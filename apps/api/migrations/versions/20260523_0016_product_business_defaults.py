from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260523_0016"
down_revision: str | None = "20260523_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("product_overrides", sa.Column("category", sa.String(length=128), nullable=True))
    op.add_column("product_overrides", sa.Column("default_factory", sa.String(length=255), nullable=True))
    op.add_column(
        "product_overrides",
        sa.Column("default_purchase_unit_price", sa.Numeric(14, 4), nullable=True),
    )
    op.add_column("product_overrides", sa.Column("purchase_currency", sa.String(length=8), nullable=True))
    op.add_column(
        "product_overrides",
        sa.Column("default_quote_unit_price", sa.Numeric(14, 4), nullable=True),
    )
    op.add_column("product_overrides", sa.Column("moq_remark", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_overrides", "moq_remark")
    op.drop_column("product_overrides", "default_quote_unit_price")
    op.drop_column("product_overrides", "purchase_currency")
    op.drop_column("product_overrides", "default_purchase_unit_price")
    op.drop_column("product_overrides", "default_factory")
    op.drop_column("product_overrides", "category")
