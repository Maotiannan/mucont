from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa

revision: str = "20260527_0025"
down_revision: str | None = "20260527_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "factory_profiles" not in tables:
        _create_factory_profiles()
    if "factory_profile_attachments" not in tables:
        _create_factory_profile_attachments()
    if "external_api_credentials" not in tables:
        _create_external_api_credentials()
    _ensure_indexes(inspector)


def downgrade() -> None:
    pass


def _create_factory_profiles() -> None:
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


def _create_factory_profile_attachments() -> None:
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


def _create_external_api_credentials() -> None:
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


def _ensure_indexes(inspector: sa.Inspector) -> None:
    _ensure_table_indexes(
        inspector,
        "factory_profiles",
        [
            ("ix_factory_profiles_short_name", ["short_name"]),
            ("ix_factory_profiles_status", ["status"]),
            ("ix_factory_profiles_created_at", ["created_at"]),
            ("ix_factory_profiles_updated_at", ["updated_at"]),
        ],
    )
    _ensure_table_indexes(
        inspector,
        "factory_profile_attachments",
        [
            ("ix_factory_profile_attachments_factory_profile_id", ["factory_profile_id"]),
            ("ix_factory_profile_attachments_storage_object_id", ["storage_object_id"]),
            ("ix_factory_profile_attachments_storage_path", ["storage_path"]),
            ("ix_factory_profile_attachments_created_at", ["created_at"]),
            ("ix_factory_profile_attachments_deleted_at", ["deleted_at"]),
        ],
    )
    _ensure_table_indexes(
        inspector,
        "external_api_credentials",
        [
            ("ix_external_api_credentials_name", ["name"]),
            ("ix_external_api_credentials_token_hash", ["token_hash"]),
            ("ix_external_api_credentials_token_prefix", ["token_prefix"]),
            ("ix_external_api_credentials_status", ["status"]),
            ("ix_external_api_credentials_last_used_at", ["last_used_at"]),
            ("ix_external_api_credentials_created_at", ["created_at"]),
            ("ix_external_api_credentials_disabled_at", ["disabled_at"]),
        ],
    )


def _ensure_table_indexes(inspector: sa.Inspector, table_name: str, indexes: list[tuple[str, list[str]]]) -> None:
    existing = {index["name"] for index in inspector.get_indexes(table_name)}
    for index_name, columns in indexes:
        if index_name not in existing:
            op.create_index(index_name, table_name, columns)


def _offline_upgrade() -> None:
    op.execute(
        """
CREATE TABLE IF NOT EXISTS factory_profiles (
    id VARCHAR(36) NOT NULL,
    short_name VARCHAR(255) NOT NULL,
    aliases JSON NOT NULL,
    invoice_product_name TEXT,
    invoice_address TEXT,
    invoice_unit TEXT,
    category_tags JSON NOT NULL,
    remark TEXT,
    status VARCHAR(32) NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (id)
)
"""
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profiles_short_name ON factory_profiles (short_name)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profiles_status ON factory_profiles (status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profiles_created_at ON factory_profiles (created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profiles_updated_at ON factory_profiles (updated_at)")

    op.execute(
        """
CREATE TABLE IF NOT EXISTS factory_profile_attachments (
    id VARCHAR(36) NOT NULL,
    factory_profile_id VARCHAR(36) NOT NULL,
    storage_object_id VARCHAR(36) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    storage_path VARCHAR(512) NOT NULL,
    content_type VARCHAR(128),
    file_size INTEGER NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    deleted_at VARCHAR(64),
    PRIMARY KEY (id),
    FOREIGN KEY(factory_profile_id) REFERENCES factory_profiles (id),
    FOREIGN KEY(storage_object_id) REFERENCES storage_objects (id)
)
"""
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_factory_profile_attachments_factory_profile_id ON factory_profile_attachments (factory_profile_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_factory_profile_attachments_storage_object_id ON factory_profile_attachments (storage_object_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_factory_profile_attachments_storage_path ON factory_profile_attachments (storage_path)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profile_attachments_created_at ON factory_profile_attachments (created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_factory_profile_attachments_deleted_at ON factory_profile_attachments (deleted_at)")

    op.execute(
        """
CREATE TABLE IF NOT EXISTS external_api_credentials (
    id VARCHAR(36) NOT NULL,
    name VARCHAR(255) NOT NULL,
    token_hash VARCHAR(128) NOT NULL,
    token_prefix VARCHAR(32) NOT NULL,
    scopes JSON NOT NULL,
    status VARCHAR(32) NOT NULL,
    last_used_at VARCHAR(64),
    created_at VARCHAR(64) NOT NULL,
    disabled_at VARCHAR(64),
    PRIMARY KEY (id),
    CONSTRAINT uq_external_api_credentials_token_hash UNIQUE (token_hash)
)
"""
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_name ON external_api_credentials (name)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_token_hash ON external_api_credentials (token_hash)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_token_prefix ON external_api_credentials (token_prefix)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_status ON external_api_credentials (status)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_last_used_at ON external_api_credentials (last_used_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_created_at ON external_api_credentials (created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_external_api_credentials_disabled_at ON external_api_credentials (disabled_at)")
