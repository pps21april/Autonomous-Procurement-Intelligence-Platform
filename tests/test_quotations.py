"""Quotation upload validation, storage, and SHA-256 deduplication tests."""

import io
import zipfile
from pathlib import Path

from httpx import AsyncClient

from app.services.storage_service import LocalStorageService


def _make_fake_pdf(content: bytes = b"Vendor A laptop quotation") -> bytes:
    return b"%PDF-1.4\n" + content + b"\n%%EOF\n"


def _make_fake_zip_doc(prefix: str, marker_text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{prefix}document.xml", f"<doc>{marker_text}</doc>")
    return buf.getvalue()


async def test_multi_file_upload_auto_creates_rfq_and_deduplicates(
    client: AsyncClient,
    storage_service: LocalStorageService,
) -> None:
    pdf_bytes = _make_fake_pdf(b"Apex Quote 35L")
    xlsx_bytes = _make_fake_zip_doc("xl/", "TechNova Quote 33L")
    docx_bytes = _make_fake_zip_doc("word/", "Vertex Quote 37L")

    files = [
        ("files", ("vendor_a.pdf", pdf_bytes, "application/pdf")),
        (
            "files",
            (
                "vendor_b.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
        ),
        (
            "files",
            (
                "vendor_c.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        ),
    ]
    resp = await client.post(
        "/api/v1/quotations/upload",
        files=files,
        data={"uploaded_by": "buyer.test", "user_query": "Compare 3 laptop quotes"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["request_auto_created"] is True
    assert body["uploaded_count"] == 3
    assert body["deduplicated_count"] == 0
    assert len(body["quotations"]) == 3

    for item in body["quotations"]:
        assert storage_service.exists(item["storage_key"])
        assert item["deduplicated"] is False

    # Re-uploading the same PDF into the same RFQ must be idempotent (200 OK).
    retry = await client.post(
        "/api/v1/quotations/upload",
        files=[("files", ("vendor_a_renamed.pdf", pdf_bytes, "application/pdf"))],
        data={"request_id": body["request_id"]},
    )
    assert retry.status_code == 200
    retry_body = retry.json()
    assert retry_body["request_auto_created"] is False
    assert retry_body["uploaded_count"] == 0
    assert retry_body["deduplicated_count"] == 1
    assert retry_body["quotations"][0]["deduplicated"] is True
    assert retry_body["quotations"][0]["id"] == body["quotations"][0]["id"]

    # Confirm listing and RFQ quotation_count match 3 unique rows.
    list_resp = await client.get("/api/v1/quotations", params={"request_id": body["request_id"]})
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 3

    rfq_resp = await client.get(f"/api/v1/procurement-requests/{body['request_id']}")
    assert rfq_resp.status_code == 200
    assert rfq_resp.json()["quotation_count"] == 3


async def test_sample_quotation_files_upload_cleanly(client: AsyncClient) -> None:
    sample_dir = Path("data/sample_quotations")
    if not sample_dir.exists():
        return
    files = [
        ("files", (p.name, p.read_bytes(), "application/octet-stream"))
        for p in sorted(sample_dir.iterdir())
        if p.suffix.lower() in {".pdf", ".xlsx", ".docx"}
    ]
    assert len(files) == 3

    resp = await client.post("/api/v1/quotations/upload", files=files)
    assert resp.status_code == 201
    assert resp.json()["uploaded_count"] == 3


async def test_invalid_extension_and_spoofed_pdf_rejected(client: AsyncClient) -> None:
    bad_ext = await client.post(
        "/api/v1/quotations/upload",
        files=[("files", ("notes.txt", b"hello world", "text/plain"))],
    )
    assert bad_ext.status_code == 415
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    spoofed_pdf = await client.post(
        "/api/v1/quotations/upload",
        files=[("files", ("fake.pdf", b"not actually a pdf", "application/pdf"))],
    )
    assert spoofed_pdf.status_code == 415
    assert spoofed_pdf.json()["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"


async def test_oversized_file_rejected(client: AsyncClient) -> None:
    # test_settings limits uploads to 1 MB.
    oversized = _make_fake_pdf(b"A" * (1024 * 1024 + 50))
    resp = await client.post(
        "/api/v1/quotations/upload",
        files=[("files", ("huge.pdf", oversized, "application/pdf"))],
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
