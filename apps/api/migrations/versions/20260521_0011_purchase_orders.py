from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260521_0011"
down_revision: str | None = "20260520_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("purchase_order_no", sa.String(length=64), nullable=False, unique=True),
        sa.Column("source_pi_id", sa.String(length=128), nullable=False),
        sa.Column("source_pi_file_id", sa.String(length=128), nullable=True),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("customer_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("trade_terms", sa.String(length=255), nullable=False),
        sa.Column("payment_terms", sa.String(length=255), nullable=False),
        sa.Column("delivery_date", sa.String(length=32), nullable=True),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("confirmed_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("confirmed_at", sa.String(length=64), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    for column in [
        "purchase_order_no",
        "source_pi_id",
        "source_pi_file_id",
        "customer_id",
        "status",
        "delivery_date",
        "confirmed_by_account_id",
        "confirmed_at",
    ]:
        op.create_index(f"ix_purchase_orders_{column}", "purchase_orders", [column])

    op.create_table(
        "purchase_order_lines",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("purchase_order_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("product_name", sa.String(length=255), nullable=True),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("packing", sa.Text(), nullable=True),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["purchase_order_id"], ["purchase_orders.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    for column in ["purchase_order_id", "product_id", "item_no"]:
        op.create_index(f"ix_purchase_order_lines_{column}", "purchase_order_lines", [column])


def downgrade() -> None:
    for column in ["item_no", "product_id", "purchase_order_id"]:
        op.drop_index(f"ix_purchase_order_lines_{column}", table_name="purchase_order_lines")
    op.drop_table("purchase_order_lines")

    for column in [
        "confirmed_at",
        "confirmed_by_account_id",
        "delivery_date",
        "status",
        "customer_id",
        "source_pi_file_id",
        "source_pi_id",
        "purchase_order_no",
    ]:
        op.drop_index(f"ix_purchase_orders_{column}", table_name="purchase_orders")
    op.drop_table("purchase_orders")
