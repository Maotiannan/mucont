"""Independent integration credentials and explicit purchase factory identity.

No historical name matching or data backfill. Integration defaults to disabled.
"""

from alembic import op
import sqlalchemy as sa

revision = "20261103_0060"
down_revision = "20261102_0059"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "collaboration_credentials",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("service_id", sa.String(128), nullable=False),
        sa.Column("token_sha256", sa.String(64), nullable=False, unique=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("factory_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(64), nullable=False),
    )
    op.create_index(
        "ix_collaboration_credentials_service_id", "collaboration_credentials", ["service_id"]
    )
    op.create_table(
        "collaboration_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "credential_id",
            sa.String(36),
            sa.ForeignKey("collaboration_credentials.id"),
            nullable=False,
        ),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("resource_id", sa.String(36), nullable=False),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("actor", sa.JSON(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.String(64), nullable=False),
        sa.Column("completed_at", sa.String(64), nullable=True),
        sa.UniqueConstraint(
            "credential_id", "request_id", name="uq_collaboration_request_identity"
        ),
    )
    op.create_index(
        "ix_collaboration_requests_credential_id", "collaboration_requests", ["credential_id"]
    )
    op.create_index(
        "ix_collaboration_request_resource",
        "collaboration_requests",
        ["credential_id", "resource_id", "id"],
    )
    op.add_column(
        "purchase_order_lines", sa.Column("factory_profile_id", sa.String(36), nullable=True)
    )
    op.create_foreign_key(
        "fk_purchase_line_factory_profile",
        "purchase_order_lines",
        "factory_profiles",
        ["factory_profile_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_purchase_order_lines_factory_profile_id", "purchase_order_lines", ["factory_profile_id"]
    )


def downgrade():
    op.drop_index("ix_purchase_order_lines_factory_profile_id", table_name="purchase_order_lines")
    op.drop_constraint(
        "fk_purchase_line_factory_profile", "purchase_order_lines", type_="foreignkey"
    )
    op.drop_column("purchase_order_lines", "factory_profile_id")
    op.drop_table("collaboration_requests")
    op.drop_index("ix_collaboration_credentials_service_id", table_name="collaboration_credentials")
    op.drop_table("collaboration_credentials")
