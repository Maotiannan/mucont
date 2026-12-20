"""Add attachment purchase contract header toggle."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260707_0045"
down_revision: str | None = "20260706_0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("contract_attachment_category_defaults") as batch_op:
        batch_op.add_column(
            sa.Column(
                "show_purchase_contract_no_in_header",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("contract_attachment_category_defaults") as batch_op:
        batch_op.drop_column("show_purchase_contract_no_in_header")
