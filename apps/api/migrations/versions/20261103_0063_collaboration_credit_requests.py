"""Recoverable explicit insurance writeback; no business backfill."""

from alembic import op
import sqlalchemy as sa

revision = "20261103_0063"
down_revision = "20261103_0062"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "collaboration_credit_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("invoice_batch_id", sa.String(36), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("source_result", sa.JSON()),
        sa.Column("result", sa.JSON()),
        sa.Column("created_at", sa.String(64), nullable=False),
        sa.UniqueConstraint("actor_id", "request_id", name="uq_collaboration_credit_request"),
    )
    op.create_index(
        "ix_collaboration_credit_requests_invoice_batch_id",
        "collaboration_credit_requests",
        ["invoice_batch_id"],
    )


def downgrade():
    op.drop_table("collaboration_credit_requests")
