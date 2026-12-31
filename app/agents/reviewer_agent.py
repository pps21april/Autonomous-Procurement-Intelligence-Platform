"""Quality Reviewer Agent node: deterministic policy/leak/grounding checks + LLM review."""

from datetime import UTC, datetime
from typing import Any

from langchain_core.tools import StructuredTool

from app.agents.llm import (
    AnalysisLLM,
    AnalysisLLMError,
    call_llm_with_retry,
    classify_llm_error,
)
from app.agents.state import ProcurementState
from app.schemas.analysis import AgentError, ReviewFinding, ReviewResult
from app.tools import run_audited_tool

MAX_AUTO_RETRIES = 1

_RETRYABLE_BLOCKING_CODES = {
    "COMPETITOR_IDENTITY_LEAK",
    "COMPETITOR_PRICE_LEAK",
    "AUTONOMOUS_SEND_CLAIM",
    "UNVERIFIED_PO_REFERENCE",
}


def build_reviewer_agent_node(
    *,
    validate_tool: StructuredTool,
    evidence_tool: StructuredTool,
    compliance_tool: StructuredTool,
    analysis_llm: AnalysisLLM,
):
    """Create the Quality Reviewer Agent LangGraph node."""

    async def reviewer_agent(state: ProcurementState) -> dict[str, Any]:
        scores = state.get("evaluation_results") or []
        recommendation = state.get("recommendation")
        approval_requirement = state.get("approval_requirement")
        vendor_history_by_id = state.get("vendor_history_by_id") or {}
        missing_history_vendors = state.get("missing_history_vendors") or []
        extracted_quotations = state.get("extracted_quotations") or []
        negotiation_strategy = state.get("negotiation_strategy")
        negotiation_email = state.get("negotiation_email")
        auto_retry_count = int(state.get("auto_retry_count", 0))
        degraded = bool(state.get("degraded", False))

        audits: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        findings: list[ReviewFinding] = []

        # 1. Deterministic recommendation validation.
        val_result, val_audit = await run_audited_tool(
            node="reviewer_agent",
            tool_name=validate_tool.name,
            arguments={"score_count": len(scores)},
            func=lambda: validate_tool.ainvoke(
                {
                    "scores": scores,
                    "recommendation": recommendation,
                    "approval_requirement": approval_requirement,
                }
            ),
            summarize=lambda r: (
                f"valid={r.get('valid')}; findings={len(r.get('findings', []))}"
            ),
        )
        audits.append(val_audit.model_dump(mode="json"))
        findings.extend(ReviewFinding.model_validate(f) for f in val_result.get("findings", []))
        missing_items = list(val_result.get("missing_fields_or_data") or [])

        # 2. Deterministic PO/evidence grounding check.
        ev_result, ev_audit = await run_audited_tool(
            node="reviewer_agent",
            tool_name=evidence_tool.name,
            arguments={"has_email": negotiation_email is not None},
            func=lambda: evidence_tool.ainvoke(
                {
                    "recommendation": recommendation,
                    "vendor_history_by_id": vendor_history_by_id,
                    "missing_history_vendors": missing_history_vendors,
                    "negotiation_strategy": negotiation_strategy,
                    "negotiation_email": negotiation_email,
                }
            ),
            summarize=lambda r: (
                f"verified_pos={len(r.get('verified_po_references', []))}; "
                f"unverified={len(r.get('unverified_references', []))}"
            ),
        )
        audits.append(ev_audit.model_dump(mode="json"))
        findings.extend(ReviewFinding.model_validate(f) for f in ev_result.get("findings", []))
        verified_pos = list(ev_result.get("verified_po_references") or [])
        unverified_pos = list(ev_result.get("unverified_references") or [])

        # 3. Deterministic outbound email confidentiality & policy compliance scan.
        rec_code = (recommendation or {}).get("recommended_vendor_code")
        comp_result, comp_audit = await run_audited_tool(
            node="reviewer_agent",
            tool_name=compliance_tool.name,
            arguments={"has_email": negotiation_email is not None},
            func=lambda: compliance_tool.ainvoke(
                {
                    "negotiation_email": negotiation_email,
                    "scores": scores,
                    "extracted_quotations": extracted_quotations,
                    "recommended_vendor_code": rec_code,
                }
            ),
            summarize=lambda r: (
                f"compliant={r.get('compliant')}; "
                f"competitor_leak={r.get('competitor_leak_detected')}"
            ),
        )
        audits.append(comp_audit.model_dump(mode="json"))
        findings.extend(ReviewFinding.model_validate(f) for f in comp_result.get("findings", []))
        leak_detected = bool(comp_result.get("competitor_leak_detected", False))

        # 4. Optional qualitative LLM review (graceful fallback if unavailable).
        review_summary = ""
        review_source = "degraded_fallback"
        review_context = {
            "recommendation": recommendation,
            "negotiation_strategy": negotiation_strategy,
            "negotiation_email": negotiation_email,
            "manager_feedback": state.get("manager_feedback"),
            "deterministic_findings": [f.model_dump(mode="json") for f in findings],
            "missing_fields_or_data": missing_items,
        }
        try:
            llm_review, _attempts = await call_llm_with_retry(
                lambda: analysis_llm.review_recommendation(context=review_context),
                operation_name="reviewer_agent.qualitative_review",
            )
            review_summary = llm_review.summary
            review_source = "generated"
            for note in llm_review.qualitative_warnings:
                findings.append(
                    ReviewFinding(
                        code="LLM_QUALITATIVE_NOTE",
                        severity="warning",
                        message=note,
                        source="llm",
                    )
                )
            if not llm_review.evidence_alignment_ok:
                findings.append(
                    ReviewFinding(
                        code="LLM_EVIDENCE_ALIGNMENT_CONCERN",
                        severity="warning",
                        message="Qualitative reviewer noted potential evidence alignment concern.",
                        source="llm",
                    )
                )
        except AnalysisLLMError as exc:
            degraded = True
            review_source = "degraded_fallback"
            errors.append(
                AgentError(
                    node="reviewer_agent",
                    code=exc.code,
                    message=f"Qualitative reviewer fell back to deterministic checks: {exc}",
                    recoverable=True,
                    error_class=classify_llm_error(exc),
                ).model_dump(mode="json")
            )

        blocking_findings = [f for f in findings if f.severity == "blocking"]
        has_blocking = len(blocking_findings) > 0
        retryable_blocking = [f for f in blocking_findings if f.code in _RETRYABLE_BLOCKING_CODES]
        auto_retry_recommended = bool(
            negotiation_email is not None
            and retryable_blocking
            and auto_retry_count < MAX_AUTO_RETRIES
        )

        if not review_summary:
            if has_blocking:
                review_summary = (
                    f"Quality review flagged {len(blocking_findings)} blocking issue(s): "
                    + "; ".join(f.message for f in blocking_findings)
                )
            elif findings:
                review_summary = (
                    f"Quality review passed deterministic gates with {len(findings)} advisory "
                    "note(s)/warning(s) for human review."
                )
            else:
                review_summary = "Quality review passed all deterministic and policy checks."

        review_result = ReviewResult(
            passed=not has_blocking,
            has_blocking_warnings=has_blocking,
            competitor_leak_detected=leak_detected,
            auto_retry_recommended=auto_retry_recommended,
            summary=review_summary,
            findings=findings,
            missing_fields_or_data=missing_items,
            verified_po_references=verified_pos,
            unverified_references=unverified_pos,
            checked_at=datetime.now(UTC),
            review_source=review_source,  # type: ignore[arg-type]
        )

        review_feedback: str | None = (
            "; ".join(f"[{f.code}] {f.message}" for f in retryable_blocking)
            if auto_retry_recommended
            else (
                "; ".join(f"[{f.code}] {f.message}" for f in blocking_findings)
                if has_blocking
                else None
            )
        )

        updates: dict[str, Any] = {
            "current_node": "reviewer_agent",
            "review_result": review_result.model_dump(mode="json"),
            "review_feedback": review_feedback,
            "degraded": degraded,
            "tool_calls": audits,
            "errors": errors,
        }
        if auto_retry_recommended:
            updates["pending_revision_trigger"] = "auto_retry"
        return updates

    return reviewer_agent
