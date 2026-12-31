"""Unit tests for deterministic PDF, XLSX (with formula evaluation), and DOCX parsers."""

import io
from pathlib import Path

import pymupdf
import pytest
from openpyxl import Workbook

from app.services.document_parser import DocumentParseError, parse_document

SAMPLE_DIR = Path("data/sample_quotations")


def test_parse_sample_vendor_a_pdf() -> None:
    pdf_bytes = (SAMPLE_DIR / "vendor_a_apex_500_laptops.pdf").read_bytes()
    parsed = parse_document(".pdf", pdf_bytes)

    assert parsed.parser_name == "pymupdf"
    assert parsed.page_or_sheet_count == 1
    assert "APEX ENTERPRISE SYSTEMS" in parsed.text
    assert "35,00,000.00" in parsed.text
    assert "VND-A-APEX" in parsed.text
    assert parsed.warnings == []


def test_parse_sample_vendor_b_xlsx_evaluates_uncached_formulas() -> None:
    xlsx_bytes = (SAMPLE_DIR / "vendor_b_technova_500_laptops.xlsx").read_bytes()
    parsed = parse_document(".xlsx", xlsx_bytes)

    assert parsed.parser_name == "openpyxl"
    assert "TECHNOVA SOLUTIONS" in parsed.text
    assert "3200000 [evaluated from =C15*D15]" in parsed.text
    assert "100000 [evaluated from =C16*D16]" in parsed.text
    assert "3300000 [evaluated from =SUM(F15:F16)]" in parsed.text
    assert len(parsed.formula_evaluations) == 3
    assert parsed.warnings == []


def test_parse_sample_vendor_c_docx() -> None:
    docx_bytes = (SAMPLE_DIR / "vendor_c_vertex_500_laptops.docx").read_bytes()
    parsed = parse_document(".docx", docx_bytes)

    assert parsed.parser_name == "python-docx"
    assert "VERTEX HARDWARE PVT LTD" in parsed.text
    assert "VND-C-VERTEX" in parsed.text
    assert "37,00,000.00" in parsed.text
    assert "Table 1" in parsed.text
    assert "Table 2" in parsed.text


def test_parse_blank_pdf_raises_no_extractable_text() -> None:
    doc = pymupdf.open()
    doc.new_page(width=200, height=200)
    data = doc.tobytes()
    doc.close()

    with pytest.raises(DocumentParseError) as exc_info:
        parse_document(".pdf", data)

    assert exc_info.value.code == "NO_EXTRACTABLE_TEXT"


def test_parse_xlsx_flags_unsupported_formula_as_warning() -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Quote"
    ws["A1"] = "Item"
    ws["B1"] = "Price"
    ws["A2"] = "Laptop"
    ws["B2"] = "=VLOOKUP(A2,D1:E5,2,FALSE)"
    buf = io.BytesIO()
    wb.save(buf)

    parsed = parse_document(".xlsx", buf.getvalue())
    assert "[UNRESOLVED_FORMULA: =VLOOKUP(A2,D1:E5,2,FALSE)]" in parsed.text
    assert len(parsed.warnings) == 1
    assert "VLOOKUP" in parsed.warnings[0]
