"""Quotation upload and metadata query endpoints."""

import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import ALL_ROLES, require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.common import PaginatedResponse
from app.schemas.quotation import (
    QuotationResponse,
    QuotationUploadBatchResponse,
    QuotationUploadItem,
)
from app.services import quotation_service
from app.services.storage_service import StorageService, get_storage_service

router = APIRouter(prefix="/quotations", tags=["Quotations"])


@router.post(
    "/upload",
    response_model=QuotationUploadBatchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload one or more vendor quotation files (PDF, XLSX, DOCX)",
)
async def upload_quotations(
    response: Response,
    files: list[UploadFile] = File(..., description="Quotation documents (PDF, XLSX, DOCX)"),
    request_id: uuid.UUID | None = Form(
        default=None,
        description="Optional existing ProcurementRequest UUID; auto-creates a draft if omitted",
    ),
    vendor_id: uuid.UUID | None = Form(default=None),
    uploaded_by: str | None = Form(default=None),
    user_query: str | None = Form(
        default=None,
        description="Optional business question used if a draft ProcurementRequest is auto-created",
    ),
    current_user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> QuotationUploadBatchResponse:
    resolved_request_id, auto_created, items = await quotation_service.upload_quotations(
        session,
        storage,
        settings,
        files=files,
        request_id=request_id,
        vendor_id=vendor_id,
        uploaded_by=uploaded_by or current_user.email,
        user_query=user_query,
    )

    response_items = [
        QuotationUploadItem(
            **QuotationResponse.model_validate(quotation).model_dump(),
            deduplicated=deduplicated,
        )
        for quotation, deduplicated in items
    ]
    deduplicated_count = sum(1 for item in response_items if item.deduplicated)
    uploaded_count = len(response_items) - deduplicated_count

    # Idempotent retry returning only existing records responds with 200 OK.
    if uploaded_count == 0 and deduplicated_count > 0:
        response.status_code = status.HTTP_200_OK

    return QuotationUploadBatchResponse(
        request_id=resolved_request_id,
        request_auto_created=auto_created,
        uploaded_count=uploaded_count,
        deduplicated_count=deduplicated_count,
        quotations=response_items,
    )


@router.get(
    "",
    response_model=PaginatedResponse[QuotationResponse],
    summary="List uploaded quotations",
)
async def list_quotations(
    request_id: uuid.UUID | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> PaginatedResponse[QuotationResponse]:
    items, total = await quotation_service.list_quotations(
        session,
        request_id=request_id,
        vendor_id=vendor_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[QuotationResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{quotation_id}",
    response_model=QuotationResponse,
    summary="Get uploaded quotation metadata by ID",
)
async def get_quotation(
    quotation_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> QuotationResponse:
    quotation = await quotation_service.get_quotation(session, quotation_id)
    return QuotationResponse.model_validate(quotation)
