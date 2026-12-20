"""Add shipment worklist group ordering metadata."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260707_0046"
down_revision: str | None = "20260707_0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shipment_worklist_group_orders",
        sa.Column("group_id", sa.String(length=128), nullable=False),
        sa.Column("entered_at", sa.String(length=64), nullable=False),
        sa.Column("pinned_at", sa.String(length=64), nullable=True),
        sa.Column("pinned_by_account_id", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("group_id"),
    )
    op.create_index("ix_shipment_worklist_group_orders_entered_at", "shipment_worklist_group_orders", ["entered_at"])
    op.create_index("ix_shipment_worklist_group_orders_pinned_at", "shipment_worklist_group_orders", ["pinned_at"])
    op.create_index(
        "ix_shipment_worklist_group_orders_pinned_by_account_id",
        "shipment_worklist_group_orders",
        ["pinned_by_account_id"],
    )
    op.create_index("ix_shipment_worklist_group_orders_updated_at", "shipment_worklist_group_orders", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_shipment_worklist_group_orders_updated_at", table_name="shipment_worklist_group_orders")
    op.drop_index("ix_shipment_worklist_group_orders_pinned_by_account_id", table_name="shipment_worklist_group_orders")
    op.drop_index("ix_shipment_worklist_group_orders_pinned_at", table_name="shipment_worklist_group_orders")
    op.drop_index("ix_shipment_worklist_group_orders_entered_at", table_name="shipment_worklist_group_orders")
    op.drop_table("shipment_worklist_group_orders")
