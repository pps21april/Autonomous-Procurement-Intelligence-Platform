"""Vendor directory and historical purchase order endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import ALL_ROLES, require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.common import PaginatedResponse
from app.schemas.vendor import PurchaseHistoryResponse, VendorResponse
from app.services import vendor_service

router = APIRouter(prefix="/vendors", tags=["Vendors"])


@router.get(
    "",
    response_model=PaginatedResponse[VendorResponse],
    summary="List vendors",
)
async def list_vendors(
    category: str | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[VendorResponse]:
    items, total = await vendor_service.list_vendors(
        session,
        category=category,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[VendorResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{vendor_id}",
    response_model=VendorResponse,
    summary="Get vendor details",
)
async def get_vendor(
    vendor_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> VendorResponse:
    vendor = await vendor_service.get_vendor(session, vendor_id)
    return VendorResponse.model_validate(vendor)


@router.get(
    "/{vendor_id}/purchase-history",
    response_model=PaginatedResponse[PurchaseHistoryResponse],
    summary="Get historical purchase orders for a vendor",
)
async def get_vendor_purchase_history(
    vendor_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[PurchaseHistoryResponse]:
    items, total = await vendor_service.list_vendor_purchase_history(
        session,
        vendor_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[PurchaseHistoryResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
