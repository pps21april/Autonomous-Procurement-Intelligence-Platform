"""Offline integration tests for quotation extraction, validation rules, and API endpoints."""

from decimal import Decimal
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Vendor
from app.schemas.extraction import LLMQuotationPayload, QuotationLineItem
from app.services.extraction_service import ExtractionLLMError, get_extraction_llm

SAMPLE_DIR = Path("data/sample_quotations")


class FakeExtractionLLM:
    """Deterministic fake LLM for offline pytest runs."""

    def __init__(self, payloads: dict[str, LLMQuotationPayload | Exception]) -> None:
        self._payloads = payloads
        self.calls: list[str] = []

    @property
    def model_name(self) -> str:
        return "fake-gemini-2.5-flash"

    async def extract(self, *, filename: str, document_text: str) -> LLMQuotationPayload:
        self.calls.append(filename)
        item = self._payloads[filename]
        if isinstance(item, Exception):
            raise item
        return item


async def _seed_laptop_vendors(db_session: AsyncSession) -> tuple[Vendor, Vendor]:
    apex = Vendor(
        code="VND-A-APEX",
        name="Apex Enterprise Systems",
        category="Laptops",
        contact_email="sales@apex.example.in",
        reliability_score=Decimal("93.5"),
        is_active=True,
    )
    legacy = Vendor(
        code="VND-G-LEGACYIT",
        name="LegacyIT Traders",
        category="Laptops",
        contact_email="info@legacyit.example.in",
        reliability_score=Decimal("58.0"),
        is_active=False,
    )
    db_session.add_all([apex, legacy])
    await db_session.commit()
    await db_session.refresh(apex)
    await db_session.refresh(legacy)
    return apex, legacy


async def _upload_sample(client: AsyncClient, filename: str) -> tuple[str, str]:
    path = SAMPLE_DIR / filename
    resp = await client.post(
        "/api/v1/quotations/upload",
        files=[("files", (filename, path.read_bytes(), "application/octet-stream"))],
    )
    assert resp.status_code == 201
    body = resp.json()
    return body["request_id"], body["quotations"][0]["id"]


async def test_extract_quotation_valid_links_vendor_and_is_idempotent(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    apex, _ = await _seed_laptop_vendors(db_session)
    _, q_id = await _upload_sample(client, "vendor_a_apex_500_laptops.pdf")

    fake = FakeExtractionLLM(
        {
            "vendor_a_apex_500_laptops.pdf": LLMQuotationPayload(
                quotation_number="APEX-Q-2026-501",
                vendor_name="Apex Enterprise Systems",
                vendor_code="VND-A-APEX",
                currency="inr",
                total_price=Decimal("3500000.00"),
                delivery_days=7,
                warranty_months=36,
                payment_terms="Net 30",
                line_items=[
                    QuotationLineItem(
                        description="Enterprise Business Laptop",
                        quantity=500,
                        unit_price=Decimal("6800.00"),
                        extended_total=Decimal("3400000.00"),
                    ),
                    QuotationLineItem(
                        description="Onsite Imaging & Asset Tagging",
                        quantity=1,
                        unit_price=Decimal("100000.00"),
                        extended_total=Decimal("100000.00"),
                    ),
                ],
            )
        }
    )
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_extraction_llm] = lambda: fake

    resp = await client.post(f"/api/v1/quotations/{q_id}/extract")
    assert resp.status_code == 200
    data = resp.json()
    assert data["upload_status"] == "extracted"
    assert data["skipped"] is False
    assert data["vendor_id"] == str(apex.id)
    assert data["extracted_data"]["math_verified"] is True
    assert data["extracted_data"]["fields"]["currency"] == "INR"
    assert data["extracted_data"]["vendor_match_method"] == "vendor_code"
    assert len(fake.calls) == 1

    # Second call without force=true skips re-extraction.
    resp2 = await client.post(f"/api/v1/quotations/{q_id}/extract")
    assert resp2.status_code == 200
    assert resp2.json()["skipped"] is True
    assert len(fake.calls) == 1

    # force=true re-runs extraction.
    resp3 = await client.post(f"/api/v1/quotations/{q_id}/extract?force=true")
    assert resp3.status_code == 200
    assert resp3.json()["skipped"] is False
    assert len(fake.calls) == 2


async def test_extract_quotation_math_mismatch_and_missing_fields_needs_review(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    await _seed_laptop_vendors(db_session)
    _, q_id = await _upload_sample(client, "vendor_b_technova_500_laptops.xlsx")

    fake = FakeExtractionLLM(
        {
            "vendor_b_technova_500_laptops.xlsx": LLMQuotationPayload(
                vendor_name="Unknown New Bidder",
                currency="INR",
                total_price=Decimal("3300000.00"),
                delivery_days=10,
                warranty_months=None,  # Missing required field
                line_items=[
                    QuotationLineItem(
                        description="Business Laptop 14",
                        quantity=500,
                        unit_price=Decimal("6400.00"),
                        extended_total=Decimal("3200000.00"),
                    ),
                ],
            )
        }
    )
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_extraction_llm] = lambda: fake

    resp = await client.post(f"/api/v1/quotations/{q_id}/extract")
    assert resp.status_code == 200
    body = resp.json()
    assert body["upload_status"] == "needs_review"
    assert body["vendor_id"] is None
    extracted = body["extracted_data"]
    assert "warranty_months" in extracted["missing_required_fields"]
    assert extracted["math_verified"] is False
    assert len(extracted["formula_evaluations"]) == 3
    assert any("mismatch" in w.lower() for w in extracted["validation_warnings"])
    assert any("vendor could not be matched" in w.lower() for w in extracted["validation_warnings"])


async def test_extract_quotation_inactive_vendor_flagged_needs_review(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    _, legacy = await _seed_laptop_vendors(db_session)
    _, q_id = await _upload_sample(client, "vendor_c_vertex_500_laptops.docx")

    fake = FakeExtractionLLM(
        {
            "vendor_c_vertex_500_laptops.docx": LLMQuotationPayload(
                vendor_name="LegacyIT Traders",
                currency="INR",
                total_price=Decimal("500000.00"),
                delivery_days=12,
                warranty_months=12,
                line_items=[
                    QuotationLineItem(
                        description="Laptop",
                        quantity=10,
                        unit_price=Decimal("50000.00"),
                        extended_total=Decimal("500000.00"),
                    ),
                ],
            )
        }
    )
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_extraction_llm] = lambda: fake

    resp = await client.post(f"/api/v1/quotations/{q_id}/extract")
    assert resp.status_code == 200
    body = resp.json()
    assert body["upload_status"] == "needs_review"
    assert body["vendor_id"] == str(legacy.id)
    assert body["extracted_data"]["vendor_is_active"] is False
    assert any("INACTIVE" in w for w in body["extracted_data"]["validation_warnings"])


async def test_extract_quotation_llm_failure_marks_failed_and_batch_counts(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    await _seed_laptop_vendors(db_session)
    req_resp = await client.post(
        "/api/v1/procurement-requests",
        json={"title": "Laptop RFQ", "user_query": "Compare 500 laptop quotes"},
    )
    req_id = req_resp.json()["id"]

    files = [
        (
            "files",
            (
                "vendor_a_apex_500_laptops.pdf",
                (SAMPLE_DIR / "vendor_a_apex_500_laptops.pdf").read_bytes(),
                "application/pdf",
            ),
        ),
        (
            "files",
            (
                "vendor_c_vertex_500_laptops.docx",
                (SAMPLE_DIR / "vendor_c_vertex_500_laptops.docx").read_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
        ),
    ]
    upload_resp = await client.post(
        "/api/v1/quotations/upload",
        data={"request_id": req_id},
        files=files,
    )
    assert upload_resp.status_code == 201

    fake = FakeExtractionLLM(
        {
            "vendor_a_apex_500_laptops.pdf": LLMQuotationPayload(
                vendor_name="Apex Enterprise Systems",
                vendor_code="VND-A-APEX",
                currency="INR",
                total_price=Decimal("3500000.00"),
                delivery_days=7,
                warranty_months=36,
                line_items=[
                    QuotationLineItem(
                        description="Enterprise Laptop",
                        quantity=500,
                        unit_price=Decimal("7000.00"),
                        extended_total=Decimal("3500000.00"),
                    )
                ],
            ),
            "vendor_c_vertex_500_laptops.docx": ExtractionLLMError(
                "Simulated timeout", code="LLM_API_ERROR"
            ),
        }
    )
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_extraction_llm] = lambda: fake

    batch_resp = await client.post(f"/api/v1/procurement-requests/{req_id}/extract")
    assert batch_resp.status_code == 200
    batch = batch_resp.json()
    assert batch["total_count"] == 2
    assert batch["extracted_count"] == 1
    assert batch["failed_count"] == 1
    assert batch["skipped_count"] == 0
    statuses = {item["upload_status"] for item in batch["results"]}
    assert statuses == {"extracted", "extraction_failed"}
