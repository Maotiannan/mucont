from collections.abc import Sequence

from alembic import op

revision: str = "20260522_0013"
down_revision: str | None = "20260522_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE products SET is_active = false "
        "WHERE id IN ('prod-1', 'product-demo-1') "
        "OR source_record_id IN ('source-prod-1') "
        "OR item_no LIKE 'SMOKE-%'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE products SET is_active = true "
        "WHERE id IN ('prod-1', 'product-demo-1') "
        "OR source_record_id IN ('source-prod-1') "
        "OR item_no LIKE 'SMOKE-%'"
    )
