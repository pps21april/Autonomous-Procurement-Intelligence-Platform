"""LangGraph Supervisor Orchestrator assembling Day 5 multi-agent HITL workflow."""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.document_agent import build_document_agent_node
from app.agents.evaluation_agent import build_evaluation_agent_node
from app.agents.llm import (
    AnalysisLLM,
    AnalysisLLMError,
    call_llm_with_retry,
    classify_llm_error,
)
from app.agents.negotiation_agent import build_negotiation_agent_node
from app.agents.research_agent import build_research_agent_node
from app.agents.reviewer_agent import build_reviewer_agent_node
from app.agents.state import ProcurementState
from app.core.config import get_settings
from app.core.logging import node_name_ctx, run_id_ctx
from app.core.resilience import classify_error
from app.database.models import NodeExecution
from app.schemas.analysis import AgentError, IntentClassification
from app.services.extraction_service import ExtractionLLM
from app.services.report_service import generate_markdown_report
from app.services.retrieval_service import EmbeddingProvider, VectorStore
from app.services.storage_service import StorageService
from app.tools.database_tools import build_vendor_history_sql_tool
from app.tools.document_tools import build_extract_quotation_tool
from app.tools.evaluation_tools import build_evaluate_quotations_tool
from app.tools.negotiation_tools import build_negotiation_targets_tool
from app.tools.retrieval_tools import (
    build_search_policy_documents_tool,
    build_search_vendor_history_tool,
)
from app.tools.review_tools import (
    build_check_email_compliance_tool,
    build_check_evidence_tool,
    build_validate_recommendation_tool,
)

logger = logging.getLogger(__name__)

MAX_MANAGER_REVISIONS = 3

_NEGOTIATION_KEYWORDS = re.compile(
    r"\b(negotiat\w*|counter[- ]?offer|draft (?:an? )?email|vendor email|discount email|"
    r"ask for (?:a )?discount|email draft)\b",
    re.IGNORECASE,
)


def classify_intent_rule_fallback(user_query: str) -> IntentClassification:
    """Deterministic fallback intent classifier used when LLM routing is unavailable."""
    if _NEGOTIATION_KEYWORDS.search(user_query or ""):
        return IntentClassification(
            intent="compare_and_negotiate",
            negotiation_requested=True,
            reasoning="Query contains negotiation/email keywords (rule fallback).",
            source="rule_fallback",
        )
    return IntentClassification(
        intent="compare_only",
        negotiation_requested=False,
        reasoning="No negotiation/email intent keywords detected (rule fallback).",
        source="rule_fallback",
    )


def build_supervisor_node(*, analysis_llm: AnalysisLLM):
    """Create the Supervisor node performing hybrid intent routing."""

    async def supervisor(state: ProcurementState) -> dict[str, Any]:
        user_query = state.get("user_query") or ""
        errors: list[dict[str, Any]] = []
        degraded = bool(state.get("degraded", False))

        try:
            classification, _attempts = await call_llm_with_retry(
                lambda: analysis_llm.classify_intent(user_query=user_query),
                operation_name="supervisor.classify_intent",
            )
        except AnalysisLLMError as exc:
            degraded = True
            classification = classify_intent_rule_fallback(user_query)
            errors.append(
                AgentError(
                    node="supervisor",
                    code=exc.code,
                    message=f"Intent classifier fell back to deterministic rules: {exc}",
                    recoverable=True,
                    error_class=classify_llm_error(exc),
                ).model_dump(mode="json")
            )

        return {
            "current_node": "supervisor",
            "intent": classification.intent,
            "negotiation_requested": classification.negotiation_requested,
            "intent_reasoning": classification.reasoning,
            "intent_source": classification.source,
            "degraded": degraded,
            "status": "running",
            "errors": errors,
        }

    return supervisor


def _route_after_document(state: ProcurementState) -> Literal["research_agent", "__end__"]:
    """Halt cleanly if zero usable quotations remain after extraction."""
    if int(state.get("usable_quotation_count", 0)) <= 0:
        return END
    return "research_agent"


def _route_after_evaluation(
    state: ProcurementState,
) -> Literal["negotiation_agent", "reviewer_agent", "finalize_report"]:
    """Route dynamically based on eligibility and negotiation intent."""
    rec = state.get("recommendation") or {}
    if not rec.get("recommended_vendor_code"):
        return "finalize_report"
    if state.get("negotiation_requested"):
        return "negotiation_agent"
    return "reviewer_agent"


def _route_after_reviewer(
    state: ProcurementState,
) -> Literal["negotiation_agent", "human_approval"]:
    """Auto-retry negotiation once on blocking leak/grounding violation, else pause for HITL."""
    review = state.get("review_result") or {}
    if review.get("auto_retry_recommended"):
        return "negotiation_agent"
    return "human_approval"


def _route_after_human_approval(
    state: ProcurementState,
) -> Literal["negotiation_agent", "finalize_report"]:
    """Loop back to negotiation on manager modification requests; else finalize."""
    if state.get("approval_status") == "revision_requested":
        return "negotiation_agent"
    return "finalize_report"


def _human_approval_node(state: ProcurementState) -> dict[str, Any]:
    """Pause workflow execution via LangGraph `interrupt()` for manager decision."""
    rec = state.get("recommendation") or {}
    review = state.get("review_result") or {}
    email = state.get("negotiation_email") or {}

    decision = interrupt(
        {
            "run_id": state.get("run_id"),
            "recommended_vendor_code": rec.get("recommended_vendor_code"),
            "recommended_vendor_name": rec.get("recommended_vendor_name"),
            "weighted_score": rec.get("weighted_score"),
            "required_approver": (state.get("approval_requirement") or {}).get(
                "required_approver"
            ),
            "negotiation_email_subject": email.get("subject"),
            "review_passed": review.get("passed"),
            "has_blocking_warnings": review.get("has_blocking_warnings"),
            "revision_count": int(state.get("revision_count", 0)),
            "max_revisions": MAX_MANAGER_REVISIONS,
            "allowed_actions": ["approve", "reject", "request_changes"],
        }
    )

    action = str((decision or {}).get("action") or "").strip().lower()
    if action == "approve":
        return {
            "current_node": "human_approval",
            "approval_status": "approved",
            "human_decision": dict(decision),
            "status": "running",
        }
    if action == "reject":
        return {
            "current_node": "human_approval",
            "approval_status": "rejected",
            "human_decision": dict(decision),
            "status": "running",
        }
    if action == "request_changes":
        feedback = str((decision or {}).get("feedback") or (decision or {}).get("comment") or "")
        return {
            "current_node": "human_approval",
            "approval_status": "revision_requested",
            "human_decision": dict(decision),
            "manager_feedback": feedback,
            "pending_revision_trigger": "manager_feedback",
            "auto_retry_count": 0,
            "status": "running",
        }
    raise ValueError(f"Unsupported human approval action: '{action}'")


def _finalize_report_node(state: ProcurementState) -> dict[str, Any]:
    """Generate the final persisted Markdown report and mark the workflow completed."""
    approval_status = state.get("approval_status") or "not_required"
    report = generate_markdown_report(
        run_id=str(state.get("run_id") or ""),
        request_id=str(state.get("request_id") or ""),
        user_query=str(state.get("user_query") or ""),
        approval_status=approval_status,
        scores=state.get("evaluation_results") or [],
        recommendation=state.get("recommendation"),
        negotiation_strategy=state.get("negotiation_strategy"),
        negotiation_email=state.get("negotiation_email"),
        review_result=state.get("review_result"),
        human_decision=state.get("human_decision"),
        revision_count=int(state.get("revision_count", 0)),
        degraded=bool(state.get("degraded", False)),
    )
    return {
        "current_node": "finalize_report",
        "approval_status": approval_status,
        "final_report": report,
        "status": "completed",
    }


async def _record_node_execution(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    run_id_str: str | None,
    node_name: str,
    status: str,
    started_at: datetime,
    duration_ms: float,
    error_class: str | None = None,
    error_message: str | None = None,
) -> None:
    """Persist a single `NodeExecution` audit row in its own committed transaction."""
    if session_factory is None or not run_id_str:
        return
    try:
        run_uuid = uuid.UUID(run_id_str)
    except ValueError:
        return

    try:
        async with session_factory() as log_session:
            prev_count = int(
                (
                    await log_session.execute(
                        select(func.count(NodeExecution.id)).where(
                            NodeExecution.run_id == run_uuid,
                            NodeExecution.node_name == node_name,
                        )
                    )
                ).scalar_one()
            )
            log_session.add(
                NodeExecution(
                    run_id=run_uuid,
                    node_name=node_name,
                    attempt=prev_count + 1,
                    status=status,
                    error_class=error_class,
                    error_message=error_message[:2000] if error_message else None,
                    started_at=started_at,
                    completed_at=datetime.now(UTC),
                    duration_ms=round(duration_ms, 2),
                )
            )
            await log_session.commit()
    except Exception:
        logger.exception(
            "node_execution_audit_write_failed",
            extra={"node_name": node_name, "run_id": run_id_str},
        )


def _wrap_node(
    node_name: str,
    node_fn: Callable[[ProcurementState], Any],
    *,
    timeout_seconds: float,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    enforce_timeout: bool = True,
) -> Callable[[ProcurementState], Awaitable[dict[str, Any]]]:
    """Attach correlation IDs, timeout enforcement, and `node_executions` telemetry."""

    async def _wrapped(state: ProcurementState) -> dict[str, Any]:
        run_id_str = state.get("run_id") or "-"
        r_token = run_id_ctx.set(run_id_str)
        n_token = node_name_ctx.set(node_name)
        started_at = datetime.now(UTC)
        start = time.perf_counter()
        logger.info("node_started", extra={"node_name": node_name, "run_id": run_id_str})
        try:
            coro_or_val = node_fn(state)
            if asyncio.iscoroutine(coro_or_val):
                result = (
                    await asyncio.wait_for(coro_or_val, timeout=timeout_seconds)
                    if enforce_timeout
                    else await coro_or_val
                )
            else:
                result = coro_or_val
            duration_ms = (time.perf_counter() - start) * 1000.0
            await _record_node_execution(
                session_factory=session_factory,
                run_id_str=run_id_str if run_id_str != "-" else None,
                node_name=node_name,
                status="completed",
                started_at=started_at,
                duration_ms=duration_ms,
            )
            logger.info(
                "node_completed",
                extra={
                    "node_name": node_name,
                    "run_id": run_id_str,
                    "duration_ms": round(duration_ms, 2),
                },
            )
            return result
        except GraphInterrupt:
            duration_ms = (time.perf_counter() - start) * 1000.0
            await _record_node_execution(
                session_factory=session_factory,
                run_id_str=run_id_str if run_id_str != "-" else None,
                node_name=node_name,
                status="interrupted",
                started_at=started_at,
                duration_ms=duration_ms,
            )
            logger.info(
                "node_interrupted",
                extra={"node_name": node_name, "run_id": run_id_str},
            )
            raise
        except Exception as exc:
            duration_ms = (time.perf_counter() - start) * 1000.0
            err_class = classify_error(exc)
            await _record_node_execution(
                session_factory=session_factory,
                run_id_str=run_id_str if run_id_str != "-" else None,
                node_name=node_name,
                status="failed",
                started_at=started_at,
                duration_ms=duration_ms,
                error_class=err_class,
                error_message=str(exc),
            )
            logger.error(
                "node_failed",
                extra={
                    "node_name": node_name,
                    "run_id": run_id_str,
                    "error_class": err_class,
                    "error": str(exc),
                    "duration_ms": round(duration_ms, 2),
                },
            )
            raise
        finally:
            node_name_ctx.reset(n_token)
            run_id_ctx.reset(r_token)

    return _wrapped


def build_procurement_graph(
    *,
    session: AsyncSession,
    storage: StorageService,
    extraction_llm: ExtractionLLM,
    analysis_llm: AnalysisLLM,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    checkpointer: Any = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    node_timeout_seconds: float | None = None,
):
    """Assemble and compile the Day 5 LangGraph procurement HITL workflow."""
    resolved_node_timeout = (
        node_timeout_seconds
        if node_timeout_seconds is not None
        else get_settings().node_timeout_seconds
    )

    extract_tool = build_extract_quotation_tool(
        session=session,
        storage=storage,
        llm=extraction_llm,
    )
    vendor_sql_tool = build_vendor_history_sql_tool(session=session)
    policy_search_tool = build_search_policy_documents_tool(
        vector_store=vector_store,
        embedder=embedder,
    )
    vendor_history_search_tool = build_search_vendor_history_tool(
        vector_store=vector_store,
        embedder=embedder,
    )
    evaluate_tool = build_evaluate_quotations_tool()
    negotiation_targets_tool = build_negotiation_targets_tool()
    validate_rec_tool = build_validate_recommendation_tool()
    check_evidence_tool = build_check_evidence_tool()
    check_email_compliance_tool = build_check_email_compliance_tool()

    graph = StateGraph(ProcurementState)
    graph.add_node(
        "supervisor",
        _wrap_node(
            "supervisor",
            build_supervisor_node(analysis_llm=analysis_llm),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "document_agent",
        _wrap_node(
            "document_agent",
            build_document_agent_node(session=session, extract_tool=extract_tool),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "research_agent",
        _wrap_node(
            "research_agent",
            build_research_agent_node(
                vendor_sql_tool=vendor_sql_tool,
                policy_search_tool=policy_search_tool,
                vendor_history_search_tool=vendor_history_search_tool,
            ),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "evaluation_agent",
        _wrap_node(
            "evaluation_agent",
            build_evaluation_agent_node(
                evaluate_tool=evaluate_tool,
                analysis_llm=analysis_llm,
            ),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "negotiation_agent",
        _wrap_node(
            "negotiation_agent",
            build_negotiation_agent_node(
                targets_tool=negotiation_targets_tool,
                vendor_sql_tool=vendor_sql_tool,
                analysis_llm=analysis_llm,
            ),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "reviewer_agent",
        _wrap_node(
            "reviewer_agent",
            build_reviewer_agent_node(
                validate_tool=validate_rec_tool,
                evidence_tool=check_evidence_tool,
                compliance_tool=check_email_compliance_tool,
                analysis_llm=analysis_llm,
            ),
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )
    graph.add_node(
        "human_approval",
        _wrap_node(
            "human_approval",
            _human_approval_node,
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
            enforce_timeout=False,
        ),
    )
    graph.add_node(
        "finalize_report",
        _wrap_node(
            "finalize_report",
            _finalize_report_node,
            timeout_seconds=resolved_node_timeout,
            session_factory=session_factory,
        ),
    )

    graph.add_edge(START, "supervisor")
    graph.add_edge("supervisor", "document_agent")
    graph.add_conditional_edges(
        "document_agent",
        _route_after_document,
        {"research_agent": "research_agent", END: END},
    )
    graph.add_edge("research_agent", "evaluation_agent")
    graph.add_conditional_edges(
        "evaluation_agent",
        _route_after_evaluation,
        {
            "negotiation_agent": "negotiation_agent",
            "reviewer_agent": "reviewer_agent",
            "finalize_report": "finalize_report",
        },
    )
    graph.add_edge("negotiation_agent", "reviewer_agent")
    graph.add_conditional_edges(
        "reviewer_agent",
        _route_after_reviewer,
        {
            "negotiation_agent": "negotiation_agent",
            "human_approval": "human_approval",
        },
    )
    graph.add_conditional_edges(
        "human_approval",
        _route_after_human_approval,
        {
            "negotiation_agent": "negotiation_agent",
            "finalize_report": "finalize_report",
        },
    )
    graph.add_edge("finalize_report", END)

    return graph.compile(checkpointer=checkpointer)
