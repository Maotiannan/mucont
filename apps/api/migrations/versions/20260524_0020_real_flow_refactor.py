from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260524_0020"
down_revision: str | None = "20260524_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("product_overrides", sa.Column("pending_english_packing", sa.Text(), nullable=True))
    op.add_column("product_overrides", sa.Column("english_packing_confirmed", sa.Boolean(), nullable=True))
    op.add_column("product_overrides", sa.Column("chinese_name", sa.String(length=255), nullable=True))
    op.add_column("product_overrides", sa.Column("chinese_specification", sa.Text(), nullable=True))
    op.add_column("product_overrides", sa.Column("chinese_packing", sa.Text(), nullable=True))

    op.create_table(
        "product_attachment_defaults",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("customer_key", sa.String(length=255), nullable=True),
        sa.Column("delivery_place", sa.Text(), nullable=True),
        sa.Column("color_quantity_note", sa.Text(), nullable=True),
        sa.Column("show_color_quantity_note", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("packing_text", sa.Text(), nullable=True),
        sa.Column("packing_image_paths", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("quality_text", sa.Text(), nullable=True),
        sa.Column("other_requirements", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("mark_text", sa.Text(), nullable=True),
        sa.Column("mark_image_path", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.UniqueConstraint(
            "product_id",
            "customer_key",
            name="uq_product_attachment_defaults_product_customer",
        ),
    )
    op.create_index("ix_product_attachment_defaults_product_id", "product_attachment_defaults", ["product_id"])
    op.create_index("ix_product_attachment_defaults_customer_key", "product_attachment_defaults", ["customer_key"])
    op.create_index("ix_product_attachment_defaults_updated_at", "product_attachment_defaults", ["updated_at"])

    op.create_table(
        "business_pi_records",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("order_no", sa.String(length=128), nullable=False),
        sa.Column("customer_name", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("total_amount", sa.String(length=64), nullable=False),
        sa.Column("pi_payload", sa.JSON(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("generated_files", sa.JSON(), nullable=False),
        sa.Column("created_by_account_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    for column in ["order_no", "customer_name", "status", "created_by_account_id", "created_at", "updated_at"]:
        op.create_index(f"ix_business_pi_records_{column}", "business_pi_records", [column])


def downgrade() -> None:
    for column in ["updated_at", "created_at", "created_by_account_id", "status", "customer_name", "order_no"]:
        op.drop_index(f"ix_business_pi_records_{column}", table_name="business_pi_records")
    op.drop_table("business_pi_records")
    op.drop_index("ix_product_attachment_defaults_updated_at", table_name="product_attachment_defaults")
    op.drop_index("ix_product_attachment_defaults_customer_key", table_name="product_attachment_defaults")
    op.drop_index("ix_product_attachment_defaults_product_id", table_name="product_attachment_defaults")
    op.drop_table("product_attachment_defaults")
    op.drop_column("product_overrides", "chinese_packing")
    op.drop_column("product_overrides", "chinese_specification")
    op.drop_column("product_overrides", "chinese_name")
    op.drop_column("product_overrides", "english_packing_confirmed")
    op.drop_column("product_overrides", "pending_english_packing")
