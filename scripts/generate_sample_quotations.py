"""Generate realistic sample vendor quotation files (PDF, XLSX, DOCX).

Demo scenario: Procurement of 500 enterprise laptops
- Vendor A (Apex Enterprise Systems): INR 35,00,000 | 7-day delivery | 36-month warranty (PDF)
- Vendor B (TechNova Solutions):      INR 33,00,000 | 10-day delivery | 24-month warranty (XLSX)
- Vendor C (Vertex Hardware Pvt Ltd): INR 37,00,000 | 15-day delivery | 36-month warranty (DOCX)
"""

from pathlib import Path

import pymupdf
from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

OUTPUT_DIR = Path("data/sample_quotations")


def generate_vendor_a_pdf(output_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)  # A4

    lines = [
        ("APEX ENTERPRISE SYSTEMS", 18, True),
        ("Formal Vendor Quotation — Enterprise IT Hardware", 11, False),
        ("-" * 72, 10, False),
        ("Quotation No: APEX-Q-2026-501", 10, False),
        ("Date: 2026-12-28   |   Valid Until: 2027-01-27", 10, False),
        ("Vendor Code: VND-A-APEX", 10, False),
        ("Contact: Rohan Mehta <enterprise.sales@apexsystems.example.in>", 10, False),
        ("Location: Bengaluru, KA", 10, False),
        ("", 8, False),
        ("Customer RFQ: Procurement of 500 Laptops (Corporate Fleet Refresh)", 11, True),
        ("Note: Illustrative commercial figures aligned with ProcureAI demo scenario.", 9, False),
        ("", 6, False),
        ("Commercial Line Items:", 11, True),
        ("  1. Enterprise Business Laptop (14\" FHD, 16GB RAM, 512GB SSD)", 10, False),
        ("     Quantity: 500 units", 10, False),
        ("     Base Unit Rate: INR 6,800.00   |   Extended: INR 34,00,000.00", 10, False),
        ("  2. Onsite Imaging & Asset Tagging (500 units)", 10, False),
        ("     Flat Service Fee: INR 1,00,000.00", 10, False),
        ("-" * 72, 10, False),
        ("TOTAL QUOTED PRICE: INR 35,00,000.00 (INR 35.0 Lakhs, inclusive of taxes)", 12, True),
        ("", 8, False),
        ("Delivery & SLA Terms:", 11, True),
        ("  - Delivery Timeline: 7 calendar days from PO issuance", 10, False),
        ("  - Warranty: 36 months comprehensive onsite warranty (NBD SLA)", 10, False),
        ("  - Payment Terms: Net 30 days from delivery acceptance", 10, False),
        ("  - Compliance: ISO 9001:2015 & ISO 27001 certified", 10, False),
        ("  - Replacement Policy: Dead-on-arrival swap within 24 hours", 10, False),
        ("", 8, False),
        ("Authorized Signatory: Rohan Mehta, Enterprise Accounts Lead", 10, False),
    ]

    y = 60
    for text, size, bold in lines:
        if size == 0:
            continue
        if text:
            fontname = "hebo" if bold else "helv"
            page.insert_text((48, y), text, fontsize=size, fontname=fontname)
        y += max(size + 8, 12)

    doc.save(str(output_path))
    doc.close()


def generate_vendor_b_xlsx(output_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Quotation"

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    title_font = Font(bold=True, size=14)
    bold_font = Font(bold=True)

    ws["A1"] = "TECHNOVA SOLUTIONS — VENDOR QUOTATION"
    ws["A1"].font = title_font
    ws.merge_cells("A1:F1")

    meta = [
        ("Quotation No", "TN-QT-2026-882"),
        ("Vendor Name", "TechNova Solutions"),
        ("Vendor Code", "VND-B-TECHNOVA"),
        ("Contact", "Priya Nair <bids@technovasolutions.example.in>"),
        ("Date", "2026-12-28"),
        ("Valid Until", "2027-01-20"),
        ("Delivery Timeline (days)", 10),
        ("Warranty (months)", 24),
        ("Payment Terms", "Net 45"),
        ("ISO Certified", "Yes (ISO 9001:2015)"),
    ]
    for idx, (label, value) in enumerate(meta, start=3):
        ws.cell(row=idx, column=1, value=label).font = bold_font
        ws.cell(row=idx, column=2, value=value)

    table_start = 14
    headers = [
        "Item Code",
        "Description",
        "Quantity",
        "Unit Price (INR)",
        "Currency",
        "Total (INR)",
    ]
    for col, text in enumerate(headers, start=1):
        cell = ws.cell(row=table_start, column=col, value=text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    rows = [
        ("TN-LT-14", "Business Laptop 14\" (16GB/512GB SSD)", 500, 6400, "INR", "=C15*D15"),
        ("TN-LOG-01", "Standard Logistics & Bulk Packaging", 1, 100000, "INR", "=C16*D16"),
    ]
    for offset, row in enumerate(rows, start=1):
        for col, value in enumerate(row, start=1):
            ws.cell(row=table_start + offset, column=col, value=value)

    total_row = table_start + len(rows) + 1
    ws.cell(row=total_row, column=5, value="GRAND TOTAL").font = bold_font
    total_cell = ws.cell(row=total_row, column=6, value="=SUM(F15:F16)")
    total_cell.font = bold_font

    ws.cell(row=total_row + 2, column=1, value="Notes").font = bold_font
    ws.cell(
        row=total_row + 2,
        column=2,
        value=(
            "Illustrative demo pricing: INR 33,00,000 total. "
            "Optional 36-mo warranty upgrade available."
        ),
    )

    widths = {"A": 26, "B": 42, "C": 12, "D": 18, "E": 14, "F": 18}
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    wb.save(str(output_path))


def generate_vendor_c_docx(output_path: Path) -> None:
    doc = Document()
    doc.add_heading("VERTEX HARDWARE PVT LTD", level=1)
    doc.add_paragraph("Commercial Proposal — 500 Enterprise Laptops")

    meta_table = doc.add_table(rows=6, cols=2)
    meta_table.style = "Light Grid Accent 1"
    meta_rows = [
        ("Quotation Reference", "VH-PROP-2026-319"),
        ("Vendor Code", "VND-C-VERTEX"),
        ("Contact Person", "Ankit Sharma <quotes@vertexhardware.example.in>"),
        ("Location", "Gurugram, HR"),
        ("Quotation Date / Validity", "2026-12-28 / Valid for 30 days"),
        ("Compliance Status", "ISO certification renewal in progress"),
    ]
    for i, (k, v) in enumerate(meta_rows):
        meta_table.rows[i].cells[0].text = k
        meta_table.rows[i].cells[1].text = v

    doc.add_heading("Pricing Schedule", level=2)
    price_table = doc.add_table(rows=4, cols=4)
    price_table.style = "Light Grid Accent 1"
    headers = ["Description", "Quantity", "Unit Price (INR)", "Extended Total (INR)"]
    for j, h in enumerate(headers):
        price_table.rows[0].cells[j].text = h

    items = [
        ("Enterprise Laptop 14\" (16GB RAM, 512GB NVMe SSD)", "500", "7,200.00", "36,00,000.00"),
        ("Extended Handling & Insured Delivery", "1", "1,00,000.00", "1,00,000.00"),
        ("GRAND TOTAL (INR, incl. taxes)", "-", "-", "37,00,000.00"),
    ]
    for i, row in enumerate(items, start=1):
        for j, val in enumerate(row):
            price_table.rows[i].cells[j].text = val

    doc.add_heading("Commercial Terms & SLA", level=2)
    doc.add_paragraph("Delivery Timeline: 15 calendar days from confirmed PO", style="List Bullet")
    doc.add_paragraph("Warranty: 36 months standard onsite warranty", style="List Bullet")
    doc.add_paragraph("Payment Terms: Net 30 days", style="List Bullet")
    doc.add_paragraph(
        "Note: Illustrative commercial figures aligned with the ProcureAI demo scenario."
    )

    doc.save(str(output_path))


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    generate_vendor_a_pdf(OUTPUT_DIR / "vendor_a_apex_500_laptops.pdf")
    generate_vendor_b_xlsx(OUTPUT_DIR / "vendor_b_technova_500_laptops.xlsx")
    generate_vendor_c_docx(OUTPUT_DIR / "vendor_c_vertex_500_laptops.docx")
    print(f"Generated 3 sample quotation files in {OUTPUT_DIR.resolve()}")


if __name__ == "__main__":
    main()
