"""Add optimistic concurrency version to purchase order lines."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20261019_0056"
down_revision: str | Sequence[str] | None = "20261012_0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "purchase_order_lines",
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade() -> None:
    op.drop_column("purchase_order_lines", "row_version")
