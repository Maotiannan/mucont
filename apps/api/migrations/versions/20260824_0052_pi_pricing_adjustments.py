"""Add persisted PI pricing adjustment state."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260824_0052"
down_revision: str | Sequence[str] | None = "20260720_0051"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("business_pi_records") as batch:
        batch.add_column(
            sa.Column(
                "price_changed_since_generation",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("business_pi_records") as batch:
        batch.drop_column("price_changed_since_generation")
