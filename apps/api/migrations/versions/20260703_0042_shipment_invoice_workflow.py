"""Add allocation, shipment, and invoice workflow persistence."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "20260703_0042"
down_revision: str | None = "20260702_0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _extend_worklist_rows()
    _extend_shipments()
    _extend_shipment_allocations()
    _create_invoice_workflow_tables()
    _extend_invoice_sets()


def downgrade() -> None:
    _downgrade_invoice_sets()
    op.drop_table("invoice_customer_freight")
    op.drop_table("invoice_file_slots")
    op.drop_table("invoice_draft_lines")
    op.drop_table("invoice_batches")
    _downgrade_shipment_allocations()
    _downgrade_shipments()
    _downgrade_worklist_rows()


def _extend_worklist_rows() -> None:
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.add_column(sa.Column("source_purchase_order_line_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("source_pi_line_id", sa.String(128), nullable=True))
        batch_op.add_column(sa.Column("customer_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("product_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("pi_quantity", sa.Numeric(14, 4), nullable=True))
        batch_op.add_column(sa.Column("actual_quantity", sa.Numeric(14, 4), nullable=True))
        batch_op.add_column(
            sa.Column(
                "actual_quantity_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "actual_packages_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(sa.Column("actual_gross_weight", sa.Numeric(14, 4), nullable=True))
        batch_op.add_column(
            sa.Column(
                "actual_gross_weight_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(sa.Column("actual_net_weight", sa.Numeric(14, 4), nullable=True))
        batch_op.add_column(
            sa.Column(
                "actual_net_weight_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "actual_volume_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "force_completed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(sa.Column("force_completed_by_account_id", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("force_completed_at", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("copied_from_row_id", sa.String(36), nullable=True))
        batch_op.add_column(
            sa.Column(
                "row_version",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )
        )

    op.execute(
        """
        UPDATE shipment_worklist_rows
           SET pi_quantity = shipment_quantity,
               actual_quantity = shipment_quantity,
               actual_gross_weight = estimated_gross_weight,
               actual_net_weight = estimated_net_weight
        """
    )

    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        batch_op.alter_column("pi_quantity", existing_type=sa.Numeric(14, 4), nullable=False)
        batch_op.alter_column("actual_quantity", existing_type=sa.Numeric(14, 4), nullable=False)
        batch_op.alter_column("actual_gross_weight", existing_type=sa.Numeric(14, 4), nullable=False)
        batch_op.alter_column("actual_net_weight", existing_type=sa.Numeric(14, 4), nullable=False)
        batch_op.create_foreign_key(
            "fk_worklist_source_purchase_line",
            "purchase_order_lines",
            ["source_purchase_order_line_id"],
            ["id"],
        )
        batch_op.create_foreign_key(
            "fk_worklist_customer",
            "customers",
            ["customer_id"],
            ["id"],
        )
        batch_op.create_foreign_key(
            "fk_worklist_product",
            "products",
            ["product_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_worklist_copied_from",
            "shipment_worklist_rows",
            ["copied_from_row_id"],
            ["id"],
        )

    _create_indexes(
        "shipment_worklist_rows",
        (
            "source_purchase_order_line_id",
            "source_pi_line_id",
            "customer_id",
            "product_id",
            "force_completed",
            "force_completed_by_account_id",
            "force_completed_at",
            "copied_from_row_id",
        ),
    )


def _extend_shipments() -> None:
    with op.batch_alter_table("shipments") as batch_op:
        batch_op.add_column(sa.Column("bill_of_lading_no", sa.String(128), nullable=True))
        batch_op.add_column(sa.Column("confirmed_by_account_id", sa.String(64), nullable=True))
        batch_op.add_column(sa.Column("confirmed_at", sa.String(64), nullable=True))
        batch_op.add_column(
            sa.Column(
                "row_version",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )
        )
    _create_indexes(
        "shipments",
        ("bill_of_lading_no", "confirmed_by_account_id", "confirmed_at"),
    )


def _extend_shipment_allocations() -> None:
    with op.batch_alter_table("shipment_allocations") as batch_op:
        batch_op.add_column(sa.Column("worklist_row_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("reserved_quantity", sa.Numeric(14, 4), nullable=True))
        batch_op.add_column(
            sa.Column(
                "pending_return_quantity",
                sa.Numeric(14, 4),
                nullable=False,
                server_default=sa.text("0"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "packages_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "gross_weight_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "net_weight_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "cbm_overridden",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column(
                "status",
                sa.String(32),
                nullable=False,
                server_default=sa.text("'等待发票'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "source_snapshot",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "row_version",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )
        )

    op.execute(
        """
        UPDATE shipment_allocations
           SET reserved_quantity = actual_quantity,
               pending_return_quantity = 0,
               status = '等待发票'
        """
    )

    with op.batch_alter_table("shipment_allocations") as batch_op:
        batch_op.alter_column("reserved_quantity", existing_type=sa.Numeric(14, 4), nullable=False)
        batch_op.alter_column("detail_id", existing_type=sa.String(36), nullable=True)
        batch_op.alter_column("contract_id", existing_type=sa.String(36), nullable=True)
        batch_op.alter_column("packing_scheme_id", existing_type=sa.String(36), nullable=True)
        batch_op.create_foreign_key(
            "fk_shipment_allocation_worklist",
            "shipment_worklist_rows",
            ["worklist_row_id"],
            ["id"],
        )
        batch_op.create_unique_constraint(
            "uq_shipment_allocation_worklist",
            ["shipment_id", "worklist_row_id"],
        )

    _create_indexes("shipment_allocations", ("worklist_row_id", "status"))


def _create_invoice_workflow_tables() -> None:
    op.create_table(
        "invoice_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("shipment_id", sa.String(36), nullable=False),
        sa.Column("invoice_number", sa.String(128), nullable=True),
        sa.Column("invoice_date", sa.String(32), nullable=True),
        sa.Column("container_no", sa.String(128), nullable=True),
        sa.Column("bill_of_lading_no", sa.String(128), nullable=True),
        sa.Column("consignee", sa.Text(), nullable=True),
        sa.Column("total_freight", sa.Numeric(14, 2), nullable=True),
        sa.Column("freight_currency", sa.String(8), nullable=False, server_default=sa.text("'USD'")),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("edit_state", sa.String(32), nullable=False),
        sa.Column("working_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("confirmed_version", sa.Integer(), nullable=True),
        sa.Column("published_version", sa.Integer(), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("header_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["shipment_id"], ["shipments.id"]),
        sa.UniqueConstraint("shipment_id", name="uq_invoice_batch_shipment"),
        sa.UniqueConstraint("invoice_number", name="uq_invoice_batch_invoice_number"),
    )
    _create_indexes(
        "invoice_batches",
        (
            "shipment_id",
            "invoice_number",
            "container_no",
            "bill_of_lading_no",
            "status",
            "edit_state",
            "created_at",
            "updated_at",
        ),
    )

    op.create_table(
        "invoice_draft_lines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("invoice_batch_id", sa.String(36), nullable=False),
        sa.Column("shipment_allocation_id", sa.String(36), nullable=False),
        sa.Column("source_worklist_row_id", sa.String(36), nullable=False),
        sa.Column("source_pi_line_id", sa.String(128), nullable=True),
        sa.Column("customer_id", sa.String(36), nullable=False),
        sa.Column("customer_name", sa.String(255), nullable=False),
        sa.Column("order_no", sa.String(64), nullable=False),
        sa.Column("pi_sequence", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("product_id", sa.String(36), nullable=True),
        sa.Column("item_no", sa.String(64), nullable=False),
        sa.Column("product_name", sa.String(255), nullable=True),
        sa.Column("specification", sa.Text(), nullable=True),
        sa.Column("packing", sa.Text(), nullable=True),
        sa.Column("image_path", sa.String(512), nullable=True),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False),
        sa.Column("purchase_unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("sales_unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("packages", sa.Numeric(14, 4), nullable=False),
        sa.Column("gross_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("net_weight", sa.Numeric(14, 4), nullable=False),
        sa.Column("cbm", sa.Numeric(14, 6), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_at", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["invoice_batch_id"], ["invoice_batches.id"]),
        sa.ForeignKeyConstraint(["shipment_allocation_id"], ["shipment_allocations.id"]),
        sa.ForeignKeyConstraint(["source_worklist_row_id"], ["shipment_worklist_rows.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "invoice_batch_id",
            "shipment_allocation_id",
            name="uq_invoice_draft_line_shipment_allocation",
        ),
    )
    _create_indexes(
        "invoice_draft_lines",
        (
            "invoice_batch_id",
            "shipment_allocation_id",
            "source_worklist_row_id",
            "source_pi_line_id",
            "customer_id",
            "customer_name",
            "order_no",
            "product_id",
            "item_no",
            "updated_at",
        ),
    )

    op.create_table(
        "invoice_file_slots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("invoice_batch_id", sa.String(36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("scope_key", sa.String(128), nullable=False),
        sa.Column("customer_id", sa.String(36), nullable=True),
        sa.Column("output_kind", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("generated_file_id", sa.String(36), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["invoice_batch_id"], ["invoice_batches.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.ForeignKeyConstraint(["generated_file_id"], ["generated_files.id"]),
        sa.UniqueConstraint(
            "invoice_batch_id",
            "version_number",
            "scope_key",
            "output_kind",
            name="uq_invoice_file_slot_version_scope_kind",
        ),
    )
    _create_indexes(
        "invoice_file_slots",
        (
            "invoice_batch_id",
            "version_number",
            "scope_key",
            "customer_id",
            "output_kind",
            "status",
            "generated_file_id",
            "updated_at",
        ),
    )

    op.create_table(
        "invoice_customer_freight",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("invoice_batch_id", sa.String(36), nullable=False),
        sa.Column("customer_id", sa.String(36), nullable=False),
        sa.Column("cbm", sa.Numeric(14, 6), nullable=False),
        sa.Column("freight_allocation", sa.Numeric(14, 2), nullable=False),
        sa.Column(
            "manually_adjusted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("updated_at", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["invoice_batch_id"], ["invoice_batches.id"]),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"]),
        sa.UniqueConstraint(
            "invoice_batch_id",
            "customer_id",
            name="uq_invoice_customer_freight_batch_customer",
        ),
    )
    _create_indexes(
        "invoice_customer_freight",
        ("invoice_batch_id", "customer_id", "updated_at"),
    )


def _extend_invoice_sets() -> None:
    op.drop_index("ix_invoice_sets_invoice_number", table_name="invoice_sets")
    with op.batch_alter_table("invoice_sets") as batch_op:
        batch_op.add_column(sa.Column("invoice_batch_id", sa.String(36), nullable=True))
        batch_op.add_column(sa.Column("scope_key", sa.String(128), nullable=True))
        batch_op.add_column(
            sa.Column(
                "version_number",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            )
        )
        batch_op.create_foreign_key(
            "fk_invoice_set_batch",
            "invoice_batches",
            ["invoice_batch_id"],
            ["id"],
        )
        batch_op.create_unique_constraint(
            "uq_invoice_set_batch_scope",
            ["invoice_batch_id", "scope_key"],
        )
    op.create_index("ix_invoice_sets_invoice_number", "invoice_sets", ["invoice_number"], unique=False)
    _create_indexes("invoice_sets", ("invoice_batch_id", "scope_key", "version_number"))


def _downgrade_invoice_sets() -> None:
    op.drop_index("ix_invoice_sets_version_number", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_scope_key", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_invoice_batch_id", table_name="invoice_sets")
    op.drop_index("ix_invoice_sets_invoice_number", table_name="invoice_sets")
    with op.batch_alter_table("invoice_sets") as batch_op:
        batch_op.drop_constraint("uq_invoice_set_batch_scope", type_="unique")
        batch_op.drop_constraint("fk_invoice_set_batch", type_="foreignkey")
        batch_op.drop_column("version_number")
        batch_op.drop_column("scope_key")
        batch_op.drop_column("invoice_batch_id")
    op.create_index("ix_invoice_sets_invoice_number", "invoice_sets", ["invoice_number"], unique=True)


def _downgrade_shipment_allocations() -> None:
    op.drop_index("ix_shipment_allocations_status", table_name="shipment_allocations")
    op.drop_index("ix_shipment_allocations_worklist_row_id", table_name="shipment_allocations")
    with op.batch_alter_table("shipment_allocations") as batch_op:
        batch_op.drop_constraint("uq_shipment_allocation_worklist", type_="unique")
        batch_op.drop_constraint("fk_shipment_allocation_worklist", type_="foreignkey")
        batch_op.alter_column("packing_scheme_id", existing_type=sa.String(36), nullable=False)
        batch_op.alter_column("contract_id", existing_type=sa.String(36), nullable=False)
        batch_op.alter_column("detail_id", existing_type=sa.String(36), nullable=False)
        for name in (
            "row_version",
            "source_snapshot",
            "status",
            "cbm_overridden",
            "net_weight_overridden",
            "gross_weight_overridden",
            "packages_overridden",
            "pending_return_quantity",
            "reserved_quantity",
            "worklist_row_id",
        ):
            batch_op.drop_column(name)


def _downgrade_shipments() -> None:
    for name in ("confirmed_at", "confirmed_by_account_id", "bill_of_lading_no"):
        op.drop_index(f"ix_shipments_{name}", table_name="shipments")
    with op.batch_alter_table("shipments") as batch_op:
        batch_op.drop_column("row_version")
        batch_op.drop_column("confirmed_at")
        batch_op.drop_column("confirmed_by_account_id")
        batch_op.drop_column("bill_of_lading_no")


def _downgrade_worklist_rows() -> None:
    for name in (
        "copied_from_row_id",
        "force_completed_at",
        "force_completed_by_account_id",
        "force_completed",
        "product_id",
        "customer_id",
        "source_pi_line_id",
        "source_purchase_order_line_id",
    ):
        op.drop_index(f"ix_shipment_worklist_rows_{name}", table_name="shipment_worklist_rows")
    with op.batch_alter_table("shipment_worklist_rows") as batch_op:
        for name in (
            "row_version",
            "copied_from_row_id",
            "force_completed_at",
            "force_completed_by_account_id",
            "force_completed",
            "actual_volume_overridden",
            "actual_net_weight_overridden",
            "actual_net_weight",
            "actual_gross_weight_overridden",
            "actual_gross_weight",
            "actual_packages_overridden",
            "actual_quantity_overridden",
            "actual_quantity",
            "pi_quantity",
            "product_id",
            "customer_id",
            "source_pi_line_id",
            "source_purchase_order_line_id",
        ):
            batch_op.drop_column(name)


def _create_indexes(table_name: str, column_names: tuple[str, ...]) -> None:
    for column_name in column_names:
        op.create_index(
            f"ix_{table_name}_{column_name}",
            table_name,
            [column_name],
        )
