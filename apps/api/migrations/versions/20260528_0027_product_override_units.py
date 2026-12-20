"""Add product override unit fields."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260528_0027"
down_revision: str | None = "20260527_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    _ensure_column(columns, "purchase_unit", sa.Column("purchase_unit", sa.String(length=32), nullable=True))
    _ensure_column(columns, "english_unit", sa.Column("english_unit", sa.String(length=32), nullable=True))


def downgrade() -> None:
    if context.is_offline_mode():
        _offline_downgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    for column_name in ["english_unit", "purchase_unit"]:
        if column_name in columns:
            op.drop_column("product_overrides", column_name)


def _ensure_column(existing_columns: set[str], column_name: str, column: sa.Column) -> None:
    if column_name in existing_columns:
        return
    op.add_column("product_overrides", column)
    existing_columns.add(column_name)


def _offline_upgrade() -> None:
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS purchase_unit VARCHAR(32)")
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS english_unit VARCHAR(32)")


def _offline_downgrade() -> None:
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS english_unit")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS purchase_unit")
