from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260524_0018"
down_revision: str | None = "20260523_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("product_overrides", sa.Column("english_packing", sa.Text(), nullable=True))
    op.create_table(
        "product_customer_quote_prices",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("customer_key", sa.String(length=255), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="USD"),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.UniqueConstraint("product_id", "customer_key", name="uq_product_customer_quote_prices_product_customer"),
    )
    op.create_index(
        "ix_product_customer_quote_prices_product_id",
        "product_customer_quote_prices",
        ["product_id"],
    )
    op.create_index(
        "ix_product_customer_quote_prices_customer_key",
        "product_customer_quote_prices",
        ["customer_key"],
    )
    op.create_index(
        "ix_product_customer_quote_prices_updated_at",
        "product_customer_quote_prices",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_product_customer_quote_prices_updated_at", table_name="product_customer_quote_prices")
    op.drop_index("ix_product_customer_quote_prices_customer_key", table_name="product_customer_quote_prices")
    op.drop_index("ix_product_customer_quote_prices_product_id", table_name="product_customer_quote_prices")
    op.drop_table("product_customer_quote_prices")
    op.drop_column("product_overrides", "english_packing")
