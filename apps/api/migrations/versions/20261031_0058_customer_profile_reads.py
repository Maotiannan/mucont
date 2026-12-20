"""Add immutable customer profile reads; existing IDs and data stay intact."""

import sqlalchemy as sa
from alembic import op

revision = "20261031_0058"
down_revision = "20261022_0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customer_profile_reads",
        sa.Column("id", sa.String(128), primary_key=True),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("target_kind", sa.String(32), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=False),
        sa.Column("target_revision", sa.JSON(), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("muledger_customer_id", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(64), nullable=False),
    )
    for column in ("target_id", "customer_id", "muledger_customer_id"):
        op.create_index(f"ix_customer_profile_reads_{column}", "customer_profile_reads", [column])


def downgrade() -> None:
    op.drop_table("customer_profile_reads")
