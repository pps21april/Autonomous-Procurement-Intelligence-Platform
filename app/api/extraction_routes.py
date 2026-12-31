"""Quotation extraction API endpoints (single and RFQ batch)."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import ALL_ROLES, require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.extraction import BatchExtractionResponse, QuotationExtractionResponse
from app.services import extraction_service
from app.services.extraction_service import ExtractionLLM, get_extraction_llm
from app.services.storage_service import StorageService, get_storage_service

router = APIRouter(tags=["Extraction"])


@router.post(
    "/quotations/{quotation_id}/extract",
    response_model=QuotationExtractionResponse,
    summary="Extract structured commercial fields from a single uploaded quotation",
)
async def extract_single_quotation(
    quotation_id: uuid.UUID,
    force: bool = Query(
        default=False,
        description="If true, re-run extraction even when already extracted/needs_review",
    ),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageService = Depends(get_storage_service),
    llm: ExtractionLLM = Depends(get_extraction_llm),
) -> QuotationExtractionResponse:
    quotation, extracted, skipped = await extraction_service.extract_quotation(
        session,
        storage,
        llm,
        quotation_id,
        force=force,
    )
    return QuotationExtractionResponse(
        quotation_id=quotation.id,
        request_id=quotation.request_id,
        vendor_id=quotation.vendor_id,
        upload_status=quotation.upload_status,
        skipped=skipped,
        extracted_data=extracted,
    )


@router.post(
    "/procurement-requests/{request_id}/extract",
    response_model=BatchExtractionResponse,
    summary="Extract structured commercial fields for all quotations in an RFQ",
)
async def extract_procurement_request_quotations(
    request_id: uuid.UUID,
    force: bool = Query(
        default=False,
        description="If true, re-run extraction for already-extracted quotations",
    ),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    storage: StorageService = Depends(get_storage_service),
    llm: ExtractionLLM = Depends(get_extraction_llm),
) -> BatchExtractionResponse:
    return await extraction_service.extract_request_quotations(
        session,
        storage,
        llm,
        request_id,
        force=force,
    )
