"""Idempotent database seed script for vendors and historical purchase orders.

Usage:
    uv run python -m scripts.seed_db
"""

import asyncio
import csv
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.database.models import PurchaseHistory, Vendor
from app.database.session import dispose_engine, get_session_factory
from app.services.auth_service import upsert_demo_users

DATA_DIR = Path("data/vendor_history")
VENDORS_FILE = DATA_DIR / "vendors.json"
HISTORY_FILE = DATA_DIR / "purchase_history.csv"


async def seed_vendors(session: AsyncSession) -> dict[str, Vendor]:
    """Upsert vendor master records by unique vendor code."""
    raw_vendors = json.loads(VENDORS_FILE.read_text(encoding="utf-8"))
    vendor_map: dict[str, Vendor] = {}

    for row in raw_vendors:
        stmt = select(Vendor).where(Vendor.code == row["code"])
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing is None:
            vendor = Vendor(
                code=row["code"],
                name=row["name"],
                category=row["category"],
                contact_person=row.get("contact_person"),
                contact_email=row["contact_email"],
                location=row.get("location"),
                payment_terms=row.get("payment_terms"),
                reliability_score=Decimal(str(row["reliability_score"]))
                if row.get("reliability_score") is not None
                else None,
                is_active=row.get("is_active", True),
                metadata_json=row.get("metadata_json"),
            )
            session.add(vendor)
            vendor_map[row["code"]] = vendor
        else:
            existing.name = row["name"]
            existing.category = row["category"]
            existing.contact_person = row.get("contact_person")
            existing.contact_email = row["contact_email"]
            existing.location = row.get("location")
            existing.payment_terms = row.get("payment_terms")
            existing.reliability_score = (
                Decimal(str(row["reliability_score"]))
                if row.get("reliability_score") is not None
                else None
            )
            existing.is_active = row.get("is_active", True)
            existing.metadata_json = row.get("metadata_json")
            vendor_map[row["code"]] = existing

    await session.flush()
    return vendor_map


async def seed_purchase_history(
    session: AsyncSession, vendor_map: dict[str, Vendor]
) -> tuple[int, int]:
    """Insert historical PO rows skipping any existing po_number."""
    inserted = 0
    skipped = 0

    with HISTORY_FILE.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            po_number = row["po_number"].strip()
            exists = (
                await session.execute(
                    select(PurchaseHistory.id).where(PurchaseHistory.po_number == po_number)
                )
            ).scalar_one_or_none()
            if exists is not None:
                skipped += 1
                continue

            vendor = vendor_map[row["vendor_code"].strip()]
            record = PurchaseHistory(
                vendor_id=vendor.id,
                po_number=po_number,
                item_name=row["item_name"].strip(),
                item_category=row["item_category"].strip(),
                quantity=int(row["quantity"]),
                unit_price=Decimal(row["unit_price"]),
                total_price=Decimal(row["total_price"]),
                currency=row["currency"].strip().upper(),
                expected_delivery_days=int(row["expected_delivery_days"]),
                actual_delivery_days=int(row["actual_delivery_days"]),
                warranty_months=int(row["warranty_months"]),
                delivered_on_time=row["delivered_on_time"].strip().lower() == "true",
                quality_rating=Decimal(row["quality_rating"])
                if row.get("quality_rating")
                else None,
                purchase_date=date.fromisoformat(row["purchase_date"].strip()),
                notes=row.get("notes", "").strip() or None,
            )
            session.add(record)
            inserted += 1

    return inserted, skipped


async def run_seed() -> None:
    settings = get_settings()
    factory = get_session_factory()
    async with factory() as session:
        vendor_map = await seed_vendors(session)
        inserted, skipped = await seed_purchase_history(session, vendor_map)
        users_created = await upsert_demo_users(session, settings)
        await session.commit()
    await dispose_engine()
    print(
        f"Seed complete: {len(vendor_map)} vendors upserted, "
        f"{inserted} purchase orders inserted, {skipped} skipped, "
        f"{users_created} demo users created."
    )


if __name__ == "__main__":
    asyncio.run(run_seed())
