from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260524_0019"
down_revision: str | None = "20260524_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("outer_length", sa.Numeric(12, 4), nullable=False, server_default="0"),
    )
    op.add_column(
        "products",
        sa.Column("outer_width", sa.Numeric(12, 4), nullable=False, server_default="0"),
    )
    op.add_column(
        "products",
        sa.Column("outer_height", sa.Numeric(12, 4), nullable=False, server_default="0"),
    )
    op.add_column("product_overrides", sa.Column("outer_length", sa.Numeric(12, 4), nullable=True))
    op.add_column("product_overrides", sa.Column("outer_width", sa.Numeric(12, 4), nullable=True))
    op.add_column("product_overrides", sa.Column("outer_height", sa.Numeric(12, 4), nullable=True))
    op.create_table(
        "exchange_rate_records",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("pair", sa.String(length=16), nullable=False),
        sa.Column("beijing_date", sa.String(length=10), nullable=False),
        sa.Column("rate", sa.Numeric(18, 6), nullable=False),
        sa.Column("source", sa.String(length=128), nullable=False),
        sa.Column("manual", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("fetched_at", sa.String(length=64), nullable=False),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.ForeignKeyConstraint(["updated_by_account_id"], ["accounts.id"]),
        sa.UniqueConstraint("pair", "beijing_date", name="uq_exchange_rate_records_pair_date"),
    )
    op.create_index("ix_exchange_rate_records_pair", "exchange_rate_records", ["pair"])
    op.create_index("ix_exchange_rate_records_beijing_date", "exchange_rate_records", ["beijing_date"])


def downgrade() -> None:
    op.drop_index("ix_exchange_rate_records_beijing_date", table_name="exchange_rate_records")
    op.drop_index("ix_exchange_rate_records_pair", table_name="exchange_rate_records")
    op.drop_table("exchange_rate_records")
    op.drop_column("product_overrides", "outer_height")
    op.drop_column("product_overrides", "outer_width")
    op.drop_column("product_overrides", "outer_length")
    op.drop_column("products", "outer_height")
    op.drop_column("products", "outer_width")
    op.drop_column("products", "outer_length")
