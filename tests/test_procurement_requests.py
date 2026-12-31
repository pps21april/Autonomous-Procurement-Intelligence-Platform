"""Procurement request (RFQ) endpoint tests."""

import uuid

from httpx import AsyncClient


async def test_create_list_and_get_procurement_request(client: AsyncClient) -> None:
    payload = {
        "title": "500 Enterprise Laptops Q1",
        "user_query": "Compare quotations for 500 laptops considering price and delivery SLA.",
        "item_category": "Laptops",
        "requested_quantity": 500,
        "budget_amount": "3600000.00",
        "currency": "inr",
        "created_by": "procurement.lead",
    }
    create_resp = await client.post("/api/v1/procurement-requests", json=payload)
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["currency"] == "INR"
    assert created["status"] == "draft"
    assert created["quotation_count"] == 0

    list_resp = await client.get("/api/v1/procurement-requests")
    assert list_resp.status_code == 200
    listed = list_resp.json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == created["id"]

    get_resp = await client.get(f"/api/v1/procurement-requests/{created['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json()["title"] == payload["title"]


async def test_get_missing_procurement_request_returns_error_envelope(
    client: AsyncClient,
) -> None:
    missing_id = uuid.uuid4()
    resp = await client.get(f"/api/v1/procurement-requests/{missing_id}")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["request_id"]
