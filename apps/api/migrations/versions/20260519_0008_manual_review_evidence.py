from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260519_0008"
down_revision: str | None = "20260516_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "manual_review_evidence",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("gate_id", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=128), nullable=False),
        sa.Column("template_profile_id", sa.String(length=128), nullable=True),
        sa.Column("template_source", sa.String(length=256), nullable=True),
        sa.Column("preview_reference", sa.JSON(), nullable=False),
        sa.Column("adjustment_notes", sa.Text(), nullable=True),
        sa.Column("confirmed_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("confirmed_at", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["confirmed_by_account_id"], ["accounts.id"]),
    )
    for column in [
        "gate_id",
        "status",
        "object_type",
        "object_id",
        "template_profile_id",
        "confirmed_by_account_id",
        "confirmed_at",
        "created_at",
        "updated_at",
    ]:
        op.create_index(f"ix_manual_review_evidence_{column}", "manual_review_evidence", [column])


def downgrade() -> None:
    for column in [
        "updated_at",
        "created_at",
        "confirmed_at",
        "confirmed_by_account_id",
        "template_profile_id",
        "object_id",
        "object_type",
        "status",
        "gate_id",
    ]:
        op.drop_index(f"ix_manual_review_evidence_{column}", table_name="manual_review_evidence")
    op.drop_table("manual_review_evidence")
