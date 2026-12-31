"""Deterministic unit tests for Day 3 vendor evaluation scoring and policy checks."""

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.analysis import HistoricalMetrics, ScoringWeights
from app.tools.evaluation_tools import evaluate_quotations_deterministic


def _quote(
    *,
    qid: str,
    filename: str,
    vendor_id: str | None,
    price: str | None,
    currency: str | None = "INR",
    delivery_days: int | None = 7,
    warranty_months: int | None = 36,
    status: str = "extracted",
    vendor_name: str = "Vendor",
    vendor_code: str | None = None,
) -> dict[str, Any]:
    return {
        "quotation_id": qid,
        "original_filename": filename,
        "vendor_id": vendor_id,
        "upload_status": status,
        "extracted_data": {
            "status": status,
            "fields": {
                "vendor_name": vendor_name,
                "vendor_code": vendor_code,
                "total_price": price,
                "currency": currency,
                "delivery_days": delivery_days,
                "warranty_months": warranty_months,
            },
        },
    }


def _vendor_hist(
    *,
    vendor_id: str,
    code: str,
    name: str,
    is_active: bool = True,
    iso_certified: bool | None = True,
    reliability: float | None = 90.0,
    purchase_count: int = 3,
    on_time_rate_pct: float | None = 100.0,
    avg_quality_rating: float | None = 4.6,
    deactivation_reason: str | None = None,
) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    if iso_certified is not None:
        meta["iso_certified"] = iso_certified
    if deactivation_reason:
        meta["deactivation_reason"] = deactivation_reason

    metrics = HistoricalMetrics(
        vendor_code=code,
        vendor_name=name,
        purchase_count=purchase_count,
        on_time_count=purchase_count if on_time_rate_pct == 100.0 else max(0, purchase_count - 1),
        on_time_rate_pct=on_time_rate_pct if purchase_count > 0 else None,
        avg_quality_rating=avg_quality_rating if purchase_count > 0 else None,
        reliability_score=reliability,
        po_numbers=[f"PO-{code}-{i}" for i in range(1, purchase_count + 1)],
        data_available=(purchase_count > 0 or reliability is not None),
    )
    return {
        "found": True,
        "vendor_id": vendor_id,
        "vendor_code": code,
        "vendor_name": name,
        "is_active": is_active,
        "metadata_json": meta,
        "metrics": metrics.model_dump(mode="json"),
        "orders": [],
    }


def test_scoring_weights_must_sum_to_100() -> None:
    w = ScoringWeights()
    assert w.price + w.delivery + w.warranty + w.history + w.compliance == 100.0

    with pytest.raises(ValidationError):
        ScoringWeights(price=50, delivery=20, warranty=15, history=15, compliance=10)


def test_demo_500_laptops_balanced_and_reweighted_flip() -> None:
    quotes = [
        _quote(
            qid="q-a",
            filename="vendor_a.pdf",
            vendor_id="v-a",
            price="3500000.00",
            delivery_days=7,
            warranty_months=36,
            vendor_name="Apex Enterprise Systems",
            vendor_code="VND-A-APEX",
        ),
        _quote(
            qid="q-b",
            filename="vendor_b.xlsx",
            vendor_id="v-b",
            price="3300000.00",
            delivery_days=10,
            warranty_months=24,
            vendor_name="TechNova Solutions",
            vendor_code="VND-B-TECHNOVA",
        ),
        _quote(
            qid="q-c",
            filename="vendor_c.docx",
            vendor_id="v-c",
            price="3700000.00",
            delivery_days=15,
            warranty_months=36,
            vendor_name="Vertex Hardware Pvt Ltd",
            vendor_code="VND-C-VERTEX",
        ),
    ]
    hist = {
        "v-a": _vendor_hist(
            vendor_id="v-a",
            code="VND-A-APEX",
            name="Apex Enterprise Systems",
            iso_certified=True,
            reliability=93.5,
            on_time_rate_pct=100.0,
            avg_quality_rating=4.7,
        ),
        "v-b": _vendor_hist(
            vendor_id="v-b",
            code="VND-B-TECHNOVA",
            name="TechNova Solutions",
            iso_certified=True,
            reliability=86.0,
            on_time_rate_pct=85.0,
            avg_quality_rating=4.2,
        ),
        "v-c": _vendor_hist(
            vendor_id="v-c",
            code="VND-C-VERTEX",
            name="Vertex Hardware Pvt Ltd",
            iso_certified=False,
            reliability=74.5,
            on_time_rate_pct=66.7,
            avg_quality_rating=3.6,
        ),
    }

    # Balanced weights (40/20/15/15/10): Apex wins #1, TechNova #2, Vertex #3.
    scores, approval = evaluate_quotations_deterministic(
        extracted_quotations=quotes,
        vendor_history_by_id=hist,
        weights=ScoringWeights(),
        target_currency="INR",
    )
    assert [s.vendor_code for s in scores] == ["VND-A-APEX", "VND-B-TECHNOVA", "VND-C-VERTEX"]
    assert [s.rank for s in scores] == [1, 2, 3]
    assert scores[1].price_score == 100.0
    assert any("missing_iso_certification" in f for f in scores[2].flags)
    assert any("14d" in f for f in scores[2].flags)
    assert approval.required_approver == "VP of Operations and Finance Controller (Joint Approval)"
    assert approval.min_quotations_required == 3
    assert approval.meets_min_quotations is True

    # Price-heavy weights flip winner to TechNova.
    price_heavy = ScoringWeights(price=80, delivery=5, warranty=5, history=5, compliance=5)
    scores_flipped, _ = evaluate_quotations_deterministic(
        extracted_quotations=quotes,
        vendor_history_by_id=hist,
        weights=price_heavy,
        target_currency="INR",
    )
    assert scores_flipped[0].vendor_code == "VND-B-TECHNOVA"
    assert scores_flipped[0].rank == 1


def test_inactive_vendor_is_hard_gated_even_when_cheapest() -> None:
    quotes = [
        _quote(
            qid="q-active",
            filename="apex.pdf",
            vendor_id="v-a",
            price="3500000.00",
            vendor_name="Apex Enterprise Systems",
        ),
        _quote(
            qid="q-legacy",
            filename="legacy.pdf",
            vendor_id="v-g",
            price="2500000.00",
            vendor_name="LegacyIT Traders",
        ),
    ]
    hist = {
        "v-a": _vendor_hist(vendor_id="v-a", code="VND-A-APEX", name="Apex Enterprise Systems"),
        "v-g": _vendor_hist(
            vendor_id="v-g",
            code="VND-G-LEGACYIT",
            name="LegacyIT Traders",
            is_active=False,
            iso_certified=False,
            reliability=58.0,
            deactivation_reason="Repeated SLA breaches in FY2025",
        ),
    }

    scores, approval = evaluate_quotations_deterministic(
        extracted_quotations=quotes,
        vendor_history_by_id=hist,
        weights=ScoringWeights(),
    )
    assert scores[0].vendor_code == "VND-A-APEX"
    assert scores[0].eligible_for_award is True
    assert scores[0].rank == 1
    assert scores[0].price_score == 100.0  # Inactive vendor must not skew price anchor

    legacy = scores[1]
    assert legacy.vendor_code == "VND-G-LEGACYIT"
    assert legacy.eligible_for_award is False
    assert legacy.rank is None
    assert legacy.compliance_score == 0.0
    assert any("vendor_inactive" in r for r in legacy.disqualification_reasons)
    assert approval.meets_min_quotations is False


def test_missing_history_renormalizes_remaining_weights_to_100() -> None:
    quotes = [
        _quote(
            qid="q-new",
            filename="new_vendor.pdf",
            vendor_id="v-new",
            price="3500000.00",
            delivery_days=7,
            warranty_months=36,
            vendor_name="NewCo Systems",
        )
    ]
    hist = {
        "v-new": _vendor_hist(
            vendor_id="v-new",
            code="VND-NEW",
            name="NewCo Systems",
            iso_certified=True,
            reliability=None,
            purchase_count=0,
            on_time_rate_pct=None,
            avg_quality_rating=None,
        )
    }

    scores, _ = evaluate_quotations_deterministic(
        extracted_quotations=quotes,
        vendor_history_by_id=hist,
        weights=ScoringWeights(),
    )
    s = scores[0]
    assert s.history_score is None
    assert "no historical data available" in s.flags
    assert "history" not in s.effective_weights
    assert abs(sum(s.effective_weights.values()) - 100.0) <= 0.05
    # With all remaining dimensions scoring 100, weighted score must be 100.0.
    assert s.weighted_score == 100.0


def test_mixed_currency_flagged_and_excluded_from_price_comparison() -> None:
    quotes = [
        _quote(
            qid="q-inr",
            filename="apex_inr.pdf",
            vendor_id="v-a",
            price="3500000.00",
            currency="INR",
        ),
        _quote(
            qid="q-usd",
            filename="global_usd.pdf",
            vendor_id="v-u",
            price="42000.00",
            currency="USD",
        ),
    ]
    hist = {
        "v-a": _vendor_hist(vendor_id="v-a", code="VND-A-APEX", name="Apex Enterprise Systems"),
        "v-u": _vendor_hist(vendor_id="v-u", code="VND-U-GLOBAL", name="Global Corp"),
    }

    scores, _ = evaluate_quotations_deterministic(
        extracted_quotations=quotes,
        vendor_history_by_id=hist,
        weights=ScoringWeights(),
        target_currency="INR",
    )
    inr_bid = next(s for s in scores if s.vendor_code == "VND-A-APEX")
    usd_bid = next(s for s in scores if s.vendor_code == "VND-U-GLOBAL")

    assert inr_bid.eligible_for_award is True
    assert inr_bid.price_score == 100.0
    assert usd_bid.eligible_for_award is False
    assert usd_bid.price_score is None
    assert any("currency_mismatch" in f for f in usd_bid.flags)
    assert Decimal(str(usd_bid.total_price)) == Decimal("42000.00")
