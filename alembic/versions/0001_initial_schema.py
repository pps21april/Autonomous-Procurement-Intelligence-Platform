"""Initial Day 1 schema: procurement_requests, vendors, purchase_history, quotations.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_PAYLOAD = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "procurement_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("user_query", sa.Text(), nullable=False),
        sa.Column("item_category", sa.String(length=100), nullable=True),
        sa.Column("requested_quantity", sa.Integer(), nullable=True),
        sa.Column("budget_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_by", sa.String(length=120), nullable=True),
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
            "requested_quantity IS NULL OR requested_quantity > 0",
            name=op.f("ck_procurement_requests_requested_quantity_positive"),
        ),
        sa.CheckConstraint(
            "budget_amount IS NULL OR budget_amount >= 0",
            name=op.f("ck_procurement_requests_budget_non_negative"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_procurement_requests")),
    )
    op.create_index(
        op.f("ix_procurement_requests_status"),
        "procurement_requests",
        ["status"],
        unique=False,
    )

    op.create_table(
        "vendors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("contact_person", sa.String(length=150), nullable=True),
        sa.Column("contact_email", sa.String(length=255), nullable=False),
        sa.Column("location", sa.String(length=150), nullable=True),
        sa.Column("payment_terms", sa.String(length=100), nullable=True),
        sa.Column("reliability_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", JSON_PAYLOAD, nullable=True),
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
            "reliability_score IS NULL OR (reliability_score >= 0 AND reliability_score <= 100)",
            name=op.f("ck_vendors_reliability_score_range"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendors")),
    )
    op.create_index(op.f("ix_vendors_category"), "vendors", ["category"], unique=False)
    op.create_index(op.f("ix_vendors_code"), "vendors", ["code"], unique=True)
    op.create_index(op.f("ix_vendors_name"), "vendors", ["name"], unique=False)

    op.create_table(
        "purchase_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("vendor_id", sa.Uuid(), nullable=False),
        sa.Column("po_number", sa.String(length=64), nullable=False),
        sa.Column("item_name", sa.String(length=200), nullable=False),
        sa.Column("item_category", sa.String(length=100), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_price", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("expected_delivery_days", sa.Integer(), nullable=False),
        sa.Column("actual_delivery_days", sa.Integer(), nullable=False),
        sa.Column("warranty_months", sa.Integer(), nullable=False),
        sa.Column("delivered_on_time", sa.Boolean(), nullable=False),
        sa.Column("quality_rating", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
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
        sa.CheckConstraint("quantity > 0", name=op.f("ck_purchase_history_quantity_positive")),
        sa.CheckConstraint(
            "unit_price >= 0",
            name=op.f("ck_purchase_history_unit_price_non_negative"),
        ),
        sa.CheckConstraint(
            "total_price >= 0",
            name=op.f("ck_purchase_history_total_price_non_negative"),
        ),
        sa.CheckConstraint(
            "expected_delivery_days > 0",
            name=op.f("ck_purchase_history_expected_delivery_positive"),
        ),
        sa.CheckConstraint(
            "actual_delivery_days > 0",
            name=op.f("ck_purchase_history_actual_delivery_positive"),
        ),
        sa.CheckConstraint(
            "quality_rating IS NULL OR (quality_rating >= 0 AND quality_rating <= 5)",
            name=op.f("ck_purchase_history_quality_rating_range"),
        ),
        sa.ForeignKeyConstraint(
            ["vendor_id"],
            ["vendors.id"],
            name=op.f("fk_purchase_history_vendor_id_vendors"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_history")),
    )
    op.create_index(
        op.f("ix_purchase_history_item_category"),
        "purchase_history",
        ["item_category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_history_po_number"),
        "purchase_history",
        ["po_number"],
        unique=True,
    )
    op.create_index(
        op.f("ix_purchase_history_purchase_date"),
        "purchase_history",
        ["purchase_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_purchase_history_vendor_id"),
        "purchase_history",
        ["vendor_id"],
        unique=False,
    )

    op.create_table(
        "quotations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("vendor_id", sa.Uuid(), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("file_extension", sa.String(length=16), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column("upload_status", sa.String(length=32), nullable=False),
        sa.Column("uploaded_by", sa.String(length=120), nullable=True),
        sa.Column("extracted_data", JSON_PAYLOAD, nullable=True),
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
            "file_size_bytes > 0",
            name=op.f("ck_quotations_file_size_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["procurement_requests.id"],
            name=op.f("fk_quotations_request_id_procurement_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["vendor_id"],
            ["vendors.id"],
            name=op.f("fk_quotations_vendor_id_vendors"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quotations")),
        sa.UniqueConstraint(
            "request_id",
            "sha256_checksum",
            name="uq_quotations_request_checksum",
        ),
        sa.UniqueConstraint("storage_key", name=op.f("uq_quotations_storage_key")),
    )
    op.create_index(op.f("ix_quotations_request_id"), "quotations", ["request_id"], unique=False)
    op.create_index(
        op.f("ix_quotations_sha256_checksum"),
        "quotations",
        ["sha256_checksum"],
        unique=False,
    )
    op.create_index(
        op.f("ix_quotations_upload_status"),
        "quotations",
        ["upload_status"],
        unique=False,
    )
    op.create_index(op.f("ix_quotations_vendor_id"), "quotations", ["vendor_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_quotations_vendor_id"), table_name="quotations")
    op.drop_index(op.f("ix_quotations_upload_status"), table_name="quotations")
    op.drop_index(op.f("ix_quotations_sha256_checksum"), table_name="quotations")
    op.drop_index(op.f("ix_quotations_request_id"), table_name="quotations")
    op.drop_table("quotations")

    op.drop_index(op.f("ix_purchase_history_vendor_id"), table_name="purchase_history")
    op.drop_index(op.f("ix_purchase_history_purchase_date"), table_name="purchase_history")
    op.drop_index(op.f("ix_purchase_history_po_number"), table_name="purchase_history")
    op.drop_index(op.f("ix_purchase_history_item_category"), table_name="purchase_history")
    op.drop_table("purchase_history")

    op.drop_index(op.f("ix_vendors_name"), table_name="vendors")
    op.drop_index(op.f("ix_vendors_code"), table_name="vendors")
    op.drop_index(op.f("ix_vendors_category"), table_name="vendors")
    op.drop_table("vendors")

    op.drop_index(op.f("ix_procurement_requests_status"), table_name="procurement_requests")
    op.drop_table("procurement_requests")
