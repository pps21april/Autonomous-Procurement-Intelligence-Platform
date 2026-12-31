"""Evaluation Agent node: deterministic scoring + grounded LLM recommendation narrative."""

from decimal import Decimal
from typing import Any

from langchain_core.tools import StructuredTool

from app.agents.llm import (
    AnalysisLLM,
    AnalysisLLMError,
    call_llm_with_retry,
    classify_llm_error,
)
from app.agents.state import ProcurementState
from app.schemas.analysis import (
    AgentError,
    ApprovalPolicyRequirement,
    EvaluationNarrative,
    RecommendationOutput,
    ScoringWeights,
    VendorScoreBreakdown,
)
from app.tools import run_audited_tool


def _determine_confidence(
    *,
    eligible: list[VendorScoreBreakdown],
    degraded: bool,
    approval: ApprovalPolicyRequirement,
) -> str:
    if not eligible:
        return "low"
    top = eligible[0]
    has_missing_data = any(
        "no historical data available" in f or "needs_review" in f for f in top.flags
    )
    if degraded or not approval.meets_min_quotations or has_missing_data:
        return "medium"
    return "high"


def _build_fallback_narrative(
    *,
    top: VendorScoreBreakdown | None,
    scores: list[VendorScoreBreakdown],
    approval: ApprovalPolicyRequirement,
) -> EvaluationNarrative:
    """Deterministic fallback summary when Gemini narrative generation is unavailable."""
    if top is None:
        return EvaluationNarrative(
            executive_summary=(
                "No eligible vendor could be recommended automatically because all quotations "
                "were disqualified, incomplete, or failed extraction."
            ),
            recommended_vendor_code=None,
            risks_and_uncertainties=[
                f"{s.vendor_code or s.original_filename}: {', '.join(s.disqualification_reasons)}"
                for s in scores
                if s.disqualification_reasons
            ],
            next_steps=["Resolve flagged extraction/compliance issues and re-run analysis."],
            cited_evidence=[approval.policy_source],
        )

    tradeoffs = [
        (
            f"{s.vendor_code or s.original_filename}: score={s.weighted_score}, "
            f"price={s.currency} {s.total_price}, delivery={s.delivery_days}d, "
            f"warranty={s.warranty_months}mo, eligible={s.eligible_for_award}"
        )
        for s in scores
    ]
    risks = [
        f"{s.vendor_code or s.original_filename}: {', '.join(s.flags)}"
        for s in scores
        if s.flags
    ]
    cited = [approval.policy_source]
    if top.history_summary and top.history_summary.po_numbers:
        cited.extend(top.history_summary.po_numbers[:3])

    return EvaluationNarrative(
        executive_summary=(
            f"Deterministic weighted scoring ranks {top.vendor_name} ({top.vendor_code}) #1 "
            f"with a score of {top.weighted_score}/100 ({top.currency} {top.total_price}, "
            f"{top.delivery_days}-day delivery, {top.warranty_months}-month warranty). "
            f"Required approver: {approval.required_approver}. "
            "(Generated via deterministic fallback because LLM narrative was unavailable.)"
        ),
        recommended_vendor_code=top.vendor_code,
        key_tradeoffs=tradeoffs,
        risks_and_uncertainties=risks,
        next_steps=[
            f"Submit recommendation for approval by {approval.required_approver}.",
            "Review flagged warranty/compliance items before issuing PO.",
        ],
        cited_evidence=cited,
    )


def build_evaluation_agent_node(
    *,
    evaluate_tool: StructuredTool,
    analysis_llm: AnalysisLLM,
):
    """Create the Evaluation Agent LangGraph node."""

    async def evaluation_agent(state: ProcurementState) -> dict[str, Any]:
        extracted_quotations = state.get("extracted_quotations") or []
        vendor_history_by_id = state.get("vendor_history_by_id") or {}
        raw_weights = state.get("weights") or ScoringWeights().as_dict()
        target_currency = state.get("target_currency") or "INR"
        negotiation_requested = bool(state.get("negotiation_requested", False))

        audits: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        degraded = bool(state.get("degraded", False))

        eval_args = {
            "extracted_quotations": extracted_quotations,
            "vendor_history_by_id": vendor_history_by_id,
            "weights": raw_weights,
            "target_currency": target_currency,
        }
        eval_result, audit = await run_audited_tool(
            node="evaluation_agent",
            tool_name=evaluate_tool.name,
            arguments={
                "quotation_count": len(extracted_quotations),
                "weights": raw_weights,
                "target_currency": target_currency,
            },
            func=lambda: evaluate_tool.ainvoke(eval_args),
            summarize=lambda r: (
                f"scored {len(r.get('scores', []))} quote(s); "
                f"eligible={sum(1 for s in r.get('scores', []) if s.get('eligible_for_award'))}"
            ),
        )
        audits.append(audit.model_dump(mode="json"))

        scores = [VendorScoreBreakdown.model_validate(s) for s in eval_result["scores"]]
        approval = ApprovalPolicyRequirement.model_validate(eval_result["approval_requirement"])

        eligible = [s for s in scores if s.eligible_for_award]
        top = eligible[0] if eligible else None
        runner_up = eligible[1] if len(eligible) > 1 else None

        comparable_prices = [s.total_price for s in eligible if s.total_price is not None]
        price_delta: Decimal | None = None
        if top and top.total_price is not None and comparable_prices:
            price_delta = (top.total_price - min(comparable_prices)).quantize(Decimal("0.01"))

        confidence = _determine_confidence(eligible=eligible, degraded=degraded, approval=approval)

        # Grounded qualitative narrative via Gemini (graceful fallback on failure).
        narrative: EvaluationNarrative | None = None
        narrative_status = "unavailable"
        narrative_context = {
            "user_query": state.get("user_query"),
            "weights": raw_weights,
            "recommended_vendor_code": top.vendor_code if top else None,
            "scores": [s.model_dump(mode="json") for s in scores],
            "approval_requirement": approval.model_dump(mode="json"),
            "missing_history_vendors": state.get("missing_history_vendors") or [],
            "policy_snippets": [
                {
                    "source_file": (h.get("metadata") or {}).get("source_file"),
                    "section": (h.get("metadata") or {}).get("section"),
                    "excerpt": (h.get("document") or "")[:500],
                }
                for h in (state.get("policy_context") or [])[:4]
            ],
            "vendor_history_snippets": [
                {
                    "source_file": (h.get("metadata") or {}).get("source_file"),
                    "vendor_code": (h.get("metadata") or {}).get("vendor_code"),
                    "excerpt": (h.get("document") or "")[:400],
                }
                for h in (state.get("vendor_history_hits") or [])[:4]
            ],
        }
        try:
            narrative, _attempts = await call_llm_with_retry(
                lambda: analysis_llm.generate_evaluation_narrative(context=narrative_context),
                operation_name="evaluation_agent.narrative",
            )
            # Guardrail: never allow LLM prose to override deterministic winner.
            expected_code = top.vendor_code if top else None
            if narrative.recommended_vendor_code != expected_code:
                narrative = narrative.model_copy(
                    update={"recommended_vendor_code": expected_code}
                )
            narrative_status = "generated"
        except AnalysisLLMError as exc:
            degraded = True
            narrative = _build_fallback_narrative(top=top, scores=scores, approval=approval)
            narrative_status = "degraded_fallback"
            errors.append(
                AgentError(
                    node="evaluation_agent",
                    code=exc.code,
                    message=f"Evaluation narrative fell back to deterministic summary: {exc}",
                    recoverable=True,
                    error_class=classify_llm_error(exc),
                ).model_dump(mode="json")
            )

        day4_next_action = (
            "negotiation_agent_and_hitl_approval"
            if negotiation_requested
            else "human_approval_optional_report"
        )

        recommendation = RecommendationOutput(
            recommended_vendor_code=top.vendor_code if top else None,
            recommended_vendor_name=top.vendor_name if top else None,
            recommended_quotation_id=top.quotation_id if top else None,
            weighted_score=top.weighted_score if top else None,
            currency=target_currency,
            total_price=top.total_price if top else None,
            delivery_days=top.delivery_days if top else None,
            warranty_months=top.warranty_months if top else None,
            runner_up_vendor_code=runner_up.vendor_code if runner_up else None,
            price_delta_vs_cheapest=price_delta,
            confidence=confidence,  # type: ignore[arg-type]
            approval_requirement=approval,
            narrative=narrative,
            narrative_status=narrative_status,  # type: ignore[arg-type]
            negotiation_requested=negotiation_requested,
            day4_next_action=day4_next_action,
        )

        return {
            "current_node": "evaluation_agent",
            "evaluation_results": [s.model_dump(mode="json") for s in scores],
            "approval_requirement": approval.model_dump(mode="json"),
            "recommendation": recommendation.model_dump(mode="json"),
            "degraded": degraded,
            "status": "running",
            "tool_calls": audits,
            "errors": errors,
        }

    return evaluation_agent
