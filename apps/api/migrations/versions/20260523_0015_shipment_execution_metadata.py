from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260523_0015"
down_revision: str | None = "20260522_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("shipments", sa.Column("invoice_no", sa.String(length=128), nullable=True))
    op.add_column("shipments", sa.Column("total_freight", sa.Numeric(14, 2), nullable=True))
    op.add_column("shipments", sa.Column("freight_currency", sa.String(length=8), nullable=True))
    op.add_column("shipments", sa.Column("consignee", sa.Text(), nullable=True))
    op.create_index("ix_shipments_invoice_no", "shipments", ["invoice_no"])
    op.create_index("ix_shipments_freight_currency", "shipments", ["freight_currency"])


def downgrade() -> None:
    op.drop_index("ix_shipments_freight_currency", table_name="shipments")
    op.drop_index("ix_shipments_invoice_no", table_name="shipments")
    op.drop_column("shipments", "consignee")
    op.drop_column("shipments", "freight_currency")
    op.drop_column("shipments", "total_freight")
    op.drop_column("shipments", "invoice_no")
