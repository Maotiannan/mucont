"""Key customer quote prices by PI line id."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260618_0035"
down_revision: str | None = "20260613_0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("product_customer_quote_prices") as batch_op:
        batch_op.add_column(sa.Column("pi_line_id", sa.String(length=128), nullable=True))
        batch_op.drop_constraint("uq_product_customer_quote_prices_product_customer", type_="unique")
        batch_op.create_unique_constraint("uq_product_customer_quote_prices_pi_line_id", ["pi_line_id"])
        batch_op.create_index("ix_product_customer_quote_prices_pi_line_id", ["pi_line_id"])
        batch_op.create_index("ix_product_customer_quote_prices_product_customer", ["product_id", "customer_key"])


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM product_customer_quote_prices
            WHERE id NOT IN (
                SELECT id
                FROM (
                    SELECT
                        id,
                        ROW_NUMBER() OVER (
                            PARTITION BY product_id, customer_key
                            ORDER BY updated_at DESC, id DESC
                        ) AS row_number
                    FROM product_customer_quote_prices
                ) ranked
                WHERE row_number = 1
            )
            """
        )
    )
    with op.batch_alter_table("product_customer_quote_prices") as batch_op:
        batch_op.drop_index("ix_product_customer_quote_prices_product_customer")
        batch_op.drop_index("ix_product_customer_quote_prices_pi_line_id")
        batch_op.drop_constraint("uq_product_customer_quote_prices_pi_line_id", type_="unique")
        batch_op.create_unique_constraint(
            "uq_product_customer_quote_prices_product_customer",
            ["product_id", "customer_key"],
        )
        batch_op.drop_column("pi_line_id")
