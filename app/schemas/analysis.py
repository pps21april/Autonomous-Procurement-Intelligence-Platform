"""Pydantic schemas for Day 3 LangGraph procurement analysis runs."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel

AnalysisRunStatus = Literal["queued", "running", "awaiting_approval", "completed", "failed"]
ApprovalStatus = Literal[
    "pending_approval",
    "approved",
    "rejected",
    "revision_requested",
    "not_required",
]
ApprovalAction = Literal["approve", "reject", "request_changes"]
RevisionTrigger = Literal["initial", "auto_retry", "manager_feedback"]
ProcurementIntent = Literal["compare_only", "compare_and_negotiate"]
NarrativeStatus = Literal["generated", "degraded_fallback", "unavailable"]


class ScoringWeights(BaseModel):
    """Configurable weighted evaluation formula (defaults: 40/20/15/15/10)."""

    price: float = Field(default=40.0, ge=0.0, le=100.0)
    delivery: float = Field(default=20.0, ge=0.0, le=100.0)
    warranty: float = Field(default=15.0, ge=0.0, le=100.0)
    history: float = Field(default=15.0, ge=0.0, le=100.0)
    compliance: float = Field(default=10.0, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def validate_sum(self) -> "ScoringWeights":
        total = self.price + self.delivery + self.warranty + self.history + self.compliance
        if abs(total - 100.0) > 0.01:
            raise ValueError(f"Scoring weights must sum to 100.0 (got {total:.2f}).")
        return self

    def as_dict(self) -> dict[str, float]:
        return {
            "price": self.price,
            "delivery": self.delivery,
            "warranty": self.warranty,
            "history": self.history,
            "compliance": self.compliance,
        }


class AnalyzeRequest(BaseModel):
    """Payload to trigger a Day 3 multi-agent procurement analysis run."""

    request_id: uuid.UUID
    user_query: str | None = Field(default=None, min_length=5, max_length=4000)
    weights: ScoringWeights | None = None
    force_extract: bool = Field(
        default=False,
        description="If true, re-run document extraction even for already-extracted quotations",
    )


class IntentClassification(BaseModel):
    """Structured output for the Supervisor's intent router."""

    intent: ProcurementIntent
    negotiation_requested: bool
    reasoning: str = Field(..., min_length=1, max_length=500)
    source: Literal["llm", "rule_fallback"] = "llm"


class ToolCallAudit(BaseModel):
    """Audit record for a single structured tool execution inside a graph node."""

    node: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["success", "error"]
    duration_ms: float
    summary: str
    error: str | None = None
    attempt: int = 1
    error_class: Literal["transient", "permanent", "degraded"] | None = None


class AgentError(BaseModel):
    """Structured error recorded by an agent node without silently hiding failures."""

    node: str
    code: str
    message: str
    recoverable: bool = True
    error_class: Literal["transient", "permanent", "degraded"] = "degraded"
    attempt: int = 1
    details: dict[str, Any] | None = None


class NodeExecutionResponse(ORMModel):
    """Serialized per-node execution telemetry from `node_executions`."""

    id: uuid.UUID
    run_id: uuid.UUID
    node_name: str
    attempt: int
    status: Literal["running", "completed", "failed", "interrupted"]
    error_class: str | None = None
    error_message: str | None = None
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: float | None = None


class HistoricalMetrics(BaseModel):
    """Deterministic historical vendor metrics computed from live SQL records."""

    vendor_code: str
    vendor_name: str
    purchase_count: int = 0
    on_time_count: int = 0
    on_time_rate_pct: float | None = None
    avg_quality_rating: float | None = None
    avg_unit_price: Decimal | None = None
    avg_delay_days: float | None = None
    latest_po_number: str | None = None
    latest_po_date: str | None = None
    reliability_score: float | None = None
    po_numbers: list[str] = Field(default_factory=list)
    data_available: bool = False
    notes: list[str] = Field(default_factory=list)


class VendorScoreBreakdown(BaseModel):
    """Deterministic weighted evaluation output for one quotation."""

    quotation_id: str
    original_filename: str
    vendor_id: str | None = None
    vendor_code: str | None = None
    vendor_name: str | None = None
    currency: str | None = None
    total_price: Decimal | None = None
    delivery_days: int | None = None
    warranty_months: int | None = None
    payment_terms: str | None = None
    is_active: bool | None = None
    iso_certified: bool | None = None
    extraction_status: str
    eligible_for_award: bool = True
    disqualification_reasons: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    price_score: float | None = None
    delivery_score: float | None = None
    warranty_score: float | None = None
    history_score: float | None = None
    compliance_score: float | None = None
    effective_weights: dict[str, float] = Field(default_factory=dict)
    weighted_score: float | None = None
    rank: int | None = None
    history_summary: HistoricalMetrics | None = None
    policy_notes: list[str] = Field(default_factory=list)


class ApprovalPolicyRequirement(BaseModel):
    """Approval threshold requirement derived from corporate approval policy."""

    max_bid_amount: Decimal | None = None
    currency: str = "INR"
    required_approver: str
    min_quotations_required: int
    quotations_evaluated: int
    meets_min_quotations: bool
    policy_source: str = "approval_thresholds.md"
    notes: list[str] = Field(default_factory=list)


class EvaluationNarrative(BaseModel):
    """Structured narrative produced by Gemini strictly grounded in deterministic evidence."""

    executive_summary: str
    recommended_vendor_code: str | None = None
    key_tradeoffs: list[str] = Field(default_factory=list)
    risks_and_uncertainties: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    cited_evidence: list[str] = Field(default_factory=list)


class RecommendationOutput(BaseModel):
    """Final Day 3 vendor recommendation combining deterministic scores & narrative."""

    recommended_vendor_code: str | None = None
    recommended_vendor_name: str | None = None
    recommended_quotation_id: str | None = None
    weighted_score: float | None = None
    currency: str = "INR"
    total_price: Decimal | None = None
    delivery_days: int | None = None
    warranty_months: int | None = None
    runner_up_vendor_code: str | None = None
    price_delta_vs_cheapest: Decimal | None = None
    confidence: Literal["high", "medium", "low"] = "medium"
    approval_requirement: ApprovalPolicyRequirement
    narrative: EvaluationNarrative | None = None
    narrative_status: NarrativeStatus = "unavailable"
    negotiation_requested: bool = False
    day4_next_action: str | None = None


class NegotiationTargets(BaseModel):
    """Deterministic negotiation targets computed from policy tiers and historical POs."""

    vendor_code: str
    vendor_name: str
    contact_email: str | None = None
    currency: str = "INR"
    quantity: int | None = None
    current_total_price: Decimal
    current_unit_price: Decimal | None = None
    discount_band_min_pct: float
    discount_band_max_pct: float
    recommended_discount_pct: float
    target_total_price: Decimal
    target_unit_price: Decimal | None = None
    stretch_total_price: Decimal
    estimated_savings_min: Decimal
    estimated_savings_max: Decimal
    recommended_savings: Decimal
    prior_po_avg_unit_price: Decimal | None = None
    price_vs_prior_po_pct: float | None = None
    current_warranty_months: int | None = None
    target_warranty_months: int = 36
    warranty_upgrade_needed: bool = False
    current_delivery_days: int | None = None
    target_delivery_days: int = 7
    current_payment_terms: str | None = None
    target_payment_terms: str = "Net 45"
    policy_source: str = "negotiation_guidelines.md"
    historical_po_references: list[str] = Field(default_factory=list)
    levers: list[str] = Field(default_factory=list)


class NegotiationStrategy(BaseModel):
    """Structured negotiation strategy prepared for the recommended vendor."""

    vendor_code: str
    vendor_name: str
    objective: str
    opening_position: str
    target_concessions: list[str] = Field(default_factory=list)
    walk_away_constraints: list[str] = Field(default_factory=list)
    historical_leverage_points: list[str] = Field(default_factory=list)
    confidence_notes: list[str] = Field(default_factory=list)
    source: NarrativeStatus = "generated"
    targets: NegotiationTargets | None = None


class NegotiationEmailDraft(BaseModel):
    """Draft outbound negotiation email (never sent autonomously)."""

    to_vendor_code: str
    to_vendor_name: str
    to_email: str | None = None
    subject: str = Field(..., min_length=3, max_length=200)
    body: str = Field(..., min_length=20)
    tone: Literal["collaborative", "firm", "executive"] = "collaborative"
    key_asks: list[str] = Field(default_factory=list)
    source: NarrativeStatus = "generated"
    requires_human_send: bool = True


class NegotiationPackageLLM(BaseModel):
    """Structured LLM output combining qualitative strategy and email draft."""

    objective: str
    opening_position: str
    target_concessions: list[str] = Field(default_factory=list)
    walk_away_constraints: list[str] = Field(default_factory=list)
    historical_leverage_points: list[str] = Field(default_factory=list)
    confidence_notes: list[str] = Field(default_factory=list)
    email_subject: str = Field(..., min_length=3, max_length=200)
    email_body: str = Field(..., min_length=20)
    email_tone: Literal["collaborative", "firm", "executive"] = "collaborative"
    key_asks: list[str] = Field(default_factory=list)


class ReviewFinding(BaseModel):
    """Individual deterministic or LLM quality-review finding."""

    code: str
    severity: Literal["info", "warning", "blocking"]
    message: str
    source: Literal["deterministic", "llm"] = "deterministic"


class ReviewLLMOutput(BaseModel):
    """Optional qualitative check emitted by the Reviewer Agent LLM."""

    summary: str
    qualitative_warnings: list[str] = Field(default_factory=list)
    evidence_alignment_ok: bool = True


class ReviewResult(BaseModel):
    """Consolidated quality & compliance review outcome before human approval."""

    passed: bool
    has_blocking_warnings: bool = False
    competitor_leak_detected: bool = False
    auto_retry_recommended: bool = False
    summary: str
    findings: list[ReviewFinding] = Field(default_factory=list)
    missing_fields_or_data: list[str] = Field(default_factory=list)
    verified_po_references: list[str] = Field(default_factory=list)
    unverified_references: list[str] = Field(default_factory=list)
    checked_at: datetime | None = None
    review_source: NarrativeStatus = "generated"


class NegotiationRevisionResponse(ORMModel):
    """Serialized snapshot from `negotiation_revisions`."""

    id: uuid.UUID
    run_id: uuid.UUID
    revision_number: int
    trigger: RevisionTrigger
    manager_feedback: str | None = None
    strategy: dict[str, Any] | None = None
    email: dict[str, Any] | None = None
    review: dict[str, Any] | None = None
    created_at: datetime


class ApprovalDecisionResponse(ORMModel):
    """Serialized audit entry from `approval_decisions`."""

    id: uuid.UUID
    run_id: uuid.UUID
    action: ApprovalAction
    actor_name: str
    actor_role: str
    comment: str | None = None
    override_warnings: bool = False
    resulting_status: str
    snapshot_revision_number: int | None = None
    created_at: datetime


class ApproveRunRequest(BaseModel):
    """Manager approval payload (actor identity is derived solely from JWT)."""

    comment: str | None = Field(default=None, max_length=2000)
    override_warnings: bool = Field(
        default=False,
        description="Explicitly acknowledge blocking reviewer warnings to approve anyway.",
    )


class RejectRunRequest(BaseModel):
    """Manager rejection payload (actor identity is derived solely from JWT)."""

    comment: str = Field(..., min_length=3, max_length=2000)


class RequestChangesRequest(BaseModel):
    """Manager modification payload (actor identity is derived solely from JWT)."""

    feedback: str = Field(..., min_length=5, max_length=3000)


class AnalysisRunStatusResponse(ORMModel):
    """Polling response for `GET /api/v1/procurement/{run_id}/status`."""

    id: uuid.UUID
    request_id: uuid.UUID
    status: AnalysisRunStatus
    approval_status: ApprovalStatus | None = None
    revision_count: int = 0
    retry_count: int = 0
    last_error_class: str | None = None
    current_node: str | None
    intent: str | None
    negotiation_requested: bool
    degraded: bool
    errors: list[AgentError] = Field(default_factory=list)
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AnalysisRunResultResponse(ORMModel):
    """Full result response for `GET /api/v1/procurement/{run_id}/result`."""

    id: uuid.UUID
    request_id: uuid.UUID
    user_query: str
    status: AnalysisRunStatus
    approval_status: ApprovalStatus | None = None
    revision_count: int = 0
    retry_count: int = 0
    last_error_class: str | None = None
    current_node: str | None
    intent: str | None
    negotiation_requested: bool
    degraded: bool
    weights: ScoringWeights
    scores: list[VendorScoreBreakdown] = Field(default_factory=list)
    recommendation: RecommendationOutput | None = None
    negotiation_strategy: NegotiationStrategy | None = None
    negotiation_email: NegotiationEmailDraft | None = None
    review: ReviewResult | None = None
    negotiation_revisions: list[NegotiationRevisionResponse] = Field(default_factory=list)
    approval_decisions: list[ApprovalDecisionResponse] = Field(default_factory=list)
    node_executions: list[NodeExecutionResponse] = Field(default_factory=list)
    final_report: str | None = None
    evidence: dict[str, Any] | None = None
    tool_calls: list[ToolCallAudit] = Field(default_factory=list)
    errors: list[AgentError] = Field(default_factory=list)
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AnalysisRunSummary(ORMModel):
    """Compact row returned when listing runs for an RFQ."""

    id: uuid.UUID
    request_id: uuid.UUID
    status: AnalysisRunStatus
    approval_status: ApprovalStatus | None = None
    revision_count: int = 0
    retry_count: int = 0
    last_error_class: str | None = None
    intent: str | None
    negotiation_requested: bool
    degraded: bool
    recommended_vendor_code: str | None = None
    weighted_score: float | None = None
    created_at: datetime
    completed_at: datetime | None
