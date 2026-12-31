"""Pydantic schemas for structured quotation extraction and validation."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

ExtractionStatus = Literal["extracted", "needs_review", "extraction_failed"]


class QuotationLineItem(BaseModel):
    """Single commercial line item parsed from a vendor quotation."""

    item_code: str | None = Field(default=None, description="Vendor SKU or item code if listed")
    description: str = Field(..., min_length=1, description="Line item description")
    quantity: float = Field(..., gt=0, description="Item quantity")
    unit_price: Decimal = Field(..., ge=0, description="Unit price in quoted currency")
    extended_total: Decimal | None = Field(
        default=None,
        ge=0,
        description="Line item extended total if explicitly listed or computed",
    )


class LLMQuotationPayload(BaseModel):
    """Structured output schema requested from Gemini during quotation extraction.

    Fields are intentionally optional so the LLM never hallucinates missing values;
    deterministic Python validation checks required fields and arithmetic afterward.
    """

    quotation_number: str | None = Field(default=None, description="Formal quote/proposal number")
    vendor_name: str | None = Field(default=None, description="Legal or display vendor name")
    vendor_code: str | None = Field(default=None, description="Vendor code e.g. VND-A-APEX")
    contact_person: str | None = Field(default=None, description="Sales contact person name")
    contact_email: str | None = Field(default=None, description="Vendor contact email address")
    quotation_date: str | None = Field(default=None, description="ISO date YYYY-MM-DD if present")
    valid_until: str | None = Field(default=None, description="ISO date YYYY-MM-DD if present")
    currency: str | None = Field(default=None, description="3-letter ISO currency code e.g. INR")
    total_price: Decimal | None = Field(
        default=None, ge=0, description="Grand total quoted price as numeric value"
    )
    delivery_days: int | None = Field(
        default=None, gt=0, description="Delivery timeline in calendar days"
    )
    warranty_months: int | None = Field(
        default=None, ge=0, description="Warranty duration in months"
    )
    payment_terms: str | None = Field(default=None, description="Payment terms e.g. Net 30")
    compliance_notes: str | None = Field(
        default=None, description="ISO certifications or compliance status notes"
    )
    line_items: list[QuotationLineItem] = Field(
        default_factory=list,
        description="Commercial line items (exclude grand total summary rows)",
    )
    notes: str | None = Field(default=None, description="Other notable SLA or commercial notes")


class ExtractedQuotationData(BaseModel):
    """Canonical payload persisted inside Quotation.extracted_data."""

    schema_version: str = "1.0"
    parser_name: str
    extractor_model: str
    extracted_at: datetime
    status: ExtractionStatus
    fields: LLMQuotationPayload
    math_verified: bool = False
    computed_total_from_items: Decimal | None = None
    missing_required_fields: list[str] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)
    formula_evaluations: list[str] = Field(default_factory=list)
    vendor_match_method: str | None = None
    vendor_linked_code: str | None = None
    vendor_is_active: bool | None = None
    error_code: str | None = None
    error_message: str | None = None


class QuotationExtractionResponse(BaseModel):
    """API response for single quotation extraction."""

    quotation_id: uuid.UUID
    request_id: uuid.UUID
    vendor_id: uuid.UUID | None
    upload_status: str
    skipped: bool = False
    extracted_data: ExtractedQuotationData


class BatchExtractionItem(BaseModel):
    quotation_id: uuid.UUID
    vendor_id: uuid.UUID | None
    upload_status: str
    skipped: bool = False
    error_code: str | None = None
    error_message: str | None = None


class BatchExtractionResponse(BaseModel):
    """API response for extracting all quotations attached to an RFQ."""

    request_id: uuid.UUID
    total_count: int
    extracted_count: int
    needs_review_count: int
    failed_count: int
    skipped_count: int
    results: list[BatchExtractionItem]
