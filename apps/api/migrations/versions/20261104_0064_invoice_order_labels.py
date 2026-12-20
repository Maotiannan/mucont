"""Persist active invoice order occurrences; backfill is explicit and previewed."""
from alembic import op
import sqlalchemy as sa

revision = "20261104_0064"
down_revision = "20261103_0063"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("invoice_order_labels",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("invoice_batch_id", sa.String(36), sa.ForeignKey("invoice_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("order_key", sa.String(64), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("display_order_no", sa.String(128), nullable=False),
        sa.UniqueConstraint("invoice_batch_id", "customer_id", "order_key", name="uq_invoice_order_label_batch"),
        sa.UniqueConstraint("customer_id", "order_key", "ordinal", name="uq_invoice_order_label_ordinal"),
        sa.UniqueConstraint("customer_id", "display_order_no", name="uq_invoice_order_label_display"),
        sa.CheckConstraint("ordinal > 0", name="ck_invoice_order_label_ordinal"),
    )
    for field in ("invoice_batch_id", "customer_id", "order_key"):
        op.create_index(f"ix_invoice_order_labels_{field}", "invoice_order_labels", [field])


def downgrade():
    op.drop_table("invoice_order_labels")
