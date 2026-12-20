"""Add editable English specification for product overrides."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260604_0030"
down_revision: str | None = "20260602_0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    if "english_specification" not in columns:
        op.add_column("product_overrides", sa.Column("english_specification", sa.Text(), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode():
        _offline_downgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    if "english_specification" in columns:
        op.drop_column("product_overrides", "english_specification")


def _offline_upgrade() -> None:
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS english_specification TEXT")


def _offline_downgrade() -> None:
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS english_specification")
