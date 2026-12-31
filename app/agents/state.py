"""Shared LangGraph state schema for the ProcureAI multi-agent workflow."""

import operator
from typing import Annotated, Any, TypedDict


class ProcurementState(TypedDict, total=False):
    """Typed state exchanged across LangGraph nodes.

    Append-only audit fields (`tool_calls`, `errors`) use `operator.add` reducers
    so each node emits only its own updates without clobbering prior nodes.
    """

    # Request identity & inputs
    run_id: str
    request_id: str
    user_query: str
    target_currency: str
    item_category: str | None
    requested_quantity: int | None
    weights: dict[str, float]
    force_extract: bool

    # Supervisor routing outputs
    current_node: str
    intent: str
    negotiation_requested: bool
    intent_reasoning: str
    intent_source: str

    # Document Agent outputs
    quotation_files: list[str]
    extracted_quotations: list[dict[str, Any]]
    usable_quotation_count: int

    # Research Agent outputs
    vendor_history_by_id: dict[str, dict[str, Any]]
    policy_context: list[dict[str, Any]]
    vendor_history_hits: list[dict[str, Any]]
    missing_history_vendors: list[str]

    # Evaluation Agent outputs
    evaluation_results: list[dict[str, Any]]
    approval_requirement: dict[str, Any]
    recommendation: dict[str, Any]

    # Day 4 Negotiation + Reviewer + HITL state
    negotiation_targets: dict[str, Any] | None
    negotiation_strategy: dict[str, Any] | None
    negotiation_email: dict[str, Any] | None
    negotiation_history: Annotated[list[dict[str, Any]], operator.add]
    revision_count: int
    auto_retry_count: int
    pending_revision_trigger: str | None
    manager_feedback: str | None
    review_result: dict[str, Any] | None
    review_feedback: str | None
    approval_status: str | None
    human_decision: dict[str, Any] | None
    final_report: str | None

    # Control / observability / audit
    degraded: bool
    status: str
    tool_calls: Annotated[list[dict[str, Any]], operator.add]
    errors: Annotated[list[dict[str, Any]], operator.add]
