"""Procurement report generators (Markdown and executive ReportLab PDF)."""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# Corporate palette matching the Streamlit dashboard
_NAVY = colors.HexColor("#0F172A")
_SLATE = colors.HexColor("#334155")
_MUTED = colors.HexColor("#64748B")
_BLUE = colors.HexColor("#2563EB")
_BLUE_LIGHT = colors.HexColor("#EFF6FF")
_GREEN = colors.HexColor("#059669")
_GREEN_LIGHT = colors.HexColor("#ECFDF5")
_AMBER = colors.HexColor("#B45309")
_AMBER_LIGHT = colors.HexColor("#FFFBEB")
_RED = colors.HexColor("#B91C1C")
_RED_LIGHT = colors.HexColor("#FEF2F2")
_BG_CARD = colors.HexColor("#F8FAFC")
_BORDER = colors.HexColor("#CBD5E1")
_ROW_ALT = colors.HexColor("#F1F5F9")
_WHITE = colors.white

_CHART_SERIES = [
    colors.HexColor("#2563EB"),  # Weighted
    colors.HexColor("#059669"),  # Price
    colors.HexColor("#7C3AED"),  # Delivery
    colors.HexColor("#D97706"),  # Warranty
    colors.HexColor("#0891B2"),  # History
]


def _sanitize_text(value: Any) -> str:
    """Normalize unsupported Helvetica glyphs (e.g. INR symbol, curly quotes) for PDF rendering."""
    if value is None:
        return ""
    text = str(value)
    replacements = {
        "\u20b9": "INR ",
        "\u2013": "-",
        "\u2014": "--",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2192": "->",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    # Strip any remaining non-latin-1 characters safely so Helvetica renders cleanly.
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _esc(value: Any) -> str:
    """Escape text for ReportLab Paragraph XML and sanitize non-latin-1 glyphs."""
    return escape(_sanitize_text(value)).replace("\n", "<br/>")


def _fmt_indian_int(n: int) -> str:
    s = str(abs(n))
    if len(s) <= 3:
        out = s
    else:
        last3 = s[-3:]
        rest = s[:-3]
        groups: list[str] = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        out = ",".join(groups) + "," + last3
    return f"-{out}" if n < 0 else out


def _fmt_money(amount: Any, currency: str | None = "INR") -> str:
    """Format currency using Indian grouping for INR (avoiding missing rupee glyphs)."""
    if amount is None or amount == "":
        return "N/A"
    cur = (currency or "INR").upper()
    try:
        dec = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return _sanitize_text(f"{cur} {amount}")
    whole = int(dec)
    frac = abs(dec - whole)
    frac_str = f"{frac:.2f}"[1:]  # ".00"
    if cur == "INR":
        return f"INR {_fmt_indian_int(whole)}{frac_str}"
    return f"{cur} {dec:,.2f}"


def _build_pdf_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "brand": ParagraphStyle(
            "Brand",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=19,
            leading=23,
            textColor=_WHITE,
            spaceAfter=2,
        ),
        "brand_sub": ParagraphStyle(
            "BrandSub",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#CBD5E1"),
        ),
        "section": ParagraphStyle(
            "Section",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=14,
            textColor=_NAVY,
            spaceBefore=10,
            spaceAfter=4,
        ),
        "subsection": ParagraphStyle(
            "SubSection",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=_SLATE,
            spaceBefore=6,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "Body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8.5,
            leading=11.5,
            textColor=_SLATE,
            spaceAfter=3,
        ),
        "small": ParagraphStyle(
            "Small",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.5,
            leading=10,
            textColor=_SLATE,
        ),
        "small_bold": ParagraphStyle(
            "SmallBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=10,
            textColor=_NAVY,
        ),
        "kpi_label": ParagraphStyle(
            "KpiLabel",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=6.8,
            leading=8.5,
            textColor=_MUTED,
        ),
        "kpi_value": ParagraphStyle(
            "KpiValue",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=12.5,
            textColor=_NAVY,
        ),
        "email_body": ParagraphStyle(
            "EmailBody",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=7.3,
            leading=9.8,
            textColor=_NAVY,
        ),
        "badge_white": ParagraphStyle(
            "BadgeWhite",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=_WHITE,
            alignment=1,
        ),
    }


def _status_color(approval_status: str) -> colors.Color:
    normalized = (approval_status or "").lower()
    if normalized == "approved":
        return _GREEN
    if normalized == "rejected":
        return _RED
    if normalized in {"pending_approval", "awaiting_approval", "revision_requested"}:
        return _AMBER
    return _BLUE


def _build_score_chart(scores: list[dict[str, Any]], width: float) -> Drawing | None:
    """Create a native ReportLab grouped bar chart of weighted & component scores."""
    plottable = [s for s in scores if s.get("weighted_score") is not None][:6]
    if not plottable:
        return None

    height = 155
    drawing = Drawing(width, height)
    labels = [
        _sanitize_text((s.get("vendor_code") or s.get("vendor_name") or "Vendor")[:14])
        for s in plottable
    ]
    series_defs = [
        ("Weighted", "weighted_score"),
        ("Price", "price_score"),
        ("Delivery", "delivery_score"),
        ("Warranty", "warranty_score"),
        ("History", "history_score"),
    ]
    data = [
        [float(s.get(key)) if s.get(key) is not None else 0.0 for s in plottable]
        for _, key in series_defs
    ]

    chart = VerticalBarChart()
    chart.x = 34
    chart.y = 32
    chart.width = width - 48
    chart.height = height - 66
    chart.data = data
    chart.valueAxis.valueMin = 0
    chart.valueAxis.valueMax = 100
    chart.valueAxis.valueStep = 20
    chart.valueAxis.labels.fontName = "Helvetica"
    chart.valueAxis.labels.fontSize = 6.5
    chart.valueAxis.labels.fillColor = _MUTED
    chart.valueAxis.strokeColor = _BORDER
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = "Helvetica-Bold"
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.fillColor = _NAVY
    chart.categoryAxis.strokeColor = _BORDER
    chart.groupSpacing = 12
    chart.barSpacing = 1.5
    for idx, clr in enumerate(_CHART_SERIES):
        chart.bars[idx].fillColor = clr
        chart.bars[idx].strokeColor = None

    title = String(
        width / 2,
        height - 14,
        "Vendor Weighted & Component Scores (0 - 100)",
        fontName="Helvetica-Bold",
        fontSize=8.5,
        fillColor=_NAVY,
        textAnchor="middle",
    )

    legend = Legend()
    legend.x = 34
    legend.y = 10
    legend.dx = 7
    legend.dy = 7
    legend.fontName = "Helvetica"
    legend.fontSize = 6.8
    legend.boxAnchor = "sw"
    legend.columnMaximum = 1
    legend.deltax = 62
    legend.colorNamePairs = [(_CHART_SERIES[i], series_defs[i][0]) for i in range(len(series_defs))]

    drawing.add(title)
    drawing.add(chart)
    drawing.add(legend)
    return drawing


def _section_heading(title: str, styles: dict[str, ParagraphStyle], width: float) -> Table:
    """Section title with a subtle bottom accent rule."""
    tbl = Table(
        [[Paragraph(_esc(title), styles["section"])]],
        colWidths=[width],
    )
    tbl.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LINEBELOW", (0, 0), (-1, -1), 1.0, _BLUE),
            ]
        )
    )
    return tbl


def generate_pdf_report(
    *,
    run_id: str,
    request_id: str,
    user_query: str,
    approval_status: str,
    scores: list[dict[str, Any]],
    recommendation: dict[str, Any] | None,
    weights: dict[str, float] | None = None,
    negotiation_strategy: dict[str, Any] | None = None,
    negotiation_email: dict[str, Any] | None = None,
    review_result: dict[str, Any] | None = None,
    approval_decisions: list[dict[str, Any]] | None = None,
    node_executions: list[dict[str, Any]] | None = None,
    revision_count: int = 0,
    degraded: bool = False,
    is_draft: bool = False,
) -> bytes:
    """Render an executive, evidence-backed procurement decision report as PDF bytes."""
    buf = BytesIO()
    margin = 14 * mm
    page_w, page_h = A4
    content_w = page_w - (2 * margin)
    styles = _build_pdf_styles()
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    short_run = run_id[:8]

    def draw_page_chrome(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        # Top accent stripe
        canvas.setFillColor(_BLUE)
        canvas.rect(0, page_h - 4, page_w, 4, stroke=0, fill=1)

        # Diagonal DRAFT watermark when awaiting human approval
        if is_draft:
            canvas.saveState()
            canvas.translate(page_w / 2, page_h / 2)
            canvas.rotate(42)
            canvas.setFont("Helvetica-Bold", 38)
            canvas.setFillColor(colors.Color(0.72, 0.11, 0.11, alpha=0.10))
            canvas.drawCentredString(0, 10, "DRAFT")
            canvas.setFont("Helvetica-Bold", 18)
            canvas.drawCentredString(0, -18, "AWAITING APPROVAL")
            canvas.restoreState()

        # Footer rule & text
        canvas.setStrokeColor(_BORDER)
        canvas.setLineWidth(0.5)
        canvas.line(margin, 12 * mm, page_w - margin, 12 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(_MUTED)
        footer_left = f"ProcureAI Decision Report | Run {short_run} | Generated {generated_at}"
        if is_draft:
            footer_left += " | DRAFT"
        canvas.drawString(margin, 8.2 * mm, _sanitize_text(footer_left))
        canvas.drawRightString(page_w - margin, 8.2 * mm, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=14 * mm,
        bottomMargin=17 * mm,
        title=f"ProcureAI Procurement Report - {short_run}",
        author="ProcureAI Autonomous Procurement Platform",
    )

    story: list[Any] = []

    # 1. Header Banner
    badge_bg = _status_color(approval_status)
    badge_label = approval_status.replace("_", " ").upper()
    banner = Table(
        [
            [
                Paragraph("ProcureAI", styles["brand"]),
                Paragraph(_esc(badge_label), styles["badge_white"]),
            ],
            [
                Paragraph(
                    "Autonomous Procurement &amp; Vendor Intelligence Decision Report",
                    styles["brand_sub"],
                ),
                Paragraph(
                    _esc("DRAFT - HUMAN REVIEW" if is_draft else "DECISION RECORD"),
                    ParagraphStyle(
                        "BadgeSub",
                        fontName="Helvetica",
                        fontSize=6.8,
                        textColor=colors.HexColor("#E2E8F0"),
                        alignment=1,
                    ),
                ),
            ],
        ],
        colWidths=[content_w * 0.72, content_w * 0.28],
    )
    banner.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _NAVY),
                ("BACKGROUND", (1, 0), (1, 0), badge_bg),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (0, -1), 12),
                ("RIGHTPADDING", (0, 0), (0, -1), 8),
                ("LEFTPADDING", (1, 0), (1, -1), 6),
                ("RIGHTPADDING", (1, 0), (1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, 0), 10),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
                ("TOPPADDING", (0, 1), (-1, 1), 2),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 10),
                ("ROUNDEDCORNERS", [4, 4, 4, 4]),
            ]
        )
    )
    story.append(banner)
    story.append(Spacer(1, 6))

    # Draft banner warning if awaiting approval
    if is_draft:
        warn_tbl = Table(
            [
                [
                    Paragraph(
                        "<b>DRAFT REPORT - AWAITING HUMAN APPROVAL:</b> "
                        "This report reflects agent recommendations and drafts prior to final "
                        "procurement manager sign-off. Do not transmit vendor emails without "
                        "explicit approval.",
                        ParagraphStyle(
                            "DraftWarn",
                            fontName="Helvetica",
                            fontSize=8,
                            leading=10.5,
                            textColor=_RED,
                        ),
                    )
                ]
            ],
            colWidths=[content_w],
        )
        warn_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), _RED_LIGHT),
                    ("BOX", (0, 0), (-1, -1), 0.8, _RED),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.append(warn_tbl)
        story.append(Spacer(1, 5))

    # Metadata strip
    meta_cells = [
        ("RUN ID", short_run + "..."),
        ("REQUEST ID", request_id[:8] + "..."),
        ("GENERATED", generated_at),
        ("REVISIONS", str(revision_count)),
        ("DEGRADED MODE", "Yes" if degraded else "No"),
    ]
    meta_tbl = Table(
        [
            [
                Paragraph(
                    f"<b>{_esc(label)}</b><br/>{_esc(val)}",
                    ParagraphStyle(
                        "MetaCell",
                        fontName="Helvetica",
                        fontSize=7.3,
                        leading=10,
                        textColor=_SLATE,
                    ),
                )
                for label, val in meta_cells
            ]
        ],
        colWidths=[content_w / len(meta_cells)] * len(meta_cells),
    )
    meta_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _BG_CARD),
                ("BOX", (0, 0), (-1, -1), 0.5, _BORDER),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(meta_tbl)

    # 2. Business Request
    story.append(_section_heading("1. Business Request", styles, content_w))
    req_tbl = Table([[Paragraph(_esc(user_query), styles["body"])]], colWidths=[content_w])
    req_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _BLUE_LIGHT),
                ("LINEBEFORE", (0, 0), (0, -1), 2.5, _BLUE),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(req_tbl)

    # 3. Recommendation
    story.append(_section_heading("2. Executive Recommendation", styles, content_w))
    if recommendation and recommendation.get("recommended_vendor_code"):
        rec_cur = recommendation.get("currency") or "INR"
        kpi_data = [
            (
                "RECOMMENDED VENDOR",
                f"{recommendation.get('recommended_vendor_name') or 'N/A'}\n"
                f"({recommendation.get('recommended_vendor_code')})",
            ),
            (
                "WEIGHTED SCORE",
                f"{recommendation.get('weighted_score')}/100"
                if recommendation.get("weighted_score") is not None
                else "N/A",
            ),
            ("TOTAL PRICE", _fmt_money(recommendation.get("total_price"), rec_cur)),
            (
                "DELIVERY",
                f"{recommendation.get('delivery_days')} days"
                if recommendation.get("delivery_days") is not None
                else "N/A",
            ),
            (
                "WARRANTY",
                f"{recommendation.get('warranty_months')} mo"
                if recommendation.get("warranty_months") is not None
                else "N/A",
            ),
            ("CONFIDENCE", str(recommendation.get("confidence") or "N/A").upper()),
        ]
        kpi_row = [
            [
                Paragraph(_esc(lbl), styles["kpi_label"]),
                Spacer(1, 2),
                Paragraph(_esc(val), styles["kpi_value"]),
            ]
            for lbl, val in kpi_data
        ]
        kpi_tbl = Table(
            [kpi_row[:3], kpi_row[3:]],
            colWidths=[content_w / 3] * 3,
        )
        kpi_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), _GREEN_LIGHT),
                    ("BOX", (0, 0), (-1, -1), 0.7, _GREEN),
                    ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#A7F3D0")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(kpi_tbl)
        story.append(Spacer(1, 5))

        appr = recommendation.get("approval_requirement") or {}
        if appr.get("required_approver"):
            min_q = appr.get("min_quotations_required")
            ev_q = appr.get("quotations_evaluated")
            story.append(
                Paragraph(
                    f"<b>Approval Policy:</b> {_esc(appr.get('required_approver'))} "
                    f"(Quotes evaluated: {_esc(ev_q)} / min required: {_esc(min_q)}, "
                    f"source: {_esc(appr.get('policy_source', 'approval_thresholds.md'))})",
                    styles["body"],
                )
            )

        narr = recommendation.get("narrative") or {}
        if narr.get("executive_summary"):
            story.append(Paragraph(_esc(narr["executive_summary"]), styles["body"]))
        if narr.get("key_tradeoffs"):
            story.append(Paragraph("Key Trade-Offs", styles["subsection"]))
            for item in narr["key_tradeoffs"]:
                story.append(Paragraph(f"* {_esc(item)}", styles["small"]))
        if narr.get("risks_and_uncertainties"):
            story.append(Paragraph("Risks &amp; Uncertainties", styles["subsection"]))
            for item in narr["risks_and_uncertainties"]:
                story.append(Paragraph(f"* {_esc(item)}", styles["small"]))
        if narr.get("cited_evidence"):
            cited = ", ".join(_sanitize_text(c) for c in narr["cited_evidence"])
            story.append(
                Paragraph(f"<b>Cited Evidence:</b> {_esc(cited)}", styles["small"])
            )
    else:
        story.append(
            Paragraph(
                "No eligible vendor could be recommended automatically for award.",
                styles["body"],
            )
        )

    # 4. Vendor Comparison Table + Native Bar Chart
    story.append(_section_heading("3. Vendor Comparison &amp; Scoring", styles, content_w))
    headers = [
        "Rank",
        "Vendor",
        "Total Price",
        "Delivery",
        "Warranty",
        "Score",
        "Eligible",
        "Flags",
    ]
    rows: list[list[Any]] = [
        [
            Paragraph(
                _esc(h),
                ParagraphStyle(
                    "TH",
                    fontName="Helvetica-Bold",
                    fontSize=7.2,
                    textColor=_WHITE,
                ),
            )
            for h in headers
        ]
    ]
    for s in scores:
        rank = str(s.get("rank")) if s.get("rank") is not None else "-"
        vendor = (
            f"{s.get('vendor_name') or s.get('original_filename')}\n"
            f"({s.get('vendor_code') or 'N/A'})"
        )
        price = _fmt_money(s.get("total_price"), s.get("currency"))
        delivery = f"{s.get('delivery_days')} d" if s.get("delivery_days") is not None else "N/A"
        warranty = (
            f"{s.get('warranty_months')} mo" if s.get("warranty_months") is not None else "N/A"
        )
        wscore = (
            f"{float(s.get('weighted_score')):.1f}"
            if s.get("weighted_score") is not None
            else "N/A"
        )
        eligible = "Yes" if s.get("eligible_for_award") else "No"
        flags = (
            "; ".join((s.get("disqualification_reasons") or []) + (s.get("flags") or [])) or "-"
        )
        rows.append(
            [
                Paragraph(_esc(rank), styles["small_bold"]),
                Paragraph(_esc(vendor), styles["small"]),
                Paragraph(_esc(price), styles["small"]),
                Paragraph(_esc(delivery), styles["small"]),
                Paragraph(_esc(warranty), styles["small"]),
                Paragraph(_esc(wscore), styles["small_bold"]),
                Paragraph(_esc(eligible), styles["small"]),
                Paragraph(_esc(flags), styles["small"]),
            ]
        )
    col_widths = [
        content_w * 0.06,
        content_w * 0.23,
        content_w * 0.16,
        content_w * 0.08,
        content_w * 0.09,
        content_w * 0.08,
        content_w * 0.08,
        content_w * 0.22,
    ]
    comp_tbl = Table(rows, colWidths=col_widths, repeatRows=1)
    comp_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _NAVY),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [_WHITE, _ROW_ALT]),
                ("GRID", (0, 0), (-1, -1), 0.35, _BORDER),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(comp_tbl)
    story.append(Spacer(1, 6))

    # Embedded chart
    chart_drawing = _build_score_chart(scores, content_w)
    if chart_drawing is not None:
        story.append(KeepTogether([chart_drawing, Spacer(1, 4)]))

    # Scoring weights formula box
    effective_w = weights or {
        "price": 40,
        "delivery": 20,
        "warranty": 15,
        "history": 15,
        "compliance": 10,
    }
    w_items = [
        ("Price", f"{float(effective_w.get('price', 40)):.0f}%"),
        ("Delivery", f"{float(effective_w.get('delivery', 20)):.0f}%"),
        ("Warranty", f"{float(effective_w.get('warranty', 15)):.0f}%"),
        ("History", f"{float(effective_w.get('history', 15)):.0f}%"),
        ("Compliance", f"{float(effective_w.get('compliance', 10)):.0f}%"),
    ]
    w_tbl = Table(
        [
            [
                Paragraph(
                    "<b>Scoring Weights</b> (deterministic formula, normalized 0-100):  "
                    + "  |  ".join(f"{k}: <b>{v}</b>" for k, v in w_items),
                    styles["small"],
                )
            ]
        ],
        colWidths=[content_w],
    )
    w_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), _BG_CARD),
                ("BOX", (0, 0), (-1, -1), 0.4, _BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(w_tbl)

    # 5. Negotiation Package
    if negotiation_strategy or negotiation_email:
        story.append(
            _section_heading("4. Negotiation Strategy &amp; Email Draft", styles, content_w)
        )
        if negotiation_strategy:
            story.append(
                Paragraph(
                    f"<b>Objective:</b> {_esc(negotiation_strategy.get('objective', 'N/A'))}",
                    styles["body"],
                )
            )
            targets = negotiation_strategy.get("targets") or {}
            if targets:
                cur = targets.get("currency") or "INR"
                t_rows = [
                    [
                        Paragraph("<b>Current Total</b>", styles["small"]),
                        Paragraph("<b>Target Total</b>", styles["small"]),
                        Paragraph("<b>Est. Savings</b>", styles["small"]),
                        Paragraph("<b>Discount Band</b>", styles["small"]),
                        Paragraph("<b>Payment Terms</b>", styles["small"]),
                        Paragraph("<b>Target Warranty</b>", styles["small"]),
                    ],
                    [
                        Paragraph(
                            _esc(_fmt_money(targets.get("current_total_price"), cur)),
                            styles["small"],
                        ),
                        Paragraph(
                            _esc(_fmt_money(targets.get("target_total_price"), cur)),
                            styles["small_bold"],
                        ),
                        Paragraph(
                            _esc(_fmt_money(targets.get("recommended_savings"), cur)),
                            styles["small_bold"],
                        ),
                        Paragraph(
                            _esc(
                                f"{targets.get('discount_band_min_pct')}%-"
                                f"{targets.get('discount_band_max_pct')}%"
                            ),
                            styles["small"],
                        ),
                        Paragraph(
                            _esc(targets.get("target_payment_terms") or "N/A"),
                            styles["small"],
                        ),
                        Paragraph(
                            _esc(f"{targets.get('target_warranty_months')} mo")
                            if targets.get("target_warranty_months") is not None
                            else "N/A",
                            styles["small"],
                        ),
                    ],
                ]
                t_tbl = Table(t_rows, colWidths=[content_w / 6] * 6)
                t_tbl.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), _BLUE_LIGHT),
                            ("GRID", (0, 0), (-1, -1), 0.35, _BORDER),
                            ("LEFTPADDING", (0, 0), (-1, -1), 4),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ]
                    )
                )
                story.append(t_tbl)
                story.append(Spacer(1, 4))

            concessions = negotiation_strategy.get("target_concessions") or []
            if concessions:
                story.append(Paragraph("Target Concessions", styles["subsection"]))
                for c in concessions:
                    story.append(Paragraph(f"* {_esc(c)}", styles["small"]))

        if negotiation_email:
            story.append(Spacer(1, 4))
            email_header = (
                f"<b>DRAFT VENDOR EMAIL (HUMAN SEND REQUIRED - NEVER SENT AUTONOMOUSLY)</b><br/>"
                f"<b>To:</b> {_esc(negotiation_email.get('to_vendor_name'))} "
                f"({_esc(negotiation_email.get('to_email') or 'email pending')}) | "
                f"<b>Tone:</b> {_esc(negotiation_email.get('tone'))}<br/>"
                f"<b>Subject:</b> {_esc(negotiation_email.get('subject'))}"
            )
            email_body_text = _sanitize_text(negotiation_email.get("body") or "")
            email_tbl = Table(
                [
                    [Paragraph(email_header, styles["small"])],
                    [Preformatted(email_body_text, styles["email_body"], maxLineLength=96)],
                ],
                colWidths=[content_w],
            )
            email_tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (0, 0), _AMBER_LIGHT),
                        ("BACKGROUND", (0, 1), (0, 1), _BG_CARD),
                        ("BOX", (0, 0), (-1, -1), 0.6, _AMBER),
                        ("LINEBELOW", (0, 0), (0, 0), 0.5, _AMBER),
                        ("LEFTPADDING", (0, 0), (-1, -1), 7),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            story.append(KeepTogether([email_tbl]))

    # 6. Quality & Compliance Review
    if review_result:
        story.append(_section_heading("5. Quality &amp; Compliance Review", styles, content_w))
        r_status = "PASSED" if review_result.get("passed") else "REVIEW FLAGGED"
        leak = "Yes" if review_result.get("competitor_leak_detected") else "No"
        blocking = "Yes" if review_result.get("has_blocking_warnings") else "No"
        story.append(
            Paragraph(
                f"<b>Status:</b> {_esc(r_status)} | "
                f"<b>Blocking Warnings:</b> {_esc(blocking)} | "
                f"<b>Competitor Leak Detected:</b> {_esc(leak)}<br/>"
                f"{_esc(review_result.get('summary') or '')}",
                styles["body"],
            )
        )
        r_findings = review_result.get("findings") or []
        if r_findings:
            f_rows = [
                [
                    Paragraph("<b>Severity</b>", styles["small_bold"]),
                    Paragraph("<b>Code</b>", styles["small_bold"]),
                    Paragraph("<b>Finding</b>", styles["small_bold"]),
                ]
            ]
            for f in r_findings:
                sev = str(f.get("severity", "info")).upper()
                f_rows.append(
                    [
                        Paragraph(_esc(sev), styles["small_bold"]),
                        Paragraph(_esc(f.get("code") or "-"), styles["small"]),
                        Paragraph(_esc(f.get("message") or "-"), styles["small"]),
                    ]
                )
            f_tbl = Table(
                f_rows,
                colWidths=[content_w * 0.13, content_w * 0.25, content_w * 0.62],
                repeatRows=1,
            )
            f_tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), _ROW_ALT),
                        ("GRID", (0, 0), (-1, -1), 0.35, _BORDER),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                    ]
                )
            )
            story.append(f_tbl)

    # 7. Human Approval Audit Trail
    story.append(_section_heading("6. Human Approval Audit Trail", styles, content_w))
    if approval_decisions:
        d_rows = [
            [
                Paragraph("<b>Action</b>", styles["small_bold"]),
                Paragraph("<b>Actor</b>", styles["small_bold"]),
                Paragraph("<b>Role</b>", styles["small_bold"]),
                Paragraph("<b>Override</b>", styles["small_bold"]),
                Paragraph("<b>Comment</b>", styles["small_bold"]),
                Paragraph("<b>Timestamp</b>", styles["small_bold"]),
            ]
        ]
        for dec in approval_decisions:
            d_rows.append(
                [
                    Paragraph(_esc(str(dec.get("action") or "").upper()), styles["small_bold"]),
                    Paragraph(_esc(dec.get("actor_name") or "-"), styles["small"]),
                    Paragraph(_esc(dec.get("actor_role") or "-"), styles["small"]),
                    Paragraph("Yes" if dec.get("override_warnings") else "No", styles["small"]),
                    Paragraph(_esc(dec.get("comment") or "-"), styles["small"]),
                    Paragraph(_esc(dec.get("created_at") or "-"), styles["small"]),
                ]
            )
        d_tbl = Table(
            d_rows,
            colWidths=[
                content_w * 0.14,
                content_w * 0.16,
                content_w * 0.16,
                content_w * 0.08,
                content_w * 0.28,
                content_w * 0.18,
            ],
            repeatRows=1,
        )
        d_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), _ROW_ALT),
                    ("GRID", (0, 0), (-1, -1), 0.35, _BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ]
            )
        )
        story.append(d_tbl)
    else:
        story.append(
            Paragraph(
                f"Current approval status: <b>{_esc(approval_status)}</b>. "
                "No human approval decisions recorded yet.",
                styles["body"],
            )
        )

    # 8. Node Execution Telemetry Appendix
    if node_executions:
        story.append(_section_heading("7. Agent Execution Telemetry", styles, content_w))
        n_rows = [
            [
                Paragraph("<b>Agent / Node</b>", styles["small_bold"]),
                Paragraph("<b>Attempt</b>", styles["small_bold"]),
                Paragraph("<b>Status</b>", styles["small_bold"]),
                Paragraph("<b>Duration (ms)</b>", styles["small_bold"]),
                Paragraph("<b>Error Class</b>", styles["small_bold"]),
            ]
        ]
        for ne in node_executions:
            dur = (
                f"{float(ne['duration_ms']):.1f}"
                if ne.get("duration_ms") is not None
                else "-"
            )
            n_rows.append(
                [
                    Paragraph(_esc(ne.get("node_name") or "-"), styles["small"]),
                    Paragraph(_esc(ne.get("attempt", 1)), styles["small"]),
                    Paragraph(_esc(str(ne.get("status") or "-").upper()), styles["small"]),
                    Paragraph(_esc(dur), styles["small"]),
                    Paragraph(_esc(ne.get("error_class") or "-"), styles["small"]),
                ]
            )
        n_tbl = Table(
            n_rows,
            colWidths=[
                content_w * 0.32,
                content_w * 0.12,
                content_w * 0.18,
                content_w * 0.18,
                content_w * 0.20,
            ],
            repeatRows=1,
        )
        n_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), _ROW_ALT),
                    ("GRID", (0, 0), (-1, -1), 0.35, _BORDER),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(n_tbl)

    doc.build(story, onFirstPage=draw_page_chrome, onLaterPages=draw_page_chrome)
    return buf.getvalue()


def generate_markdown_report(
    *,
    run_id: str,
    request_id: str,
    user_query: str,
    approval_status: str,
    scores: list[dict[str, Any]],
    recommendation: dict[str, Any] | None,
    negotiation_strategy: dict[str, Any] | None = None,
    negotiation_email: dict[str, Any] | None = None,
    review_result: dict[str, Any] | None = None,
    human_decision: dict[str, Any] | None = None,
    revision_count: int = 0,
    degraded: bool = False,
) -> str:
    """Build a structured, evidence-backed Markdown procurement report."""
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        "# ProcureAI Procurement Decision Report",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Request ID:** `{request_id}`",
        f"- **Generated:** {generated_at}",
        f"- **Approval Status:** `{approval_status}`",
        f"- **Manager Revisions:** {revision_count}",
        f"- **Degraded Mode:** {'Yes' if degraded else 'No'}",
        "",
        "## Business Request",
        "",
        user_query,
        "",
    ]

    # Recommendation Summary
    lines.append("## Recommendation")
    lines.append("")
    if recommendation and recommendation.get("recommended_vendor_code"):
        lines.extend(
            [
                f"- **Recommended Vendor:** {recommendation.get('recommended_vendor_name')} "
                f"(`{recommendation.get('recommended_vendor_code')}`)",
                f"- **Weighted Score:** {recommendation.get('weighted_score')}/100",
                f"- **Total Price:** {recommendation.get('currency')} "
                f"{recommendation.get('total_price')}",
                f"- **Delivery:** {recommendation.get('delivery_days')} days",
                f"- **Warranty:** {recommendation.get('warranty_months')} months",
                f"- **Confidence:** {recommendation.get('confidence')}",
            ]
        )
        appr = recommendation.get("approval_requirement") or {}
        if appr.get("required_approver"):
            lines.append(f"- **Required Approver Policy:** {appr.get('required_approver')}")
        narr = recommendation.get("narrative") or {}
        if narr.get("executive_summary"):
            lines.extend(["", narr["executive_summary"]])
        if narr.get("cited_evidence"):
            lines.extend(
                [
                    "",
                    "**Cited Evidence:** " + ", ".join(f"`{c}`" for c in narr["cited_evidence"]),
                ]
            )
    else:
        lines.append("No eligible vendor could be recommended automatically for award.")
    lines.append("")

    # Vendor Comparison Table
    lines.extend(
        [
            "## Vendor Comparison",
            "",
            "| Rank | Vendor | Total Price | Delivery (d) | Warranty (mo) | Score | Eligible "
            "| Flags |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for s in scores:
        rank = s.get("rank") if s.get("rank") is not None else "-"
        vendor = (
            f"{s.get('vendor_name') or s.get('original_filename')} "
            f"({s.get('vendor_code') or 'N/A'})"
        )
        price = (
            f"{s.get('currency') or ''} {s.get('total_price')}"
            if s.get("total_price") is not None
            else "N/A"
        )
        delivery = s.get("delivery_days") if s.get("delivery_days") is not None else "N/A"
        warranty = s.get("warranty_months") if s.get("warranty_months") is not None else "N/A"
        wscore = s.get("weighted_score") if s.get("weighted_score") is not None else "N/A"
        eligible = "Yes" if s.get("eligible_for_award") else "No"
        flags = (
            "; ".join((s.get("disqualification_reasons") or []) + (s.get("flags") or [])) or "-"
        )
        lines.append(
            f"| {rank} | {vendor} | {price} | {delivery} | {warranty} | {wscore} "
            f"| {eligible} | {flags} |"
        )
    lines.append("")

    # Negotiation Strategy & Email Draft
    if negotiation_strategy or negotiation_email:
        lines.extend(["## Negotiation Package", ""])
        if negotiation_strategy:
            lines.append(f"**Objective:** {negotiation_strategy.get('objective', '')}")
            targets = negotiation_strategy.get("targets") or {}
            if targets:
                lines.extend(
                    [
                        "",
                        f"- **Target Total:** {targets.get('currency')} "
                        f"{targets.get('target_total_price')} "
                        f"({targets.get('recommended_discount_pct')}% discount, est. savings "
                        f"{targets.get('currency')} {targets.get('recommended_savings')})",
                        f"- **Discount Band:** {targets.get('discount_band_min_pct')}%–"
                        f"{targets.get('discount_band_max_pct')}%",
                        f"- **Target Payment Terms:** {targets.get('target_payment_terms')}",
                        f"- **Target Warranty:** {targets.get('target_warranty_months')} months",
                    ]
                )
            concessions = negotiation_strategy.get("target_concessions") or []
            if concessions:
                lines.extend(["", "**Target Concessions:**"])
                lines.extend(f"- {c}" for c in concessions)
        if negotiation_email:
            lines.extend(
                [
                    "",
                    "### Draft Vendor Negotiation Email (Human Send Required)",
                    "",
                    f"- **To:** {negotiation_email.get('to_vendor_name')} "
                    f"({negotiation_email.get('to_email') or 'email pending'})",
                    f"- **Subject:** {negotiation_email.get('subject')}",
                    f"- **Tone:** {negotiation_email.get('tone')}",
                    "",
                    "```text",
                    str(negotiation_email.get("body") or ""),
                    "```",
                ]
            )
        lines.append("")

    # Quality Review Summary
    if review_result:
        lines.extend(
            [
                "## Quality & Compliance Review",
                "",
                f"- **Passed:** {'Yes' if review_result.get('passed') else 'No'}",
                f"- **Blocking Warnings:** "
                f"{'Yes' if review_result.get('has_blocking_warnings') else 'No'}",
                f"- **Competitor Leak Detected:** "
                f"{'Yes' if review_result.get('competitor_leak_detected') else 'No'}",
                f"- **Summary:** {review_result.get('summary')}",
            ]
        )
        r_findings = review_result.get("findings") or []
        if r_findings:
            lines.append("")
            for f in r_findings:
                sev = str(f.get("severity", "info")).upper()
                lines.append(f"- **[{sev}] `{f.get('code')}`:** {f.get('message')}")
        lines.append("")

    # Human Decision
    lines.extend(["## Human Approval Decision", ""])
    if human_decision:
        lines.extend(
            [
                f"- **Action:** `{human_decision.get('action')}`",
                f"- **Actor:** {human_decision.get('actor_name')} "
                f"({human_decision.get('actor_role')})",
                f"- **Override Warnings:** "
                f"{'Yes' if human_decision.get('override_warnings') else 'No'}",
                f"- **Comment:** {human_decision.get('comment') or 'N/A'}",
            ]
        )
    else:
        lines.append(f"Approval status: `{approval_status}`.")
    lines.append("")

    return "\n".join(lines)
