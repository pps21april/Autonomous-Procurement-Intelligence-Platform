"""Unit and end-to-end offline tests for Day 4 Negotiation, Reviewer, and HITL flows."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from app.database.models import Vendor
from app.schemas.analysis import IntentClassification, NegotiationPackageLLM
from app.tools.negotiation_tools import calculate_negotiation_targets_deterministic
from app.tools.review_tools import (
    check_email_policy_compliance_deterministic,
    check_evidence_deterministic,
    validate_recommendation_deterministic,
)
from tests.test_agents_and_api import (
    FakeAnalysisLLM,
    FakeExtractionLLM,
    _auth_headers,
    _default_payloads,
    _make_test_env,
    _upload_three_laptop_quotes,
)


def test_negotiation_targets_500_units_discount_band_and_math() -> None:
    scores = [
        {
            "quotation_id": "q-1",
            "vendor_id": "v-1",
            "vendor_code": "VND-A-APEX",
            "vendor_name": "Apex Enterprise Systems",
            "currency": "INR",
            "total_price": "3500000.00",
            "delivery_days": 7,
            "warranty_months": 24,
            "payment_terms": "Net 30",
            "eligible_for_award": True,
        },
        {
            "quotation_id": "q-2",
            "vendor_id": "v-2",
            "vendor_code": "VND-B-TECHNOVA",
            "vendor_name": "TechNova Solutions",
            "currency": "INR",
            "total_price": "3300000.00",
            "delivery_days": 10,
            "warranty_months": 36,
            "payment_terms": "Net 45",
            "eligible_for_award": True,
        },
    ]
    rec = {"recommended_vendor_code": "VND-A-APEX", "recommended_quotation_id": "q-1"}
    history = {
        "v-1": {
            "contact_email": "sales@apex.example.in",
            "metrics": {"avg_unit_price": "7100.00", "po_numbers": ["PO-APEX-101"]},
        }
    }
    targets = calculate_negotiation_targets_deterministic(
        scores=scores,
        recommendation=rec,
        vendor_history_by_id=history,
        extracted_quotations=[],
        requested_quantity=500,
    )
    assert targets.discount_band_min_pct == 6.0
    assert targets.discount_band_max_pct == 8.0
    assert targets.recommended_discount_pct == 7.0
    assert targets.recommended_savings == Decimal("245000.00")
    assert targets.target_total_price == Decimal("3255000.00")
    assert targets.stretch_total_price == Decimal("3220000.00")
    assert targets.current_unit_price == Decimal("7000.00")
    assert targets.target_unit_price == Decimal("6510.00")
    assert targets.warranty_upgrade_needed is True
    assert targets.target_warranty_months == 36
    assert targets.target_payment_terms == "Net 45"
    assert "PO-APEX-101" in targets.historical_po_references


def test_email_compliance_detects_competitor_name_price_and_autosend() -> None:
    scores = [
        {
            "vendor_code": "VND-A-APEX",
            "vendor_name": "Apex Enterprise Systems",
            "original_filename": "vendor_a_apex_500_laptops.pdf",
            "total_price": "3500000.00",
            "eligible_for_award": True,
        },
        {
            "vendor_code": "VND-B-TECHNOVA",
            "vendor_name": "TechNova Solutions",
            "original_filename": "vendor_b_technova_500_laptops.xlsx",
            "total_price": "3300000.00",
            "eligible_for_award": True,
        },
    ]
    extracted = [
        {
            "extracted_data": {
                "fields": {
                    "vendor_code": "VND-B-TECHNOVA",
                    "line_items": [{"unit_price": "6600.00"}],
                }
            }
        }
    ]
    email = {
        "subject": "Match TechNova quote",
        "body": "Please beat Rs 33,00,000. This email has been sent automatically.",
    }
    res = check_email_policy_compliance_deterministic(
        negotiation_email=email,
        scores=scores,
        extracted_quotations=extracted,
        recommended_vendor_code="VND-A-APEX",
    )
    assert res["competitor_leak_detected"] is True
    assert res["compliant"] is False
    codes = {f["code"] for f in res["findings"]}
    assert "COMPETITOR_IDENTITY_LEAK" in codes
    assert "COMPETITOR_PRICE_LEAK" in codes
    assert "AUTONOMOUS_SEND_CLAIM" in codes


def test_evidence_and_recommendation_validators_catch_hallucinated_po_and_mismatch() -> None:
    ev = check_evidence_deterministic(
        recommendation={"narrative": {"executive_summary": "Per PO-FAKE-999 and PO-APEX-101."}},
        vendor_history_by_id={"v-1": {"metrics": {"po_numbers": ["PO-APEX-101"]}, "orders": []}},
        missing_history_vendors=["VND-C-VERTEX"],
    )
    assert ev["verified_po_references"] == ["PO-APEX-101"]
    assert ev["unverified_references"] == ["PO-FAKE-999"]
    assert any(f["code"] == "UNVERIFIED_PO_REFERENCE" for f in ev["findings"])

    val = validate_recommendation_deterministic(
        scores=[{"vendor_code": "VND-A", "quotation_id": "q-1", "eligible_for_award": True}],
        recommendation={"recommended_vendor_code": "VND-B", "recommended_quotation_id": "q-2"},
        approval_requirement={"meets_min_quotations": True},
    )
    assert val["valid"] is False
    assert any(f["code"] == "WINNER_SCORE_MISMATCH" for f in val["findings"])


class _LeakingThenCleanNegotiationLLM(FakeAnalysisLLM):
    """Emits a competitor leak on call 1, then fixes it on auto-retry call 2."""

    def __init__(self, *, always_leak: bool = False) -> None:
        super().__init__(
            intent=IntentClassification(
                intent="compare_and_negotiate",
                negotiation_requested=True,
                reasoning="Negotiation requested.",
                source="llm",
            )
        )
        self.calls = 0
        self.always_leak = always_leak
        self.seen_triggers: list[str] = []

    async def generate_negotiation_package(
        self, *, context: dict[str, Any]
    ) -> NegotiationPackageLLM:
        self.calls += 1
        self.seen_triggers.append(str(context.get("trigger")))
        targets = context["targets"]
        if self.always_leak or self.calls == 1:
            return NegotiationPackageLLM(
                objective="Match lowest competing bid.",
                opening_position="Reference competing offer.",
                target_concessions=["Match target total"],
                walk_away_constraints=["Keep warranty"],
                historical_leverage_points=[],
                confidence_notes=[],
                email_subject="Counter-offer request",
                email_body=(
                    "Please beat TechNova Solutions who quoted 33,00,000 for the same laptops."
                ),
                email_tone="firm",
                key_asks=["Lower price"],
            )
        return NegotiationPackageLLM(
            objective=f"Target {targets['currency']} {targets['target_total_price']}",
            opening_position="Reference internal volume benchmark.",
            target_concessions=list(targets.get("levers") or []),
            walk_away_constraints=["Keep 36-month warranty"],
            historical_leverage_points=[],
            confidence_notes=["Sanitized after auto-retry."],
            email_subject=f"Revised Offer Request - {targets['vendor_name']}",
            email_body=(
                f"Dear {targets['vendor_name']} Team,\n\n"
                f"Based on our internal volume procurement benchmark, please share a revised "
                f"offer targeting {targets['currency']} {targets['target_total_price']} "
                "with Net 45 terms and 36-month onsite warranty.\n\nBest regards,\nProcurement Team"
            ),
            email_tone="collaborative",
            key_asks=["Volume discount"],
        )


async def test_hitl_request_changes_loop_revision_cap_and_approve(tmp_path: Path) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(
            intent=IntentClassification(
                intent="compare_and_negotiate",
                negotiation_requested=True,
                reasoning="User requested negotiation.",
                source="llm",
            )
        ),
    )
    try:
        mgr_headers = await _auth_headers(factory, "procurement_manager")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=mgr_headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            start = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Compare and negotiate laptops."},
            )
            assert start.status_code == 202
            run_id = start.json()["id"]

            # Duplicate /analyze blocked while awaiting_approval.
            dup = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Duplicate run"},
            )
            assert dup.status_code == 409

            # Execute all 3 allowed manager modification cycles.
            for idx in range(1, 4):
                rc = await client.post(
                    f"/api/v1/procurement/{run_id}/request-changes",
                    json={
                        "feedback": f"Revision {idx}: emphasize Net 45 and waived imaging fee.",
                    },
                )
                assert rc.status_code == 202
                st = (await client.get(f"/api/v1/procurement/{run_id}/status")).json()
                assert st["status"] == "awaiting_approval"
                assert st["revision_count"] == idx

            # 4th modification request exceeds cap -> 409 Conflict.
            rc4 = await client.post(
                f"/api/v1/procurement/{run_id}/request-changes",
                json={
                    "feedback": "One more tweak over the cap.",
                },
            )
            assert rc4.status_code == 409

            # Approve synchronously -> 200 OK + finalized Markdown report with JWT actor identity.
            appr = await client.post(
                f"/api/v1/procurement/{run_id}/approve",
                json={
                    "comment": "Approved to send manually after review.",
                },
            )
            assert appr.status_code == 200
            body = appr.json()
            assert body["status"] == "completed"
            assert body["approval_status"] == "approved"
            assert body["revision_count"] == 3
            assert len(body["negotiation_revisions"]) == 4  # initial + 3 manager revisions
            assert len(body["approval_decisions"]) == 4  # 3 request_changes + 1 approve
            assert body["approval_decisions"][-1]["actor_name"] == "Vikram Mehta"
            assert body["approval_decisions"][-1]["actor_role"] == "procurement_manager"
            assert "Revision 3" in body["negotiation_email"]["body"]
            assert "# ProcureAI Procurement Decision Report" in body["final_report"]
            assert "VND-A-APEX" in body["final_report"]
            assert "approved" in body["final_report"]
    finally:
        await engine.dispose()


async def test_compare_only_pauses_skips_negotiation_and_promotes_on_request_changes(
    tmp_path: Path,
) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        mgr_headers = await _auth_headers(factory, "procurement_manager")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=mgr_headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            start = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Compare all vendors only."},
            )
            run_id = start.json()["id"]

            paused = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert paused["status"] == "awaiting_approval"
            assert paused["negotiation_requested"] is False
            assert paused["negotiation_email"] is None
            assert paused["review"]["passed"] is True

            # Promoting compare_only via /request-changes triggers negotiation_agent on demand.
            rc = await client.post(
                f"/api/v1/procurement/{run_id}/request-changes",
                json={
                    "feedback": "Please draft a negotiation email asking for 7% discount.",
                },
            )
            assert rc.status_code == 202

            updated = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert updated["status"] == "awaiting_approval"
            assert updated["negotiation_requested"] is True
            assert updated["negotiation_email"] is not None
            assert updated["revision_count"] == 1
            assert len(updated["negotiation_revisions"]) == 1
            assert updated["negotiation_revisions"][0]["trigger"] == "manager_feedback"
    finally:
        await engine.dispose()


async def test_reject_flow_and_report(tmp_path: Path) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        mgr_headers = await _auth_headers(factory, "procurement_manager")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=mgr_headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    json={"request_id": req_id, "user_query": "Compare laptops."},
                )
            ).json()["id"]

            rej = await client.post(
                f"/api/v1/procurement/{run_id}/reject",
                json={
                    "comment": "Freeze hardware spend until Q2.",
                },
            )
            assert rej.status_code == 200
            body = rej.json()
            assert body["status"] == "completed"
            assert body["approval_status"] == "rejected"
            assert body["approval_decisions"][-1]["actor_name"] == "Vikram Mehta"
            assert "Freeze hardware spend until Q2." in body["final_report"]
    finally:
        await engine.dispose()


async def test_reviewer_auto_retries_competitor_leak_and_clears(tmp_path: Path) -> None:
    llm = _LeakingThenCleanNegotiationLLM(always_leak=False)
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=llm,
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    json={"request_id": req_id, "user_query": "Compare and negotiate."},
                )
            ).json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert llm.calls == 2
            assert llm.seen_triggers == ["initial", "auto_retry"]
            assert body["status"] == "awaiting_approval"
            assert body["review"]["passed"] is True
            assert body["review"]["competitor_leak_detected"] is False
            assert len(body["negotiation_revisions"]) == 2
            assert body["negotiation_revisions"][1]["trigger"] == "auto_retry"
            assert body["revision_count"] == 0  # auto-retry doesn't consume manager budget
    finally:
        await engine.dispose()


async def test_persistent_leak_blocks_approve_until_override(tmp_path: Path) -> None:
    llm = _LeakingThenCleanNegotiationLLM(always_leak=True)
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=llm,
    )
    try:
        mgr_headers = await _auth_headers(factory, "procurement_manager")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=mgr_headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    json={"request_id": req_id, "user_query": "Compare and negotiate."},
                )
            ).json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert llm.calls == 2  # initial + 1 auto-retry, then stops
            assert body["review"]["has_blocking_warnings"] is True
            assert body["review"]["competitor_leak_detected"] is True

            # Normal approve blocked with 409.
            blocked = await client.post(
                f"/api/v1/procurement/{run_id}/approve",
                json={},
            )
            assert blocked.status_code == 409

            # Explicit override succeeds and records override_warnings=True in audit trail.
            overridden = await client.post(
                f"/api/v1/procurement/{run_id}/approve",
                json={
                    "comment": "Will redact before manual sending.",
                    "override_warnings": True,
                },
            )
            assert overridden.status_code == 200
            out = overridden.json()
            assert out["status"] == "completed"
            assert out["approval_status"] == "approved"
            assert out["approval_decisions"][-1]["override_warnings"] is True
    finally:
        await engine.dispose()


async def test_zero_eligible_vendors_skips_hitl_and_completes_not_required(
    tmp_path: Path,
) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        async with factory() as s:
            await s.execute(update(Vendor).values(is_active=False))
            await s.commit()

        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    json={"request_id": req_id, "user_query": "Compare and negotiate."},
                )
            ).json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert body["status"] == "completed"
            assert body["approval_status"] == "not_required"
            assert body["negotiation_email"] is None
            assert "No eligible vendor could be recommended" in body["final_report"]
    finally:
        await engine.dispose()
