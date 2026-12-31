"""Pure deterministic vendor scoring, comparison, and approval-policy tools.

No LLM calls live here: all arithmetic, normalization, weight re-normalization,
hard-gating, and approval-threshold checks are reproducible Python functions.
"""

from decimal import Decimal
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.schemas.analysis import (
    ApprovalPolicyRequirement,
    HistoricalMetrics,
    ScoringWeights,
    VendorScoreBreakdown,
)


def _score_delivery(delivery_days: int | None) -> tuple[float | None, list[str]]:
    """Policy-anchored delivery scoring (target: 7-14 calendar days)."""
    if delivery_days is None:
        return None, ["missing_delivery_days"]
    if delivery_days <= 7:
        return 100.0, []
    if delivery_days <= 14:
        score = 100.0 - ((delivery_days - 7) / 7.0) * 40.0
        return round(score, 2), []
    score = max(0.0, 60.0 - (delivery_days - 14) * 10.0)
    return round(score, 2), [
        f"delivery_exceeds_14d_policy ({delivery_days} days; SLA penalty risk)"
    ]


def _score_warranty(warranty_months: int | None) -> tuple[float | None, list[str]]:
    """Policy-anchored warranty scoring (24mo baseline, 36mo preferred)."""
    if warranty_months is None:
        return None, ["missing_warranty_months"]
    if warranty_months >= 36:
        return 100.0, []
    score = round((warranty_months / 36.0) * 100.0, 2)
    flags: list[str] = []
    if warranty_months < 24:
        flags.append(
            f"below_24mo_warranty_policy ({warranty_months} months; TCO upgrade note required)"
        )
    elif warranty_months < 36:
        flags.append(
            f"below_36mo_preferred_warranty ({warranty_months} months vs 36-month preference)"
        )
    return score, flags


def _score_history(metrics: HistoricalMetrics | None) -> tuple[float | None, list[str]]:
    """Blend live SQL PO performance with vendor.reliability_score (50/50 when both exist)."""
    if metrics is None:
        return None, ["no historical data available"]

    po_score: float | None = None
    if metrics.purchase_count > 0 and metrics.on_time_rate_pct is not None:
        if metrics.avg_quality_rating is not None:
            quality_pct = (metrics.avg_quality_rating / 5.0) * 100.0
            po_score = 0.6 * metrics.on_time_rate_pct + 0.4 * quality_pct
        else:
            po_score = metrics.on_time_rate_pct

    rel_score = metrics.reliability_score
    if po_score is not None and rel_score is not None:
        return round(0.5 * po_score + 0.5 * rel_score, 2), []
    if po_score is not None:
        return round(po_score, 2), ["reliability_score_missing_used_po_history_only"]
    if rel_score is not None:
        return round(rel_score, 2), ["no_po_records_used_vendor_reliability_score"]
    return None, ["no historical data available"]


def _score_compliance(
    *,
    matched_in_master: bool,
    is_active: bool | None,
    metadata_json: dict[str, Any] | None,
) -> tuple[float, list[str], list[str], bool | None]:
    """Return `(compliance_score, flags, disqualification_reasons, iso_certified)`."""
    if not matched_in_master:
        return (
            20.0,
            ["vendor_not_in_master_directory"],
            ["unverified_vendor_not_in_master"],
            None,
        )

    meta = metadata_json or {}
    iso_val = meta.get("iso_certified")
    iso_bool: bool | None = iso_val if isinstance(iso_val, bool) else None

    if is_active is False:
        reason = meta.get("deactivation_reason") or "Vendor is deactivated in master directory"
        return (
            0.0,
            ["vendor_deactivated"],
            [f"vendor_inactive: {reason}"],
            iso_bool,
        )

    if iso_bool is True:
        return 100.0, [], [], True
    if meta.get("iso_renewal_in_progress") is True:
        return 70.0, ["iso_renewal_in_progress"], [], False
    if iso_bool is False:
        return 30.0, ["missing_iso_certification"], [], False
    return 50.0, ["iso_certification_unknown"], [], None


def _compute_approval_requirement(
    *,
    max_bid_amount: Decimal | None,
    currency: str,
    quotations_evaluated: int,
) -> ApprovalPolicyRequirement:
    """Derive approval tier from `approval_thresholds.md` (INR thresholds)."""
    notes: list[str] = []
    if max_bid_amount is None or currency.upper() != "INR":
        notes.append(
            "Exact INR approval threshold could not be confirmed automatically; "
            "verify with Finance Controller."
        )
        return ApprovalPolicyRequirement(
            max_bid_amount=max_bid_amount,
            currency=currency.upper(),
            required_approver="Senior Procurement Manager / Finance Controller (Manual Check)",
            min_quotations_required=3,
            quotations_evaluated=quotations_evaluated,
            meets_min_quotations=quotations_evaluated >= 3,
            notes=notes,
        )

    if max_bid_amount <= Decimal("500000"):
        approver = "Department Manager"
        min_quotes = 1
    elif max_bid_amount <= Decimal("2500000"):
        approver = "Senior Procurement Manager"
        min_quotes = 2
    elif max_bid_amount <= Decimal("10000000"):
        approver = "VP of Operations and Finance Controller (Joint Approval)"
        min_quotes = 3
    else:
        approver = "CFO and Executive Committee (Formal RFP Tender)"
        min_quotes = 3

    meets_min = quotations_evaluated >= min_quotes
    if not meets_min:
        notes.append(
            f"Policy requires at least {min_quotes} competitive quotations for this tier; "
            f"only {quotations_evaluated} comparable quotation(s) evaluated."
        )
    return ApprovalPolicyRequirement(
        max_bid_amount=max_bid_amount,
        currency=currency.upper(),
        required_approver=approver,
        min_quotations_required=min_quotes,
        quotations_evaluated=quotations_evaluated,
        meets_min_quotations=meets_min,
        notes=notes,
    )


def evaluate_quotations_deterministic(
    *,
    extracted_quotations: list[dict[str, Any]],
    vendor_history_by_id: dict[str, dict[str, Any]],
    weights: ScoringWeights,
    target_currency: str = "INR",
) -> tuple[list[VendorScoreBreakdown], ApprovalPolicyRequirement]:
    """Deterministically score, gate, rank, and compare extracted quotations."""
    currency_norm = target_currency.strip().upper()
    base_weights = weights.as_dict()

    # Pass 1: find comparable eligible prices (active, non-missing, matching currency).
    comparable_prices: list[Decimal] = []
    parsed_entries: list[dict[str, Any]] = []

    for q in extracted_quotations:
        ext = q.get("extracted_data") or {}
        fields = ext.get("fields") or {}
        extraction_status = q.get("upload_status") or ext.get("status") or "unknown"

        vendor_id = q.get("vendor_id")
        vendor_record = vendor_history_by_id.get(str(vendor_id)) if vendor_id else None
        matched = vendor_record is not None and bool(vendor_record.get("found"))
        is_active = bool(vendor_record["is_active"]) if matched else None

        raw_price = fields.get("total_price")
        price: Decimal | None = None
        if raw_price is not None:
            price = Decimal(str(raw_price))
            if price <= Decimal("0"):
                price = None

        bid_currency = (fields.get("currency") or "").strip().upper() or None
        currency_ok = bid_currency == currency_norm if bid_currency else False

        if (
            extraction_status != "extraction_failed"
            and matched
            and is_active
            and price
            and currency_ok
        ):
            comparable_prices.append(price)

        parsed_entries.append(
            {
                "q": q,
                "ext": ext,
                "fields": fields,
                "status": extraction_status,
                "vendor_record": vendor_record,
                "matched": matched,
                "is_active": is_active,
                "price": price,
                "bid_currency": bid_currency,
                "currency_ok": currency_ok,
            }
        )

    min_price = min(comparable_prices) if comparable_prices else None
    max_price = max(comparable_prices) if comparable_prices else None

    breakdowns: list[VendorScoreBreakdown] = []

    # Pass 2: compute component scores, hard-gates, and re-normalized weighted total.
    for entry in parsed_entries:
        q = entry["q"]
        ext = entry["ext"]
        fields = entry["fields"]
        status = entry["status"]
        vendor_record = entry["vendor_record"]
        matched = entry["matched"]
        is_active = entry["is_active"]
        price: Decimal | None = entry["price"]
        bid_currency: str | None = entry["bid_currency"]
        currency_ok: bool = entry["currency_ok"]

        flags: list[str] = []
        disqualifications: list[str] = []
        policy_notes: list[str] = []

        if status == "extraction_failed":
            disqualifications.append("extraction_failed")
            flags.append(f"extraction_error: {ext.get('error_code') or 'unknown'}")
        elif status == "needs_review":
            flags.append("needs_review_from_extraction")

        # Price score
        price_score: float | None = None
        if price is None:
            flags.append("missing_price")
            disqualifications.append("missing_total_price")
        elif bid_currency is None:
            flags.append("missing_currency")
            disqualifications.append("missing_currency")
        elif not currency_ok:
            flags.append(
                f"currency_mismatch: quoted {bid_currency}, expected {currency_norm}; "
                "excluded from relative price comparison"
            )
            disqualifications.append(f"currency_mismatch ({bid_currency} != {currency_norm})")
        elif min_price is not None and status != "extraction_failed":
            price_score = round(float((min_price / price) * Decimal("100")), 2)

        delivery_days = fields.get("delivery_days")
        delivery_score, d_flags = _score_delivery(delivery_days)
        flags.extend(d_flags)

        warranty_months = fields.get("warranty_months")
        warranty_score, w_flags = _score_warranty(warranty_months)
        flags.extend(w_flags)

        history_metrics: HistoricalMetrics | None = None
        if matched and vendor_record.get("metrics"):
            history_metrics = HistoricalMetrics.model_validate(vendor_record["metrics"])
        history_score, h_flags = _score_history(history_metrics)
        flags.extend(h_flags)

        compliance_score, c_flags, c_disq, iso_bool = _score_compliance(
            matched_in_master=matched,
            is_active=is_active,
            metadata_json=vendor_record.get("metadata_json") if matched else None,
        )
        flags.extend(c_flags)
        disqualifications.extend(c_disq)

        # Deduplicate while preserving order
        flags = list(dict.fromkeys(flags))
        disqualifications = list(dict.fromkeys(disqualifications))

        # Re-normalize weights across available (non-None) components.
        component_scores: dict[str, float | None] = {
            "price": price_score,
            "delivery": delivery_score,
            "warranty": warranty_score,
            "history": history_score,
            "compliance": compliance_score if status != "extraction_failed" else None,
        }
        available = {
            dim: score
            for dim, score in component_scores.items()
            if score is not None and base_weights.get(dim, 0.0) > 0.0
        }
        weight_sum = sum(base_weights[dim] for dim in available)

        effective_weights: dict[str, float] = {}
        weighted_score: float | None = None
        if available and weight_sum > 0.0 and status != "extraction_failed":
            total = 0.0
            for dim, score in available.items():
                eff_w = (base_weights[dim] / weight_sum) * 100.0
                effective_weights[dim] = round(eff_w, 2)
                total += score * (eff_w / 100.0)
            weighted_score = round(total, 2)

            omitted = [d for d in base_weights if d not in available and base_weights[d] > 0.0]
            if omitted:
                policy_notes.append(
                    f"Weights re-normalized to 100% excluding missing dimension(s): "
                    f"{', '.join(omitted)}."
                )

        if iso_bool is False and is_active:
            policy_notes.append(
                "Compliance risk: vendor lacks confirmed ISO 9001 certification "
                "per vendor_compliance_sla.md."
            )
        if warranty_months is not None and warranty_months < 36:
            policy_notes.append(
                "Negotiation lever: request complimentary upgrade to 36-month onsite warranty "
                "per negotiation_guidelines.md."
            )

        eligible = len(disqualifications) == 0 and weighted_score is not None

        breakdowns.append(
            VendorScoreBreakdown(
                quotation_id=str(q["quotation_id"]),
                original_filename=str(q.get("original_filename") or ""),
                vendor_id=str(vendor_id) if vendor_id else None,
                vendor_code=(
                    vendor_record["vendor_code"] if matched else fields.get("vendor_code")
                ),
                vendor_name=(
                    vendor_record["vendor_name"] if matched else fields.get("vendor_name")
                ),
                currency=bid_currency,
                total_price=price,
                delivery_days=delivery_days,
                warranty_months=warranty_months,
                payment_terms=fields.get("payment_terms")
                or (vendor_record.get("payment_terms") if matched else None),
                is_active=is_active,
                iso_certified=iso_bool,
                extraction_status=status,
                eligible_for_award=eligible,
                disqualification_reasons=disqualifications,
                flags=flags,
                price_score=price_score,
                delivery_score=delivery_score,
                warranty_score=warranty_score,
                history_score=history_score,
                compliance_score=component_scores["compliance"],
                effective_weights=effective_weights,
                weighted_score=weighted_score,
                history_summary=history_metrics,
                policy_notes=policy_notes,
            )
        )

    # Sort eligible bids first (highest weighted score, then lowest price), then disqualified bids.
    breakdowns.sort(
        key=lambda b: (
            0 if b.eligible_for_award else 1,
            -(b.weighted_score if b.weighted_score is not None else -1.0),
            float(b.total_price) if b.total_price is not None else float("inf"),
        )
    )
    rank = 1
    for b in breakdowns:
        if b.eligible_for_award:
            b.rank = rank
            rank += 1

    approval = _compute_approval_requirement(
        max_bid_amount=max_price,
        currency=currency_norm,
        quotations_evaluated=len(comparable_prices),
    )
    return breakdowns, approval


class EvaluateQuotationsArgs(BaseModel):
    extracted_quotations: list[dict[str, Any]] = Field(
        ..., description="List of extracted quotation payloads"
    )
    vendor_history_by_id: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="SQL vendor metadata and history metrics keyed by vendor_id",
    )
    weights: dict[str, float] = Field(default_factory=dict)
    target_currency: str = Field(default="INR")


def build_evaluate_quotations_tool() -> StructuredTool:
    """Build a StructuredTool executing deterministic vendor scoring & policy checks."""

    async def _evaluate(
        extracted_quotations: list[dict[str, Any]],
        vendor_history_by_id: dict[str, dict[str, Any]] | None = None,
        weights: dict[str, float] | None = None,
        target_currency: str = "INR",
    ) -> dict[str, Any]:
        scoring_weights = ScoringWeights.model_validate(weights) if weights else ScoringWeights()
        breakdowns, approval = evaluate_quotations_deterministic(
            extracted_quotations=extracted_quotations,
            vendor_history_by_id=vendor_history_by_id or {},
            weights=scoring_weights,
            target_currency=target_currency,
        )
        return {
            "scores": [b.model_dump(mode="json") for b in breakdowns],
            "approval_requirement": approval.model_dump(mode="json"),
        }

    return StructuredTool.from_function(
        coroutine=_evaluate,
        name="calculate_vendor_scores",
        description=(
            "Deterministically score and rank vendor quotations using weighted business rules "
            "(Price 40%, Delivery 20%, Warranty 15%, History 15%, Compliance 10% by default), "
            "hard-gating inactive vendors and flagging missing data."
        ),
        args_schema=EvaluateQuotationsArgs,
    )
