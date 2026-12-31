"""Service orchestrating Day 4 LangGraph procurement analysis, HITL resume, and persistence."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.agents.llm import AnalysisLLM
from app.agents.orchestrator import MAX_MANAGER_REVISIONS, build_procurement_graph
from app.agents.state import ProcurementState
from app.core.errors import ConflictError, NotFoundError
from app.core.logging import run_id_ctx
from app.core.observability import build_langgraph_run_config
from app.core.resilience import classify_error
from app.database.models import (
    AnalysisRun,
    ApprovalDecision,
    NegotiationRevision,
    ProcurementRequest,
    User,
)
from app.schemas.analysis import (
    AgentError,
    AnalysisRunResultResponse,
    AnalysisRunStatusResponse,
    AnalysisRunSummary,
    AnalyzeRequest,
    ApprovalDecisionResponse,
    ApproveRunRequest,
    NegotiationEmailDraft,
    NegotiationRevisionResponse,
    NegotiationStrategy,
    NodeExecutionResponse,
    RecommendationOutput,
    RejectRunRequest,
    RequestChangesRequest,
    ReviewResult,
    ScoringWeights,
    ToolCallAudit,
    VendorScoreBreakdown,
)
from app.services.extraction_service import ExtractionLLM
from app.services.report_service import generate_markdown_report, generate_pdf_report
from app.services.retrieval_service import EmbeddingProvider, VectorStore
from app.services.storage_service import StorageService

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def _sync_negotiation_revisions(
    session: AsyncSession,
    run: AnalysisRun,
    history: list[dict[str, Any]],
    latest_review: dict[str, Any] | None,
) -> None:
    """Persist any new negotiation draft revisions and attach the latest review verdict."""
    if not history:
        return

    existing_stmt = select(NegotiationRevision).where(NegotiationRevision.run_id == run.id)
    existing_rows = {
        row.revision_number: row
        for row in (await session.execute(existing_stmt)).scalars().all()
    }

    latest_num = max(int(item.get("revision_number", 0)) for item in history)
    for item in history:
        rev_num = int(item.get("revision_number", 0))
        if rev_num <= 0:
            continue
        review_for_row = latest_review if rev_num == latest_num else None
        if rev_num in existing_rows:
            row = existing_rows[rev_num]
            if review_for_row is not None:
                row.review_json = review_for_row
            continue
        session.add(
            NegotiationRevision(
                run_id=run.id,
                revision_number=rev_num,
                trigger=str(item.get("trigger") or "initial"),
                manager_feedback=item.get("manager_feedback"),
                strategy_json=item.get("strategy"),
                email_json=item.get("email"),
                review_json=review_for_row,
            )
        )


async def _sync_run_from_snapshot(
    *,
    session: AsyncSession,
    run: AnalysisRun,
    snapshot: Any,
) -> None:
    """Synchronize `AnalysisRun` columns and revision snapshots from LangGraph state."""
    state: dict[str, Any] = dict(snapshot.values or {})
    is_interrupted = bool(getattr(snapshot, "next", ()))

    if is_interrupted:
        run.status = "awaiting_approval"
        run.approval_status = "pending_approval"
        run.completed_at = None
        run.last_error_class = None
    else:
        final_status = state.get("status") or "completed"
        if final_status not in {"completed", "failed"}:
            final_status = "completed"
        run.status = final_status
        run.approval_status = state.get("approval_status") or (
            "not_required" if final_status == "completed" else None
        )
        run.completed_at = _utc_now()
        if final_status == "completed":
            run.last_error_class = None

    run.current_node = state.get("current_node") or run.current_node
    run.intent = state.get("intent") or run.intent
    run.negotiation_requested = bool(state.get("negotiation_requested", False))
    run.degraded = bool(state.get("degraded", False))
    run.revision_count = int(state.get("revision_count", run.revision_count or 0))
    run.scores_json = state.get("evaluation_results")
    run.recommendation_json = state.get("recommendation")
    run.negotiation_strategy_json = state.get("negotiation_strategy")
    run.negotiation_email_json = state.get("negotiation_email")
    run.review_json = state.get("review_result")
    run.final_report = state.get("final_report")
    run.evidence_json = {
        "policy_context": state.get("policy_context") or [],
        "vendor_history_hits": state.get("vendor_history_hits") or [],
        "vendor_history_by_id": state.get("vendor_history_by_id") or {},
        "missing_history_vendors": state.get("missing_history_vendors") or [],
        "quotation_files": state.get("quotation_files") or [],
        "intent_reasoning": state.get("intent_reasoning"),
        "intent_source": state.get("intent_source"),
    }
    run.tool_calls_json = state.get("tool_calls") or []
    run.errors_json = state.get("errors") or []

    await _sync_negotiation_revisions(
        session=session,
        run=run,
        history=list(state.get("negotiation_history") or []),
        latest_review=state.get("review_result"),
    )
    await session.commit()


async def create_analysis_run(
    session: AsyncSession,
    payload: AnalyzeRequest,
) -> AnalysisRun:
    """Create a queued `AnalysisRun` row, enforcing 409 Conflict for active/paused RFQ runs."""
    req = await session.get(ProcurementRequest, payload.request_id)
    if req is None:
        raise NotFoundError("ProcurementRequest", payload.request_id)

    active_stmt = (
        select(AnalysisRun.id, AnalysisRun.status)
        .where(
            AnalysisRun.request_id == payload.request_id,
            AnalysisRun.status.in_(("queued", "running", "awaiting_approval")),
        )
        .limit(1)
    )
    active = (await session.execute(active_stmt)).first()
    if active is not None:
        raise ConflictError(
            f"An analysis run ('{active.id}') is already {active.status} for "
            f"procurement request '{payload.request_id}'.",
            details={"active_run_id": str(active.id), "status": active.status},
        )

    weights = payload.weights or ScoringWeights()
    user_query = (payload.user_query or req.user_query).strip()

    run = AnalysisRun(
        id=uuid.uuid4(),
        request_id=req.id,
        user_query=user_query,
        weights_json=weights.as_dict(),
        status="queued",
        approval_status=None,
        revision_count=0,
        current_node=None,
        degraded=False,
        negotiation_requested=False,
        tool_calls_json=[],
        errors_json=[],
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)
    return run


async def _stream_graph_and_sync(
    *,
    session: AsyncSession,
    run: AnalysisRun,
    graph: Any,
    input_data: Any,
    config: dict[str, Any],
) -> None:
    """Stream node-by-node progress updates into DB, then sync full snapshot."""
    async for update in graph.astream(input_data, config=config, stream_mode="updates"):
        for node_name, node_payload in update.items():
            if node_name.startswith("__"):
                continue
            run.current_node = node_name
            if isinstance(node_payload, dict):
                if "intent" in node_payload:
                    run.intent = node_payload["intent"]
                if "negotiation_requested" in node_payload:
                    run.negotiation_requested = bool(node_payload["negotiation_requested"])
                if "degraded" in node_payload:
                    run.degraded = bool(node_payload["degraded"])
            await session.commit()

    snapshot = await graph.aget_state(config)
    await _sync_run_from_snapshot(session=session, run=run, snapshot=snapshot)


async def _record_workflow_crash(
    *,
    session: AsyncSession,
    run_id: uuid.UUID,
    exc: Exception,
) -> None:
    err_class = classify_error(exc)
    await session.rollback()
    failed_run = await session.get(AnalysisRun, run_id)
    if failed_run is not None:
        existing_errors = list(failed_run.errors_json or [])
        existing_errors.append(
            AgentError(
                node=failed_run.current_node or "orchestrator",
                code="NODE_TIMEOUT" if err_class == "transient" and "timeout" in str(exc).lower()
                else "WORKFLOW_CRASH",
                message=f"Unexpected workflow failure ({err_class}): {exc}",
                recoverable=err_class == "transient",
                error_class=err_class,
                attempt=(failed_run.retry_count or 0) + 1,
            ).model_dump(mode="json")
        )
        failed_run.status = "failed"
        failed_run.degraded = True
        failed_run.last_error_class = err_class
        failed_run.errors_json = existing_errors
        failed_run.completed_at = _utc_now()
        await session.commit()


async def recover_stale_runs(session_factory: async_sessionmaker[AsyncSession]) -> int:
    """Mark orphaned `queued`/`running` runs as failed after an unclean server restart."""
    async with session_factory() as session:
        stmt = select(AnalysisRun).where(AnalysisRun.status.in_(("queued", "running")))
        stale_runs = list((await session.execute(stmt)).scalars().all())
        if not stale_runs:
            return 0
        now = _utc_now()
        for run in stale_runs:
            existing_errors = list(run.errors_json or [])
            existing_errors.append(
                AgentError(
                    node=run.current_node or "orchestrator",
                    code="SERVER_RESTART_INTERRUPTED",
                    message=(
                        "Run was interrupted while queued/running (likely server restart). "
                        "Use POST /api/v1/procurement/{run_id}/retry to resume from checkpoint."
                    ),
                    recoverable=True,
                    error_class="transient",
                    attempt=(run.retry_count or 0) + 1,
                ).model_dump(mode="json")
            )
            run.status = "failed"
            run.degraded = True
            run.last_error_class = "transient"
            run.errors_json = existing_errors
            run.completed_at = now
        await session.commit()
        logger.warning("stale_runs_recovered", extra={"count": len(stale_runs)})
        return len(stale_runs)


async def execute_analysis_run(
    *,
    run_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
    force_extract: bool = False,
) -> None:
    """Execute the LangGraph workflow in the background and persist checkpoints + results."""
    async with session_factory() as session:
        run = await session.get(AnalysisRun, run_id)
        if run is None:
            logger.error("analysis_run_missing_for_execution", extra={"run_id": str(run_id)})
            return

        req = await session.get(ProcurementRequest, run.request_id)
        if req is None:
            run.status = "failed"
            run.errors_json = [
                AgentError(
                    node="orchestrator",
                    code="REQUEST_NOT_FOUND",
                    message=f"ProcurementRequest '{run.request_id}' no longer exists.",
                    recoverable=False,
                ).model_dump(mode="json")
            ]
            run.completed_at = _utc_now()
            await session.commit()
            return

        run.status = "running"
        run.started_at = _utc_now()
        run.current_node = "supervisor"
        await session.commit()

        initial_state: ProcurementState = {
            "run_id": str(run.id),
            "request_id": str(req.id),
            "user_query": run.user_query,
            "target_currency": req.currency,
            "item_category": req.item_category,
            "requested_quantity": req.requested_quantity,
            "weights": run.weights_json or ScoringWeights().as_dict(),
            "force_extract": force_extract,
            "negotiation_history": [],
            "revision_count": 0,
            "auto_retry_count": 0,
            "degraded": False,
            "status": "running",
            "tool_calls": [],
            "errors": [],
        }
        config = build_langgraph_run_config(
            run_id=str(run.id),
            phase="analyze",
            request_id=str(run.request_id),
        )
        r_token = run_id_ctx.set(str(run.id))

        try:
            graph = build_procurement_graph(
                session=session,
                storage=storage,
                extraction_llm=extraction_llm,
                analysis_llm=analysis_llm,
                vector_store=vector_store,
                embedder=embedder,
                checkpointer=checkpointer,
                session_factory=session_factory,
            )
            await _stream_graph_and_sync(
                session=session,
                run=run,
                graph=graph,
                input_data=initial_state,
                config=config,
            )
            logger.info(
                "analysis_run_finished",
                extra={
                    "run_id": str(run.id),
                    "request_id": str(run.request_id),
                    "status": run.status,
                    "approval_status": run.approval_status,
                    "intent": run.intent,
                    "degraded": run.degraded,
                },
            )
        except Exception as exc:
            logger.exception("analysis_run_unexpected_failure", extra={"run_id": str(run.id)})
            await _record_workflow_crash(session=session, run_id=run_id, exc=exc)
        finally:
            run_id_ctx.reset(r_token)


async def _ensure_awaiting_approval(session: AsyncSession, run_id: uuid.UUID) -> AnalysisRun:
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        raise NotFoundError("AnalysisRun", run_id)
    if run.status != "awaiting_approval":
        raise ConflictError(
            f"AnalysisRun '{run_id}' is in status '{run.status}' and is not awaiting approval.",
            details={"status": run.status, "approval_status": run.approval_status},
        )
    return run


async def _resume_graph_inline(
    *,
    session: AsyncSession,
    run: AnalysisRun,
    decision_payload: dict[str, Any],
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AnalysisRun:
    config = build_langgraph_run_config(
        run_id=str(run.id),
        phase="hitl_resume",
        request_id=str(run.request_id),
        intent=run.intent,
        negotiation_requested=run.negotiation_requested,
        extra_metadata={"action": str(decision_payload.get("action") or "")},
    )
    graph = build_procurement_graph(
        session=session,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        session_factory=session_factory,
    )
    snapshot = await graph.aget_state(config)
    if not getattr(snapshot, "next", ()):
        raise ConflictError(
            f"No active interrupt checkpoint found for AnalysisRun '{run.id}'.",
            details={"status": run.status},
        )

    await _stream_graph_and_sync(
        session=session,
        run=run,
        graph=graph,
        input_data=Command(resume=decision_payload),
        config=config,
    )
    return run


async def prepare_retry_run(
    *,
    run_id: uuid.UUID,
    session: AsyncSession,
    checkpointer: Any,
) -> AnalysisRun:
    """Validate that a failed run has a resumable LangGraph checkpoint and mark running."""
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        raise NotFoundError("AnalysisRun", run_id)
    if run.status != "failed":
        raise ConflictError(
            f"AnalysisRun '{run_id}' is in status '{run.status}'; only failed runs can be retried.",
            details={"status": run.status},
        )

    # Confirm a saved checkpoint exists before queueing retry.
    config = {"configurable": {"thread_id": str(run.id)}}
    tup = await checkpointer.aget_tuple(config) if hasattr(checkpointer, "aget_tuple") else None
    if tup is None:
        raise ConflictError(
            f"No resumable checkpoint exists for failed AnalysisRun '{run_id}'. "
            "Start a new analysis run via POST /api/v1/procurement/analyze.",
            details={"run_id": str(run_id)},
        )

    run.status = "running"
    run.retry_count = (run.retry_count or 0) + 1
    run.completed_at = None
    await session.commit()
    await session.refresh(run)
    return run


async def execute_retry_analysis_run(
    *,
    run_id: uuid.UUID,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
) -> None:
    """Resume a failed LangGraph run from its last saved checkpoint without re-running nodes."""
    async with session_factory() as session:
        run = await session.get(AnalysisRun, run_id)
        if run is None:
            logger.error("analysis_run_missing_for_retry", extra={"run_id": str(run_id)})
            return

        config = build_langgraph_run_config(
            run_id=str(run.id),
            phase="retry",
            request_id=str(run.request_id),
            intent=run.intent,
            negotiation_requested=run.negotiation_requested,
            extra_metadata={"retry_count": run.retry_count},
        )
        r_token = run_id_ctx.set(str(run.id))
        try:
            graph = build_procurement_graph(
                session=session,
                storage=storage,
                extraction_llm=extraction_llm,
                analysis_llm=analysis_llm,
                vector_store=vector_store,
                embedder=embedder,
                checkpointer=checkpointer,
                session_factory=session_factory,
            )
            snapshot = await graph.aget_state(config)
            if not getattr(snapshot, "next", ()):
                raise RuntimeError(
                    f"Checkpoint for run '{run.id}' has no pending node to resume."
                )
            await _stream_graph_and_sync(
                session=session,
                run=run,
                graph=graph,
                input_data=None,
                config=config,
            )
            logger.info(
                "analysis_run_retry_finished",
                extra={
                    "run_id": str(run.id),
                    "retry_count": run.retry_count,
                    "status": run.status,
                },
            )
        except Exception as exc:
            logger.exception("analysis_run_retry_failure", extra={"run_id": str(run.id)})
            await _record_workflow_crash(session=session, run_id=run_id, exc=exc)
        finally:
            run_id_ctx.reset(r_token)


def build_report_markdown(run: AnalysisRun) -> str:
    """Return the stored Markdown report, or synthesize a draft preview if awaiting approval."""
    if run.final_report:
        return run.final_report

    approval_status = run.approval_status or (
        "pending_approval" if run.status == "awaiting_approval" else run.status
    )
    latest_decision = None
    if run.approval_decisions:
        dec = run.approval_decisions[-1]
        latest_decision = {
            "action": dec.action,
            "actor_name": dec.actor_name,
            "actor_role": dec.actor_role,
            "override_warnings": dec.override_warnings,
            "comment": dec.comment,
        }

    report = generate_markdown_report(
        run_id=str(run.id),
        request_id=str(run.request_id),
        user_query=run.user_query,
        approval_status=approval_status,
        scores=list(run.scores_json or []),
        recommendation=run.recommendation_json,
        negotiation_strategy=run.negotiation_strategy_json,
        negotiation_email=run.negotiation_email_json,
        review_result=run.review_json,
        human_decision=latest_decision,
        revision_count=run.revision_count or 0,
        degraded=run.degraded,
    )
    if run.status == "awaiting_approval":
        report = (
            "> **DRAFT REPORT — AWAITING HUMAN APPROVAL**\n\n"
            + report
        )
    return report


def build_report_pdf(run: AnalysisRun) -> bytes:
    """Render an executive PDF decision report for a completed or paused analysis run."""
    approval_status = run.approval_status or (
        "pending_approval" if run.status == "awaiting_approval" else run.status
    )
    decisions = [
        {
            "action": dec.action,
            "actor_name": dec.actor_name,
            "actor_role": dec.actor_role,
            "override_warnings": dec.override_warnings,
            "comment": dec.comment,
            "created_at": dec.created_at.strftime("%Y-%m-%d %H:%M UTC") if dec.created_at else "-",
        }
        for dec in (run.approval_decisions or [])
    ]
    node_execs = [
        {
            "node_name": ne.node_name,
            "attempt": ne.attempt,
            "status": ne.status,
            "duration_ms": float(ne.duration_ms) if ne.duration_ms is not None else None,
            "error_class": ne.error_class,
        }
        for ne in (run.node_executions or [])
    ]
    return generate_pdf_report(
        run_id=str(run.id),
        request_id=str(run.request_id),
        user_query=run.user_query,
        approval_status=approval_status,
        scores=list(run.scores_json or []),
        recommendation=run.recommendation_json,
        weights=dict(run.weights_json) if run.weights_json else None,
        negotiation_strategy=run.negotiation_strategy_json,
        negotiation_email=run.negotiation_email_json,
        review_result=run.review_json,
        approval_decisions=decisions,
        node_executions=node_execs,
        revision_count=run.revision_count or 0,
        degraded=run.degraded,
        is_draft=(run.status == "awaiting_approval"),
    )


async def approve_analysis_run(
    *,
    run_id: uuid.UUID,
    payload: ApproveRunRequest,
    acting_user: User,
    session: AsyncSession,
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AnalysisRun:
    """Synchronously approve a paused run, resume graph to finalize report, and audit."""
    run = await _ensure_awaiting_approval(session, run_id)
    review = run.review_json or {}
    if review.get("has_blocking_warnings") and not payload.override_warnings:
        raise ConflictError(
            "Cannot approve run while blocking reviewer warnings are unresolved. "
            "Request changes, reject, or pass override_warnings=true to acknowledge.",
            details={
                "review_summary": review.get("summary"),
                "blocking_findings": [
                    f for f in (review.get("findings") or []) if f.get("severity") == "blocking"
                ],
            },
        )

    decision_payload = {
        "action": "approve",
        "actor_name": acting_user.full_name,
        "actor_role": acting_user.role,
        "comment": payload.comment,
        "override_warnings": payload.override_warnings,
    }
    session.add(
        ApprovalDecision(
            run_id=run.id,
            action="approve",
            actor_name=acting_user.full_name,
            actor_role=acting_user.role,
            comment=payload.comment,
            override_warnings=payload.override_warnings,
            resulting_status="approved",
            snapshot_revision_number=run.revision_count or None,
        )
    )
    await session.commit()

    await _resume_graph_inline(
        session=session,
        run=run,
        decision_payload=decision_payload,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        session_factory=session_factory,
    )
    return await get_analysis_run_with_audit(session, run.id)


async def reject_analysis_run(
    *,
    run_id: uuid.UUID,
    payload: RejectRunRequest,
    acting_user: User,
    session: AsyncSession,
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AnalysisRun:
    """Synchronously reject a paused run, resume graph to finalize report, and audit."""
    run = await _ensure_awaiting_approval(session, run_id)
    decision_payload = {
        "action": "reject",
        "actor_name": acting_user.full_name,
        "actor_role": acting_user.role,
        "comment": payload.comment,
        "override_warnings": False,
    }
    session.add(
        ApprovalDecision(
            run_id=run.id,
            action="reject",
            actor_name=acting_user.full_name,
            actor_role=acting_user.role,
            comment=payload.comment,
            override_warnings=False,
            resulting_status="rejected",
            snapshot_revision_number=run.revision_count or None,
        )
    )
    await session.commit()

    await _resume_graph_inline(
        session=session,
        run=run,
        decision_payload=decision_payload,
        storage=storage,
        extraction_llm=extraction_llm,
        analysis_llm=analysis_llm,
        vector_store=vector_store,
        embedder=embedder,
        checkpointer=checkpointer,
        session_factory=session_factory,
    )
    return await get_analysis_run_with_audit(session, run.id)


async def prepare_request_changes(
    *,
    run_id: uuid.UUID,
    payload: RequestChangesRequest,
    acting_user: User,
    session: AsyncSession,
) -> tuple[AnalysisRun, dict[str, Any]]:
    """Validate modification request, persist audit row, and mark run running for bg resume."""
    run = await _ensure_awaiting_approval(session, run_id)
    if (run.revision_count or 0) >= MAX_MANAGER_REVISIONS:
        raise ConflictError(
            f"Maximum of {MAX_MANAGER_REVISIONS} manager revision cycles reached for "
            f"AnalysisRun '{run_id}'. Please approve or reject.",
            details={
                "revision_count": run.revision_count,
                "max_revisions": MAX_MANAGER_REVISIONS,
            },
        )

    run.status = "running"
    run.approval_status = "revision_requested"
    run.current_node = "human_approval"
    session.add(
        ApprovalDecision(
            run_id=run.id,
            action="request_changes",
            actor_name=acting_user.full_name,
            actor_role=acting_user.role,
            comment=payload.feedback,
            override_warnings=False,
            resulting_status="revision_requested",
            snapshot_revision_number=(run.revision_count or 0) + 1,
        )
    )
    await session.commit()
    await session.refresh(run)

    decision_payload = {
        "action": "request_changes",
        "actor_name": acting_user.full_name,
        "actor_role": acting_user.role,
        "feedback": payload.feedback,
        "comment": payload.feedback,
        "override_warnings": False,
    }
    return run, decision_payload


async def execute_request_changes_resume(
    *,
    run_id: uuid.UUID,
    decision_payload: dict[str, Any],
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any,
) -> None:
    """Resume a paused run in BackgroundTasks to loop back into Negotiation -> Reviewer -> HITL."""
    async with session_factory() as session:
        run = await session.get(AnalysisRun, run_id)
        if run is None:
            logger.error("analysis_run_missing_for_resume", extra={"run_id": str(run_id)})
            return
        r_token = run_id_ctx.set(str(run.id))
        try:
            await _resume_graph_inline(
                session=session,
                run=run,
                decision_payload=decision_payload,
                storage=storage,
                extraction_llm=extraction_llm,
                analysis_llm=analysis_llm,
                vector_store=vector_store,
                embedder=embedder,
                checkpointer=checkpointer,
                session_factory=session_factory,
            )
            logger.info(
                "analysis_run_revision_completed",
                extra={
                    "run_id": str(run.id),
                    "status": run.status,
                    "revision_count": run.revision_count,
                },
            )
        except Exception as exc:
            logger.exception("analysis_run_resume_failure", extra={"run_id": str(run.id)})
            await _record_workflow_crash(session=session, run_id=run_id, exc=exc)
        finally:
            run_id_ctx.reset(r_token)


async def get_analysis_run(session: AsyncSession, run_id: uuid.UUID) -> AnalysisRun:
    run = await session.get(AnalysisRun, run_id)
    if run is None:
        raise NotFoundError("AnalysisRun", run_id)
    return run


async def get_analysis_run_with_audit(session: AsyncSession, run_id: uuid.UUID) -> AnalysisRun:
    stmt = (
        select(AnalysisRun)
        .options(
            selectinload(AnalysisRun.negotiation_revisions),
            selectinload(AnalysisRun.approval_decisions),
            selectinload(AnalysisRun.node_executions),
        )
        .where(AnalysisRun.id == run_id)
    )
    run = (await session.execute(stmt)).scalar_one_or_none()
    if run is None:
        raise NotFoundError("AnalysisRun", run_id)
    return run


async def list_request_analysis_runs(
    session: AsyncSession,
    request_id: uuid.UUID,
) -> list[AnalysisRun]:
    req = await session.get(ProcurementRequest, request_id)
    if req is None:
        raise NotFoundError("ProcurementRequest", request_id)

    stmt = (
        select(AnalysisRun)
        .where(AnalysisRun.request_id == request_id)
        .order_by(AnalysisRun.created_at.desc())
    )
    return list((await session.execute(stmt)).scalars().all())


def to_status_response(run: AnalysisRun) -> AnalysisRunStatusResponse:
    return AnalysisRunStatusResponse(
        id=run.id,
        request_id=run.request_id,
        status=run.status,  # type: ignore[arg-type]
        approval_status=run.approval_status,  # type: ignore[arg-type]
        revision_count=run.revision_count or 0,
        retry_count=run.retry_count or 0,
        last_error_class=run.last_error_class,
        current_node=run.current_node,
        intent=run.intent,
        negotiation_requested=run.negotiation_requested,
        degraded=run.degraded,
        errors=[AgentError.model_validate(e) for e in (run.errors_json or [])],
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def to_result_response(run: AnalysisRun) -> AnalysisRunResultResponse:
    weights = (
        ScoringWeights.model_validate(run.weights_json)
        if run.weights_json
        else ScoringWeights()
    )
    scores = [VendorScoreBreakdown.model_validate(s) for s in (run.scores_json or [])]
    recommendation = (
        RecommendationOutput.model_validate(run.recommendation_json)
        if run.recommendation_json
        else None
    )
    negotiation_strategy = (
        NegotiationStrategy.model_validate(run.negotiation_strategy_json)
        if run.negotiation_strategy_json
        else None
    )
    negotiation_email = (
        NegotiationEmailDraft.model_validate(run.negotiation_email_json)
        if run.negotiation_email_json
        else None
    )
    review = ReviewResult.model_validate(run.review_json) if run.review_json else None
    revisions = [
        NegotiationRevisionResponse(
            id=rev.id,
            run_id=rev.run_id,
            revision_number=rev.revision_number,
            trigger=rev.trigger,  # type: ignore[arg-type]
            manager_feedback=rev.manager_feedback,
            strategy=rev.strategy_json,
            email=rev.email_json,
            review=rev.review_json,
            created_at=rev.created_at,
        )
        for rev in (run.negotiation_revisions or [])
    ]
    decisions = [
        ApprovalDecisionResponse(
            id=dec.id,
            run_id=dec.run_id,
            action=dec.action,  # type: ignore[arg-type]
            actor_name=dec.actor_name,
            actor_role=dec.actor_role,
            comment=dec.comment,
            override_warnings=dec.override_warnings,
            resulting_status=dec.resulting_status,
            snapshot_revision_number=dec.snapshot_revision_number,
            created_at=dec.created_at,
        )
        for dec in (run.approval_decisions or [])
    ]
    node_executions = [
        NodeExecutionResponse(
            id=ne.id,
            run_id=ne.run_id,
            node_name=ne.node_name,
            attempt=ne.attempt,
            status=ne.status,  # type: ignore[arg-type]
            error_class=ne.error_class,
            error_message=ne.error_message,
            started_at=ne.started_at,
            completed_at=ne.completed_at,
            duration_ms=float(ne.duration_ms) if ne.duration_ms is not None else None,
        )
        for ne in (run.node_executions or [])
    ]
    tool_calls = [ToolCallAudit.model_validate(t) for t in (run.tool_calls_json or [])]
    errors = [AgentError.model_validate(e) for e in (run.errors_json or [])]

    return AnalysisRunResultResponse(
        id=run.id,
        request_id=run.request_id,
        user_query=run.user_query,
        status=run.status,  # type: ignore[arg-type]
        approval_status=run.approval_status,  # type: ignore[arg-type]
        revision_count=run.revision_count or 0,
        retry_count=run.retry_count or 0,
        last_error_class=run.last_error_class,
        current_node=run.current_node,
        intent=run.intent,
        negotiation_requested=run.negotiation_requested,
        degraded=run.degraded,
        weights=weights,
        scores=scores,
        recommendation=recommendation,
        negotiation_strategy=negotiation_strategy,
        negotiation_email=negotiation_email,
        review=review,
        negotiation_revisions=revisions,
        approval_decisions=decisions,
        node_executions=node_executions,
        final_report=run.final_report,
        evidence=run.evidence_json,
        tool_calls=tool_calls,
        errors=errors,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def to_summary_response(run: AnalysisRun) -> AnalysisRunSummary:
    rec = run.recommendation_json or {}
    return AnalysisRunSummary(
        id=run.id,
        request_id=run.request_id,
        status=run.status,  # type: ignore[arg-type]
        approval_status=run.approval_status,  # type: ignore[arg-type]
        revision_count=run.revision_count or 0,
        retry_count=run.retry_count or 0,
        last_error_class=run.last_error_class,
        intent=run.intent,
        negotiation_requested=run.negotiation_requested,
        degraded=run.degraded,
        recommended_vendor_code=rec.get("recommended_vendor_code"),
        weighted_score=rec.get("weighted_score"),
        created_at=run.created_at,
        completed_at=run.completed_at,
    )
