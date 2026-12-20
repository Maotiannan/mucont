"""Support hard product deletion with retained historical rows."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260702_0041"
down_revision: str | None = "20260702_0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


HISTORICAL_PRODUCT_REFERENCE_TABLES = [
    "purchase_order_lines",
    "inquiry_items",
    "quote_items",
    "contract_items",
    "packing_schemes",
    "details",
    "shipment_allocations",
]


def upgrade() -> None:
    op.create_table(
        "product_deletion_markers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("source_record_id", sa.String(length=64), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("deleted_by_account_id", sa.String(length=64), nullable=True),
        sa.Column("deleted_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_product_deletion_markers_product_id",
        "product_deletion_markers",
        ["product_id"],
    )
    op.create_index(
        "ix_product_deletion_markers_source_record_id",
        "product_deletion_markers",
        ["source_record_id"],
        unique=True,
    )
    op.create_index(
        "ix_product_deletion_markers_item_no",
        "product_deletion_markers",
        ["item_no"],
    )
    op.create_index(
        "ix_product_deletion_markers_deleted_by_account_id",
        "product_deletion_markers",
        ["deleted_by_account_id"],
    )
    op.create_index(
        "ix_product_deletion_markers_deleted_at",
        "product_deletion_markers",
        ["deleted_at"],
    )

    with op.batch_alter_table("product_photos") as batch_op:
        batch_op.add_column(sa.Column("deleted_product_id", sa.String(length=36), nullable=True))
        batch_op.alter_column("product_id", existing_type=sa.String(length=36), nullable=True)
    op.create_index(
        "ix_product_photos_deleted_product_id",
        "product_photos",
        ["deleted_product_id"],
    )

    for table_name in HISTORICAL_PRODUCT_REFERENCE_TABLES:
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column("product_id", existing_type=sa.String(length=36), nullable=True)


def downgrade() -> None:
    for table_name in reversed(HISTORICAL_PRODUCT_REFERENCE_TABLES):
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.alter_column("product_id", existing_type=sa.String(length=36), nullable=False)

    op.drop_index("ix_product_photos_deleted_product_id", table_name="product_photos")
    with op.batch_alter_table("product_photos") as batch_op:
        batch_op.alter_column("product_id", existing_type=sa.String(length=36), nullable=False)
        batch_op.drop_column("deleted_product_id")

    op.drop_index("ix_product_deletion_markers_deleted_at", table_name="product_deletion_markers")
    op.drop_index(
        "ix_product_deletion_markers_deleted_by_account_id",
        table_name="product_deletion_markers",
    )
    op.drop_index("ix_product_deletion_markers_item_no", table_name="product_deletion_markers")
    op.drop_index(
        "ix_product_deletion_markers_source_record_id",
        table_name="product_deletion_markers",
    )
    op.drop_index("ix_product_deletion_markers_product_id", table_name="product_deletion_markers")
    op.drop_table("product_deletion_markers")
