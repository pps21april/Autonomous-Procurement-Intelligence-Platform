"""Document Agent node: ensures RFQ quotations are extracted via Day 2 pipeline."""

import uuid
from typing import Any

from langchain_core.tools import StructuredTool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.state import ProcurementState
from app.core.config import get_settings
from app.core.resilience import classify_error
from app.database.models import Quotation
from app.schemas.analysis import AgentError
from app.tools import ToolExecutionError, run_audited_tool


def build_document_agent_node(
    *,
    session: AsyncSession,
    extract_tool: StructuredTool,
):
    """Create the Document Agent LangGraph node."""

    async def document_agent(state: ProcurementState) -> dict[str, Any]:
        request_id = uuid.UUID(state["request_id"])
        force_extract = bool(state.get("force_extract", False))

        stmt = (
            select(Quotation)
            .where(Quotation.request_id == request_id)
            .order_by(Quotation.created_at.asc())
        )
        quotations = list((await session.execute(stmt)).scalars().all())
        quotation_files = [q.original_filename for q in quotations]

        if not quotations:
            return {
                "current_node": "document_agent",
                "quotation_files": [],
                "extracted_quotations": [],
                "usable_quotation_count": 0,
                "degraded": True,
                "status": "failed",
                "errors": [
                    AgentError(
                        node="document_agent",
                        code="NO_QUOTATIONS_FOUND",
                        message=f"No quotations attached to procurement request '{request_id}'.",
                        recoverable=False,
                    ).model_dump(mode="json")
                ],
            }

        extracted_list: list[dict[str, Any]] = []
        audits: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        usable_count = 0
        degraded = bool(state.get("degraded", False))

        extraction_timeout = get_settings().extraction_tool_timeout_seconds
        for q in quotations:
            args = {"quotation_id": str(q.id), "force": force_extract}
            try:
                result, audit = await run_audited_tool(
                    node="document_agent",
                    tool_name=extract_tool.name,
                    arguments=args,
                    func=lambda a=args: extract_tool.ainvoke(a),
                    summarize=lambda r: (
                        f"status={r['upload_status']}, skipped={r['skipped']}, "
                        f"file={r['original_filename']}"
                    ),
                    timeout_seconds=extraction_timeout,
                )
                audits.append(audit.model_dump(mode="json"))
                extracted_list.append(result)

                if result["upload_status"] == "extraction_failed":
                    degraded = True
                    ext_data = result.get("extracted_data") or {}
                    err_code = ext_data.get("error_code") or "EXTRACTION_FAILED"
                    errors.append(
                        AgentError(
                            node="document_agent",
                            code=err_code,
                            message=(
                                f"Extraction failed for '{q.original_filename}': "
                                f"{ext_data.get('error_message') or 'unknown error'}"
                            ),
                            recoverable=True,
                            error_class=classify_error(RuntimeError(err_code), code=err_code),
                            details={"quotation_id": str(q.id)},
                        ).model_dump(mode="json")
                    )
                else:
                    usable_count += 1
            except ToolExecutionError as exc:
                degraded = True
                audits.append(exc.audit.model_dump(mode="json"))
                errors.append(
                    AgentError(
                        node="document_agent",
                        code="DOCUMENT_TOOL_ERROR",
                        message=f"Failed extracting '{q.original_filename}': {exc}",
                        recoverable=True,
                        error_class=exc.error_class,
                        attempt=exc.audit.attempt,
                        details={"quotation_id": str(q.id)},
                    ).model_dump(mode="json")
                )
                extracted_list.append(
                    {
                        "quotation_id": str(q.id),
                        "original_filename": q.original_filename,
                        "vendor_id": str(q.vendor_id) if q.vendor_id else None,
                        "upload_status": "extraction_failed",
                        "skipped": False,
                        "extracted_data": {
                            "status": "extraction_failed",
                            "error_code": "DOCUMENT_TOOL_ERROR",
                            "error_message": str(exc),
                            "fields": {},
                        },
                    }
                )
            except Exception as exc:
                degraded = True
                errors.append(
                    AgentError(
                        node="document_agent",
                        code="DOCUMENT_TOOL_ERROR",
                        message=f"Failed extracting '{q.original_filename}': {exc}",
                        recoverable=True,
                        error_class=classify_error(exc),
                        details={"quotation_id": str(q.id)},
                    ).model_dump(mode="json")
                )
                extracted_list.append(
                    {
                        "quotation_id": str(q.id),
                        "original_filename": q.original_filename,
                        "vendor_id": str(q.vendor_id) if q.vendor_id else None,
                        "upload_status": "extraction_failed",
                        "skipped": False,
                        "extracted_data": {
                            "status": "extraction_failed",
                            "error_code": "DOCUMENT_TOOL_ERROR",
                            "error_message": str(exc),
                            "fields": {},
                        },
                    }
                )

        if usable_count == 0:
            errors.append(
                AgentError(
                    node="document_agent",
                    code="NO_USABLE_QUOTATIONS",
                    message=(
                        "All quotations failed extraction; cannot proceed with vendor evaluation."
                    ),
                    recoverable=False,
                ).model_dump(mode="json")
            )

        return {
            "current_node": "document_agent",
            "quotation_files": quotation_files,
            "extracted_quotations": extracted_list,
            "usable_quotation_count": usable_count,
            "degraded": degraded,
            "status": "failed" if usable_count == 0 else "running",
            "tool_calls": audits,
            "errors": errors,
        }

    return document_agent
