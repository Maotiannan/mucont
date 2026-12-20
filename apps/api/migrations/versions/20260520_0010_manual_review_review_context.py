from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260520_0010"
down_revision: str | None = "20260519_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "manual_review_evidence",
        sa.Column(
            "review_context",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("manual_review_evidence", "review_context")
