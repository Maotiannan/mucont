from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260624_0036"
down_revision: str | None = "20260618_0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "shipment_worklist_rows",
        sa.Column(
            "estimated_gross_weight",
            sa.Numeric(14, 4),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "shipment_worklist_rows",
        sa.Column(
            "estimated_net_weight",
            sa.Numeric(14, 4),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    op.drop_column("shipment_worklist_rows", "estimated_net_weight")
    op.drop_column("shipment_worklist_rows", "estimated_gross_weight")
