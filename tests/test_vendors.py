"""Vendor and purchase-history API + idempotent seeding tests."""

import uuid

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from scripts.seed_db import seed_purchase_history, seed_vendors


async def test_seed_is_idempotent_and_vendor_endpoints_work(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    vendor_map_1 = await seed_vendors(db_session)
    inserted_1, skipped_1 = await seed_purchase_history(db_session, vendor_map_1)
    await db_session.commit()
    assert len(vendor_map_1) == 7
    assert inserted_1 == 21
    assert skipped_1 == 0

    # Running again must skip all existing PO rows without duplicating vendors.
    vendor_map_2 = await seed_vendors(db_session)
    inserted_2, skipped_2 = await seed_purchase_history(db_session, vendor_map_2)
    await db_session.commit()
    assert len(vendor_map_2) == 7
    assert inserted_2 == 0
    assert skipped_2 == 21

    # Filter active Laptop vendors (Apex, TechNova, Vertex; LegacyIT is inactive).
    resp = await client.get("/api/v1/vendors", params={"category": "Laptops", "is_active": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    apex = next(v for v in body["items"] if v["code"] == "VND-A-APEX")

    detail = await client.get(f"/api/v1/vendors/{apex['id']}")
    assert detail.status_code == 200
    assert detail.json()["name"] == "Apex Enterprise Systems"

    history = await client.get(f"/api/v1/vendors/{apex['id']}/purchase-history")
    assert history.status_code == 200
    hist_body = history.json()
    assert hist_body["total"] == 4
    assert all(row["currency"] == "INR" for row in hist_body["items"])


async def test_vendor_not_found_returns_404_envelope(client: AsyncClient) -> None:
    resp = await client.get(f"/api/v1/vendors/{uuid.uuid4()}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
