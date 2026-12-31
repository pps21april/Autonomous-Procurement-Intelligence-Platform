"""Vendor and purchase-history query service."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.database.models import PurchaseHistory, Vendor


async def list_vendors(
    session: AsyncSession,
    *,
    category: str | None = None,
    is_active: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Vendor], int]:
    """List vendors with optional category/active filters and pagination."""
    filters = []
    if category:
        filters.append(func.lower(Vendor.category) == category.strip().lower())
    if is_active is not None:
        filters.append(Vendor.is_active == is_active)

    count_stmt = select(func.count(Vendor.id)).where(*filters)
    total = int((await session.execute(count_stmt)).scalar_one())

    stmt = (
        select(Vendor)
        .where(*filters)
        .order_by(Vendor.name.asc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await session.execute(stmt)).scalars().all())
    return items, total


async def get_vendor(session: AsyncSession, vendor_id: uuid.UUID) -> Vendor:
    """Fetch a single vendor by UUID or raise NotFoundError."""
    vendor = await session.get(Vendor, vendor_id)
    if vendor is None:
        raise NotFoundError("Vendor", vendor_id)
    return vendor


async def list_vendor_purchase_history(
    session: AsyncSession,
    vendor_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PurchaseHistory], int]:
    """Fetch paginated historical purchase orders for a given vendor."""
    await get_vendor(session, vendor_id)

    count_stmt = select(func.count(PurchaseHistory.id)).where(
        PurchaseHistory.vendor_id == vendor_id
    )
    total = int((await session.execute(count_stmt)).scalar_one())

    stmt = (
        select(PurchaseHistory)
        .where(PurchaseHistory.vendor_id == vendor_id)
        .order_by(PurchaseHistory.purchase_date.desc(), PurchaseHistory.po_number.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await session.execute(stmt)).scalars().all())
    return items, total
