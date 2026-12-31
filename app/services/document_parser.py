"""Deterministic document parsers for PDF, XLSX (with safe formula evaluation), and DOCX."""

import ast
import io
import operator
import re
from dataclasses import dataclass, field
from typing import Any

import pymupdf
from docx import Document
from openpyxl import load_workbook
from openpyxl.utils import range_boundaries

from app.core.errors import AppError

_CELL_REF_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")
_SUM_CALL_RE = re.compile(
    r"\bSUM\(\s*\$?([A-Za-z]{1,3}\$?\d+)\s*:\s*\$?([A-Za-z]{1,3}\$?\d+)\s*\)",
    re.IGNORECASE,
)

_SAFE_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}

_SAFE_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class DocumentParseError(AppError):
    """Raised when a document cannot be parsed deterministically."""

    def __init__(self, message: str, *, code: str = "DOCUMENT_PARSE_ERROR") -> None:
        super().__init__(message, code=code, status_code=422)


@dataclass(frozen=True)
class ParsedDocument:
    """Normalized text extracted from a quotation file."""

    parser_name: str
    text: str
    page_or_sheet_count: int
    formula_evaluations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _safe_eval_arithmetic(expr: str) -> float:
    """Safely evaluate numeric arithmetic expressions (+, -, *, /, unary +/-) via AST."""
    tree = ast.parse(expr, mode="eval")

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Div) and right == 0:
                raise ZeroDivisionError("Division by zero in Excel formula")
            return float(_SAFE_BIN_OPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
            return float(_SAFE_UNARY_OPS[type(node.op)](_eval(node.operand)))
        raise ValueError(f"Unsupported expression node: {type(node).__name__}")

    return _eval(tree)


def _to_float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _format_number(value: float) -> str:
    if value.is_integer():
        return str(int(value))
    return f"{value:.2f}"


def _evaluate_excel_formula(
    formula: str,
    ws_values: Any,
    ws_formulas: Any,
    _visiting: set[str] | None = None,
) -> float:
    """Safely evaluate simple uncached Excel formulas (cell refs, +, -, *, /, SUM ranges)."""
    visiting = set(_visiting or ())
    raw_expr = formula.strip().lstrip("=")
    if not raw_expr:
        raise ValueError("Empty formula")

    def _cell_numeric(coord: str) -> float:
        norm = coord.replace("$", "").upper()
        if norm in visiting:
            raise ValueError(f"Circular reference detected at {norm}")
        cached = _to_float_or_none(ws_values[norm].value)
        if cached is not None:
            return cached
        raw_cell = ws_formulas[norm].value
        if isinstance(raw_cell, str) and raw_cell.startswith("="):
            return _evaluate_excel_formula(
                raw_cell,
                ws_values,
                ws_formulas,
                _visiting=visiting | {norm},
            )
        if raw_cell is None:
            return 0.0
        raise ValueError(f"Non-numeric cell referenced: {norm}")

    def _replace_sum(match: re.Match[str]) -> str:
        start_ref = match.group(1).replace("$", "").upper()
        end_ref = match.group(2).replace("$", "").upper()
        min_col, min_row, max_col, max_row = range_boundaries(f"{start_ref}:{end_ref}")
        total = 0.0
        for row in ws_formulas.iter_rows(
            min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col
        ):
            for cell in row:
                total += _cell_numeric(cell.coordinate)
        return repr(total)

    expanded = _SUM_CALL_RE.sub(_replace_sum, raw_expr)

    # Reject any remaining function calls or unsupported characters before AST evaluation.
    if re.search(r"[A-Za-z_]\w*\s*\(", expanded):
        raise ValueError(f"Unsupported Excel function in formula: {formula}")

    def _replace_ref(match: re.Match[str]) -> str:
        coord = f"{match.group(1).upper()}{match.group(2)}"
        return repr(_cell_numeric(coord))

    numeric_expr = _CELL_REF_RE.sub(_replace_ref, expanded)
    return _safe_eval_arithmetic(numeric_expr)


def parse_pdf(data: bytes) -> ParsedDocument:
    """Extract text page-by-page from a digital PDF using PyMuPDF."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise DocumentParseError(f"Failed to open PDF: {exc}") from exc

    try:
        pages: list[str] = []
        for idx, page in enumerate(doc, start=1):
            text = (page.get_text("text") or "").strip()
            if text:
                pages.append(f"--- Page {idx} ---\n{text}")
        page_count = len(doc)
    finally:
        doc.close()

    combined = "\n\n".join(pages).strip()
    if not combined:
        raise DocumentParseError(
            "PDF contains no extractable text (scanned/image-only PDFs require OCR, "
            "which is not supported in Day 2 MVP).",
            code="NO_EXTRACTABLE_TEXT",
        )

    return ParsedDocument(
        parser_name="pymupdf",
        text=combined,
        page_or_sheet_count=page_count,
    )


def parse_xlsx(data: bytes) -> ParsedDocument:
    """Extract rows from all worksheets and safely evaluate uncached basic formulas."""
    try:
        wb_values = load_workbook(io.BytesIO(data), data_only=True)
        wb_formulas = load_workbook(io.BytesIO(data), data_only=False)
    except Exception as exc:
        raise DocumentParseError(f"Failed to open XLSX workbook: {exc}") from exc

    sections: list[str] = []
    formula_evals: list[str] = []
    warnings: list[str] = []

    try:
        sheet_names = list(wb_formulas.sheetnames)
        for sheet_name in sheet_names:
            ws_v = wb_values[sheet_name]
            ws_f = wb_formulas[sheet_name]
            sheet_lines: list[str] = [f"--- Sheet: {sheet_name} ---"]

            for row_idx in range(1, ws_f.max_row + 1):
                rendered_cells: list[str] = []
                row_has_data = False
                for col_idx in range(1, ws_f.max_column + 1):
                    cell_f = ws_f.cell(row=row_idx, column=col_idx)
                    cell_v = ws_v.cell(row=row_idx, column=col_idx)
                    raw_val = cell_f.value
                    cached_val = cell_v.value

                    if isinstance(raw_val, str) and raw_val.startswith("="):
                        row_has_data = True
                        if cached_val is not None:
                            rendered = f"{cached_val} [formula: {raw_val}]"
                        else:
                            try:
                                computed = _evaluate_excel_formula(
                                    raw_val, ws_v, ws_f, _visiting={cell_f.coordinate.upper()}
                                )
                                formatted = _format_number(computed)
                                rendered = f"{formatted} [evaluated from {raw_val}]"
                                formula_evals.append(
                                    f"{sheet_name}!{cell_f.coordinate}: {raw_val} = {formatted}"
                                )
                            except Exception as exc:
                                rendered = f"[UNRESOLVED_FORMULA: {raw_val}]"
                                warnings.append(
                                    f"Could not evaluate formula at "
                                    f"{sheet_name}!{cell_f.coordinate} ({raw_val}): {exc}"
                                )
                        rendered_cells.append(rendered)
                    elif raw_val is not None and str(raw_val).strip() != "":
                        row_has_data = True
                        rendered_cells.append(str(raw_val).strip())
                    else:
                        rendered_cells.append("")

                if row_has_data:
                    # Trim trailing empty cells for cleaner LLM prompt context.
                    while rendered_cells and rendered_cells[-1] == "":
                        rendered_cells.pop()
                    sheet_lines.append(" | ".join(rendered_cells))

            if len(sheet_lines) > 1:
                sections.append("\n".join(sheet_lines))
    finally:
        wb_values.close()
        wb_formulas.close()

    combined = "\n\n".join(sections).strip()
    if not combined:
        raise DocumentParseError(
            "XLSX workbook contains no extractable cell content.",
            code="NO_EXTRACTABLE_TEXT",
        )

    return ParsedDocument(
        parser_name="openpyxl",
        text=combined,
        page_or_sheet_count=len(sheet_names),
        formula_evaluations=formula_evals,
        warnings=warnings,
    )


def parse_docx(data: bytes) -> ParsedDocument:
    """Extract headings, paragraphs, and tables from a DOCX file."""
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError(f"Failed to open DOCX document: {exc}") from exc

    blocks: list[str] = []

    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    if paragraphs:
        blocks.append("--- Document Text ---\n" + "\n".join(paragraphs))

    for t_idx, table in enumerate(doc.tables, start=1):
        rows: list[str] = [f"--- Table {t_idx} ---"]
        for row in table.rows:
            cells = [cell.text.replace("\n", " ").strip() for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if len(rows) > 1:
            blocks.append("\n".join(rows))

    combined = "\n\n".join(blocks).strip()
    if not combined:
        raise DocumentParseError(
            "DOCX document contains no extractable text or tables.",
            code="NO_EXTRACTABLE_TEXT",
        )

    return ParsedDocument(
        parser_name="python-docx",
        text=combined,
        page_or_sheet_count=1 + len(doc.tables),
    )


def parse_document(file_extension: str, data: bytes) -> ParsedDocument:
    """Dispatch document bytes to the appropriate deterministic parser."""
    ext = file_extension.lower()
    if ext == ".pdf":
        return parse_pdf(data)
    if ext == ".xlsx":
        return parse_xlsx(data)
    if ext == ".docx":
        return parse_docx(data)
    raise DocumentParseError(
        f"Unsupported extension for parsing: '{ext}'", code="UNSUPPORTED_FORMAT"
    )
