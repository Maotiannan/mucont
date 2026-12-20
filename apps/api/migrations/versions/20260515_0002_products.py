from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0002"
down_revision: str | None = "20260515_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "product_import_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_name", sa.String(length=255), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PENDING", "COMPLETED", "FAILED", name="product_import_status", native_enum=False),
            nullable=False,
        ),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("added_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_product_import_runs_status", "product_import_runs", ["status"])

    op.create_table(
        "products",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_record_id", sa.String(length=64), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("customer_item_no", sa.String(length=128), nullable=True),
        sa.Column("customer_no", sa.String(length=64), nullable=True),
        sa.Column("customer_short_name", sa.String(length=128), nullable=True),
        sa.Column("english_name", sa.String(length=255), nullable=False),
        sa.Column("chinese_name", sa.String(length=255), nullable=True),
        sa.Column("packing", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("outer_capacity", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        sa.Column("outer_volume", sa.Numeric(12, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("outer_gross_weight", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        sa.Column("outer_net_weight", sa.Numeric(12, 4), nullable=False, server_default=sa.text("0")),
        sa.Column("raw_snapshot", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_products_source_record_id", "products", ["source_record_id"], unique=True)
    op.create_index("ix_products_item_no", "products", ["item_no"], unique=True)
    op.create_index("ix_products_customer_item_no", "products", ["customer_item_no"])
    op.create_index("ix_products_customer_no", "products", ["customer_no"])
    op.create_index("ix_products_customer_short_name", "products", ["customer_short_name"])

    op.create_table(
        "product_import_records",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("import_run_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=True),
        sa.Column("source_record_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("raw_snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["import_run_id"], ["product_import_runs.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_product_import_records_import_run_id", "product_import_records", ["import_run_id"])
    op.create_index("ix_product_import_records_product_id", "product_import_records", ["product_id"])
    op.create_index("ix_product_import_records_source_record_id", "product_import_records", ["source_record_id"])
    op.create_index("ix_product_import_records_status", "product_import_records", ["status"])

    op.create_table(
        "product_overrides",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("display_specification", sa.Text(), nullable=True),
        sa.Column("material", sa.String(length=255), nullable=True),
        sa.Column("packing", sa.Text(), nullable=True),
        sa.Column("outer_capacity", sa.Numeric(12, 4), nullable=True),
        sa.Column("outer_volume", sa.Numeric(12, 6), nullable=True),
        sa.Column("outer_gross_weight", sa.Numeric(12, 4), nullable=True),
        sa.Column("outer_net_weight", sa.Numeric(12, 4), nullable=True),
        sa.Column("visible_by_default", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_product_overrides_product_id", "product_overrides", ["product_id"], unique=True)

    op.create_table(
        "product_photos",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("source_record_id", sa.String(length=64), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_product_photos_product_id", "product_photos", ["product_id"])
    op.create_index("ix_product_photos_source_record_id", "product_photos", ["source_record_id"])
    op.create_index("ix_product_photos_item_no", "product_photos", ["item_no"])


def downgrade() -> None:
    op.drop_index("ix_product_photos_item_no", table_name="product_photos")
    op.drop_index("ix_product_photos_source_record_id", table_name="product_photos")
    op.drop_index("ix_product_photos_product_id", table_name="product_photos")
    op.drop_table("product_photos")

    op.drop_index("ix_product_overrides_product_id", table_name="product_overrides")
    op.drop_table("product_overrides")

    op.drop_index("ix_product_import_records_status", table_name="product_import_records")
    op.drop_index("ix_product_import_records_source_record_id", table_name="product_import_records")
    op.drop_index("ix_product_import_records_product_id", table_name="product_import_records")
    op.drop_index("ix_product_import_records_import_run_id", table_name="product_import_records")
    op.drop_table("product_import_records")

    op.drop_index("ix_products_customer_short_name", table_name="products")
    op.drop_index("ix_products_customer_no", table_name="products")
    op.drop_index("ix_products_customer_item_no", table_name="products")
    op.drop_index("ix_products_item_no", table_name="products")
    op.drop_index("ix_products_source_record_id", table_name="products")
    op.drop_table("products")

    op.drop_index("ix_product_import_runs_status", table_name="product_import_runs")
    op.drop_table("product_import_runs")
