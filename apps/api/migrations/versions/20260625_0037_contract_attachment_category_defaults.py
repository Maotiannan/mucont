from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260625_0037"
down_revision: str | None = "20260624_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract_attachment_category_defaults",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("category", sa.String(length=255), nullable=False),
        sa.Column("packing_text", sa.Text(), nullable=True),
        sa.Column("quality_text", sa.Text(), nullable=True),
        sa.Column("other_requirements", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("side_mark_text", sa.Text(), nullable=True),
        sa.Column("updated_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("category", name="uq_contract_attachment_category_defaults_category"),
    )
    op.create_index(
        "ix_contract_attachment_category_defaults_category",
        "contract_attachment_category_defaults",
        ["category"],
    )
    op.create_index(
        "ix_contract_attachment_category_defaults_updated_by_account_id",
        "contract_attachment_category_defaults",
        ["updated_by_account_id"],
    )
    op.create_index(
        "ix_contract_attachment_category_defaults_created_at",
        "contract_attachment_category_defaults",
        ["created_at"],
    )
    op.create_index(
        "ix_contract_attachment_category_defaults_updated_at",
        "contract_attachment_category_defaults",
        ["updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_contract_attachment_category_defaults_updated_at", table_name="contract_attachment_category_defaults")
    op.drop_index("ix_contract_attachment_category_defaults_created_at", table_name="contract_attachment_category_defaults")
    op.drop_index("ix_contract_attachment_category_defaults_updated_by_account_id", table_name="contract_attachment_category_defaults")
    op.drop_index("ix_contract_attachment_category_defaults_category", table_name="contract_attachment_category_defaults")
    op.drop_table("contract_attachment_category_defaults")
