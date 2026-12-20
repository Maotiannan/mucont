"""Add shipment worklist production and inbound tracking fields."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260826_0053"
down_revision: str | Sequence[str] | None = "20260824_0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch:
        batch.add_column(
            sa.Column(
                "production_completed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(
            sa.Column(
                "inbound_operation_no",
                sa.Text(),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch:
        batch.drop_column("inbound_operation_no")
        batch.drop_column("production_completed")
