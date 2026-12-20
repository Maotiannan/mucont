"""Allow manual shipment worklist rows."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260706_0044"
down_revision: str | None = "20260704_0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.add_column(
            sa.Column("source_kind", sa.String(length=32), nullable=False, server_default="attachment")
        )
        batch_op.add_column(sa.Column("manual_sequence", sa.Integer(), nullable=True))
        batch_op.alter_column(
            "source_attachment_batch_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
        batch_op.alter_column(
            "purchase_order_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
        batch_op.create_index("ix_shipment_worklist_rows_source_kind", ["source_kind"])
        batch_op.create_index("ix_shipment_worklist_rows_manual_sequence", ["manual_sequence"])


def downgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.drop_index("ix_shipment_worklist_rows_manual_sequence")
        batch_op.drop_index("ix_shipment_worklist_rows_source_kind")
        batch_op.alter_column(
            "purchase_order_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
        batch_op.alter_column(
            "source_attachment_batch_id",
            existing_type=sa.String(length=36),
            nullable=False,
        )
        batch_op.drop_column("manual_sequence")
        batch_op.drop_column("source_kind")
