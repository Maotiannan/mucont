"""Backfill shipment worklist source identity."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.orm import Session

from mu_contract_api.modules.shipments.worklist_identity import apply_worklist_identity_backfill


revision: str = "20260704_0043"
down_revision: str | None = "20260703_0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_offline_mode() -> bool:
    try:
        return context.is_offline_mode()
    except Exception:
        return False


def upgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.add_column(sa.Column("source_pi_sequence", sa.Integer(), nullable=True))
        batch_op.create_index(
            "ix_shipment_worklist_rows_source_pi_sequence",
            ["source_pi_sequence"],
        )

    if _is_offline_mode():
        return

    session = Session(bind=op.get_bind())
    try:
        apply_worklist_identity_backfill(session)
    finally:
        session.close()


def downgrade() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.drop_index("ix_shipment_worklist_rows_source_pi_sequence")
        batch_op.drop_column("source_pi_sequence")
