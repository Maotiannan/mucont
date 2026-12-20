"""Add product-level contract attachment requirements."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260602_0029"
down_revision: str | None = "20260602_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_attachment_defaults")}
    if "product_requirements" not in columns:
        op.add_column(
            "product_attachment_defaults",
            sa.Column("product_requirements", sa.JSON(), nullable=False, server_default="[]"),
        )


def downgrade() -> None:
    if context.is_offline_mode():
        _offline_downgrade()
        return

    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("product_attachment_defaults")}
    if "product_requirements" in columns:
        op.drop_column("product_attachment_defaults", "product_requirements")


def _offline_upgrade() -> None:
    op.execute("ALTER TABLE product_attachment_defaults ADD COLUMN IF NOT EXISTS product_requirements JSON DEFAULT '[]' NOT NULL")


def _offline_downgrade() -> None:
    op.execute("ALTER TABLE product_attachment_defaults DROP COLUMN IF EXISTS product_requirements")
