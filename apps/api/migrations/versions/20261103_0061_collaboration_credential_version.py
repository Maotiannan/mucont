"""Versioned operator credential management, no business data backfill."""

from alembic import op
import sqlalchemy as sa

revision = "20261103_0061"
down_revision = "20261103_0060"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "collaboration_credentials",
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade():
    op.drop_column("collaboration_credentials", "row_version")
