from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260522_0012"
down_revision: str | None = "20260521_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE products SET is_active = false "
        "WHERE id = 'prod-1' AND source_record_id = 'source-prod-1'"
    )
    op.create_table(
        "business_workflow_runs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("workflow_kind", sa.String(length=64), nullable=False),
        sa.Column("business_key", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("generated_files", sa.JSON(), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    for column in ["workflow_kind", "business_key", "status", "created_by_account_id", "created_at", "updated_at"]:
        op.create_index(f"ix_business_workflow_runs_{column}", "business_workflow_runs", [column])


def downgrade() -> None:
    for column in ["updated_at", "created_at", "created_by_account_id", "status", "business_key", "workflow_kind"]:
        op.drop_index(f"ix_business_workflow_runs_{column}", table_name="business_workflow_runs")
    op.drop_table("business_workflow_runs")
