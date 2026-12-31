"""Research Agent node: retrieves authoritative SQL vendor history and ChromaDB policies."""

from typing import Any

from langchain_core.tools import StructuredTool

from app.agents.state import ProcurementState
from app.core.resilience import classify_error
from app.schemas.analysis import AgentError
from app.tools import ToolExecutionError, run_audited_tool


def build_research_agent_node(
    *,
    vendor_sql_tool: StructuredTool,
    policy_search_tool: StructuredTool,
    vendor_history_search_tool: StructuredTool,
):
    """Create the Research Agent LangGraph node."""

    async def research_agent(state: ProcurementState) -> dict[str, Any]:
        extracted_quotations = state.get("extracted_quotations") or []
        user_query = state.get("user_query") or ""
        item_category = state.get("item_category")
        negotiation_requested = bool(state.get("negotiation_requested", False))

        vendor_history_by_id: dict[str, dict[str, Any]] = {}
        missing_history_vendors: list[str] = []
        audits: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        degraded = bool(state.get("degraded", False))

        # 1. Authoritative SQL lookups for each unique matched vendor_id.
        seen_vendor_ids: set[str] = set()
        for q in extracted_quotations:
            if q.get("upload_status") == "extraction_failed":
                continue
            vid = q.get("vendor_id")
            if not vid:
                fields = (q.get("extracted_data") or {}).get("fields") or {}
                label = fields.get("vendor_name") or q.get("original_filename") or "unknown"
                missing_history_vendors.append(f"{label} (unmatched in Vendor Master Directory)")
                continue
            if vid in seen_vendor_ids:
                continue
            seen_vendor_ids.add(vid)

            args = {"vendor_id": vid, "limit": 25}
            try:
                res, audit = await run_audited_tool(
                    node="research_agent",
                    tool_name=vendor_sql_tool.name,
                    arguments=args,
                    func=lambda a=args: vendor_sql_tool.ainvoke(a),
                    summarize=lambda r: (
                        f"vendor={r.get('vendor_code')} pos={len(r.get('orders', []))}"
                        if r.get("found")
                        else "vendor not found"
                    ),
                )
                audits.append(audit.model_dump(mode="json"))
                vendor_history_by_id[vid] = res
                if res.get("found"):
                    metrics = res.get("metrics") or {}
                    if not metrics.get("data_available") or metrics.get("purchase_count", 0) == 0:
                        missing_history_vendors.append(
                            f"{res.get('vendor_name')} ({res.get('vendor_code')})"
                        )
                else:
                    missing_history_vendors.append(vid)
            except ToolExecutionError as exc:
                degraded = True
                audits.append(exc.audit.model_dump(mode="json"))
                errors.append(
                    AgentError(
                        node="research_agent",
                        code="VENDOR_SQL_LOOKUP_ERROR",
                        message=f"SQL lookup failed for vendor '{vid}': {exc}",
                        recoverable=True,
                        error_class=exc.error_class,
                        attempt=exc.audit.attempt,
                        details={"vendor_id": vid},
                    ).model_dump(mode="json")
                )
            except Exception as exc:
                degraded = True
                errors.append(
                    AgentError(
                        node="research_agent",
                        code="VENDOR_SQL_LOOKUP_ERROR",
                        message=f"SQL lookup failed for vendor '{vid}': {exc}",
                        recoverable=True,
                        error_class=classify_error(exc),
                        details={"vendor_id": vid},
                    ).model_dump(mode="json")
                )

        # 2. Semantic retrieval of procurement policy chunks via ChromaDB.
        policy_query = user_query
        if negotiation_requested:
            policy_query = (
                f"{user_query} approval thresholds compliance SLA warranty negotiation guidelines"
            )
        else:
            policy_query = f"{user_query} approval thresholds compliance SLA warranty baseline"

        policy_hits: list[dict[str, Any]] = []
        policy_args = {"query": policy_query, "top_k": 5}
        try:
            res, audit = await run_audited_tool(
                node="research_agent",
                tool_name=policy_search_tool.name,
                arguments=policy_args,
                func=lambda a=policy_args: policy_search_tool.ainvoke(a),
                summarize=lambda r: f"retrieved {r.get('total_hits', 0)} policy chunk(s)",
            )
            audits.append(audit.model_dump(mode="json"))
            policy_hits = list(res.get("results") or [])
        except ToolExecutionError as exc:
            degraded = True
            audits.append(exc.audit.model_dump(mode="json"))
            errors.append(
                AgentError(
                    node="research_agent",
                    code="POLICY_RAG_ERROR",
                    message=f"Policy RAG retrieval failed: {exc}",
                    recoverable=True,
                    error_class=exc.error_class,
                    attempt=exc.audit.attempt,
                ).model_dump(mode="json")
            )
        except Exception as exc:
            degraded = True
            errors.append(
                AgentError(
                    node="research_agent",
                    code="POLICY_RAG_ERROR",
                    message=f"Policy RAG retrieval failed: {exc}",
                    recoverable=True,
                    error_class=classify_error(exc),
                ).model_dump(mode="json")
            )

        # 3. Semantic retrieval over vendor history & PO notes.
        history_hits: list[dict[str, Any]] = []
        history_query = (
            f"vendor reliability on-time delivery warranty SLA quality issues {item_category or ''}"
        ).strip()
        history_args: dict[str, Any] = {
            "query": history_query,
            "top_k": 5,
            "category": item_category,
            "only_active": False,
        }
        try:
            res, audit = await run_audited_tool(
                node="research_agent",
                tool_name=vendor_history_search_tool.name,
                arguments=history_args,
                func=lambda a=history_args: vendor_history_search_tool.ainvoke(a),
                summarize=lambda r: f"retrieved {r.get('total_hits', 0)} vendor history chunk(s)",
            )
            audits.append(audit.model_dump(mode="json"))
            history_hits = list(res.get("results") or [])
        except ToolExecutionError as exc:
            degraded = True
            audits.append(exc.audit.model_dump(mode="json"))
            errors.append(
                AgentError(
                    node="research_agent",
                    code="VENDOR_HISTORY_RAG_ERROR",
                    message=f"Vendor history RAG retrieval failed: {exc}",
                    recoverable=True,
                    error_class=exc.error_class,
                    attempt=exc.audit.attempt,
                ).model_dump(mode="json")
            )
        except Exception as exc:
            degraded = True
            errors.append(
                AgentError(
                    node="research_agent",
                    code="VENDOR_HISTORY_RAG_ERROR",
                    message=f"Vendor history RAG retrieval failed: {exc}",
                    recoverable=True,
                    error_class=classify_error(exc),
                ).model_dump(mode="json")
            )

        return {
            "current_node": "research_agent",
            "vendor_history_by_id": vendor_history_by_id,
            "policy_context": policy_hits,
            "vendor_history_hits": history_hits,
            "missing_history_vendors": list(dict.fromkeys(missing_history_vendors)),
            "degraded": degraded,
            "tool_calls": audits,
            "errors": errors,
        }

    return research_agent
