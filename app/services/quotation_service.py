"""Quotation validation, idempotent deduplication, and persistence service."""

import hashlib
import io
import logging
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, FileTooLargeError, NotFoundError, UnsupportedFileError
from app.database.models import ProcurementRequest, Quotation, Vendor
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)

CANONICAL_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_ZIP_REQUIRED_PREFIX: dict[str, str] = {
    ".xlsx": "xl/",
    ".docx": "word/",
}

_READ_CHUNK_BYTES = 1024 * 1024  # 1 MiB


@dataclass(frozen=True)
class ValidatedUpload:
    """In-memory representation of a validated uploaded document."""

    original_filename: str
    extension: str
    content_type: str
    data: bytes
    size_bytes: int
    sha256_checksum: str


def _sanitize_filename(raw_name: str | None) -> str:
    base = Path(raw_name or "").name.strip()
    if not base:
        raise AppError("Uploaded file must have a valid filename", code="INVALID_FILENAME")
    if len(base) > 255:
        stem = base[: 255 - len(Path(base).suffix)]
        base = f"{stem}{Path(base).suffix}"
    return base


def _validate_magic_bytes(filename: str, extension: str, data: bytes) -> None:
    if extension == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise UnsupportedFileError(
                f"File '{filename}' does not appear to be a valid PDF document"
            )
        return

    if extension in _ZIP_REQUIRED_PREFIX:
        if not data.startswith(b"PK\x03\x04"):
            raise UnsupportedFileError(
                f"File '{filename}' does not appear to be a valid {extension.upper()} archive"
            )
        required_prefix = _ZIP_REQUIRED_PREFIX[extension]
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = archive.namelist()
        except zipfile.BadZipFile as exc:
            raise UnsupportedFileError(
                f"File '{filename}' is corrupted or not a valid {extension.upper()} document"
            ) from exc
        if not any(name.startswith(required_prefix) for name in names):
            raise UnsupportedFileError(
                f"File '{filename}' is missing expected {extension.upper()} structure"
            )


async def _read_bounded(upload: UploadFile, max_bytes: int, filename: str) -> bytes:
    """Read an uploaded file in chunks while enforcing the size limit before exhausting RAM."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise FileTooLargeError(
                f"File '{filename}' exceeds the maximum allowed size of "
                f"{max_bytes // (1024 * 1024)} MB"
            )
        chunks.append(chunk)
    if total == 0:
        raise AppError(f"File '{filename}' is empty", code="EMPTY_FILE")
    return b"".join(chunks)


async def validate_uploads(files: list[UploadFile], settings: Settings) -> list[ValidatedUpload]:
    """Validate an entire upload batch before persisting anything (all-or-nothing)."""
    if not files:
        raise AppError("At least one quotation file is required", code="NO_FILES_PROVIDED")

    allowed = {ext.lower() for ext in settings.allowed_upload_extensions}
    validated: list[ValidatedUpload] = []

    for upload in files:
        filename = _sanitize_filename(upload.filename)
        extension = Path(filename).suffix.lower()
        if extension not in allowed or extension not in CANONICAL_CONTENT_TYPES:
            raise UnsupportedFileError(
                f"File '{filename}' has unsupported extension '{extension or 'none'}'. "
                f"Allowed: {', '.join(sorted(allowed))}"
            )
        data = await _read_bounded(upload, settings.max_upload_size_bytes, filename)
        _validate_magic_bytes(filename, extension, data)
        checksum = hashlib.sha256(data).hexdigest()
        validated.append(
            ValidatedUpload(
                original_filename=filename,
                extension=extension,
                content_type=CANONICAL_CONTENT_TYPES[extension],
                data=data,
                size_bytes=len(data),
                sha256_checksum=checksum,
            )
        )
    return validated


async def _find_existing_by_checksum(
    session: AsyncSession,
    request_id: uuid.UUID,
    checksum: str,
) -> Quotation | None:
    stmt = select(Quotation).where(
        Quotation.request_id == request_id,
        Quotation.sha256_checksum == checksum,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def upload_quotations(
    session: AsyncSession,
    storage: StorageService,
    settings: Settings,
    *,
    files: list[UploadFile],
    request_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    uploaded_by: str | None = None,
    user_query: str | None = None,
) -> tuple[uuid.UUID, bool, list[tuple[Quotation, bool]]]:
    """Validate, deduplicate, store, and record a batch of quotation files."""
    validated_files = await validate_uploads(files, settings)

    if vendor_id is not None:
        vendor = await session.get(Vendor, vendor_id)
        if vendor is None:
            raise NotFoundError("Vendor", vendor_id)

    request_auto_created = False
    if request_id is not None:
        req = await session.get(ProcurementRequest, request_id)
        if req is None:
            raise NotFoundError("ProcurementRequest", request_id)
    else:
        default_title = f"Draft RFQ ({len(validated_files)} quotation(s))"
        default_query = (
            user_query.strip()
            if user_query and user_query.strip()
            else "Compare uploaded vendor quotations and recommend the best option."
        )
        req = ProcurementRequest(
            title=default_title,
            user_query=default_query,
            status="draft",
            created_by=uploaded_by,
        )
        session.add(req)
        await session.flush()
        request_id = req.id
        request_auto_created = True

    results: list[tuple[Quotation, bool]] = []
    seen_in_batch: dict[str, Quotation] = {}
    written_keys: list[str] = []

    try:
        for item in validated_files:
            # Handle duplicate files within the same HTTP multipart batch.
            if item.sha256_checksum in seen_in_batch:
                results.append((seen_in_batch[item.sha256_checksum], True))
                continue

            existing = await _find_existing_by_checksum(
                session, request_id, item.sha256_checksum
            )
            if existing is not None:
                seen_in_batch[item.sha256_checksum] = existing
                results.append((existing, True))
                continue

            storage_key = f"quotations/{request_id}/{uuid.uuid4()}{item.extension}"
            saved_key = storage.save(storage_key, item.data)
            written_keys.append(saved_key)

            quotation = Quotation(
                request_id=request_id,
                vendor_id=vendor_id,
                original_filename=item.original_filename,
                storage_key=saved_key,
                content_type=item.content_type,
                file_extension=item.extension,
                file_size_bytes=item.size_bytes,
                sha256_checksum=item.sha256_checksum,
                upload_status="uploaded",
                uploaded_by=uploaded_by,
            )
            try:
                async with session.begin_nested():
                    session.add(quotation)
                    await session.flush()
            except IntegrityError:
                # Concurrent identical upload hit uq_quotations_request_checksum.
                storage.delete(saved_key)
                written_keys.remove(saved_key)
                existing = await _find_existing_by_checksum(
                    session, request_id, item.sha256_checksum
                )
                if existing is None:
                    raise
                seen_in_batch[item.sha256_checksum] = existing
                results.append((existing, True))
                continue

            seen_in_batch[item.sha256_checksum] = quotation
            results.append((quotation, False))

        await session.commit()
    except Exception:
        await session.rollback()
        for key in written_keys:
            storage.delete(key)
        raise

    for quotation, _deduped in results:
        await session.refresh(quotation)

    logger.info(
        "quotations_uploaded",
        extra={
            "request_id_ref": str(request_id),
            "request_auto_created": request_auto_created,
            "file_count": len(results),
            "deduplicated_count": sum(1 for _, d in results if d),
        },
    )
    return request_id, request_auto_created, results


async def list_quotations(
    session: AsyncSession,
    *,
    request_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Quotation], int]:
    """List uploaded quotations with optional RFQ/vendor filtering."""
    filters = []
    if request_id is not None:
        filters.append(Quotation.request_id == request_id)
    if vendor_id is not None:
        filters.append(Quotation.vendor_id == vendor_id)

    count_stmt = select(func.count(Quotation.id)).where(*filters)
    total = int((await session.execute(count_stmt)).scalar_one())

    stmt = (
        select(Quotation)
        .where(*filters)
        .order_by(Quotation.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list((await session.execute(stmt)).scalars().all())
    return items, total


async def get_quotation(session: AsyncSession, quotation_id: uuid.UUID) -> Quotation:
    """Fetch a single quotation by UUID or raise NotFoundError."""
    quotation = await session.get(Quotation, quotation_id)
    if quotation is None:
        raise NotFoundError("Quotation", quotation_id)
    return quotation
