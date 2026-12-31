"""Deterministic quality-review, evidence-grounding, and competitor-leak checks."""

import re
from decimal import Decimal
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.schemas.analysis import ReviewFinding

_GENERIC_NAME_TOKENS = {
    "a",
    "an",
    "and",
    "co",
    "company",
    "corp",
    "corporation",
    "enterprise",
    "enterprises",
    "global",
    "hardware",
    "inc",
    "india",
    "international",
    "it",
    "limited",
    "llp",
    "ltd",
    "private",
    "pvt",
    "services",
    "solutions",
    "suppliers",
    "supply",
    "systems",
    "tech",
    "technologies",
    "technology",
    "the",
    "trading",
}

_PO_PATTERN = re.compile(r"\bPO-[A-Z0-9-]+\b", re.IGNORECASE)
_AUTONOMOUS_SEND_PATTERN = re.compile(
    r"\b(email has been sent|we have automatically sent|sent automatically|"
    r"po has been issued|purchase order has been issued|order is confirmed automatically)\b",
    re.IGNORECASE,
)


def _format_indian_int(value: int) -> str:
    """Format integer using Indian lakh/crore comma grouping (e.g., 3300000 -> 33,00,000)."""
    s = str(abs(value))
    if len(s) <= 3:
        return s
    last3 = s[-3:]
    rest = s[:-3]
    groups: list[str] = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return ",".join(reversed(groups)) + "," + last3


def _price_variants(raw_price: Any) -> set[str]:
    """Build textual representations of a competing vendor's price to detect leaks."""
    variants: set[str] = set()
    try:
        dec = Decimal(str(raw_price))
    except Exception:
        return variants
    if dec <= 0:
        return variants
    whole = int(dec)
    if dec == Decimal(whole):
        variants.add(str(whole))
        variants.add(f"{whole:,}")
        variants.add(_format_indian_int(whole))
        # Detect lakh shorthand (e.g., 3300000 -> 33L, 33 lakh, 33 lakhs)
        if whole >= 100000 and whole % 100000 == 0:
            lakhs = whole // 100000
            variants.add(f"{lakhs}l")
            variants.add(f"{lakhs} lakh")
            variants.add(f"{lakhs} lakhs")
        elif whole >= 100000:
            lakhs_dec = dec / Decimal("100000")
            if (lakhs_dec * 10) == int(lakhs_dec * 10):
                s = f"{lakhs_dec:.1f}".rstrip("0").rstrip(".")
                variants.add(f"{s}l")
                variants.add(f"{s} lakh")
                variants.add(f"{s} lakhs")
    else:
        variants.add(f"{dec:.2f}")
        variants.add(f"{dec:,.2f}")
    return {v.lower() for v in variants if v}


def _distinctive_vendor_tokens(name: str, target_name: str) -> list[str]:
    target_words = set(re.findall(r"[a-z0-9]+", target_name.lower()))
    tokens: list[str] = []
    for raw in re.findall(r"[a-zA-Z0-9]+", name):
        low = raw.lower()
        if len(low) < 4:
            continue
        if low in _GENERIC_NAME_TOKENS or low in target_words:
            continue
        tokens.append(raw)
    return tokens


def validate_recommendation_deterministic(
    *,
    scores: list[dict[str, Any]],
    recommendation: dict[str, Any] | None,
    approval_requirement: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate deterministic recommendation integrity and approval-policy coverage."""
    findings: list[ReviewFinding] = []
    missing_items: list[str] = []

    if not recommendation or not recommendation.get("recommended_vendor_code"):
        findings.append(
            ReviewFinding(
                code="NO_ELIGIBLE_RECOMMENDATION",
                severity="warning",
                message="No eligible vendor recommendation is available for award.",
            )
        )
        return {
            "findings": [f.model_dump(mode="json") for f in findings],
            "missing_fields_or_data": ["eligible_vendor_recommendation"],
            "valid": False,
        }

    rec_code = recommendation.get("recommended_vendor_code")
    rec_qid = recommendation.get("recommended_quotation_id")
    eligible = [s for s in scores if s.get("eligible_for_award")]

    if not eligible:
        findings.append(
            ReviewFinding(
                code="RECOMMENDED_WITH_ZERO_ELIGIBLE",
                severity="blocking",
                message="Recommendation names a vendor even though zero quotations are eligible.",
            )
        )
    else:
        top = eligible[0]
        if rec_code != top.get("vendor_code") or (rec_qid and rec_qid != top.get("quotation_id")):
            findings.append(
                ReviewFinding(
                    code="WINNER_SCORE_MISMATCH",
                    severity="blocking",
                    message=(
                        f"Recommendation '{rec_code}' does not match top-ranked eligible vendor "
                        f"'{top.get('vendor_code')}'."
                    ),
                )
            )
        if top.get("is_active") is False:
            findings.append(
                ReviewFinding(
                    code="INACTIVE_VENDOR_RECOMMENDED",
                    severity="blocking",
                    message=(
                        f"Recommended vendor '{rec_code}' is marked inactive in master directory."
                    ),
                )
            )
        for flag in top.get("flags") or []:
            if "needs_review" in flag or "missing_" in flag or "no historical data" in flag:
                missing_items.append(f"{rec_code}: {flag}")

    if approval_requirement:
        if not approval_requirement.get("meets_min_quotations", True):
            findings.append(
                ReviewFinding(
                    code="BELOW_MIN_QUOTATIONS",
                    severity="warning",
                    message=(
                        f"Evaluated {approval_requirement.get('quotations_evaluated')} "
                        f"quotation(s), below policy minimum of "
                        f"{approval_requirement.get('min_quotations_required')}."
                    ),
                )
            )
            missing_items.append("minimum_competitive_quotations_waiver_or_extra_bids")
    else:
        findings.append(
            ReviewFinding(
                code="MISSING_APPROVAL_POLICY",
                severity="warning",
                message="Approval threshold metadata is missing from the recommendation.",
            )
        )
        missing_items.append("approval_requirement")

    if missing_items:
        findings.append(
            ReviewFinding(
                code="MISSING_OR_REVIEW_DATA",
                severity="info",
                message=f"Items requiring human attention: {', '.join(missing_items)}",
            )
        )

    has_blocking = any(f.severity == "blocking" for f in findings)
    return {
        "findings": [f.model_dump(mode="json") for f in findings],
        "missing_fields_or_data": list(dict.fromkeys(missing_items)),
        "valid": not has_blocking,
    }


def check_evidence_deterministic(
    *,
    recommendation: dict[str, Any] | None,
    vendor_history_by_id: dict[str, dict[str, Any]],
    missing_history_vendors: list[str],
    negotiation_strategy: dict[str, Any] | None = None,
    negotiation_email: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify PO citations against authoritative SQL history and flag missing history."""
    known_pos: set[str] = set()
    for record in vendor_history_by_id.values():
        metrics = record.get("metrics") or {}
        for po in metrics.get("po_numbers") or []:
            known_pos.add(str(po).upper())
        for order in record.get("orders") or []:
            if order.get("po_number"):
                known_pos.add(str(order["po_number"]).upper())

    text_blobs: list[str] = []
    if recommendation and recommendation.get("narrative"):
        narr = recommendation["narrative"]
        text_blobs.append(str(narr.get("executive_summary") or ""))
        text_blobs.extend(str(x) for x in (narr.get("cited_evidence") or []))
    if negotiation_strategy:
        text_blobs.append(str(negotiation_strategy.get("opening_position") or ""))
        lev_pts = negotiation_strategy.get("historical_leverage_points") or []
        text_blobs.extend(str(x) for x in lev_pts)
    if negotiation_email:
        text_blobs.append(str(negotiation_email.get("subject") or ""))
        text_blobs.append(str(negotiation_email.get("body") or ""))

    combined = "\n".join(text_blobs)
    cited_pos = sorted({m.group(0).upper() for m in _PO_PATTERN.finditer(combined)})
    verified_pos = [po for po in cited_pos if po in known_pos]
    unverified_pos = [po for po in cited_pos if po not in known_pos]

    findings: list[ReviewFinding] = []
    if unverified_pos:
        findings.append(
            ReviewFinding(
                code="UNVERIFIED_PO_REFERENCE",
                severity="blocking",
                message=(
                    "Output cites PO number(s) not found in SQL purchase history: "
                    f"{', '.join(unverified_pos)}"
                ),
            )
        )
    if missing_history_vendors:
        findings.append(
            ReviewFinding(
                code="MISSING_VENDOR_HISTORY",
                severity="info",
                message=(
                    "No historical PO records found for vendor(s): "
                    f"{', '.join(missing_history_vendors)}"
                ),
            )
        )

    return {
        "findings": [f.model_dump(mode="json") for f in findings],
        "verified_po_references": verified_pos,
        "unverified_references": unverified_pos,
    }


def check_email_policy_compliance_deterministic(
    *,
    negotiation_email: dict[str, Any] | None,
    scores: list[dict[str, Any]],
    extracted_quotations: list[dict[str, Any]],
    recommended_vendor_code: str | None,
) -> dict[str, Any]:
    """Scan outbound negotiation draft for competitor leaks and autonomous-send claims."""
    if not negotiation_email:
        return {
            "findings": [],
            "competitor_leak_detected": False,
            "compliant": True,
        }

    text = f"{negotiation_email.get('subject') or ''}\n{negotiation_email.get('body') or ''}"
    text_lower = text.lower()
    findings: list[ReviewFinding] = []
    leak_detected = False

    target_entry = next(
        (s for s in scores if s.get("vendor_code") == recommended_vendor_code),
        None,
    )
    target_name = str((target_entry or {}).get("vendor_name") or "")
    target_price_variants = _price_variants((target_entry or {}).get("total_price"))

    # Collect competitor identifiers & prices (never include the target vendor itself).
    competitor_prices: set[str] = set()
    competitor_labels: list[str] = []
    for s in scores:
        code = s.get("vendor_code")
        name = str(s.get("vendor_name") or "")
        if code and recommended_vendor_code and code == recommended_vendor_code:
            continue
        if code and re.search(rf"(?<!\w){re.escape(code)}(?!\w)", text, re.IGNORECASE):
            leak_detected = True
            competitor_labels.append(code)
        if name:
            if name.lower() in text_lower:
                leak_detected = True
                competitor_labels.append(name)
            else:
                for token in _distinctive_vendor_tokens(name, target_name):
                    if re.search(rf"(?<!\w){re.escape(token)}(?!\w)", text, re.IGNORECASE):
                        leak_detected = True
                        competitor_labels.append(token)
        # Competing quotation filename leak
        fname = str(s.get("original_filename") or "")
        if fname and fname.lower() in text_lower:
            leak_detected = True
            competitor_labels.append(fname)

        # Competing exact total price (skip if equal to target vendor's price)
        for v in _price_variants(s.get("total_price")):
            if v not in target_price_variants:
                competitor_prices.add(v)

    # Also check competing line-item unit prices from extracted_quotations
    target_unit_variants: set[str] = set()
    for q in extracted_quotations:
        ext_fields = (q.get("extracted_data") or {}).get("fields") or {}
        if ext_fields.get("vendor_code") == recommended_vendor_code:
            for item in ext_fields.get("line_items") or []:
                target_unit_variants.update(_price_variants(item.get("unit_price")))
    for q in extracted_quotations:
        ext_fields = (q.get("extracted_data") or {}).get("fields") or {}
        if ext_fields.get("vendor_code") == recommended_vendor_code:
            continue
        for item in ext_fields.get("line_items") or []:
            u_price = item.get("unit_price")
            if u_price is not None:
                try:
                    # Only flag unit prices >= 100 to avoid false positives on quantities/days
                    if Decimal(str(u_price)) >= Decimal("100"):
                        for v in _price_variants(u_price):
                            if v not in target_unit_variants:
                                competitor_prices.add(v)
                except Exception:
                    pass

    leaked_prices: list[str] = []
    for pv in sorted(competitor_prices, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(pv)}(?!\w|\.\d)", text_lower):
            leak_detected = True
            leaked_prices.append(pv)

    if competitor_labels:
        deduped = list(dict.fromkeys(competitor_labels))
        findings.append(
            ReviewFinding(
                code="COMPETITOR_IDENTITY_LEAK",
                severity="blocking",
                message=(
                    "Outbound negotiation email discloses competing vendor identity/file: "
                    f"{', '.join(deduped)}"
                ),
            )
        )
    if leaked_prices:
        deduped_prices = list(dict.fromkeys(leaked_prices))[:5]
        findings.append(
            ReviewFinding(
                code="COMPETITOR_PRICE_LEAK",
                severity="blocking",
                message=(
                    "Outbound negotiation email discloses exact competing vendor price(s): "
                    f"{', '.join(deduped_prices)}"
                ),
            )
        )
    if _AUTONOMOUS_SEND_PATTERN.search(text):
        findings.append(
            ReviewFinding(
                code="AUTONOMOUS_SEND_CLAIM",
                severity="blocking",
                message=(
                    "Draft email implies autonomous sending or PO issuance, violating "
                    "human-approval policy in negotiation_guidelines.md."
                ),
            )
        )

    compliant = not any(f.severity == "blocking" for f in findings)
    return {
        "findings": [f.model_dump(mode="json") for f in findings],
        "competitor_leak_detected": leak_detected,
        "compliant": compliant,
    }


class ValidateRecommendationArgs(BaseModel):
    scores: list[dict[str, Any]]
    recommendation: dict[str, Any] | None = None
    approval_requirement: dict[str, Any] | None = None


class CheckEvidenceArgs(BaseModel):
    recommendation: dict[str, Any] | None = None
    vendor_history_by_id: dict[str, dict[str, Any]] = Field(default_factory=dict)
    missing_history_vendors: list[str] = Field(default_factory=list)
    negotiation_strategy: dict[str, Any] | None = None
    negotiation_email: dict[str, Any] | None = None


class CheckEmailComplianceArgs(BaseModel):
    negotiation_email: dict[str, Any] | None = None
    scores: list[dict[str, Any]] = Field(default_factory=list)
    extracted_quotations: list[dict[str, Any]] = Field(default_factory=list)
    recommended_vendor_code: str | None = None


def build_validate_recommendation_tool() -> StructuredTool:
    async def _validate(
        scores: list[dict[str, Any]],
        recommendation: dict[str, Any] | None = None,
        approval_requirement: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return validate_recommendation_deterministic(
            scores=scores,
            recommendation=recommendation,
            approval_requirement=approval_requirement,
        )

    return StructuredTool.from_function(
        coroutine=_validate,
        name="validate_recommendation",
        description=(
            "Deterministically validate that the recommendation matches the top eligible "
            "weighted score, excludes inactive vendors, and checks approval thresholds."
        ),
        args_schema=ValidateRecommendationArgs,
    )


def build_check_evidence_tool() -> StructuredTool:
    async def _check(
        recommendation: dict[str, Any] | None = None,
        vendor_history_by_id: dict[str, dict[str, Any]] | None = None,
        missing_history_vendors: list[str] | None = None,
        negotiation_strategy: dict[str, Any] | None = None,
        negotiation_email: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return check_evidence_deterministic(
            recommendation=recommendation,
            vendor_history_by_id=vendor_history_by_id or {},
            missing_history_vendors=missing_history_vendors or [],
            negotiation_strategy=negotiation_strategy,
            negotiation_email=negotiation_email,
        )

    return StructuredTool.from_function(
        coroutine=_check,
        name="check_evidence",
        description=(
            "Verify every cited PO reference against live SQL purchase history and report "
            "vendors with missing historical records."
        ),
        args_schema=CheckEvidenceArgs,
    )


def build_check_email_compliance_tool() -> StructuredTool:
    async def _check(
        negotiation_email: dict[str, Any] | None = None,
        scores: list[dict[str, Any]] | None = None,
        extracted_quotations: list[dict[str, Any]] | None = None,
        recommended_vendor_code: str | None = None,
    ) -> dict[str, Any]:
        return check_email_policy_compliance_deterministic(
            negotiation_email=negotiation_email,
            scores=scores or [],
            extracted_quotations=extracted_quotations or [],
            recommended_vendor_code=recommended_vendor_code,
        )

    return StructuredTool.from_function(
        coroutine=_check,
        name="check_email_policy_compliance",
        description=(
            "Scan outbound negotiation email drafts for competing vendor identities, "
            "competing exact pricing, filenames, and autonomous-send policy violations."
        ),
        args_schema=CheckEmailComplianceArgs,
    )
