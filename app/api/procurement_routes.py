"""Procurement request (RFQ) CRUD endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.security import ALL_ROLES, require_roles
from app.database.models import ProcurementRequest, Quotation, User
from app.database.session import get_db_session
from app.schemas.common import PaginatedResponse
from app.schemas.procurement import ProcurementRequestCreate, ProcurementRequestResponse

router = APIRouter(prefix="/procurement-requests", tags=["Procurement Requests"])


def _to_response(req: ProcurementRequest, quotation_count: int) -> ProcurementRequestResponse:
    return ProcurementRequestResponse(
        id=req.id,
        title=req.title,
        user_query=req.user_query,
        item_category=req.item_category,
        requested_quantity=req.requested_quantity,
        budget_amount=req.budget_amount,
        currency=req.currency,
        status=req.status,
        created_by=req.created_by,
        quotation_count=quotation_count,
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


@router.post(
    "",
    response_model=ProcurementRequestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new procurement request (RFQ)",
)
async def create_procurement_request(
    payload: ProcurementRequestCreate,
    current_user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> ProcurementRequestResponse:
    req = ProcurementRequest(
        title=payload.title.strip(),
        user_query=payload.user_query.strip(),
        item_category=payload.item_category.strip() if payload.item_category else None,
        requested_quantity=payload.requested_quantity,
        budget_amount=payload.budget_amount,
        currency=payload.currency.upper(),
        status="draft",
        created_by=payload.created_by or current_user.email,
    )
    session.add(req)
    await session.commit()
    await session.refresh(req)
    return _to_response(req, quotation_count=0)


@router.get(
    "",
    response_model=PaginatedResponse[ProcurementRequestResponse],
    summary="List procurement requests",
)
async def list_procurement_requests(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[ProcurementRequestResponse]:
    filters = []
    if status_filter:
        filters.append(ProcurementRequest.status == status_filter.strip().lower())

    total = int(
        (await session.execute(select(func.count(ProcurementRequest.id)).where(*filters)))
        .scalar_one()
    )

    q_count = func.count(Quotation.id).label("quotation_count")
    stmt = (
        select(ProcurementRequest, q_count)
        .outerjoin(Quotation, Quotation.request_id == ProcurementRequest.id)
        .where(*filters)
        .group_by(ProcurementRequest.id)
        .order_by(ProcurementRequest.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = (await session.execute(stmt)).all()
    items = [_to_response(req, int(count)) for req, count in rows]
    return PaginatedResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/{request_id}",
    response_model=ProcurementRequestResponse,
    summary="Get a procurement request by ID",
)
async def get_procurement_request(
    request_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> ProcurementRequestResponse:
    req = await session.get(ProcurementRequest, request_id)
    if req is None:
        raise NotFoundError("ProcurementRequest", request_id)

    count_stmt = select(func.count(Quotation.id)).where(Quotation.request_id == request_id)
    quotation_count = int((await session.execute(count_stmt)).scalar_one())
    return _to_response(req, quotation_count=quotation_count)
