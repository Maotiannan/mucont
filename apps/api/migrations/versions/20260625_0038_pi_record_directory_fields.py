from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260625_0038"
down_revision: str | None = "20260625_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("business_pi_records", sa.Column("purchase_contract_no", sa.String(length=255), nullable=True))
    op.add_column("business_pi_records", sa.Column("remark", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("business_pi_records", "remark")
    op.drop_column("business_pi_records", "purchase_contract_no")
