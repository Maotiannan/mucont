"""Merge inbound-order and MULEDGER order-feed migration heads."""

from collections.abc import Sequence


revision: str = "20260719_0049"
down_revision: str | Sequence[str] | None = (
    "20260717_0048",
    "20260718_0048",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
