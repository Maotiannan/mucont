from collections.abc import Sequence

from alembic import op

revision: str = "20260516_0007"
down_revision: str | None = "20260515_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_customer_freight_allocations_shipment_customer",
        "customer_freight_allocations",
        ["shipment_id", "customer_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_customer_freight_allocations_shipment_customer",
        "customer_freight_allocations",
        type_="unique",
    )
