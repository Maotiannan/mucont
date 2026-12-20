from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260515_0004"
down_revision: str | None = "20260515_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "packing_schemes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=True),
        sa.Column("supplier_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("is_product_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("conversion_value", sa.Numeric(14, 4), nullable=False),
        sa.Column("carton_unit", sa.String(length=32), nullable=False),
        sa.Column("carton_length", sa.Numeric(12, 4), nullable=False),
        sa.Column("carton_width", sa.Numeric(12, 4), nullable=False),
        sa.Column("carton_height", sa.Numeric(12, 4), nullable=False),
        sa.Column("carton_volume", sa.Numeric(12, 6), nullable=False),
        sa.Column("carton_gross_weight", sa.Numeric(12, 4), nullable=False),
        sa.Column("carton_net_weight", sa.Numeric(12, 4), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_packing_schemes_product_id", "packing_schemes", ["product_id"])
    op.create_index("ix_packing_schemes_customer_id", "packing_schemes", ["customer_id"])
    op.create_index("ix_packing_schemes_supplier_id", "packing_schemes", ["supplier_id"])
    op.create_index("ix_packing_schemes_is_product_default", "packing_schemes", ["is_product_default"])
    op.create_index("ix_packing_schemes_is_active", "packing_schemes", ["is_active"])

    op.create_table(
        "details",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("planned_quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("planned_cartons", sa.Numeric(14, 4), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
    )
    op.create_index("ix_details_contract_id", "details", ["contract_id"])
    op.create_index("ix_details_customer_id", "details", ["customer_id"])
    op.create_index("ix_details_product_id", "details", ["product_id"])
    op.create_index("ix_details_item_no", "details", ["item_no"])
    op.create_index("ix_details_status", "details", ["status"])

    op.create_table(
        "shipments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("shipment_no", sa.String(length=64), nullable=False),
        sa.Column("container_no", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("shipped_at", sa.String(length=64), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
    )
    op.create_index("ix_shipments_shipment_no", "shipments", ["shipment_no"], unique=True)
    op.create_index("ix_shipments_container_no", "shipments", ["container_no"])
    op.create_index("ix_shipments_status", "shipments", ["status"])
    op.create_index("ix_shipments_shipped_at", "shipments", ["shipped_at"])

    op.create_table(
        "shipment_allocations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("shipment_id", sa.String(length=36), nullable=False),
        sa.Column("detail_id", sa.String(length=36), nullable=False),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("product_id", sa.String(length=36), nullable=False),
        sa.Column("packing_scheme_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("actual_quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("actual_cartons", sa.Numeric(14, 4), nullable=False),
        sa.Column("gross_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("net_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("cbm", sa.Numeric(14, 6), nullable=False),
        sa.Column("used_overrides", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"]),
        sa.ForeignKeyConstraint(["detail_id"], ["details.id"]),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"]),
        sa.ForeignKeyConstraint(["packing_scheme_id"], ["packing_schemes.id"]),
    )
    for column in ["shipment_id", "detail_id", "contract_id", "customer_id", "product_id", "packing_scheme_id", "item_no"]:
        op.create_index(f"ix_shipment_allocations_{column}", "shipment_allocations", [column])

    op.create_table(
        "invoice_sets",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("invoice_number", sa.String(length=64), nullable=False),
        sa.Column("shipment_id", sa.String(length=36), nullable=True),
        sa.Column("contract_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"]),
        sa.ForeignKeyConstraint(["contract_id"], ["contracts.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_invoice_sets_invoice_number", "invoice_sets", ["invoice_number"], unique=True)
    op.create_index("ix_invoice_sets_shipment_id", "invoice_sets", ["shipment_id"])
    op.create_index("ix_invoice_sets_contract_id", "invoice_sets", ["contract_id"])
    op.create_index("ix_invoice_sets_customer_id", "invoice_sets", ["customer_id"])
    op.create_index("ix_invoice_sets_status", "invoice_sets", ["status"])

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("invoice_set_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.ForeignKeyConstraint(["invoice_set_id"], ["invoice_sets.id"]),
    )
    op.create_index("ix_invoice_lines_invoice_set_id", "invoice_lines", ["invoice_set_id"])
    op.create_index("ix_invoice_lines_item_no", "invoice_lines", ["item_no"])

    op.create_table(
        "packing_list_lines",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("invoice_set_id", sa.String(length=36), nullable=False),
        sa.Column("item_no", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("packages", sa.Numeric(14, 4), nullable=False),
        sa.Column("gross_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("net_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("cbm", sa.Numeric(14, 6), nullable=False),
        sa.ForeignKeyConstraint(["invoice_set_id"], ["invoice_sets.id"]),
    )
    op.create_index("ix_packing_list_lines_invoice_set_id", "packing_list_lines", ["invoice_set_id"])
    op.create_index("ix_packing_list_lines_item_no", "packing_list_lines", ["item_no"])

    op.create_table(
        "packing_detail_files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("invoice_set_id", sa.String(length=36), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=512), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(["invoice_set_id"], ["invoice_sets.id"]),
    )
    op.create_index("ix_packing_detail_files_invoice_set_id", "packing_detail_files", ["invoice_set_id"], unique=True)
    op.create_index("ix_packing_detail_files_file_hash", "packing_detail_files", ["file_hash"])

    op.create_table(
        "packing_detail_replacement_audits",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("invoice_set_id", sa.String(length=36), nullable=False),
        sa.Column("old_file_name", sa.String(length=255), nullable=False),
        sa.Column("old_storage_path", sa.String(length=512), nullable=False),
        sa.Column("old_file_size", sa.Integer(), nullable=False),
        sa.Column("old_file_hash", sa.String(length=128), nullable=False),
        sa.Column("replaced_by_account_id", sa.String(length=36), nullable=True),
        sa.Column("replaced_at", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("deleted_old_file", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.ForeignKeyConstraint(["invoice_set_id"], ["invoice_sets.id"]),
        sa.ForeignKeyConstraint(["replaced_by_account_id"], ["accounts.id"]),
    )
    op.create_index("ix_packing_detail_replacement_audits_invoice_set_id", "packing_detail_replacement_audits", ["invoice_set_id"])
    op.create_index("ix_packing_detail_replacement_audits_old_file_hash", "packing_detail_replacement_audits", ["old_file_hash"])
    op.create_index(
        "ix_packing_detail_replacement_audits_replaced_by_account_id",
        "packing_detail_replacement_audits",
        ["replaced_by_account_id"],
    )
    op.create_index("ix_packing_detail_replacement_audits_replaced_at", "packing_detail_replacement_audits", ["replaced_at"])

    op.create_table(
        "customer_freight_allocations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("shipment_id", sa.String(length=36), nullable=False),
        sa.Column("customer_id", sa.String(length=36), nullable=False),
        sa.Column("contract_ids", sa.JSON(), nullable=False),
        sa.Column("package_count", sa.Numeric(14, 4), nullable=False),
        sa.Column("cbm", sa.Numeric(14, 6), nullable=False),
        sa.Column("space", sa.Numeric(14, 4), nullable=False),
        sa.Column("freight_allocation", sa.Numeric(14, 2), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
    )
    op.create_index("ix_customer_freight_allocations_shipment_id", "customer_freight_allocations", ["shipment_id"])
    op.create_index("ix_customer_freight_allocations_customer_id", "customer_freight_allocations", ["customer_id"])
    op.create_index("ix_customer_freight_allocations_confirmed", "customer_freight_allocations", ["confirmed"])


def downgrade() -> None:
    op.drop_index("ix_customer_freight_allocations_confirmed", table_name="customer_freight_allocations")
    op.drop_index("ix_customer_freight_allocations_customer_id", table_name="customer_freight_allocations")
    op.drop_index("ix_customer_freight_allocations_shipment_id", table_name="customer_freight_allocations")
    op.drop_table("customer_freight_allocations")

    op.drop_index("ix_packing_detail_replacement_audits_replaced_at", table_name="packing_detail_replacement_audits")
    op.drop_index("ix_packing_detail_replacement_audits_replaced_by_account_id", table_name="packing_detail_replacement_audits")
    op.drop_index("ix_packing_detail_replacement_audits_old_file_hash", table_name="packing_detail_replacement_audits")
    op.drop_index("ix_packing_detail_replacement_audits_invoice_set_id", table_name="packing_detail_replacement_audits")
    op.drop_table("packing_detail_replacement_audits")

    op.drop_index("ix_packing_detail_files_file_hash", table_name="packing_detail_files")
    op.drop_index("ix_packing_detail_files_invoice_set_id", table_name="packing_detail_files")
    op.drop_table("packing_detail_files")

    op.drop_index("ix_packing_list_lines_item_no", table_name="packing_list_lines")
    op.drop_index("ix_packing_list_lines_invoice_set_id", table_name="packing_list_lines")
    op.drop_table("packing_list_lines")

    op.drop_index("ix_invoice_lines_item_no", table_name="invoice_lines")
    op.drop_index("ix_invoice_lines_invoice_set_id", table_name="invoice_lines")
    op.drop_table("invoice_lines")

    op.drop_index("ix_invoice_sets_status", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_customer_id", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_contract_id", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_shipment_id", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_invoice_number", table_name="invoice_sets")
    op.drop_table("invoice_sets")

    for column in ["item_no", "packing_scheme_id", "product_id", "customer_id", "contract_id", "detail_id", "shipment_id"]:
        op.drop_index(f"ix_shipment_allocations_{column}", table_name="shipment_allocations")
    op.drop_table("shipment_allocations")

    op.drop_index("ix_shipments_shipped_at", table_name="shipments")
    op.drop_index("ix_shipments_status", table_name="shipments")
    op.drop_index("ix_shipments_container_no", table_name="shipments")
    op.drop_index("ix_shipments_shipment_no", table_name="shipments")
    op.drop_table("shipments")

    op.drop_index("ix_details_status", table_name="details")
    op.drop_index("ix_details_item_no", table_name="details")
    op.drop_index("ix_details_product_id", table_name="details")
    op.drop_index("ix_details_customer_id", table_name="details")
    op.drop_index("ix_details_contract_id", table_name="details")
    op.drop_table("details")

    op.drop_index("ix_packing_schemes_is_active", table_name="packing_schemes")
    op.drop_index("ix_packing_schemes_is_product_default", table_name="packing_schemes")
    op.drop_index("ix_packing_schemes_supplier_id", table_name="packing_schemes")
    op.drop_index("ix_packing_schemes_customer_id", table_name="packing_schemes")
    op.drop_index("ix_packing_schemes_product_id", table_name="packing_schemes")
    op.drop_table("packing_schemes")
