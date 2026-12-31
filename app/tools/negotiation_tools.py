"""Deterministic negotiation target calculation tool grounded in policy and SQL history.

No LLM arithmetic lives here: volume discount tiers, target prices, savings bands,
unit-price comparisons vs prior POs, warranty upgrade checks, and payment terms are
computed strictly in Python using Decimal arithmetic.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.schemas.analysis import NegotiationTargets

_TWO_DP = Decimal("0.01")


def _discount_band_for_quantity(quantity: int | None) -> tuple[float, float, float]:
    """Volume discount benchmarks from `negotiation_guidelines.md`."""
    if quantity is not None:
        if quantity >= 500:
            return 6.0, 8.0, 7.0
        if quantity >= 250:
            return 4.0, 6.0, 5.0
        if quantity >= 100:
            return 2.0, 4.0, 3.0
    return 1.5, 3.0, 2.0


def _infer_quantity(
    *,
    requested_quantity: int | None,
    extracted_quotations: list[dict[str, Any]],
    recommended_quotation_id: str | None,
) -> int | None:
    if requested_quantity and requested_quantity > 0:
        return int(requested_quantity)
    for q in extracted_quotations:
        if str(q.get("quotation_id")) != str(recommended_quotation_id):
            continue
        fields = (q.get("extracted_data") or {}).get("fields") or {}
        items = fields.get("line_items") or []
        if len(items) == 1 and items[0].get("quantity"):
            try:
                qty = int(items[0]["quantity"])
                if qty > 0:
                    return qty
            except (TypeError, ValueError):
                pass
        if items:
            try:
                total_qty = sum(int(i["quantity"]) for i in items if i.get("quantity"))
                if total_qty > 0:
                    return total_qty
            except (TypeError, ValueError):
                pass
    return None


def calculate_negotiation_targets_deterministic(
    *,
    scores: list[dict[str, Any]],
    recommendation: dict[str, Any],
    vendor_history_by_id: dict[str, dict[str, Any]],
    extracted_quotations: list[dict[str, Any]],
    requested_quantity: int | None = None,
) -> NegotiationTargets:
    """Compute exact commercial negotiation targets for the recommended vendor."""
    rec_code = recommendation.get("recommended_vendor_code")
    rec_qid = recommendation.get("recommended_quotation_id")
    if not rec_code:
        raise ValueError("Cannot compute negotiation targets without a recommended vendor.")

    top_score = next(
        (
            s
            for s in scores
            if s.get("quotation_id") == rec_qid or s.get("vendor_code") == rec_code
        ),
        None,
    )
    if top_score is None:
        raise ValueError(f"Recommended vendor '{rec_code}' not found in evaluation scores.")

    raw_price = top_score.get("total_price")
    if raw_price is None:
        raise ValueError(f"Recommended vendor '{rec_code}' is missing total_price.")
    current_total = Decimal(str(raw_price)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

    vendor_id = top_score.get("vendor_id")
    vendor_record = vendor_history_by_id.get(str(vendor_id)) if vendor_id else None
    contact_email = vendor_record.get("contact_email") if vendor_record else None
    metrics = (vendor_record.get("metrics") or {}) if vendor_record else {}

    quantity = _infer_quantity(
        requested_quantity=requested_quantity,
        extracted_quotations=extracted_quotations,
        recommended_quotation_id=top_score.get("quotation_id"),
    )

    band_min, band_max, band_rec = _discount_band_for_quantity(quantity)
    one_hundred = Decimal("100")

    savings_min = (current_total * Decimal(str(band_min)) / one_hundred).quantize(
        _TWO_DP, rounding=ROUND_HALF_UP
    )
    savings_max = (current_total * Decimal(str(band_max)) / one_hundred).quantize(
        _TWO_DP, rounding=ROUND_HALF_UP
    )
    recommended_savings = (current_total * Decimal(str(band_rec)) / one_hundred).quantize(
        _TWO_DP, rounding=ROUND_HALF_UP
    )
    target_total = (current_total - recommended_savings).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    stretch_total = (current_total - savings_max).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

    current_unit: Decimal | None = None
    target_unit: Decimal | None = None
    if quantity and quantity > 0:
        qty_dec = Decimal(quantity)
        current_unit = (current_total / qty_dec).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        target_unit = (target_total / qty_dec).quantize(_TWO_DP, rounding=ROUND_HALF_UP)

    prior_avg_raw = metrics.get("avg_unit_price")
    prior_avg_unit: Decimal | None = (
        Decimal(str(prior_avg_raw)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        if prior_avg_raw is not None
        else None
    )
    price_vs_prior_pct: float | None = None
    if prior_avg_unit and prior_avg_unit > 0 and current_unit is not None:
        delta = (current_unit - prior_avg_unit) / prior_avg_unit * one_hundred
        price_vs_prior_pct = round(float(delta), 2)

    current_warranty = top_score.get("warranty_months")
    competing_warranties = [
        int(s["warranty_months"])
        for s in scores
        if s.get("eligible_for_award")
        and s.get("vendor_code") != rec_code
        and s.get("warranty_months") is not None
    ]
    target_warranty = max([36, *competing_warranties])
    warranty_upgrade_needed = current_warranty is None or int(current_warranty) < target_warranty

    current_delivery = top_score.get("delivery_days")
    target_delivery = (
        7 if current_delivery is None or int(current_delivery) > 7 else int(current_delivery)
    )

    current_payment = top_score.get("payment_terms")
    target_payment = "Net 45"

    po_refs = list(metrics.get("po_numbers") or [])[:5]
    currency = str(top_score.get("currency") or recommendation.get("currency") or "INR").upper()

    levers: list[str] = [
        (
            f"Request {band_min:.1f}%-{band_max:.1f}% volume discount "
            f"(target {band_rec:.1f}%, saving {currency} {recommended_savings:,.2f})."
        )
    ]
    if warranty_upgrade_needed:
        levers.append(
            f"Request complimentary upgrade to {target_warranty}-month onsite warranty "
            "(or capped upgrade fee) per negotiation guidelines."
        )
    if current_delivery is not None and int(current_delivery) > 7:
        levers.append(
            f"Request accelerated delivery from {current_delivery} days toward "
            f"{target_delivery} days with clear SLA commitment."
        )
    if not current_payment or "45" not in str(current_payment):
        levers.append(
            f"Request payment terms extension to {target_payment} from delivery acceptance."
        )
    if quantity is not None and quantity >= 500:
        levers.append("Request waived logistics, asset tagging, or onsite imaging fees.")
    if prior_avg_unit is not None and po_refs:
        levers.append(
            f"Reference prior order benchmark ({po_refs[0]} avg unit price "
            f"{currency} {prior_avg_unit:,.2f}) without mentioning other bidders."
        )

    return NegotiationTargets(
        vendor_code=str(rec_code),
        vendor_name=str(top_score.get("vendor_name") or rec_code),
        contact_email=contact_email,
        currency=currency,
        quantity=quantity,
        current_total_price=current_total,
        current_unit_price=current_unit,
        discount_band_min_pct=band_min,
        discount_band_max_pct=band_max,
        recommended_discount_pct=band_rec,
        target_total_price=target_total,
        target_unit_price=target_unit,
        stretch_total_price=stretch_total,
        estimated_savings_min=savings_min,
        estimated_savings_max=savings_max,
        recommended_savings=recommended_savings,
        prior_po_avg_unit_price=prior_avg_unit,
        price_vs_prior_po_pct=price_vs_prior_pct,
        current_warranty_months=current_warranty,
        target_warranty_months=target_warranty,
        warranty_upgrade_needed=warranty_upgrade_needed,
        current_delivery_days=current_delivery,
        target_delivery_days=target_delivery,
        current_payment_terms=current_payment,
        target_payment_terms=target_payment,
        historical_po_references=po_refs,
        levers=levers,
    )


class NegotiationTargetsArgs(BaseModel):
    scores: list[dict[str, Any]]
    recommendation: dict[str, Any]
    vendor_history_by_id: dict[str, dict[str, Any]] = Field(default_factory=dict)
    extracted_quotations: list[dict[str, Any]] = Field(default_factory=list)
    requested_quantity: int | None = None


def build_negotiation_targets_tool() -> StructuredTool:
    """Build a StructuredTool computing deterministic negotiation targets."""

    async def _compute(
        scores: list[dict[str, Any]],
        recommendation: dict[str, Any],
        vendor_history_by_id: dict[str, dict[str, Any]] | None = None,
        extracted_quotations: list[dict[str, Any]] | None = None,
        requested_quantity: int | None = None,
    ) -> dict[str, Any]:
        targets = calculate_negotiation_targets_deterministic(
            scores=scores,
            recommendation=recommendation,
            vendor_history_by_id=vendor_history_by_id or {},
            extracted_quotations=extracted_quotations or [],
            requested_quantity=requested_quantity,
        )
        return targets.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=_compute,
        name="calculate_negotiation_targets",
        description=(
            "Deterministically calculate volume-discount bands, target/stretch pricing, "
            "savings, warranty upgrade gaps, and historical PO benchmarks for negotiation."
        ),
        args_schema=NegotiationTargetsArgs,
    )
