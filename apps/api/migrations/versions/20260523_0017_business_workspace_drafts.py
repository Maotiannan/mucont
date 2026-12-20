"""Persist business workflow workspace drafts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "20260523_0017"
down_revision = "20260523_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "business_workspace_drafts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("active_step", sa.String(length=64), nullable=False),
        sa.Column("draft_store", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["updated_by_account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key"),
    )
    op.create_index("ix_business_workspace_drafts_name", "business_workspace_drafts", ["name"])
    op.create_index("ix_business_workspace_drafts_scope_key", "business_workspace_drafts", ["scope_key"])
    op.create_index("ix_business_workspace_drafts_active_step", "business_workspace_drafts", ["active_step"])
    op.create_index("ix_business_workspace_drafts_status", "business_workspace_drafts", ["status"])
    op.create_index(
        "ix_business_workspace_drafts_updated_by_account_id",
        "business_workspace_drafts",
        ["updated_by_account_id"],
    )
    op.create_index("ix_business_workspace_drafts_created_at", "business_workspace_drafts", ["created_at"])
    op.create_index("ix_business_workspace_drafts_updated_at", "business_workspace_drafts", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_business_workspace_drafts_updated_at", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_created_at", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_updated_by_account_id", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_status", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_active_step", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_scope_key", table_name="business_workspace_drafts")
    op.drop_index("ix_business_workspace_drafts_name", table_name="business_workspace_drafts")
    op.drop_table("business_workspace_drafts")
