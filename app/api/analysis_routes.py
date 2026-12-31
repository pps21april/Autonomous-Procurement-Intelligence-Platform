"""Day 5 LangGraph procurement analysis, retry, and report download API endpoints."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.llm import AnalysisLLM, get_analysis_llm
from app.core.errors import ConflictError
from app.core.security import ALL_ROLES, require_roles
from app.database.models import User
from app.database.session import get_db_session, get_session_factory
from app.schemas.analysis import (
    AnalysisRunResultResponse,
    AnalysisRunStatusResponse,
    AnalysisRunSummary,
    AnalyzeRequest,
)
from app.services import analysis_service
from app.services.checkpointer import get_checkpointer
from app.services.extraction_service import ExtractionLLM, get_extraction_llm
from app.services.retrieval_service import (
    EmbeddingProvider,
    VectorStore,
    get_embedding_provider,
    get_vector_store,
)
from app.services.storage_service import StorageService, get_storage_service

router = APIRouter(tags=["Procurement Analysis"])


def get_bg_session_factory() -> async_sessionmaker[AsyncSession]:
    """Dependency returning session factory for background task execution (overridable in tests)."""
    return get_session_factory()


@router.post(
    "/procurement/analyze",
    response_model=AnalysisRunStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger asynchronous LangGraph multi-agent procurement analysis",
)
async def start_procurement_analysis(
    payload: AnalyzeRequest,
    background_tasks: BackgroundTasks,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_bg_session_factory),
    storage: StorageService = Depends(get_storage_service),
    extraction_llm: ExtractionLLM = Depends(get_extraction_llm),
    analysis_llm: AnalysisLLM = Depends(get_analysis_llm),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    checkpointer: Any = Depends(get_checkpointer),
) -> AnalysisRunStatusResponse:
    run = await analysis_service.create_analysis_run(session, payload)
    background_tasks.add_task(
        analysis_service.execute_analysis_run,
        run_id=run.id,
        session_factory=session_factory,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        force_extract=payload.force_extract,
    )
    return analysis_service.to_status_response(run)


@router.get(
    "/procurement/{run_id}/status",
    response_model=AnalysisRunStatusResponse,
    summary="Check execution status of a procurement analysis run",
)
async def get_analysis_status(
    run_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> AnalysisRunStatusResponse:
    run = await analysis_service.get_analysis_run(session, run_id)
    return analysis_service.to_status_response(run)


@router.get(
    "/procurement/{run_id}/result",
    response_model=AnalysisRunResultResponse,
    summary="Fetch full vendor scores, recommendation, evidence, and execution telemetry",
)
async def get_analysis_result(
    run_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> AnalysisRunResultResponse:
    run = await analysis_service.get_analysis_run_with_audit(session, run_id)
    return analysis_service.to_result_response(run)


@router.get(
    "/procurement/{run_id}/report",
    response_class=Response,
    summary="Download procurement decision report as Markdown (default) or executive PDF",
)
async def download_analysis_report(
    run_id: uuid.UUID,
    report_format: Literal["md", "pdf"] = Query(
        default="md",
        alias="format",
        description="Output format: 'md' (Markdown) or 'pdf' (executive PDF report)",
    ),
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    run = await analysis_service.get_analysis_run_with_audit(session, run_id)
    if run.status not in {"completed", "awaiting_approval"}:
        raise ConflictError(
            f"Report is only available for 'completed' or 'awaiting_approval' runs "
            f"(current status: '{run.status}').",
            details={"status": run.status},
        )
    if report_format == "pdf":
        pdf_bytes = analysis_service.build_report_pdf(run)
        filename = f"procureai-report-{run.id}.pdf"
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    markdown = analysis_service.build_report_markdown(run)
    filename = f"procureai-report-{run.id}.md"
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/procurement/{run_id}/retry",
    response_model=AnalysisRunStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resume a failed run from its last saved LangGraph checkpoint (admin only)",
)
async def retry_procurement_analysis(
    run_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_bg_session_factory),
    storage: StorageService = Depends(get_storage_service),
    extraction_llm: ExtractionLLM = Depends(get_extraction_llm),
    analysis_llm: AnalysisLLM = Depends(get_analysis_llm),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    checkpointer: Any = Depends(get_checkpointer),
) -> AnalysisRunStatusResponse:
    run = await analysis_service.prepare_retry_run(
        run_id=run_id,
        session=session,
        checkpointer=checkpointer,
    )
    background_tasks.add_task(
        analysis_service.execute_retry_analysis_run,
        run_id=run.id,
        session_factory=session_factory,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
    )
    return analysis_service.to_status_response(run)


@router.get(
    "/procurement-requests/{request_id}/runs",
    response_model=list[AnalysisRunSummary],
    summary="List all procurement analysis runs for an RFQ (compare re-weighted runs)",
)
async def list_rfq_analysis_runs(
    request_id: uuid.UUID,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    session: AsyncSession = Depends(get_db_session),
) -> list[AnalysisRunSummary]:
    runs = await analysis_service.list_request_analysis_runs(session, request_id)
    return [analysis_service.to_summary_response(r) for r in runs]
