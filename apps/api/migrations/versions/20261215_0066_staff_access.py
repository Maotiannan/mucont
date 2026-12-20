"""Keep management ownership separate from immutable actor and document facts."""

import sqlalchemy as sa
from alembic import op

revision = "20261215_0066"
down_revision = "20261111_0065"
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table("shipment_allocations") as batch:
        batch.alter_column("customer_id", existing_type=sa.String(36), nullable=True)
    op.create_table(
        "staff_sessions",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("secret", sa.String(1024), nullable=False),
        sa.Column("user_id", sa.String(64)),
        sa.Column("session_version", sa.Integer()),
        sa.Column("expires_at", sa.Integer(), nullable=False, index=True),
    )
    op.create_table(
        "business_ownership",
        sa.Column("kind", sa.String(64), primary_key=True),
        sa.Column("object_id", sa.String(128), primary_key=True),
        sa.Column(
            "owner_id", sa.String(36), sa.ForeignKey("accounts.id"), index=True, nullable=False
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    op.create_table(
        "staff_grants",
        sa.Column("kind", sa.String(64), primary_key=True),
        sa.Column("object_id", sa.String(128), primary_key=True),
        sa.Column("recipient", sa.String(64), primary_key=True),
        sa.Column("granted_by", sa.String(36), sa.ForeignKey("accounts.id"), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM business_ownership LIMIT 1")):
        raise RuntimeError(
            "Ownership is active. Restore a compatible application, never legacy authentication."
        )
    with op.batch_alter_table("shipment_allocations") as batch:
        batch.alter_column("customer_id", existing_type=sa.String(36), nullable=False)
    for table in ("staff_grants", "business_ownership", "staff_sessions"):
        op.drop_table(table)
