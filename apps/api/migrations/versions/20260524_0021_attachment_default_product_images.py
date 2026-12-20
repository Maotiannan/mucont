from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260524_0021"
down_revision: str | None = "20260524_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "product_attachment_defaults",
        sa.Column("product_image_paths", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("product_attachment_defaults", "product_image_paths")
