from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260522_0014"
down_revision: str | None = "20260522_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract_attachment_batches",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("batch_name", sa.String(length=255), nullable=False),
        sa.Column("purchase_order_id", sa.String(length=36), nullable=False),
        sa.Column("purchase_order_no", sa.String(length=64), nullable=False),
        sa.Column("supplier_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_collapsed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("file_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"]),
        sa.UniqueConstraint("batch_name", name="uq_contract_attachment_batches_batch_name"),
    )
    for column in [
        "batch_name",
        "purchase_order_id",
        "purchase_order_no",
        "supplier_name",
        "status",
        "created_by_account_id",
        "created_at",
        "updated_at",
    ]:
        op.create_index(f"ix_contract_attachment_batches_{column}", "contract_attachment_batches", [column])

    op.create_table(
        "contract_attachment_files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("batch_id", sa.String(length=36), nullable=False),
        sa.Column("purchase_order_id", sa.String(length=36), nullable=False),
        sa.Column("document_number", sa.String(length=128), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False, unique=True),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["contract_attachment_batches.id"]),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"]),
        sa.UniqueConstraint("batch_id", "document_number", name="uq_contract_attachment_files_batch_document"),
    )
    for column in ["batch_id", "purchase_order_id", "document_number", "storage_path", "file_hash", "created_at"]:
        op.create_index(f"ix_contract_attachment_files_{column}", "contract_attachment_files", [column])

    op.create_table(
        "shipment_worklist_rows",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_attachment_batch_id", sa.String(length=36), nullable=False),
        sa.Column("source_attachment_file_id", sa.String(length=36), nullable=True),
        sa.Column("purchase_order_id", sa.String(length=36), nullable=False),
        sa.Column("order_no", sa.String(length=64), nullable=False),
        sa.Column("factory", sa.String(length=255), nullable=False),
        sa.Column("product_category", sa.String(length=255), nullable=False),
        sa.Column("product_name", sa.String(length=255), nullable=True),
        sa.Column("estimated_packages", sa.Numeric(14, 4), nullable=False),
        sa.Column("estimated_volume", sa.Numeric(14, 6), nullable=False),
        sa.Column("shipment_quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("actual_packages", sa.Numeric(14, 4), nullable=True),
        sa.Column("actual_volume", sa.Numeric(14, 6), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("packing_list", sa.String(length=255), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["source_attachment_batch_id"], ["contract_attachment_batches.id"]),
        sa.ForeignKeyConstraint(["source_attachment_file_id"], ["contract_attachment_files.id"]),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"]),
    )
    for column in [
        "source_attachment_batch_id",
        "source_attachment_file_id",
        "purchase_order_id",
        "order_no",
        "factory",
        "product_category",
        "status",
        "created_at",
        "updated_at",
    ]:
        op.create_index(f"ix_shipment_worklist_rows_{column}", "shipment_worklist_rows", [column])


def downgrade() -> None:
    for column in [
        "updated_at",
        "created_at",
        "status",
        "product_category",
        "factory",
        "order_no",
        "purchase_order_id",
        "source_attachment_file_id",
        "source_attachment_batch_id",
    ]:
        op.drop_index(f"ix_shipment_worklist_rows_{column}", table_name="shipment_worklist_rows")
    op.drop_table("shipment_worklist_rows")

    for column in ["created_at", "file_hash", "storage_path", "document_number", "purchase_order_id", "batch_id"]:
        op.drop_index(f"ix_contract_attachment_files_{column}", table_name="contract_attachment_files")
    op.drop_table("contract_attachment_files")

    for column in [
        "updated_at",
        "created_at",
        "created_by_account_id",
        "status",
        "supplier_name",
        "purchase_order_no",
        "purchase_order_id",
        "batch_name",
    ]:
        op.drop_index(f"ix_contract_attachment_batches_{column}", table_name="contract_attachment_batches")
    op.drop_table("contract_attachment_batches")
