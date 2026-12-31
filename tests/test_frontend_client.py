"""Day 6 unit tests for Streamlit API client, Plotly chart helpers, and formatters."""

import json
import uuid

import httpx
import pytest

from frontend.api_client import APIError, ProcureAIAPIClient
from frontend.components.charts import (
    build_component_score_chart,
    build_node_latency_chart,
    build_price_vs_score_scatter,
    build_run_comparison_chart,
    build_vendor_radar_chart,
)
from frontend.components.ui import format_indian_money


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_api_client_auth_upload_report_and_hitl() -> None:
    run_id = str(uuid.uuid4())
    req_id = str(uuid.uuid4())
    seen: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-123",
                    "token_type": "bearer",
                    "user": {"role": "analyst"},
                },
            )
        if request.url.path == "/api/v1/quotations/upload":
            return httpx.Response(
                201,
                json={"request_id": req_id, "uploaded_count": 1, "deduplicated_count": 0},
            )
        if request.url.path == "/api/v1/procurement/analyze":
            body = json.loads(request.content.decode())
            assert body["request_id"] == req_id
            assert body["weights"]["price"] == 40.0
            return httpx.Response(202, json={"id": run_id, "status": "queued"})
        if request.url.path == f"/api/v1/procurement/{run_id}/report":
            assert request.url.params.get("format") == "pdf"
            return httpx.Response(
                200,
                content=b"%PDF-1.4 sample",
                headers={
                    "content-type": "application/pdf",
                    "content-disposition": f'attachment; filename="procureai-report-{run_id}.pdf"',
                },
            )
        if request.url.path == f"/api/v1/procurement/{run_id}/approve":
            body = json.loads(request.content.decode())
            assert body["override_warnings"] is True
            return httpx.Response(200, json={"id": run_id, "status": "completed"})
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "missing"}})

    api = ProcureAIAPIClient("http://backend:8000", token="tok-123", client=_mock_client(handler))

    login_res = api.login("analyst@procureai.demo", "AnalystDemo123!")
    assert login_res["access_token"] == "tok-123"

    up_res = api.upload_quotations(files=[("quote.pdf", b"%PDF-", "application/pdf")])
    assert up_res["request_id"] == req_id

    run_res = api.start_analysis(
        request_id=req_id,
        weights={
            "price": 40.0,
            "delivery": 20.0,
            "warranty": 15.0,
            "history": 15.0,
            "compliance": 10.0,
        },
    )
    assert run_res["id"] == run_id

    pdf_bytes, filename = api.download_report(run_id, fmt="pdf")
    assert pdf_bytes.startswith(b"%PDF-")
    assert filename == f"procureai-report-{run_id}.pdf"

    approved = api.approve_run(run_id, comment="Looks good", override_warnings=True)
    assert approved["status"] == "completed"

    assert all(auth == "Bearer tok-123" for _, _, auth in seen)


def test_api_client_parses_structured_error_envelope() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={
                "error": {
                    "code": "FORBIDDEN",
                    "message": "Role 'analyst' is not authorized.",
                    "request_id": "req-abc",
                    "details": {"required_roles": ["procurement_manager"]},
                }
            },
        )

    api = ProcureAIAPIClient("http://backend:8000", client=_mock_client(handler))
    with pytest.raises(APIError) as exc_info:
        api.approve_run(str(uuid.uuid4()))

    err = exc_info.value
    assert err.status_code == 403
    assert err.code == "FORBIDDEN"
    assert err.request_id == "req-abc"
    assert "analyst" in err.message


def test_chart_builders_and_money_formatter() -> None:
    scores = [
        {
            "vendor_code": "VND-A",
            "vendor_name": "Apex Enterprise",
            "currency": "INR",
            "total_price": "3500000.00",
            "delivery_days": 7,
            "warranty_months": 36,
            "eligible_for_award": True,
            "price_score": 90.0,
            "delivery_score": 100.0,
            "warranty_score": 100.0,
            "history_score": 92.0,
            "compliance_score": 100.0,
            "weighted_score": 94.8,
        },
        {
            "vendor_code": "VND-B",
            "vendor_name": "TechNova",
            "currency": "INR",
            "total_price": "3300000.00",
            "delivery_days": 10,
            "warranty_months": 24,
            "eligible_for_award": True,
            "price_score": 100.0,
            "delivery_score": 70.0,
            "warranty_score": 66.7,
            "history_score": 80.0,
            "compliance_score": 90.0,
            "weighted_score": 85.0,
        },
    ]
    assert build_component_score_chart(scores) is not None
    assert build_vendor_radar_chart(scores) is not None
    assert build_price_vs_score_scatter(scores) is not None
    assert build_node_latency_chart(
        [{"node_name": "supervisor", "attempt": 1, "status": "completed", "duration_ms": 120.0}]
    ) is not None
    assert build_run_comparison_chart(
        [
            {
                "id": str(uuid.uuid4()),
                "weights": {"price": 40, "delivery": 20, "warranty": 15},
                "scores": scores,
            }
        ]
    ) is not None

    # Empty states return None cleanly
    assert build_component_score_chart([]) is None
    assert build_vendor_radar_chart([]) is None
    assert build_price_vs_score_scatter([]) is None
    assert build_node_latency_chart([]) is None
    assert build_run_comparison_chart([]) is None

    assert format_indian_money("3500000", "INR") == "INR 35,00,000.00"
    assert format_indian_money("1234.5", "USD") == "USD 1,234.50"
    assert format_indian_money(None) == "N/A"
