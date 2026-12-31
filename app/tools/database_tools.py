"""Structured SQL tools for vendor master data and historical purchase orders."""

import uuid
from decimal import Decimal
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import PurchaseHistory, Vendor
from app.schemas.analysis import HistoricalMetrics


class VendorHistoryArgs(BaseModel):
    vendor_id: str = Field(..., description="UUID string of the vendor in the master directory")
    limit: int = Field(default=25, ge=1, le=100)


def compute_historical_metrics(
    vendor: Vendor,
    orders: list[PurchaseHistory],
) -> HistoricalMetrics:
    """Compute objective historical vendor metrics strictly from live SQL rows."""
    rel_score = float(vendor.reliability_score) if vendor.reliability_score is not None else None
    notes: list[str] = []

    if not vendor.is_active:
        meta = vendor.metadata_json or {}
        reason = meta.get("deactivation_reason") or "Marked inactive in Vendor Master Directory"
        notes.append(f"Vendor inactive: {reason}")

    if not orders:
        notes.append("no historical data available")
        return HistoricalMetrics(
            vendor_code=vendor.code,
            vendor_name=vendor.name,
            purchase_count=0,
            reliability_score=rel_score,
            data_available=rel_score is not None,
            notes=notes,
        )

    on_time_count = sum(1 for o in orders if o.delivered_on_time)
    on_time_rate = round((on_time_count / len(orders)) * 100.0, 2)

    quality_values = [float(o.quality_rating) for o in orders if o.quality_rating is not None]
    avg_quality = round(sum(quality_values) / len(quality_values), 2) if quality_values else None

    unit_prices = [o.unit_price for o in orders if o.unit_price is not None]
    avg_unit_price = (
        (sum(unit_prices, Decimal("0.00")) / Decimal(len(unit_prices))).quantize(Decimal("0.01"))
        if unit_prices
        else None
    )

    delays = [o.actual_delivery_days - o.expected_delivery_days for o in orders]
    avg_delay = round(sum(delays) / len(delays), 2)

    sorted_orders = sorted(
        orders,
        key=lambda o: (o.purchase_date, o.po_number),
        reverse=True,
    )
    latest = sorted_orders[0]

    for o in sorted_orders:
        if not o.delivered_on_time and o.notes:
            notes.append(f"{o.po_number}: {o.notes}")

    return HistoricalMetrics(
        vendor_code=vendor.code,
        vendor_name=vendor.name,
        purchase_count=len(orders),
        on_time_count=on_time_count,
        on_time_rate_pct=on_time_rate,
        avg_quality_rating=avg_quality,
        avg_unit_price=avg_unit_price,
        avg_delay_days=avg_delay,
        latest_po_number=latest.po_number,
        latest_po_date=latest.purchase_date.isoformat(),
        reliability_score=rel_score,
        po_numbers=[o.po_number for o in sorted_orders],
        data_available=True,
        notes=notes,
    )


def build_vendor_history_sql_tool(*, session: AsyncSession) -> StructuredTool:
    """Build a StructuredTool querying Vendor master metadata and PurchaseHistory rows."""

    async def _fetch(vendor_id: str, limit: int = 25) -> dict[str, Any]:
        v_uuid = uuid.UUID(vendor_id)
        vendor = await session.get(Vendor, v_uuid)
        if vendor is None:
            return {"found": False, "vendor_id": vendor_id}

        stmt = (
            select(PurchaseHistory)
            .where(PurchaseHistory.vendor_id == v_uuid)
            .order_by(PurchaseHistory.purchase_date.desc(), PurchaseHistory.po_number.desc())
            .limit(limit)
        )
        orders = list((await session.execute(stmt)).scalars().all())
        metrics = compute_historical_metrics(vendor, orders)
        meta = vendor.metadata_json or {}

        return {
            "found": True,
            "vendor_id": str(vendor.id),
            "vendor_code": vendor.code,
            "vendor_name": vendor.name,
            "category": vendor.category,
            "contact_person": vendor.contact_person,
            "contact_email": vendor.contact_email,
            "payment_terms": vendor.payment_terms,
            "is_active": bool(vendor.is_active),
            "reliability_score": (
                float(vendor.reliability_score) if vendor.reliability_score is not None else None
            ),
            "metadata_json": meta,
            "metrics": metrics.model_dump(mode="json"),
            "orders": [
                {
                    "po_number": o.po_number,
                    "item_name": o.item_name,
                    "quantity": o.quantity,
                    "unit_price": str(o.unit_price),
                    "total_price": str(o.total_price),
                    "currency": o.currency,
                    "expected_delivery_days": o.expected_delivery_days,
                    "actual_delivery_days": o.actual_delivery_days,
                    "warranty_months": o.warranty_months,
                    "delivered_on_time": o.delivered_on_time,
                    "quality_rating": (
                        float(o.quality_rating) if o.quality_rating is not None else None
                    ),
                    "purchase_date": o.purchase_date.isoformat(),
                    "notes": o.notes,
                }
                for o in orders
            ],
        }

    return StructuredTool.from_function(
        coroutine=_fetch,
        name="get_vendor_purchase_history_sql",
        description=(
            "Fetch authoritative vendor master metadata, active status, ISO certification flags, "
            "and historical PO performance metrics directly from PostgreSQL."
        ),
        args_schema=VendorHistoryArgs,
    )
