from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260527_0023"
down_revision: str | None = "20260526_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("product_attachment_defaults", sa.Column("side_mark_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_attachment_defaults", "side_mark_text")
