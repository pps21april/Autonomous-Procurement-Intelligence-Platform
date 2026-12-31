"""Negotiation Agent node: deterministic targets + grounded strategy & draft email."""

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
    NegotiationEmailDraft,
    NegotiationStrategy,
    NegotiationTargets,
)
from app.tools import run_audited_tool


def _build_fallback_package(
    *,
    targets: NegotiationTargets,
    manager_feedback: str | None,
    reviewer_feedback: str | None,
) -> tuple[NegotiationStrategy, NegotiationEmailDraft]:
    """Deterministic, confidentiality-safe fallback strategy and email draft."""
    target_concessions = list(targets.levers)
    if manager_feedback:
        target_concessions.append(f"Manager directive incorporated: {manager_feedback}")

    leverage_points: list[str] = []
    if targets.historical_po_references:
        po_list = ", ".join(targets.historical_po_references[:3])
        leverage_points.append(
            f"Prior procurement history exists ({po_list})"
            + (
                f" with average unit price {targets.currency} "
                f"{targets.prior_po_avg_unit_price:,.2f}."
                if targets.prior_po_avg_unit_price is not None
                else "."
            )
        )
    else:
        leverage_points.append("No prior PO records available; rely on volume-tier benchmark only.")

    confidence_notes = [
        "Generated via deterministic policy template because LLM negotiation generation "
        "was unavailable."
    ]
    if reviewer_feedback:
        confidence_notes.append(f"Regenerated to address review feedback: {reviewer_feedback}")

    strategy = NegotiationStrategy(
        vendor_code=targets.vendor_code,
        vendor_name=targets.vendor_name,
        objective=(
            f"Achieve a {targets.discount_band_min_pct:.1f}%-{targets.discount_band_max_pct:.1f}% "
            f"volume reduction toward {targets.currency} {targets.target_total_price:,.2f} "
            f"(saving {targets.currency} {targets.recommended_savings:,.2f}) while optimizing TCO."
        ),
        opening_position=(
            f"Acknowledge strong alignment on the submitted bid of "
            f"{targets.currency} {targets.current_total_price:,.2f}, cite internal volume "
            f"procurement benchmarks, and request a revised commercial offer near "
            f"{targets.currency} {targets.target_total_price:,.2f}."
        ),
        target_concessions=target_concessions,
        walk_away_constraints=[
            (
                f"Maintain full delivery commitment within {targets.target_delivery_days}-"
                f"{max(14, targets.current_delivery_days or 14)} calendar days."
            ),
            (
                f"Require minimum {targets.target_warranty_months}-month onsite warranty "
                "coverage or capped upgrade fee."
            ),
            "Do not exceed approved RFQ budget or disclose competing bidder information.",
        ],
        historical_leverage_points=leverage_points,
        confidence_notes=confidence_notes,
        source="degraded_fallback",
        targets=targets,
    )

    asks = [
        (
            f"A volume discount of {targets.recommended_discount_pct:.1f}% "
            f"(target total: {targets.currency} {targets.target_total_price:,.2f}"
            + (
                f", target unit rate: {targets.currency} {targets.target_unit_price:,.2f}"
                if targets.target_unit_price is not None
                else ""
            )
            + ")."
        )
    ]
    if targets.warranty_upgrade_needed:
        asks.append(
            f"A complimentary upgrade to {targets.target_warranty_months}-month onsite warranty "
            "(or a capped upgrade fee)."
        )
    if not targets.current_payment_terms or "45" not in str(targets.current_payment_terms):
        asks.append(f"Extended payment terms of {targets.target_payment_terms} from acceptance.")
    if targets.quantity is not None and targets.quantity >= 500:
        asks.append("Waived logistics, asset tagging, and onsite imaging fees.")
    if manager_feedback:
        asks.append(f"Commercial alignment on: {manager_feedback}")

    bullet_lines = "\n".join(f"- {a}" for a in asks)
    po_sentence = ""
    if targets.historical_po_references:
        po_sentence = (
            f"\nWe value our ongoing partnership, including prior orders such as "
            f"{targets.historical_po_references[0]}, and would like to build on that relationship "
            "for this requirement.\n"
        )

    body = (
        f"Dear {targets.vendor_name} Team,\n\n"
        "Thank you for submitting your quotation for our current procurement requirement"
        + (f" of {targets.quantity} units" if targets.quantity else "")
        + f". Following our internal technical and commercial evaluation of your proposal "
        f"({targets.currency} {targets.current_total_price:,.2f}), we are interested in moving "
        "forward subject to final commercial alignment.\n"
        f"{po_sentence}\n"
        "In line with our volume procurement benchmarks, we kindly request your best and final "
        "revised offer addressing the following items:\n"
        f"{bullet_lines}\n\n"
        "Please share your updated quotation and confirmation of delivery timelines so our "
        "procurement team can complete internal approval review.\n\n"
        "Best regards,\n"
        "Procurement Team"
    )

    email = NegotiationEmailDraft(
        to_vendor_code=targets.vendor_code,
        to_vendor_name=targets.vendor_name,
        to_email=targets.contact_email,
        subject=(
            f"Best & Final Offer Request - {targets.vendor_name}"
            + (f" ({targets.quantity} Units)" if targets.quantity else "")
        ),
        body=body,
        tone="collaborative",
        key_asks=asks,
        source="degraded_fallback",
        requires_human_send=True,
    )
    return strategy, email


def build_negotiation_agent_node(
    *,
    targets_tool: StructuredTool,
    vendor_sql_tool: StructuredTool,
    analysis_llm: AnalysisLLM,
):
    """Create the Negotiation Agent LangGraph node."""

    async def negotiation_agent(state: ProcurementState) -> dict[str, Any]:
        scores = state.get("evaluation_results") or []
        recommendation = state.get("recommendation") or {}
        vendor_history_by_id = dict(state.get("vendor_history_by_id") or {})
        extracted_quotations = state.get("extracted_quotations") or []
        requested_quantity = state.get("requested_quantity")
        trigger = state.get("pending_revision_trigger") or "initial"
        manager_feedback = state.get("manager_feedback")
        reviewer_feedback = state.get("review_feedback") if trigger == "auto_retry" else None
        existing_history = state.get("negotiation_history") or []
        revision_number = len(existing_history) + 1
        revision_count = int(state.get("revision_count", 0))
        auto_retry_count = int(state.get("auto_retry_count", 0))
        degraded = bool(state.get("degraded", False))

        audits: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        rec_code = recommendation.get("recommended_vendor_code")
        top_score = next((s for s in scores if s.get("vendor_code") == rec_code), None)
        rec_vendor_id = top_score.get("vendor_id") if top_score else None

        # Ensure live vendor purchase history is loaded for the target vendor.
        if rec_vendor_id and str(rec_vendor_id) not in vendor_history_by_id:
            sql_data, sql_audit = await run_audited_tool(
                node="negotiation_agent",
                tool_name=vendor_sql_tool.name,
                arguments={"vendor_id": str(rec_vendor_id), "limit": 25},
                func=lambda: vendor_sql_tool.ainvoke(
                    {"vendor_id": str(rec_vendor_id), "limit": 25}
                ),
                summarize=lambda r: (
                    f"loaded {len(r.get('orders', []))} PO(s) for "
                    f"{r.get('vendor_code') or rec_vendor_id}"
                ),
            )
            audits.append(sql_audit.model_dump(mode="json"))
            vendor_history_by_id[str(rec_vendor_id)] = sql_data

        # Step 1: Deterministic target calculation (no LLM math).
        targets_args = {
            "scores": scores,
            "recommendation": recommendation,
            "vendor_history_by_id": vendor_history_by_id,
            "extracted_quotations": extracted_quotations,
            "requested_quantity": requested_quantity,
        }
        raw_targets, targets_audit = await run_audited_tool(
            node="negotiation_agent",
            tool_name=targets_tool.name,
            arguments={
                "recommended_vendor_code": rec_code,
                "requested_quantity": requested_quantity,
            },
            func=lambda: targets_tool.ainvoke(targets_args),
            summarize=lambda r: (
                f"target={r.get('currency')} {r.get('target_total_price')} "
                f"(-{r.get('recommended_discount_pct')}%)"
            ),
        )
        audits.append(targets_audit.model_dump(mode="json"))
        targets = NegotiationTargets.model_validate(raw_targets)

        vendor_record = vendor_history_by_id.get(str(rec_vendor_id)) if rec_vendor_id else None
        context = {
            "user_query": state.get("user_query"),
            "trigger": trigger,
            "revision_number": revision_number,
            "targets": targets.model_dump(mode="json"),
            "vendor_history_metrics": (vendor_record or {}).get("metrics"),
            "recent_orders": ((vendor_record or {}).get("orders") or [])[:5],
            "policy_snippets": [
                {
                    "source_file": (h.get("metadata") or {}).get("source_file"),
                    "section": (h.get("metadata") or {}).get("section"),
                    "excerpt": (h.get("document") or "")[:500],
                }
                for h in (state.get("policy_context") or [])
                if "negotiation" in str((h.get("metadata") or {}).get("source_file", "")).lower()
                or "approval" in str((h.get("metadata") or {}).get("source_file", "")).lower()
            ][:4],
            "manager_feedback": manager_feedback,
            "reviewer_feedback": reviewer_feedback,
            "previous_email_subject": (state.get("negotiation_email") or {}).get("subject"),
        }

        try:
            pkg, _attempts = await call_llm_with_retry(
                lambda: analysis_llm.generate_negotiation_package(context=context),
                operation_name="negotiation_agent.package",
            )
            strategy = NegotiationStrategy(
                vendor_code=targets.vendor_code,
                vendor_name=targets.vendor_name,
                objective=pkg.objective,
                opening_position=pkg.opening_position,
                target_concessions=pkg.target_concessions,
                walk_away_constraints=pkg.walk_away_constraints,
                historical_leverage_points=pkg.historical_leverage_points,
                confidence_notes=pkg.confidence_notes,
                source="generated",
                targets=targets,
            )
            email = NegotiationEmailDraft(
                to_vendor_code=targets.vendor_code,
                to_vendor_name=targets.vendor_name,
                to_email=targets.contact_email,
                subject=pkg.email_subject,
                body=pkg.email_body,
                tone=pkg.email_tone,
                key_asks=pkg.key_asks,
                source="generated",
                requires_human_send=True,
            )
        except AnalysisLLMError as exc:
            degraded = True
            strategy, email = _build_fallback_package(
                targets=targets,
                manager_feedback=manager_feedback,
                reviewer_feedback=reviewer_feedback,
            )
            errors.append(
                AgentError(
                    node="negotiation_agent",
                    code=exc.code,
                    message=f"Negotiation draft fell back to deterministic template: {exc}",
                    recoverable=True,
                    error_class=classify_llm_error(exc),
                ).model_dump(mode="json")
            )

        if trigger == "manager_feedback":
            revision_count += 1
        elif trigger == "auto_retry":
            auto_retry_count += 1

        strategy_dump = strategy.model_dump(mode="json")
        email_dump = email.model_dump(mode="json")
        history_entry = {
            "revision_number": revision_number,
            "trigger": trigger,
            "manager_feedback": manager_feedback if trigger == "manager_feedback" else None,
            "strategy": strategy_dump,
            "email": email_dump,
        }

        return {
            "current_node": "negotiation_agent",
            "negotiation_requested": True,
            "vendor_history_by_id": vendor_history_by_id,
            "negotiation_targets": targets.model_dump(mode="json"),
            "negotiation_strategy": strategy_dump,
            "negotiation_email": email_dump,
            "negotiation_history": [history_entry],
            "revision_count": revision_count,
            "auto_retry_count": auto_retry_count,
            "pending_revision_trigger": None,
            "degraded": degraded,
            "tool_calls": audits,
            "errors": errors,
        }

    return negotiation_agent
