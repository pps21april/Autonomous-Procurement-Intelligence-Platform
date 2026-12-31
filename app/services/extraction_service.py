"""Hybrid quotation extraction service (deterministic parsing + Gemini + rule validation)."""

import logging
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError, NotFoundError
from app.database.models import ProcurementRequest, Quotation, Vendor
from app.schemas.extraction import (
    BatchExtractionItem,
    BatchExtractionResponse,
    ExtractedQuotationData,
    ExtractionStatus,
    LLMQuotationPayload,
)
from app.services.document_parser import DocumentParseError, parse_document
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)

_MATH_TOLERANCE = Decimal("1.00")
_REQUIRED_EXTRACTED_FIELDS = (
    "vendor_name",
    "total_price",
    "currency",
    "delivery_days",
    "warranty_months",
)

_EXTRACTION_SYSTEM_PROMPT = """You are a precise enterprise procurement document extraction engine.
Extract structured commercial fields from the provided vendor quotation text.

Rules:
1. Extract ONLY values explicitly present in the document. If absent or ambiguous, return null.
2. Convert Indian numbering formats cleanly (e.g., "INR 35,00,000.00" -> 3500000.00, "INR").
3. Do NOT invent vendor codes, warranties, delivery timelines, or compliance certifications.
4. Exclude grand-total/subtotal summary rows from line_items; keep only commercial items/services.
5. Prefer [evaluated from ...] or cached formula values for extended totals and grand totals.
6. Return dates in ISO format YYYY-MM-DD when clearly parseable, else null.
"""


class ExtractionLLMError(AppError):
    """Raised when the configured extraction LLM fails or is unconfigured."""

    def __init__(self, message: str, *, code: str = "LLM_EXTRACTION_ERROR") -> None:
        super().__init__(message, code=code, status_code=502)


class ExtractionLLM(Protocol):
    """Protocol abstracting structured LLM extraction for testability and provider swaps."""

    @property
    def model_name(self) -> str: ...

    async def extract(self, *, filename: str, document_text: str) -> LLMQuotationPayload: ...


class LangChainGeminiExtractor:
    """Gemini structured extractor built with langchain-google-genai (reused on Day 3)."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._runnable: Any | None = None

    @property
    def model_name(self) -> str:
        return self._model

    def _get_runnable(self) -> Any:
        if not self._api_key or self._api_key.startswith("your_"):
            raise ExtractionLLMError(
                "GEMINI_API_KEY is not configured; cannot run live quotation extraction.",
                code="LLM_NOT_CONFIGURED",
            )
        if self._runnable is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model=self._model,
                google_api_key=self._api_key,
                timeout=self._timeout_seconds,
                max_retries=self._max_retries,
            )
            self._runnable = llm.with_structured_output(LLMQuotationPayload)
        return self._runnable

    async def extract(self, *, filename: str, document_text: str) -> LLMQuotationPayload:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = self._get_runnable()
        messages = [
            SystemMessage(content=_EXTRACTION_SYSTEM_PROMPT),
            HumanMessage(
                content=(
                    f"Filename: {filename}\n\n"
                    f"Parsed quotation content:\n{document_text}"
                )
            ),
        ]
        try:
            result = await runnable.ainvoke(messages)
        except ExtractionLLMError:
            raise
        except Exception as exc:
            raise ExtractionLLMError(
                f"Gemini extraction failed for '{filename}': {exc}",
                code="LLM_API_ERROR",
            ) from exc

        if isinstance(result, LLMQuotationPayload):
            return result
        if isinstance(result, dict):
            return LLMQuotationPayload.model_validate(result)
        raise ExtractionLLMError(
            f"Unexpected structured output type from Gemini: {type(result).__name__}",
            code="LLM_INVALID_OUTPUT",
        )


def build_extraction_llm(settings: Settings | None = None) -> ExtractionLLM:
    """Construct the configured Gemini extractor outside FastAPI dependency injection."""
    cfg = settings or get_settings()
    return LangChainGeminiExtractor(
        api_key=cfg.gemini_api_key,
        model=cfg.gemini_model,
        timeout_seconds=cfg.gemini_timeout_seconds,
        max_retries=cfg.gemini_max_retries,
    )


def get_extraction_llm(settings: Settings = Depends(get_settings)) -> ExtractionLLM:
    """FastAPI dependency factory returning the configured Gemini extractor."""
    return build_extraction_llm(settings)


def _normalize_name(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", value.lower())).strip()


async def _match_vendor(
    session: AsyncSession,
    fields: LLMQuotationPayload,
) -> tuple[Vendor | None, str | None]:
    """Confidently link a vendor by exact code or exact normalized name only."""
    if fields.vendor_code:
        code = fields.vendor_code.strip().upper()
        vendor = (
            await session.execute(select(Vendor).where(Vendor.code == code))
        ).scalar_one_or_none()
        if vendor is not None:
            return vendor, "vendor_code"

    if fields.vendor_name:
        target = _normalize_name(fields.vendor_name)
        vendors = list((await session.execute(select(Vendor))).scalars().all())
        for vendor in vendors:
            if _normalize_name(vendor.name) == target:
                return vendor, "vendor_name"

    return None, None


def _validate_extracted_payload(
    fields: LLMQuotationPayload,
    *,
    parser_warnings: list[str],
    matched_vendor: Vendor | None,
) -> tuple[ExtractionStatus, list[str], list[str], bool, Decimal | None]:
    """Apply deterministic business validation rules to LLM-extracted fields."""
    # Normalize currency code.
    if fields.currency:
        fields.currency = fields.currency.strip().upper()

    missing: list[str] = []
    for field_name in _REQUIRED_EXTRACTED_FIELDS:
        val = getattr(fields, field_name)
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(field_name)

    if not fields.line_items:
        missing.append("line_items")

    warnings: list[str] = list(parser_warnings)

    # Verify line-item and grand-total arithmetic deterministically.
    computed_total: Decimal | None = None
    math_ok = False
    if fields.line_items:
        line_sum = Decimal("0.00")
        line_item_mismatch = False
        for idx, item in enumerate(fields.line_items, start=1):
            expected_ext = (Decimal(str(item.quantity)) * item.unit_price).quantize(
                Decimal("0.01")
            )
            if item.extended_total is not None:
                diff = abs(item.extended_total - expected_ext)
                if diff > _MATH_TOLERANCE:
                    line_item_mismatch = True
                    warnings.append(
                        f"Line item #{idx} math mismatch: {item.quantity} x {item.unit_price} "
                        f"= {expected_ext}, extracted extended_total = {item.extended_total}."
                    )
                line_sum += item.extended_total
            else:
                line_sum += expected_ext

        computed_total = line_sum.quantize(Decimal("0.01"))
        if fields.total_price is not None:
            total_diff = abs(fields.total_price - computed_total)
            if total_diff > _MATH_TOLERANCE:
                warnings.append(
                    f"Grand total mismatch: sum(line_items) = {computed_total}, "
                    f"extracted total_price = {fields.total_price} (diff={total_diff})."
                )
            elif not line_item_mismatch:
                math_ok = True
        else:
            warnings.append("Cannot verify grand total because total_price is missing.")

    if matched_vendor is None:
        warnings.append(
            "Vendor could not be matched to the Vendor Master Directory; "
            "manual review required before evaluation."
        )
    elif not matched_vendor.is_active:
        warnings.append(
            f"Matched vendor '{matched_vendor.code}' ({matched_vendor.name}) is INACTIVE "
            "and ineligible for award per corporate policy."
        )

    if fields.warranty_months is not None and fields.warranty_months < 24:
        warnings.append(
            f"Warranty ({fields.warranty_months} months) is below the 24-month policy baseline."
        )

    needs_review = (
        bool(missing)
        or (fields.line_items and not math_ok)
        or matched_vendor is None
        or (matched_vendor is not None and not matched_vendor.is_active)
        or bool(parser_warnings)
    )
    status: ExtractionStatus = "needs_review" if needs_review else "extracted"
    return status, missing, warnings, math_ok, computed_total


def _serialize_extracted(payload: ExtractedQuotationData) -> dict[str, Any]:
    return payload.model_dump(mode="json")


async def extract_quotation(
    session: AsyncSession,
    storage: StorageService,
    llm: ExtractionLLM,
    quotation_id: uuid.UUID,
    *,
    force: bool = False,
) -> tuple[Quotation, ExtractedQuotationData, bool]:
    """Run deterministic parse + LLM extraction + rule validation for one quotation.

    Returns `(quotation, extracted_data, skipped)`.
    """
    quotation = await session.get(Quotation, quotation_id)
    if quotation is None:
        raise NotFoundError("Quotation", quotation_id)

    # Idempotency: skip already-extracted quotes unless caller sets force=True.
    if (
        not force
        and quotation.upload_status in {"extracted", "needs_review"}
        and quotation.extracted_data is not None
    ):
        existing = ExtractedQuotationData.model_validate(quotation.extracted_data)
        return quotation, existing, True

    now = datetime.now(UTC)

    # 1. Read & deterministically parse stored bytes.
    try:
        raw_bytes = storage.read(quotation.storage_key)
        parsed = parse_document(quotation.file_extension, raw_bytes)
    except DocumentParseError as exc:
        failed = ExtractedQuotationData(
            parser_name=quotation.file_extension.lstrip("."),
            extractor_model=llm.model_name,
            extracted_at=now,
            status="extraction_failed",
            fields=LLMQuotationPayload(),
            error_code=exc.code,
            error_message=exc.message,
        )
        quotation.extracted_data = _serialize_extracted(failed)
        quotation.upload_status = "extraction_failed"
        await session.commit()
        await session.refresh(quotation)
        logger.warning(
            "quotation_parse_failed",
            extra={"quotation_id": str(quotation.id), "error_code": exc.code},
        )
        return quotation, failed, False
    except FileNotFoundError as exc:
        failed = ExtractedQuotationData(
            parser_name=quotation.file_extension.lstrip("."),
            extractor_model=llm.model_name,
            extracted_at=now,
            status="extraction_failed",
            fields=LLMQuotationPayload(),
            error_code="STORAGE_OBJECT_MISSING",
            error_message=f"Stored file '{quotation.storage_key}' was not found: {exc}",
        )
        quotation.extracted_data = _serialize_extracted(failed)
        quotation.upload_status = "extraction_failed"
        await session.commit()
        await session.refresh(quotation)
        return quotation, failed, False

    # 2. Extract structured fields using LLM (no silent fabricated fallback on failure).
    try:
        fields = await llm.extract(
            filename=quotation.original_filename,
            document_text=parsed.text,
        )
    except ExtractionLLMError as exc:
        failed = ExtractedQuotationData(
            parser_name=parsed.parser_name,
            extractor_model=llm.model_name,
            extracted_at=now,
            status="extraction_failed",
            fields=LLMQuotationPayload(),
            formula_evaluations=parsed.formula_evaluations,
            validation_warnings=parsed.warnings,
            error_code=exc.code,
            error_message=exc.message,
        )
        quotation.extracted_data = _serialize_extracted(failed)
        quotation.upload_status = "extraction_failed"
        await session.commit()
        await session.refresh(quotation)
        logger.warning(
            "quotation_llm_failed",
            extra={"quotation_id": str(quotation.id), "error_code": exc.code},
        )
        return quotation, failed, False

    # 3. Confidently match Vendor Master row (if not already explicitly supplied on upload).
    matched_vendor: Vendor | None = None
    match_method: str | None = None
    if quotation.vendor_id is not None:
        matched_vendor = await session.get(Vendor, quotation.vendor_id)
        if matched_vendor is not None:
            match_method = "existing_link"
    if matched_vendor is None:
        matched_vendor, match_method = await _match_vendor(session, fields)
        if matched_vendor is not None:
            quotation.vendor_id = matched_vendor.id

    # 4. Run deterministic validation & arithmetic cross-checks.
    status, missing, warnings, math_ok, computed_total = _validate_extracted_payload(
        fields,
        parser_warnings=parsed.warnings,
        matched_vendor=matched_vendor,
    )

    extracted = ExtractedQuotationData(
        parser_name=parsed.parser_name,
        extractor_model=llm.model_name,
        extracted_at=now,
        status=status,
        fields=fields,
        math_verified=math_ok,
        computed_total_from_items=computed_total,
        missing_required_fields=missing,
        validation_warnings=warnings,
        formula_evaluations=parsed.formula_evaluations,
        vendor_match_method=match_method,
        vendor_linked_code=matched_vendor.code if matched_vendor else None,
        vendor_is_active=matched_vendor.is_active if matched_vendor else None,
    )

    quotation.extracted_data = _serialize_extracted(extracted)
    quotation.upload_status = status
    await session.commit()
    await session.refresh(quotation)

    logger.info(
        "quotation_extracted",
        extra={
            "quotation_id": str(quotation.id),
            "status": status,
            "math_verified": math_ok,
            "missing_count": len(missing),
            "vendor_code": extracted.vendor_linked_code,
        },
    )
    return quotation, extracted, False


async def extract_request_quotations(
    session: AsyncSession,
    storage: StorageService,
    llm: ExtractionLLM,
    request_id: uuid.UUID,
    *,
    force: bool = False,
) -> BatchExtractionResponse:
    """Extract all quotations attached to a procurement request (RFQ)."""
    req = await session.get(ProcurementRequest, request_id)
    if req is None:
        raise NotFoundError("ProcurementRequest", request_id)

    stmt = (
        select(Quotation)
        .where(Quotation.request_id == request_id)
        .order_by(Quotation.created_at.asc())
    )
    quotations = list((await session.execute(stmt)).scalars().all())

    results: list[BatchExtractionItem] = []
    extracted_count = 0
    needs_review_count = 0
    failed_count = 0
    skipped_count = 0

    for q in quotations:
        updated_q, extracted, skipped = await extract_quotation(
            session, storage, llm, q.id, force=force
        )
        if skipped:
            skipped_count += 1
        elif extracted.status == "extracted":
            extracted_count += 1
        elif extracted.status == "needs_review":
            needs_review_count += 1
        else:
            failed_count += 1

        results.append(
            BatchExtractionItem(
                quotation_id=updated_q.id,
                vendor_id=updated_q.vendor_id,
                upload_status=updated_q.upload_status,
                skipped=skipped,
                error_code=extracted.error_code,
                error_message=extracted.error_message,
            )
        )

    return BatchExtractionResponse(
        request_id=request_id,
        total_count=len(results),
        extracted_count=extracted_count,
        needs_review_count=needs_review_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
        results=results,
    )
