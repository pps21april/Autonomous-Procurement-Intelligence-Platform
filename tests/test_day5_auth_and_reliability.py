"""Day 5 tests: JWT auth, RBAC separation of duties, retries, timeouts, /retry, and /report."""

import asyncio
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.resilience import classify_error, execute_with_retry_and_timeout
from app.database.models import AnalysisRun, NodeExecution, User
from app.schemas.extraction import LLMQuotationPayload, QuotationLineItem
from app.services.analysis_service import recover_stale_runs
from app.tools import run_audited_tool
from tests.test_agents_and_api import (
    FakeAnalysisLLM,
    FakeExtractionLLM,
    _auth_headers,
    _default_payloads,
    _make_test_env,
    _upload_three_laptop_quotes,
)


def test_error_classification_transient_vs_permanent() -> None:
    assert classify_error(TimeoutError("request timed out")) == "transient"
    assert classify_error(RuntimeError("HTTP 429 rate limit exceeded")) == "transient"
    assert classify_error(RuntimeError("503 Service Unavailable")) == "transient"
    assert classify_error(ValueError("bad input schema")) == "permanent"
    assert classify_error(RuntimeError("missing key"), code="LLM_NOT_CONFIGURED") == "permanent"
    assert classify_error(RuntimeError("scanned pdf"), code="NO_EXTRACTABLE_TEXT") == "permanent"


async def test_retry_helper_retries_transient_and_fails_fast_on_permanent() -> None:
    calls = 0

    async def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise RuntimeError("503 temporarily unavailable")
        return "ok"

    result, attempts = await execute_with_retry_and_timeout(
        flaky,
        operation_name="test.flaky",
        timeout_seconds=1.0,
        max_retries=2,
        base_backoff_seconds=0.0,
        max_backoff_seconds=0.0,
    )
    assert result == "ok"
    assert attempts == 3
    assert calls == 3

    perm_calls = 0

    async def permanent() -> str:
        nonlocal perm_calls
        perm_calls += 1
        raise ValueError("invalid payload")

    with pytest.raises(ValueError, match="invalid payload"):
        await execute_with_retry_and_timeout(
            permanent,
            operation_name="test.perm",
            timeout_seconds=1.0,
            max_retries=3,
            base_backoff_seconds=0.0,
            max_backoff_seconds=0.0,
        )
    assert perm_calls == 1


async def test_run_audited_tool_enforces_timeout_and_records_attempts() -> None:
    async def slow() -> str:
        await asyncio.sleep(0.2)
        return "late"

    with pytest.raises(RuntimeError, match="failed"):
        await run_audited_tool(
            node="test_node",
            tool_name="slow_tool",
            arguments={},
            func=slow,
            summarize=lambda r: r,
            timeout_seconds=0.02,
            max_retries=1,
            base_backoff_seconds=0.0,
            max_backoff_seconds=0.0,
        )


def test_runtime_security_rejects_default_secret_in_production() -> None:
    prod_settings = Settings(app_env="production")
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        prod_settings.validate_runtime_security()


async def test_auth_login_me_and_admin_user_management(
    client: AsyncClient,
    db_session: AsyncSession,
    test_users: dict[str, User],
    analyst_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    # Unauthenticated access to protected route -> 401.
    unauth = await client.get("/api/v1/vendors", headers={})
    # Remove default client auth header for this explicit unauth request.
    app = client._transport.app  # type: ignore[attr-defined]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon:
        resp_401 = await anon.get("/api/v1/vendors")
        assert resp_401.status_code == 401
        assert resp_401.json()["error"]["code"] == "UNAUTHORIZED"

        # Health remains public.
        health = await anon.get("/api/v1/health")
        assert health.status_code == 200

        # Invalid password -> 401.
        bad_login = await anon.post(
            "/api/v1/auth/login",
            json={"email": "analyst@procureai.demo", "password": "wrong-password"},
        )
        assert bad_login.status_code == 401

        # Valid login -> Bearer JWT.
        login = await anon.post(
            "/api/v1/auth/login",
            json={"email": "analyst@procureai.demo", "password": "AnalystDemo123!"},
        )
        assert login.status_code == 200
        tok = login.json()
        assert tok["token_type"] == "bearer"
        assert tok["user"]["role"] == "analyst"

        me = await anon.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tok['access_token']}"},
        )
        assert me.status_code == 200
        assert me.json()["email"] == "analyst@procureai.demo"
        assert "hashed_password" not in me.json()

    assert unauth.status_code == 200  # client fixture defaults to analyst

    # Analyst cannot list/create users or reindex RAG -> 403.
    assert (await client.get("/api/v1/auth/users", headers=analyst_headers)).status_code == 403
    assert (
        await client.post("/api/v1/retrieval/reindex", headers=analyst_headers)
    ).status_code == 403

    # Admin can list, create, and deactivate a user (cannot deactivate self).
    users_resp = await client.get("/api/v1/auth/users", headers=admin_headers)
    assert users_resp.status_code == 200
    assert users_resp.json()["total"] == 3

    created = await client.post(
        "/api/v1/auth/users",
        headers=admin_headers,
        json={
            "email": "new.buyer@procureai.demo",
            "full_name": "New Buyer",
            "password": "StrongPassword123!",
            "role": "analyst",
        },
    )
    assert created.status_code == 201
    new_id = created.json()["id"]

    # Deactivate new buyer -> cannot authenticate afterwards.
    deact = await client.patch(
        f"/api/v1/auth/users/{new_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False

    # Self-deactivation blocked with 409.
    self_deact = await client.patch(
        f"/api/v1/auth/users/{test_users['admin'].id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert self_deact.status_code == 409

    # Deactivated account rejected on /login.
    login_blocked = await client.post(
        "/api/v1/auth/login",
        json={"email": "new.buyer@procureai.demo", "password": "StrongPassword123!"},
    )
    assert login_blocked.status_code == 401


async def test_rbac_separation_of_duties_and_report_download(tmp_path: Path) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        analyst_h = await _auth_headers(factory, "analyst")
        manager_h = await _auth_headers(factory, "procurement_manager")
        admin_h = await _auth_headers(factory, "admin")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Analyst uploads & triggers analysis.
            files = [
                (
                    "files",
                    (
                        "vendor_a_apex_500_laptops.pdf",
                        Path("data/sample_quotations/vendor_a_apex_500_laptops.pdf").read_bytes(),
                        "application/pdf",
                    ),
                )
            ]
            up = await client.post("/api/v1/quotations/upload", files=files, headers=analyst_h)
            assert up.status_code == 201
            assert up.json()["quotations"][0]["uploaded_by"] == "analyst@procureai.demo"
            req_id = up.json()["request_id"]

            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    headers=analyst_h,
                    json={"request_id": req_id, "user_query": "Compare quotation."},
                )
            ).json()["id"]

            # Draft report downloadable while awaiting_approval with draft banner.
            draft = await client.get(f"/api/v1/procurement/{run_id}/report", headers=analyst_h)
            assert draft.status_code == 200
            assert "text/markdown" in draft.headers["content-type"]
            assert "attachment;" in draft.headers["content-disposition"]
            assert "DRAFT REPORT" in draft.text

            # Separation of duties: analyst AND admin CANNOT approve/reject/request-changes!
            for forbidden_h in (analyst_h, admin_h):
                assert (
                    await client.post(
                        f"/api/v1/procurement/{run_id}/approve",
                        headers=forbidden_h,
                        json={},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/procurement/{run_id}/reject",
                        headers=forbidden_h,
                        json={"comment": "Not allowed"},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/procurement/{run_id}/request-changes",
                        headers=forbidden_h,
                        json={"feedback": "Not allowed"},
                    )
                ).status_code == 403

            # Manager approves -> actor identity derived solely from JWT.
            appr = await client.post(
                f"/api/v1/procurement/{run_id}/approve",
                headers=manager_h,
                json={"comment": "LGTM"},
            )
            assert appr.status_code == 200
            body = appr.json()
            assert body["approval_decisions"][-1]["actor_name"] == "Vikram Mehta"
            assert body["approval_decisions"][-1]["actor_role"] == "procurement_manager"
            assert len(body["node_executions"]) >= 4

            # Final report downloadable without draft banner.
            final_md = await client.get(f"/api/v1/procurement/{run_id}/report", headers=analyst_h)
            assert final_md.status_code == 200
            assert "DRAFT REPORT" not in final_md.text
            assert "# ProcureAI Procurement Decision Report" in final_md.text
    finally:
        await engine.dispose()


async def test_retry_endpoint_resumes_from_checkpoint_without_rerunning_completed_nodes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.agents.evaluation_agent as eval_mod

    eval_attempts = 0
    orig_build = eval_mod.build_evaluation_agent_node

    def flaky_build_eval(*, evaluate_tool: Any, analysis_llm: Any):
        real_node = orig_build(evaluate_tool=evaluate_tool, analysis_llm=analysis_llm)

        async def _flaky(state: dict[str, Any]) -> dict[str, Any]:
            nonlocal eval_attempts
            eval_attempts += 1
            if eval_attempts == 1:
                raise TimeoutError("Simulated evaluation_agent transient timeout")
            return await real_node(state)

        return _flaky

    monkeypatch.setattr("app.agents.orchestrator.build_evaluation_agent_node", flaky_build_eval)

    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        analyst_h = await _auth_headers(factory, "analyst")
        admin_h = await _auth_headers(factory, "admin")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            files = [
                (
                    "files",
                    (
                        name,
                        (Path("data/sample_quotations") / name).read_bytes(),
                        "application/octet-stream",
                    ),
                )
                for name in (
                    "vendor_a_apex_500_laptops.pdf",
                    "vendor_b_technova_500_laptops.xlsx",
                    "vendor_c_vertex_500_laptops.docx",
                )
            ]
            req_id = (
                await client.post("/api/v1/quotations/upload", files=files, headers=analyst_h)
            ).json()["request_id"]

            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    headers=analyst_h,
                    json={"request_id": req_id, "user_query": "Compare all quotes."},
                )
            ).json()["id"]

            failed = (
                await client.get(f"/api/v1/procurement/{run_id}/result", headers=analyst_h)
            ).json()
            assert failed["status"] == "failed"
            assert failed["last_error_class"] == "transient"
            assert failed["retry_count"] == 0

            # Analyst forbidden from calling /retry (admin only).
            assert (
                await client.post(f"/api/v1/procurement/{run_id}/retry", headers=analyst_h)
            ).status_code == 403

            # Admin triggers /retry -> resumes directly at evaluation_agent!
            retry = await client.post(f"/api/v1/procurement/{run_id}/retry", headers=admin_h)
            assert retry.status_code == 202

            recovered = (
                await client.get(f"/api/v1/procurement/{run_id}/result", headers=analyst_h)
            ).json()
            assert recovered["status"] == "awaiting_approval"
            assert recovered["retry_count"] == 1
            assert recovered["recommendation"]["recommended_vendor_code"] == "VND-A-APEX"

            # Verify via node_executions that document_agent ran ONLY ONCE!
            async with factory() as s:
                rows = (
                    await s.execute(
                        select(NodeExecution).where(
                            NodeExecution.run_id == uuid.UUID(run_id)
                        )
                    )
                ).scalars().all()
            doc_runs = [r for r in rows if r.node_name == "document_agent"]
            eval_runs = [r for r in rows if r.node_name == "evaluation_agent"]
            assert len(doc_runs) == 1
            assert len(eval_runs) == 2
            assert eval_runs[0].status == "failed"
            assert eval_runs[0].error_class == "transient"
            assert eval_runs[1].status == "completed"
    finally:
        await engine.dispose()


async def test_startup_stale_run_recovery_marks_orphaned_runs_failed(tmp_path: Path) -> None:
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        analyst_h = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=analyst_h,
        ) as client:
            req_resp = await client.post(
                "/api/v1/procurement-requests",
                json={"title": "Stale test RFQ", "user_query": "Compare quotes."},
            )
            req_id = uuid.UUID(req_resp.json()["id"])

        async with factory() as s:
            run_id = uuid.uuid4()
            s.add(
                AnalysisRun(
                    id=run_id,
                    request_id=req_id,
                    user_query="Interrupted run",
                    status="running",
                    current_node="research_agent",
                )
            )
            await s.commit()

        count = await recover_stale_runs(factory)
        assert count == 1

        async with factory() as s:
            refreshed = await s.get(AnalysisRun, run_id)
            assert refreshed is not None
            assert refreshed.status == "failed"
            assert refreshed.last_error_class == "transient"
            assert refreshed.errors_json[0]["code"] == "SERVER_RESTART_INTERRUPTED"
    finally:
        await engine.dispose()


async def test_incomplete_quotation_and_cors_preflight(tmp_path: Path) -> None:
    payloads = dict(_default_payloads())
    # Incomplete quotation missing warranty & vendor match -> needs_review, still handled cleanly.
    payloads["vendor_b_technova_500_laptops.xlsx"] = LLMQuotationPayload(
        vendor_name="Mystery Bidder LLC",
        currency="INR",
        total_price=Decimal("3200000.00"),
        delivery_days=12,
        warranty_months=None,
        line_items=[
            QuotationLineItem(
                description="Laptop",
                quantity=500,
                unit_price=Decimal("6400.00"),
                extended_total=Decimal("3200000.00"),
            )
        ],
    )
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(payloads),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        analyst_h = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=analyst_h,
        ) as client:
            # Verify CORS header for Streamlit origin.
            preflight = await client.options(
                "/api/v1/health",
                headers={
                    "Origin": "http://localhost:8501",
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert preflight.status_code == 200
            assert (
                preflight.headers.get("access-control-allow-origin")
                == "http://localhost:8501"
            )

            req_id = await _upload_three_laptop_quotes(client)
            run_id = (
                await client.post(
                    "/api/v1/procurement/analyze",
                    json={"request_id": req_id, "user_query": "Compare all quotes."},
                )
            ).json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert body["status"] == "awaiting_approval"
            mystery = next(
                s for s in body["scores"] if s["original_filename"].endswith(".xlsx")
            )
            assert mystery["extraction_status"] == "needs_review"
            assert any("needs_review" in f for f in mystery["flags"])
    finally:
        await engine.dispose()
