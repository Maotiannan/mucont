"""Persist editable contract attachment drafts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260605_0031"
down_revision: str | None = "20260604_0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract_attachment_drafts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("draft_key", sa.String(length=255), nullable=False),
        sa.Column("purchase_order_id", sa.String(length=36), nullable=False),
        sa.Column("purchase_order_no", sa.String(length=255), nullable=False),
        sa.Column("document_number", sa.String(length=128), nullable=False),
        sa.Column("batch_name", sa.String(length=255), nullable=True),
        sa.Column("supplier_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("selected_directory_key", sa.String(length=512), nullable=True),
        sa.Column("line_ids", sa.JSON(), nullable=False),
        sa.Column("draft_payload", sa.JSON(), nullable=False),
        sa.Column("generated_batch_id", sa.String(length=36), nullable=True),
        sa.Column("generated_file_id", sa.String(length=36), nullable=True),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["generated_batch_id"], ["contract_attachment_batches.id"]),
        sa.ForeignKeyConstraint(["generated_file_id"], ["contract_attachment_files.id"]),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("draft_key", name="uq_contract_attachment_drafts_draft_key"),
    )
    for column in [
        "draft_key",
        "purchase_order_id",
        "purchase_order_no",
        "document_number",
        "batch_name",
        "supplier_name",
        "status",
        "generated_batch_id",
        "generated_file_id",
        "updated_by_account_id",
        "created_at",
        "updated_at",
    ]:
        op.create_index(f"ix_contract_attachment_drafts_{column}", "contract_attachment_drafts", [column])


def downgrade() -> None:
    for column in [
        "updated_at",
        "created_at",
        "updated_by_account_id",
        "generated_file_id",
        "generated_batch_id",
        "status",
        "supplier_name",
        "batch_name",
        "document_number",
        "purchase_order_no",
        "purchase_order_id",
        "draft_key",
    ]:
        op.drop_index(f"ix_contract_attachment_drafts_{column}", table_name="contract_attachment_drafts")
    op.drop_table("contract_attachment_drafts")
