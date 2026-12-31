"""Structured document extraction tool wrapping Day 2 extraction_service."""

import uuid
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import extraction_service
from app.services.extraction_service import ExtractionLLM
from app.services.storage_service import StorageService


class ExtractQuotationArgs(BaseModel):
    quotation_id: str = Field(..., description="UUID string of the uploaded quotation")
    force: bool = Field(
        default=False,
        description="Re-run extraction even if already extracted or needs_review",
    )


def build_extract_quotation_tool(
    *,
    session: AsyncSession,
    storage: StorageService,
    llm: ExtractionLLM,
) -> StructuredTool:
    """Build a StructuredTool for extracting one quotation using Day 2 pipeline."""

    async def _extract(quotation_id: str, force: bool = False) -> dict[str, Any]:
        q_uuid = uuid.UUID(quotation_id)
        quotation, extracted, skipped = await extraction_service.extract_quotation(
            session,
            storage,
            llm,
            q_uuid,
            force=force,
        )
        return {
            "quotation_id": str(quotation.id),
            "original_filename": quotation.original_filename,
            "vendor_id": str(quotation.vendor_id) if quotation.vendor_id else None,
            "upload_status": quotation.upload_status,
            "skipped": skipped,
            "extracted_data": extracted.model_dump(mode="json"),
        }

    return StructuredTool.from_function(
        coroutine=_extract,
        name="extract_quotation_document",
        description=(
            "Parse and extract structured commercial fields (vendor, price, delivery, "
            "warranty, line items) from an uploaded PDF, XLSX, or DOCX quotation."
        ),
        args_schema=ExtractQuotationArgs,
    )
