"""Day 5 Human-in-the-Loop approval endpoints (procurement_manager only, JWT identity)."""

import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.llm import AnalysisLLM, get_analysis_llm
from app.api.analysis_routes import get_bg_session_factory
from app.core.security import require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.analysis import (
    AnalysisRunResultResponse,
    AnalysisRunStatusResponse,
    ApproveRunRequest,
    RejectRunRequest,
    RequestChangesRequest,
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

router = APIRouter(tags=["Human Approval"])


@router.post(
    "/procurement/{run_id}/approve",
    response_model=AnalysisRunResultResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve a paused procurement run (procurement_manager only)",
)
async def approve_procurement_run(
    run_id: uuid.UUID,
    payload: ApproveRunRequest,
    manager: User = Depends(require_roles("procurement_manager")),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_bg_session_factory),
    storage: StorageService = Depends(get_storage_service),
    extraction_llm: ExtractionLLM = Depends(get_extraction_llm),
    analysis_llm: AnalysisLLM = Depends(get_analysis_llm),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    checkpointer: Any = Depends(get_checkpointer),
) -> AnalysisRunResultResponse:
    run = await analysis_service.approve_analysis_run(
        run_id=run_id,
        payload=payload,
        acting_user=manager,
        session=session,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        session_factory=session_factory,
    )
    return analysis_service.to_result_response(run)


@router.post(
    "/procurement/{run_id}/reject",
    response_model=AnalysisRunResultResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a paused procurement run (procurement_manager only)",
)
async def reject_procurement_run(
    run_id: uuid.UUID,
    payload: RejectRunRequest,
    manager: User = Depends(require_roles("procurement_manager")),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_bg_session_factory),
    storage: StorageService = Depends(get_storage_service),
    extraction_llm: ExtractionLLM = Depends(get_extraction_llm),
    analysis_llm: AnalysisLLM = Depends(get_analysis_llm),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    checkpointer: Any = Depends(get_checkpointer),
) -> AnalysisRunResultResponse:
    run = await analysis_service.reject_analysis_run(
        run_id=run_id,
        payload=payload,
        acting_user=manager,
        session=session,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        session_factory=session_factory,
    )
    return analysis_service.to_result_response(run)


@router.post(
    "/procurement/{run_id}/request-changes",
    response_model=AnalysisRunStatusResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request negotiation modifications asynchronously (procurement_manager only)",
)
async def request_procurement_changes(
    run_id: uuid.UUID,
    payload: RequestChangesRequest,
    background_tasks: BackgroundTasks,
    manager: User = Depends(require_roles("procurement_manager")),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_bg_session_factory),
    storage: StorageService = Depends(get_storage_service),
    extraction_llm: ExtractionLLM = Depends(get_extraction_llm),
    analysis_llm: AnalysisLLM = Depends(get_analysis_llm),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
    checkpointer: Any = Depends(get_checkpointer),
) -> AnalysisRunStatusResponse:
    run, decision_payload = await analysis_service.prepare_request_changes(
        run_id=run_id,
        payload=payload,
        acting_user=manager,
        session=session,
    )
    background_tasks.add_task(
        analysis_service.execute_request_changes_resume,
        run_id=run.id,
        decision_payload=decision_payload,
        session_factory=session_factory,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
    )
    return analysis_service.to_status_response(run)
