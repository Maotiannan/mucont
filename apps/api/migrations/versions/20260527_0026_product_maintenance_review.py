"""Add product maintenance review fields."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260527_0026"
down_revision: str | None = "20260527_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    _ensure_column(
        columns,
        "maintenance_status",
        sa.Column("maintenance_status", sa.String(length=32), nullable=False, server_default="draft"),
    )
    _ensure_column(columns, "maintenance_note", sa.Column("maintenance_note", sa.Text(), nullable=True))
    _ensure_column(
        columns,
        "maintenance_updated_at",
        sa.Column("maintenance_updated_at", sa.String(length=64), nullable=True),
    )
    _ensure_column(
        columns,
        "maintenance_reviewed_at",
        sa.Column("maintenance_reviewed_at", sa.String(length=64), nullable=True),
    )
    _ensure_column(
        columns,
        "maintenance_reviewed_by_account_id",
        sa.Column("maintenance_reviewed_by_account_id", sa.String(length=64), nullable=True),
    )
    _ensure_indexes(inspector)


def downgrade() -> None:
    if context.is_offline_mode():
        _offline_downgrade()
        return

    inspector = sa.inspect(op.get_bind())
    index_names = {index["name"] for index in inspector.get_indexes("product_overrides")}
    for index_name in [
        "ix_product_overrides_maintenance_reviewed_by_account_id",
        "ix_product_overrides_maintenance_reviewed_at",
        "ix_product_overrides_maintenance_updated_at",
        "ix_product_overrides_maintenance_status",
    ]:
        if index_name in index_names:
            op.drop_index(index_name, table_name="product_overrides")

    columns = {column["name"] for column in inspector.get_columns("product_overrides")}
    for column_name in [
        "maintenance_reviewed_by_account_id",
        "maintenance_reviewed_at",
        "maintenance_updated_at",
        "maintenance_note",
        "maintenance_status",
    ]:
        if column_name in columns:
            op.drop_column("product_overrides", column_name)


def _ensure_column(existing_columns: set[str], column_name: str, column: sa.Column) -> None:
    if column_name in existing_columns:
        return
    op.add_column("product_overrides", column)
    existing_columns.add(column_name)


def _ensure_indexes(inspector: sa.Inspector) -> None:
    existing = {index["name"] for index in inspector.get_indexes("product_overrides")}
    for index_name, columns in [
        ("ix_product_overrides_maintenance_status", ["maintenance_status"]),
        ("ix_product_overrides_maintenance_updated_at", ["maintenance_updated_at"]),
        ("ix_product_overrides_maintenance_reviewed_at", ["maintenance_reviewed_at"]),
        ("ix_product_overrides_maintenance_reviewed_by_account_id", ["maintenance_reviewed_by_account_id"]),
    ]:
        if index_name not in existing:
            op.create_index(index_name, "product_overrides", columns)


def _offline_upgrade() -> None:
    op.execute(
        "ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS "
        "maintenance_status VARCHAR(32) NOT NULL DEFAULT 'draft'"
    )
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS maintenance_note TEXT")
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS maintenance_updated_at VARCHAR(64)")
    op.execute("ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS maintenance_reviewed_at VARCHAR(64)")
    op.execute(
        "ALTER TABLE product_overrides ADD COLUMN IF NOT EXISTS "
        "maintenance_reviewed_by_account_id VARCHAR(64)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_overrides_maintenance_status "
        "ON product_overrides (maintenance_status)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_overrides_maintenance_updated_at "
        "ON product_overrides (maintenance_updated_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_overrides_maintenance_reviewed_at "
        "ON product_overrides (maintenance_reviewed_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_overrides_maintenance_reviewed_by_account_id "
        "ON product_overrides (maintenance_reviewed_by_account_id)"
    )


def _offline_downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_product_overrides_maintenance_reviewed_by_account_id")
    op.execute("DROP INDEX IF EXISTS ix_product_overrides_maintenance_reviewed_at")
    op.execute("DROP INDEX IF EXISTS ix_product_overrides_maintenance_updated_at")
    op.execute("DROP INDEX IF EXISTS ix_product_overrides_maintenance_status")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS maintenance_reviewed_by_account_id")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS maintenance_reviewed_at")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS maintenance_updated_at")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS maintenance_note")
    op.execute("ALTER TABLE product_overrides DROP COLUMN IF EXISTS maintenance_status")
