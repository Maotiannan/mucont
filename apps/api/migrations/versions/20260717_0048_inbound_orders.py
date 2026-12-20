"""Add transient inbound-order generation audit facts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260717_0048"
down_revision: str | None = "20260714_0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inbound_order_generation_batches",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("trigger_kind", sa.String(length=32), nullable=False),
        sa.Column("trigger_id", sa.String(length=128), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("expected_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("input_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("settings_snapshot", sa.JSON(), nullable=False),
        sa.Column("template_version", sa.String(length=64), nullable=True),
        sa.Column("generation_kind", sa.String(length=32), nullable=False),
        sa.Column("actor_account_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_row_count", sa.Integer(), nullable=False),
        sa.Column("planned_document_count", sa.Integer(), nullable=False),
        sa.Column("document_count", sa.Integer(), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("failure_stage", sa.String(length=64), nullable=True),
        sa.Column("issues_snapshot", sa.JSON(), nullable=False),
        sa.Column("plan_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("completed_at", sa.String(length=64), nullable=True),
    )
    for name, columns in (
        ("ix_inbound_order_generation_batches_trigger_kind", ["trigger_kind"]),
        ("ix_inbound_order_generation_batches_trigger_id", ["trigger_id"]),
        ("ix_inbound_order_generation_batches_source_kind", ["source_kind"]),
        ("ix_inbound_order_generation_batches_input_fingerprint", ["input_fingerprint"]),
        ("ix_inbound_order_generation_batches_template_version", ["template_version"]),
        ("ix_inbound_order_generation_batches_generation_kind", ["generation_kind"]),
        ("ix_inbound_order_generation_batches_actor_account_id", ["actor_account_id"]),
        ("ix_inbound_order_generation_batches_status", ["status"]),
        ("ix_inbound_order_generation_batches_created_at", ["created_at"]),
        ("ix_inbound_order_generation_batches_completed_at", ["completed_at"]),
        ("ix_inbound_order_batch_trigger", ["trigger_kind", "trigger_id"]),
        ("ix_inbound_order_batch_trigger_fingerprint", ["trigger_kind", "trigger_id", "input_fingerprint"]),
        ("ix_inbound_order_batch_status_created", ["status", "created_at"]),
        ("ix_inbound_order_batch_source_created", ["source_kind", "created_at"]),
    ):
        op.create_index(name, "inbound_order_generation_batches", columns)
    op.create_table(
        "inbound_order_document_results",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("batch_id", sa.String(length=36), nullable=False),
        sa.Column("supersedes_id", sa.String(length=36), nullable=True),
        sa.Column("document_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("source_row_ids", sa.JSON(), nullable=False),
        sa.Column("source_snapshot", sa.JSON(), nullable=False),
        sa.Column("order_no", sa.String(length=64), nullable=False),
        sa.Column("inbound_number", sa.String(length=128), nullable=False),
        sa.Column("factory", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=255), nullable=False),
        sa.Column("mark", sa.Text(), nullable=True),
        sa.Column("cartons", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("pdf_sha256", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["inbound_order_generation_batches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["supersedes_id"], ["inbound_order_document_results.id"]),
    )
    for name, columns in (
        ("ix_inbound_order_document_results_batch_id", ["batch_id"]),
        ("ix_inbound_order_document_results_supersedes_id", ["supersedes_id"]),
        ("ix_inbound_order_document_results_document_fingerprint", ["document_fingerprint"]),
        ("ix_inbound_order_document_results_order_no", ["order_no"]),
        ("ix_inbound_order_document_results_inbound_number", ["inbound_number"]),
        ("ix_inbound_order_document_results_factory", ["factory"]),
        ("ix_inbound_order_document_results_category", ["category"]),
        ("ix_inbound_order_document_results_pdf_sha256", ["pdf_sha256"]),
        ("ix_inbound_order_document_results_created_at", ["created_at"]),
        ("ix_inbound_order_document_order_created", ["order_no", "created_at"]),
    ):
        op.create_index(name, "inbound_order_document_results", columns)


def downgrade() -> None:
    op.drop_table("inbound_order_document_results")
    op.drop_table("inbound_order_generation_batches")
