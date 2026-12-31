"""Add Day 4 negotiation, reviewer, and HITL approval persistence schema.

Revision ID: 0003_day4_negotiation_hitl
Revises: 0002_analysis_runs
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_day4_negotiation_hitl"
down_revision: str | None = "0002_analysis_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_PAYLOAD = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column(
        "analysis_runs",
        sa.Column("approval_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("negotiation_strategy_json", JSON_PAYLOAD, nullable=True),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("negotiation_email_json", JSON_PAYLOAD, nullable=True),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("review_json", JSON_PAYLOAD, nullable=True),
    )
    op.add_column(
        "analysis_runs",
        sa.Column(
            "revision_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "analysis_runs",
        sa.Column("final_report", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_analysis_runs_approval_status"),
        "analysis_runs",
        ["approval_status"],
        unique=False,
    )

    op.create_table(
        "negotiation_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=32), nullable=False),
        sa.Column("manager_feedback", sa.Text(), nullable=True),
        sa.Column("strategy_json", JSON_PAYLOAD, nullable=True),
        sa.Column("email_json", JSON_PAYLOAD, nullable=True),
        sa.Column("review_json", JSON_PAYLOAD, nullable=True),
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
        sa.CheckConstraint(
            "revision_number >= 1",
            name=op.f("ck_negotiation_revisions_revision_number_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_negotiation_revisions_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_negotiation_revisions")),
        sa.UniqueConstraint(
            "run_id",
            "revision_number",
            name="uq_negotiation_revisions_run_number",
        ),
    )
    op.create_index(
        op.f("ix_negotiation_revisions_run_id"),
        "negotiation_revisions",
        ["run_id"],
        unique=False,
    )

    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_name", sa.String(length=150), nullable=False),
        sa.Column("actor_role", sa.String(length=150), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "override_warnings",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("resulting_status", sa.String(length=32), nullable=False),
        sa.Column("snapshot_revision_number", sa.Integer(), nullable=True),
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
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_approval_decisions_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_decisions")),
    )
    op.create_index(
        op.f("ix_approval_decisions_run_id"),
        "approval_decisions",
        ["run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_approval_decisions_action"),
        "approval_decisions",
        ["action"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_approval_decisions_action"), table_name="approval_decisions")
    op.drop_index(op.f("ix_approval_decisions_run_id"), table_name="approval_decisions")
    op.drop_table("approval_decisions")

    op.drop_index(op.f("ix_negotiation_revisions_run_id"), table_name="negotiation_revisions")
    op.drop_table("negotiation_revisions")

    op.drop_index(op.f("ix_analysis_runs_approval_status"), table_name="analysis_runs")
    op.drop_column("analysis_runs", "final_report")
    op.drop_column("analysis_runs", "revision_count")
    op.drop_column("analysis_runs", "review_json")
    op.drop_column("analysis_runs", "negotiation_email_json")
    op.drop_column("analysis_runs", "negotiation_strategy_json")
    op.drop_column("analysis_runs", "approval_status")
