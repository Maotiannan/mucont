from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260527_0024"
down_revision: str | None = "20260527_0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "factory_profiles",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("short_name", sa.String(length=255), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("invoice_product_name", sa.Text(), nullable=True),
        sa.Column("invoice_address", sa.Text(), nullable=True),
        sa.Column("invoice_unit", sa.Text(), nullable=True),
        sa.Column("category_tags", sa.JSON(), nullable=False),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_factory_profiles_short_name", "factory_profiles", ["short_name"])
    op.create_index("ix_factory_profiles_status", "factory_profiles", ["status"])
    op.create_index("ix_factory_profiles_created_at", "factory_profiles", ["created_at"])
    op.create_index("ix_factory_profiles_updated_at", "factory_profiles", ["updated_at"])

    op.create_table(
        "factory_profile_attachments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("factory_profile_id", sa.String(length=36), nullable=False),
        sa.Column("storage_object_id", sa.String(length=36), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("deleted_at", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["factory_profile_id"], ["factory_profiles.id"]),
        sa.ForeignKeyConstraint(["storage_object_id"], ["storage_objects.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_factory_profile_attachments_factory_profile_id", "factory_profile_attachments", ["factory_profile_id"])
    op.create_index("ix_factory_profile_attachments_storage_object_id", "factory_profile_attachments", ["storage_object_id"])
    op.create_index("ix_factory_profile_attachments_storage_path", "factory_profile_attachments", ["storage_path"])
    op.create_index("ix_factory_profile_attachments_created_at", "factory_profile_attachments", ["created_at"])
    op.create_index("ix_factory_profile_attachments_deleted_at", "factory_profile_attachments", ["deleted_at"])

    op.create_table(
        "external_api_credentials",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("token_prefix", sa.String(length=32), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("last_used_at", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.String(length=64), nullable=False),
        sa.Column("disabled_at", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_external_api_credentials_token_hash"),
    )
    op.create_index("ix_external_api_credentials_name", "external_api_credentials", ["name"])
    op.create_index("ix_external_api_credentials_token_hash", "external_api_credentials", ["token_hash"])
    op.create_index("ix_external_api_credentials_token_prefix", "external_api_credentials", ["token_prefix"])
    op.create_index("ix_external_api_credentials_status", "external_api_credentials", ["status"])
    op.create_index("ix_external_api_credentials_last_used_at", "external_api_credentials", ["last_used_at"])
    op.create_index("ix_external_api_credentials_created_at", "external_api_credentials", ["created_at"])
    op.create_index("ix_external_api_credentials_disabled_at", "external_api_credentials", ["disabled_at"])


def downgrade() -> None:
    op.drop_index("ix_external_api_credentials_disabled_at", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_created_at", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_last_used_at", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_status", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_token_prefix", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_token_hash", table_name="external_api_credentials")
    op.drop_index("ix_external_api_credentials_name", table_name="external_api_credentials")
    op.drop_table("external_api_credentials")

    op.drop_index("ix_factory_profile_attachments_deleted_at", table_name="factory_profile_attachments")
    op.drop_index("ix_factory_profile_attachments_created_at", table_name="factory_profile_attachments")
    op.drop_index("ix_factory_profile_attachments_storage_path", table_name="factory_profile_attachments")
    op.drop_index("ix_factory_profile_attachments_storage_object_id", table_name="factory_profile_attachments")
    op.drop_index("ix_factory_profile_attachments_factory_profile_id", table_name="factory_profile_attachments")
    op.drop_table("factory_profile_attachments")

    op.drop_index("ix_factory_profiles_updated_at", table_name="factory_profiles")
    op.drop_index("ix_factory_profiles_created_at", table_name="factory_profiles")
    op.drop_index("ix_factory_profiles_status", table_name="factory_profiles")
    op.drop_index("ix_factory_profiles_short_name", table_name="factory_profiles")
    op.drop_table("factory_profiles")
