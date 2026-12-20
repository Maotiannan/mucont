from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column(
            "account_kind",
            sa.Enum("INTERNAL", "CUSTOMER", "SERVICE", name="account_kind", native_enum=False),
            nullable=False,
        ),
        sa.Column(
            "internal_role",
            sa.Enum(
                "ROOT_ADMIN",
                "BRANCH_ADMIN",
                "SALES",
                "INTERNAL_USER",
                name="internal_role",
                native_enum=False,
            ),
            nullable=True,
        ),
        sa.Column(
            "customer_role",
            sa.Enum(
                "CUSTOMER_OWNER",
                "CUSTOMER_MEMBER",
                name="customer_role",
                native_enum=False,
            ),
            nullable=True,
        ),
        sa.Column("hierarchy_level", sa.Integer(), nullable=True),
        sa.Column("parent_id", sa.String(length=36), nullable=True),
        sa.Column("muledger_user_id", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["parent_id"], ["accounts.id"]),
    )
    op.create_index("ix_accounts_email", "accounts", ["email"], unique=True)
    op.create_index("ix_accounts_account_kind", "accounts", ["account_kind"], unique=False)
    op.create_index("ix_accounts_hierarchy_level", "accounts", ["hierarchy_level"], unique=False)
    op.create_index("ix_accounts_parent_id", "accounts", ["parent_id"], unique=False)
    op.create_index("ix_accounts_muledger_user_id", "accounts", ["muledger_user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_accounts_muledger_user_id", table_name="accounts")
    op.drop_index("ix_accounts_parent_id", table_name="accounts")
    op.drop_index("ix_accounts_hierarchy_level", table_name="accounts")
    op.drop_index("ix_accounts_account_kind", table_name="accounts")
    op.drop_index("ix_accounts_email", table_name="accounts")
    op.drop_table("accounts")
