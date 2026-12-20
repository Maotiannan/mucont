"""Add contract graphic assets and attachment templates."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import context, op
import sqlalchemy as sa


revision: str = "20260602_0028"
down_revision: str | None = "20260528_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if context.is_offline_mode():
        _offline_upgrade()
        return

    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "contract_graphic_assets" not in tables:
        op.create_table(
            "contract_graphic_assets",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("reference_name", sa.String(length=128), nullable=False),
            sa.Column("display_name", sa.String(length=255), nullable=False),
            sa.Column("asset_type", sa.String(length=32), nullable=False),
            sa.Column("categories", sa.JSON(), nullable=False),
            sa.Column("product_ids", sa.JSON(), nullable=False),
            sa.Column("item_nos", sa.JSON(), nullable=False),
            sa.Column("customer_keys", sa.JSON(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("active_version_id", sa.String(length=36), nullable=True),
            sa.Column("created_at", sa.String(length=64), nullable=False),
            sa.Column("updated_at", sa.String(length=64), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_contract_graphic_assets_reference_name",
            "contract_graphic_assets",
            ["reference_name"],
            unique=True,
        )
        op.create_index("ix_contract_graphic_assets_asset_type", "contract_graphic_assets", ["asset_type"])
        op.create_index("ix_contract_graphic_assets_is_active", "contract_graphic_assets", ["is_active"])
        op.create_index(
            "ix_contract_graphic_assets_active_version_id",
            "contract_graphic_assets",
            ["active_version_id"],
        )
        op.create_index("ix_contract_graphic_assets_created_at", "contract_graphic_assets", ["created_at"])
        op.create_index("ix_contract_graphic_assets_updated_at", "contract_graphic_assets", ["updated_at"])

    if "contract_graphic_asset_versions" not in tables:
        op.create_table(
            "contract_graphic_asset_versions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("asset_id", sa.String(length=36), nullable=False),
            sa.Column("version_no", sa.Integer(), nullable=False),
            sa.Column("file_name", sa.String(length=255), nullable=False),
            sa.Column("content_type", sa.String(length=128), nullable=False),
            sa.Column("original_storage_path", sa.String(length=512), nullable=False),
            sa.Column("preview_storage_path", sa.String(length=512), nullable=False),
            sa.Column("file_size", sa.Integer(), nullable=False),
            sa.Column("file_hash", sa.String(length=128), nullable=False),
            sa.Column("conversion_status", sa.String(length=32), nullable=False),
            sa.Column("created_at", sa.String(length=64), nullable=False),
            sa.ForeignKeyConstraint(["asset_id"], ["contract_graphic_assets.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "asset_id",
                "version_no",
                name="uq_contract_graphic_asset_versions_asset_version",
            ),
        )
        op.create_index("ix_contract_graphic_asset_versions_asset_id", "contract_graphic_asset_versions", ["asset_id"])
        op.create_index("ix_contract_graphic_asset_versions_file_hash", "contract_graphic_asset_versions", ["file_hash"])
        op.create_index(
            "ix_contract_graphic_asset_versions_conversion_status",
            "contract_graphic_asset_versions",
            ["conversion_status"],
        )
        op.create_index(
            "ix_contract_graphic_asset_versions_created_at",
            "contract_graphic_asset_versions",
            ["created_at"],
        )

    if "contract_attachment_templates" not in tables:
        op.create_table(
            "contract_attachment_templates",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("scope", sa.String(length=32), nullable=False),
            sa.Column("customer_key", sa.String(length=255), nullable=True),
            sa.Column("product_id", sa.String(length=36), nullable=True),
            sa.Column("category", sa.String(length=128), nullable=False),
            sa.Column("delivery_place", sa.Text(), nullable=True),
            sa.Column("color_quantity_note", sa.Text(), nullable=True),
            sa.Column("show_color_quantity_note", sa.Boolean(), nullable=False),
            sa.Column("packing_text", sa.Text(), nullable=True),
            sa.Column("quality_text", sa.Text(), nullable=True),
            sa.Column("other_requirements_text", sa.Text(), nullable=True),
            sa.Column("side_mark_text", sa.Text(), nullable=True),
            sa.Column("customer_exclusive", sa.Boolean(), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("updated_at", sa.String(length=64), nullable=False),
            sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "scope",
                "customer_key",
                "product_id",
                "category",
                name="uq_contract_attachment_templates_scope",
            ),
        )
        op.create_index("ix_contract_attachment_templates_scope", "contract_attachment_templates", ["scope"])
        op.create_index(
            "ix_contract_attachment_templates_customer_key",
            "contract_attachment_templates",
            ["customer_key"],
        )
        op.create_index("ix_contract_attachment_templates_product_id", "contract_attachment_templates", ["product_id"])
        op.create_index("ix_contract_attachment_templates_category", "contract_attachment_templates", ["category"])
        op.create_index(
            "ix_contract_attachment_templates_customer_exclusive",
            "contract_attachment_templates",
            ["customer_exclusive"],
        )
        op.create_index("ix_contract_attachment_templates_is_active", "contract_attachment_templates", ["is_active"])
        op.create_index("ix_contract_attachment_templates_updated_at", "contract_attachment_templates", ["updated_at"])


def downgrade() -> None:
    if context.is_offline_mode():
        _offline_downgrade()
        return

    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for table_name in [
        "contract_attachment_templates",
        "contract_graphic_asset_versions",
        "contract_graphic_assets",
    ]:
        if table_name in tables:
            op.drop_table(table_name)


def _offline_upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS contract_graphic_assets (
            id VARCHAR(36) PRIMARY KEY,
            reference_name VARCHAR(128) NOT NULL UNIQUE,
            display_name VARCHAR(255) NOT NULL,
            asset_type VARCHAR(32) NOT NULL,
            categories JSON NOT NULL,
            product_ids JSON NOT NULL,
            item_nos JSON NOT NULL,
            customer_keys JSON NOT NULL,
            is_active BOOLEAN NOT NULL,
            notes TEXT,
            active_version_id VARCHAR(36),
            created_at VARCHAR(64) NOT NULL,
            updated_at VARCHAR(64) NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS contract_graphic_asset_versions (
            id VARCHAR(36) PRIMARY KEY,
            asset_id VARCHAR(36) NOT NULL REFERENCES contract_graphic_assets(id),
            version_no INTEGER NOT NULL,
            file_name VARCHAR(255) NOT NULL,
            content_type VARCHAR(128) NOT NULL,
            original_storage_path VARCHAR(512) NOT NULL,
            preview_storage_path VARCHAR(512) NOT NULL,
            file_size INTEGER NOT NULL,
            file_hash VARCHAR(128) NOT NULL,
            conversion_status VARCHAR(32) NOT NULL,
            created_at VARCHAR(64) NOT NULL,
            UNIQUE(asset_id, version_no)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS contract_attachment_templates (
            id VARCHAR(36) PRIMARY KEY,
            scope VARCHAR(32) NOT NULL,
            customer_key VARCHAR(255),
            product_id VARCHAR(36) REFERENCES products(id),
            category VARCHAR(128) NOT NULL,
            delivery_place TEXT,
            color_quantity_note TEXT,
            show_color_quantity_note BOOLEAN NOT NULL,
            packing_text TEXT,
            quality_text TEXT,
            other_requirements_text TEXT,
            side_mark_text TEXT,
            customer_exclusive BOOLEAN NOT NULL,
            is_active BOOLEAN NOT NULL,
            updated_at VARCHAR(64) NOT NULL,
            UNIQUE(scope, customer_key, product_id, category)
        )
        """
    )


def _offline_downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS contract_attachment_templates")
    op.execute("DROP TABLE IF EXISTS contract_graphic_asset_versions")
    op.execute("DROP TABLE IF EXISTS contract_graphic_assets")
