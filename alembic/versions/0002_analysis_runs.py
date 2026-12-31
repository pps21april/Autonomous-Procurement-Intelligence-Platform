"""Add analysis_runs table for Day 3 LangGraph procurement analysis executions.

Revision ID: 0002_analysis_runs
Revises: 0001_initial_schema
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_analysis_runs"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_PAYLOAD = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("user_query", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=40), nullable=True),
        sa.Column("negotiation_requested", sa.Boolean(), nullable=False),
        sa.Column("weights_json", JSON_PAYLOAD, nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_node", sa.String(length=64), nullable=True),
        sa.Column("degraded", sa.Boolean(), nullable=False),
        sa.Column("scores_json", JSON_PAYLOAD, nullable=True),
        sa.Column("recommendation_json", JSON_PAYLOAD, nullable=True),
        sa.Column("evidence_json", JSON_PAYLOAD, nullable=True),
        sa.Column("tool_calls_json", JSON_PAYLOAD, nullable=True),
        sa.Column("errors_json", JSON_PAYLOAD, nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["procurement_requests.id"],
            name=op.f("fk_analysis_runs_request_id_procurement_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_runs")),
    )
    op.create_index(
        op.f("ix_analysis_runs_request_id"),
        "analysis_runs",
        ["request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_analysis_runs_status"),
        "analysis_runs",
        ["status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_analysis_runs_status"), table_name="analysis_runs")
    op.drop_index(op.f("ix_analysis_runs_request_id"), table_name="analysis_runs")
    op.drop_table("analysis_runs")
