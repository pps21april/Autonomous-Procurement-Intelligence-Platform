"""Day 6 tests: ReportLab PDF generation and /report?format=pdf API integration."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import AnalysisRun, ApprovalDecision, NodeExecution, ProcurementRequest
from app.services.report_service import _fmt_money, _sanitize_text, generate_pdf_report


def _sample_scores() -> list[dict[str, Any]]:
    return [
        {
            "rank": 1,
            "quotation_id": str(uuid.uuid4()),
            "original_filename": "vendor_a_apex.pdf",
            "vendor_code": "VND-A-APEX",
            "vendor_name": "Apex Enterprise Systems",
            "currency": "INR",
            "total_price": "3500000.00",
            "delivery_days": 7,
            "warranty_months": 36,
            "eligible_for_award": True,
            "price_score": 88.0,
            "delivery_score": 100.0,
            "warranty_score": 100.0,
            "history_score": 92.0,
            "compliance_score": 100.0,
            "weighted_score": 94.0,
            "flags": [],
            "disqualification_reasons": [],
        },
        {
            "rank": 2,
            "quotation_id": str(uuid.uuid4()),
            "original_filename": "vendor_b_technova.xlsx",
            "vendor_code": "VND-B-TECHNOVA",
            "vendor_name": "TechNova Solutions",
            "currency": "INR",
            "total_price": "3300000.00",
            "delivery_days": 10,
            "warranty_months": 24,
            "eligible_for_award": True,
            "price_score": 100.0,
            "delivery_score": 70.0,
            "warranty_score": 66.7,
            "history_score": 78.0,
            "compliance_score": 85.0,
            "weighted_score": 84.2,
            "flags": ["shorter_warranty"],
            "disqualification_reasons": [],
        },
        {
            "rank": 3,
            "quotation_id": str(uuid.uuid4()),
            "original_filename": "vendor_c_vertex.docx",
            "vendor_code": "VND-C-VERTEX",
            "vendor_name": "Vertex Hardware Pvt Ltd",
            "currency": "INR",
            "total_price": "3700000.00",
            "delivery_days": 15,
            "warranty_months": 36,
            "eligible_for_award": False,
            "price_score": 76.0,
            "delivery_score": 45.0,
            "warranty_score": 100.0,
            "history_score": 65.0,
            "compliance_score": 70.0,
            "weighted_score": 72.1,
            "flags": [],
            "disqualification_reasons": ["exceeds_delivery_sla"],
        },
    ]


def _sample_recommendation() -> dict[str, Any]:
    return {
        "recommended_vendor_code": "VND-A-APEX",
        "recommended_vendor_name": "Apex Enterprise Systems",
        "weighted_score": 94.0,
        "currency": "INR",
        "total_price": "3500000.00",
        "delivery_days": 7,
        "warranty_months": 36,
        "confidence": "high",
        "approval_requirement": {
            "required_approver": "VP Procurement / CFO",
            "min_quotations_required": 3,
            "quotations_evaluated": 3,
            "policy_source": "approval_thresholds.md",
        },
        "narrative": {
            "executive_summary": (
                "Apex offers the best risk-adjusted value at ₹35,00,000 with 7-day SLA "
                "and 36-month onsite warranty."
            ),
            "key_tradeoffs": ["INR 2,00,000 higher than TechNova, offset by faster SLA."],
            "risks_and_uncertainties": ["Confirm bulk battery replacement SLA clause."],
            "cited_evidence": ["PO-2025-101", "approval_thresholds.md"],
        },
    }


def test_money_and_sanitize_helpers() -> None:
    assert _fmt_money("3500000", "INR") == "INR 35,00,000.00"
    assert _fmt_money(Decimal("12500.5"), "USD") == "USD 12,500.50"
    assert _fmt_money(None, "INR") == "N/A"
    assert "INR " in _sanitize_text("Price is ₹35,00,000 — firm → net 45")


def test_generate_pdf_report_full_completed_run() -> None:
    pdf = generate_pdf_report(
        run_id=str(uuid.uuid4()),
        request_id=str(uuid.uuid4()),
        user_query="Compare 500 laptops quotations with ₹35L budget and draft negotiation email.",
        approval_status="approved",
        scores=_sample_scores(),
        recommendation=_sample_recommendation(),
        weights={"price": 40, "delivery": 20, "warranty": 15, "history": 15, "compliance": 10},
        negotiation_strategy={
            "objective": "Achieve 5% volume discount while holding 36-month warranty.",
            "targets": {
                "currency": "INR",
                "current_total_price": "3500000.00",
                "target_total_price": "3325000.00",
                "recommended_savings": "175000.00",
                "discount_band_min_pct": 3,
                "discount_band_max_pct": 7,
                "target_payment_terms": "Net 45",
                "target_warranty_months": 36,
            },
            "target_concessions": ["Volume discount 5%", "Free doorstep spares"],
        },
        negotiation_email={
            "to_vendor_name": "Apex Enterprise Systems",
            "to_email": "sales@apex.example",
            "subject": "Commercial Review — 500 Corporate Laptops RFQ",
            "tone": "collaborative",
            "body": (
                "Dear Apex Team,\n\nWe value our prior orders (PO-2025-101) "
                "and propose INR 33,25,000."
            ),
        },
        review_result={
            "passed": True,
            "has_blocking_warnings": False,
            "competitor_leak_detected": False,
            "summary": "All policy and confidentiality checks passed.",
            "findings": [
                {
                    "severity": "info",
                    "code": "PO_GROUNDED",
                    "message": "Referenced PO-2025-101 verified in SQL.",
                }
            ],
        },
        approval_decisions=[
            {
                "action": "approve",
                "actor_name": "Vikram Mehta",
                "actor_role": "procurement_manager",
                "override_warnings": False,
                "comment": "Approved to proceed with negotiation email.",
                "created_at": "2026-12-30 15:00 UTC",
            }
        ],
        node_executions=[
            {
                "node_name": "document_agent",
                "attempt": 1,
                "status": "completed",
                "duration_ms": 1420.5,
                "error_class": None,
            },
            {
                "node_name": "evaluation_agent",
                "attempt": 1,
                "status": "completed",
                "duration_ms": 480.2,
                "error_class": None,
            },
        ],
        revision_count=1,
        degraded=False,
        is_draft=False,
    )
    assert pdf.startswith(b"%PDF-")
    assert len(pdf) > 2000


def test_generate_pdf_report_draft_and_empty_edge_case() -> None:
    draft_pdf = generate_pdf_report(
        run_id=str(uuid.uuid4()),
        request_id=str(uuid.uuid4()),
        user_query="Compare vendors with missing data.",
        approval_status="pending_approval",
        scores=[],
        recommendation=None,
        is_draft=True,
        degraded=True,
    )
    assert draft_pdf.startswith(b"%PDF-")
    assert len(draft_pdf) > 1000


async def _seed_run(
    db_session: AsyncSession,
    *,
    status: str,
    approval_status: str | None = None,
) -> AnalysisRun:
    req = ProcurementRequest(
        title="500 Corporate Laptops RFQ",
        user_query="Compare 500 laptop quotes and prepare negotiation email.",
        item_category="IT Hardware",
        requested_quantity=500,
        currency="INR",
        status="draft",
    )
    db_session.add(req)
    await db_session.flush()

    run = AnalysisRun(
        request_id=req.id,
        user_query=req.user_query,
        status=status,
        approval_status=approval_status,
        weights_json={"price": 40, "delivery": 20, "warranty": 15, "history": 15, "compliance": 10},
        scores_json=_sample_scores(),
        recommendation_json=_sample_recommendation(),
        degraded=False,
    )
    db_session.add(run)
    await db_session.flush()

    if status == "completed":
        db_session.add(
            ApprovalDecision(
                run_id=run.id,
                action="approve",
                actor_name="Vikram Mehta",
                actor_role="procurement_manager",
                comment="Proceed.",
                override_warnings=False,
                resulting_status="approved",
            )
        )
    db_session.add(
        NodeExecution(
            run_id=run.id,
            node_name="evaluation_agent",
            attempt=1,
            status="completed",
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            duration_ms=250.0,
        )
    )
    await db_session.commit()
    await db_session.refresh(run)
    return run


async def test_report_endpoint_pdf_and_markdown_formats(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    completed = await _seed_run(db_session, status="completed", approval_status="approved")
    paused = await _seed_run(
        db_session, status="awaiting_approval", approval_status="pending_approval"
    )
    running = await _seed_run(db_session, status="running")

    # PDF for completed run
    pdf_resp = await client.get(f"/api/v1/procurement/{completed.id}/report?format=pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert f'procureai-report-{completed.id}.pdf' in pdf_resp.headers["content-disposition"]
    assert pdf_resp.content.startswith(b"%PDF-")

    # PDF draft for awaiting_approval run
    draft_pdf = await client.get(f"/api/v1/procurement/{paused.id}/report?format=pdf")
    assert draft_pdf.status_code == 200
    assert draft_pdf.content.startswith(b"%PDF-")

    # Default format remains Markdown (backward compatibility)
    md_default = await client.get(f"/api/v1/procurement/{completed.id}/report")
    assert md_default.status_code == 200
    assert "text/markdown" in md_default.headers["content-type"]
    assert "# ProcureAI Procurement Decision Report" in md_default.text

    # Explicit invalid format -> 422
    bad_fmt = await client.get(f"/api/v1/procurement/{completed.id}/report?format=docx")
    assert bad_fmt.status_code == 422

    # Running run -> 409 conflict
    busy = await client.get(f"/api/v1/procurement/{running.id}/report?format=pdf")
    assert busy.status_code == 409

    # Missing auth header -> 401
    unauth = await client.get(
        f"/api/v1/procurement/{completed.id}/report?format=pdf",
        headers={"Authorization": ""},
    )
    assert unauth.status_code == 401
