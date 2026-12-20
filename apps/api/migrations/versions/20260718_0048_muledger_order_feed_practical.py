"""Add the practical MULEDGER order projection and event feed."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260718_0048"
down_revision: str | None = "20260714_0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "muledger_order_projections",
        sa.Column("source_pi_id", sa.String(length=64), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("order_no", sa.String(length=191), nullable=False),
        sa.Column("pi_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("official_amount", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("official_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("official_generation_run_id", sa.String(length=64), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("source_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_cursor", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("source_pi_id"),
    )
    op.create_index(
        "ix_muledger_order_projections_order_no",
        "muledger_order_projections",
        ["order_no"],
    )
    op.create_index(
        "ix_muledger_order_projections_last_event_cursor",
        "muledger_order_projections",
        ["last_event_cursor"],
    )

    op.create_table(
        "muledger_order_events",
        sa.Column(
            "cursor",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            sa.Identity(always=False),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("event_id", sa.String(length=36), nullable=False),
        sa.Column("source_pi_id", sa.String(length=64), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cursor"),
        sa.UniqueConstraint("event_id", name="uq_muledger_order_events_event_id"),
    )
    op.create_index(
        "ix_muledger_order_events_source_pi_id",
        "muledger_order_events",
        ["source_pi_id"],
    )
    op.create_index(
        "ix_muledger_order_events_cursor",
        "muledger_order_events",
        ["cursor"],
    )


def downgrade() -> None:
    op.drop_table("muledger_order_events")
    op.drop_table("muledger_order_projections")
