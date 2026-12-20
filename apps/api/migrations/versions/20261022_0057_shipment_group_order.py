"""Persist display-only ORDER NO group order on each shipment."""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261022_0057"
down_revision: str | Sequence[str] | None = "20261019_0056"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("order_no_sequence", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("shipments", "order_no_sequence")
