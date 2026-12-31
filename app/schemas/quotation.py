"""Quotation document upload and read schemas."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.schemas.common import ORMModel


class QuotationResponse(ORMModel):
    id: uuid.UUID
    request_id: uuid.UUID
    vendor_id: uuid.UUID | None
    original_filename: str
    storage_key: str
    content_type: str
    file_extension: str
    file_size_bytes: int
    sha256_checksum: str
    upload_status: str
    uploaded_by: str | None
    extracted_data: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class QuotationUploadItem(QuotationResponse):
    deduplicated: bool = False


class QuotationUploadBatchResponse(BaseModel):
    request_id: uuid.UUID
    request_auto_created: bool
    uploaded_count: int
    deduplicated_count: int
    quotations: list[QuotationUploadItem]
