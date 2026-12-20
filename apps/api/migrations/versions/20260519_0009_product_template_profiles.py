from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260519_0009"
down_revision: str | None = "20260519_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column(
            "product_type",
            sa.String(length=128),
            nullable=False,
            server_default="unclassified",
        ),
    )
    op.create_index("ix_products_product_type", "products", ["product_type"])
    op.execute(
        "UPDATE products SET product_type = "
        "COALESCE(NULLIF(raw_snapshot ->> 'ItemConstruction', ''), 'unclassified')"
    )

    op.create_table(
        "template_profiles",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column("document_kind", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_family", sa.String(length=64), nullable=False),
        sa.Column("reference_paths", sa.JSON(), nullable=False),
        sa.Column("manual_gate_id", sa.String(length=128), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    for column in ["document_kind", "source_family", "manual_gate_id", "active"]:
        op.create_index(f"ix_template_profiles_{column}", "template_profiles", [column])

    op.create_table(
        "product_template_rules",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column("document_kind", sa.String(length=64), nullable=False),
        sa.Column("product_type", sa.String(length=128), nullable=True),
        sa.Column("customer_id", sa.String(length=36), nullable=True),
        sa.Column("product_id", sa.String(length=36), nullable=True),
        sa.Column("template_profile_id", sa.String(length=128), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("100")),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["template_profile_id"], ["template_profiles.id"]),
    )
    for column in [
        "document_kind",
        "product_type",
        "customer_id",
        "product_id",
        "template_profile_id",
        "priority",
        "active",
        "updated_at",
    ]:
        op.create_index(f"ix_product_template_rules_{column}", "product_template_rules", [column])


def downgrade() -> None:
    for column in [
        "updated_at",
        "active",
        "priority",
        "template_profile_id",
        "product_id",
        "customer_id",
        "product_type",
        "document_kind",
    ]:
        op.drop_index(f"ix_product_template_rules_{column}", table_name="product_template_rules")
    op.drop_table("product_template_rules")

    for column in ["active", "manual_gate_id", "source_family", "document_kind"]:
        op.drop_index(f"ix_template_profiles_{column}", table_name="template_profiles")
    op.drop_table("template_profiles")

    op.drop_index("ix_products_product_type", table_name="products")
    op.drop_column("products", "product_type")
