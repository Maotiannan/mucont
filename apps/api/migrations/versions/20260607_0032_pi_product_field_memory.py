"""Add per-product PI field memory (specification / unit / english_packing).

Lets a brand-new PI importing a product start from the last value saved in any
PI, without writing back to the product library / product_overrides.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260607_0032"
down_revision: str | None = "20260605_0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _create_memory_table()
        return
    inspector = sa.inspect(op.get_bind())
    if "pi_product_field_memory" not in set(inspector.get_table_names()):
        _create_memory_table()


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_table("pi_product_field_memory")
        return
    inspector = sa.inspect(op.get_bind())
    if "pi_product_field_memory" in set(inspector.get_table_names()):
        op.drop_table("pi_product_field_memory")


def _create_memory_table() -> None:
    op.create_table(
        "pi_product_field_memory",
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("specification", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(length=64), nullable=True),
        sa.Column("english_packing", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("product_id"),
    )
