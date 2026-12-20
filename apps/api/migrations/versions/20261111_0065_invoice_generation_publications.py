"""Add immutable invoice-generation snapshots and transactional delivery intents."""
from alembic import op
import sqlalchemy as sa

revision = "20261111_0065"
down_revision = "20261104_0064"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("invoice_generation_publications",
        sa.Column("generation_id", sa.String(128), primary_key=True),
        sa.Column("invoice_batch_id", sa.String(128), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("publication_sequence", sa.Integer()),
        sa.Column("cursor_position", sa.BigInteger(), unique=True),
        sa.Column("input_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON()),
        sa.Column("payload_sha256", sa.String(64)),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_state", sa.String(32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("lease_token", sa.String(64)),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(128)),
        sa.Column("receipt", sa.JSON()),
        sa.Column("delivered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("invoice_batch_id", "publication_sequence", name="uq_invoice_publication_sequence"))
    op.create_index("ix_invoice_generation_publications_invoice_batch_id", "invoice_generation_publications", ["invoice_batch_id"])
    op.create_index("ix_invoice_publication_due", "invoice_generation_publications", ["delivery_state", "next_attempt_at"])
    op.create_index("ix_invoice_publication_latest", "invoice_generation_publications", ["invoice_batch_id", "created_at", "generation_id"])


def downgrade():
    # Production rollback keeps this table and its delivery receipts; never downgrade a live integration.
    op.drop_table("invoice_generation_publications")
