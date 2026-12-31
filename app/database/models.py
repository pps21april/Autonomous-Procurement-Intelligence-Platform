"""Core Day 1 ORM models for ProcureAI.

Uses cross-dialect SQLAlchemy types (`Uuid`, `JSON` with PostgreSQL `JSONB` variant,
`Numeric` for currency values) so models run natively on PostgreSQL 16 and fast SQLite tests.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin

JSONPayload = JSON().with_variant(JSONB(astext_type=Text()), "postgresql")


class ProcurementRequest(TimestampMixin, Base):
    """An RFQ / procurement case that groups uploaded vendor quotations."""

    __tablename__ = "procurement_requests"
    __table_args__ = (
        CheckConstraint(
            "requested_quantity IS NULL OR requested_quantity > 0",
            name="requested_quantity_positive",
        ),
        CheckConstraint(
            "budget_amount IS NULL OR budget_amount >= 0",
            name="budget_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    user_query: Mapped[str] = mapped_column(Text, nullable=False)
    item_category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    requested_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft", index=True
    )
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)

    quotations: Mapped[list["Quotation"]] = relationship(
        back_populates="procurement_request",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    analysis_runs: Mapped[list["AnalysisRun"]] = relationship(
        back_populates="procurement_request",
        cascade="all, delete-orphan",
    )


class Vendor(TimestampMixin, Base):
    """Master vendor directory."""

    __tablename__ = "vendors"
    __table_args__ = (
        CheckConstraint(
            "reliability_score IS NULL OR (reliability_score >= 0 AND reliability_score <= 100)",
            name="reliability_score_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), index=True, nullable=False)
    category: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    contact_person: Mapped[str | None] = mapped_column(String(150), nullable=True)
    contact_email: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[str | None] = mapped_column(String(150), nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reliability_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)

    purchase_history: Mapped[list["PurchaseHistory"]] = relationship(
        back_populates="vendor",
        cascade="all, delete-orphan",
    )
    quotations: Mapped[list["Quotation"]] = relationship(back_populates="vendor")


class PurchaseHistory(TimestampMixin, Base):
    """Historical purchase orders used later by Research, Evaluation, and Negotiation agents."""

    __tablename__ = "purchase_history"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("total_price >= 0", name="total_price_non_negative"),
        CheckConstraint("expected_delivery_days > 0", name="expected_delivery_positive"),
        CheckConstraint("actual_delivery_days > 0", name="actual_delivery_positive"),
        CheckConstraint(
            "quality_rating IS NULL OR (quality_rating >= 0 AND quality_rating <= 5)",
            name="quality_rating_range",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("vendors.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    po_number: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    item_name: Mapped[str] = mapped_column(String(200), nullable=False)
    item_category: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    expected_delivery_days: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_delivery_days: Mapped[int] = mapped_column(Integer, nullable=False)
    warranty_months: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    delivered_on_time: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    quality_rating: Mapped[Decimal | None] = mapped_column(Numeric(3, 2), nullable=True)
    purchase_date: Mapped[date] = mapped_column(Date, index=True, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    vendor: Mapped["Vendor"] = relationship(back_populates="purchase_history")


class Quotation(TimestampMixin, Base):
    """Uploaded vendor quotation document metadata and storage reference."""

    __tablename__ = "quotations"
    __table_args__ = (
        UniqueConstraint(
            "request_id",
            "sha256_checksum",
            name="uq_quotations_request_checksum",
        ),
        CheckConstraint("file_size_bytes > 0", name="file_size_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("procurement_requests.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("vendors.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    file_extension: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    upload_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="uploaded", index=True
    )
    uploaded_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Populated on Day 2 by Document Intelligence pipeline.
    extracted_data: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)

    procurement_request: Mapped["ProcurementRequest"] = relationship(
        back_populates="quotations"
    )
    vendor: Mapped["Vendor | None"] = relationship(back_populates="quotations")


class AnalysisRun(TimestampMixin, Base):
    """Persisted Day 3+ LangGraph multi-agent procurement analysis execution.

    `id` also serves as the LangGraph `thread_id` in the Postgres checkpointer.
    """

    __tablename__ = "analysis_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("procurement_requests.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_query: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(40), nullable=True)
    negotiation_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weights_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", index=True
    )
    current_node: Mapped[str | None] = mapped_column(String(64), nullable=True)
    degraded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Day 4 Negotiation + Reviewer + HITL approval fields
    approval_status: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    negotiation_strategy_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONPayload, nullable=True
    )
    negotiation_email_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONPayload, nullable=True
    )
    review_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    revision_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Day 5 retry/observability fields
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error_class: Mapped[str | None] = mapped_column(String(32), nullable=True)
    final_report: Mapped[str | None] = mapped_column(Text, nullable=True)
    scores_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONPayload, nullable=True)
    recommendation_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    tool_calls_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONPayload, nullable=True)
    errors_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONPayload, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    procurement_request: Mapped["ProcurementRequest"] = relationship(
        back_populates="analysis_runs"
    )
    negotiation_revisions: Mapped[list["NegotiationRevision"]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        order_by="NegotiationRevision.revision_number",
    )
    approval_decisions: Mapped[list["ApprovalDecision"]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        order_by="ApprovalDecision.created_at",
    )
    node_executions: Mapped[list["NodeExecution"]] = relationship(
        back_populates="analysis_run",
        cascade="all, delete-orphan",
        order_by="NodeExecution.started_at",
    )


class NegotiationRevision(TimestampMixin, Base):
    """Audit snapshot for each Negotiation Agent draft cycle (initial, auto-retry, feedback)."""

    __tablename__ = "negotiation_revisions"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "revision_number",
            name="uq_negotiation_revisions_run_number",
        ),
        CheckConstraint("revision_number >= 1", name="revision_number_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String(32), nullable=False)
    manager_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    strategy_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    email_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)
    review_json: Mapped[dict[str, Any] | None] = mapped_column(JSONPayload, nullable=True)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="negotiation_revisions")


class ApprovalDecision(TimestampMixin, Base):
    """Audit trail of human-in-the-loop decisions submitted for an analysis run."""

    __tablename__ = "approval_decisions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    actor_name: Mapped[str] = mapped_column(String(150), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(150), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    override_warnings: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    resulting_status: Mapped[str] = mapped_column(String(32), nullable=False)
    snapshot_revision_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="approval_decisions")


class User(TimestampMixin, Base):
    """Day 5 authenticated user account with RBAC role."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('analyst', 'procurement_manager', 'admin')",
            name="valid_user_role",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class NodeExecution(TimestampMixin, Base):
    """Per-node execution telemetry for LangGraph observability and retry tracking."""

    __tablename__ = "node_executions"
    __table_args__ = (
        CheckConstraint("attempt >= 1", name="node_execution_attempt_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    node_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    error_class: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Numeric(12, 2), nullable=True)

    analysis_run: Mapped["AnalysisRun"] = relationship(back_populates="node_executions")
