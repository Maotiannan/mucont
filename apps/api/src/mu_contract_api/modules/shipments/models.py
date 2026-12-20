from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, JSON, Numeric, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from mu_contract_api.core.database import Base
from mu_contract_api.modules.customers import models as customer_models  # noqa: F401
from mu_contract_api.modules.orders import models as order_models  # noqa: F401
from mu_contract_api.modules.products import models as product_models  # noqa: F401
from mu_contract_api.modules.sales import models as sales_models  # noqa: F401


def _column_value(context, source: str) -> Decimal:
    value = context.get_current_parameters().get(source)
    return value if isinstance(value, Decimal) else Decimal(str(value or "0"))


def _worklist_quantity_default(context) -> Decimal:
    return _column_value(context, "shipment_quantity")


def _worklist_gross_weight_default(context) -> Decimal:
    return _column_value(context, "estimated_gross_weight")


def _worklist_net_weight_default(context) -> Decimal:
    return _column_value(context, "estimated_net_weight")


def _reserved_quantity_default(context) -> Decimal:
    return _column_value(context, "actual_quantity")


class PackingSchemeRecord(Base):
    __tablename__ = "packing_schemes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    supplier_id: Mapped[str | None] = mapped_column(String(36), index=True)
    name: Mapped[str] = mapped_column(String(255))
    is_product_default: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    conversion_value: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    carton_unit: Mapped[str] = mapped_column(String(32))
    carton_length: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    carton_width: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    carton_height: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    carton_volume: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    carton_gross_weight: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    carton_net_weight: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)


class DetailRecord(Base):
    __tablename__ = "details"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    planned_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    planned_cartons: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    status: Mapped[str] = mapped_column(String(32), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ShipmentRecord(Base):
    __tablename__ = "shipments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    invoice_no: Mapped[str | None] = mapped_column(String(128), index=True)
    container_no: Mapped[str | None] = mapped_column(String(128), index=True)
    bill_of_lading_no: Mapped[str | None] = mapped_column(String(128), index=True)
    total_freight: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    freight_currency: Mapped[str | None] = mapped_column(String(8), index=True)
    consignee: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), index=True)
    shipped_at: Mapped[str | None] = mapped_column(String(64), index=True)
    remarks: Mapped[str | None] = mapped_column(Text)
    shipment_editing_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    shipment_editing_updated_at: Mapped[str | None] = mapped_column(String(64), index=True)
    invoice_editing_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    invoice_editing_updated_at: Mapped[str | None] = mapped_column(String(64), index=True)
    order_no_sequence: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    confirmed_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    confirmed_at: Mapped[str | None] = mapped_column(String(64), index=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1)


class ShipmentAllocationRecord(Base):
    __tablename__ = "shipment_allocations"
    __table_args__ = (
        UniqueConstraint(
            "shipment_id",
            "worklist_row_id",
            name="uq_shipment_allocation_worklist",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.id"), index=True)
    worklist_row_id: Mapped[str | None] = mapped_column(
        ForeignKey("shipment_worklist_rows.id"),
        index=True,
        nullable=True,
    )
    detail_id: Mapped[str | None] = mapped_column(ForeignKey("details.id"), index=True, nullable=True)
    contract_id: Mapped[str | None] = mapped_column(ForeignKey("contracts.id"), index=True, nullable=True)
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    packing_scheme_id: Mapped[str | None] = mapped_column(
        ForeignKey("packing_schemes.id"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    actual_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    reserved_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        default=_reserved_quantity_default,
    )
    pending_return_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal("0"))
    actual_cartons: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    gross_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    net_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cbm: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    used_overrides: Mapped[bool] = mapped_column(Boolean, default=False)
    packages_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    gross_weight_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    net_weight_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    cbm_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="等待发票", index=True)
    source_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    remarks: Mapped[str | None] = mapped_column(Text)


class InvoiceBatchRecord(Base):
    __tablename__ = "invoice_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.id"), unique=True, index=True)
    invoice_number: Mapped[str | None] = mapped_column(String(128), unique=True, index=True)
    invoice_date: Mapped[str | None] = mapped_column(String(32))
    container_no: Mapped[str | None] = mapped_column(String(128), index=True)
    bill_of_lading_no: Mapped[str | None] = mapped_column(String(128), index=True)
    consignee: Mapped[str | None] = mapped_column(Text)
    total_freight: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    freight_currency: Mapped[str] = mapped_column(String(8), default="USD")
    status: Mapped[str] = mapped_column(String(32), index=True)
    edit_state: Mapped[str] = mapped_column(String(32), index=True)
    working_version: Mapped[int] = mapped_column(Integer, default=1)
    confirmed_version: Mapped[int | None] = mapped_column(Integer)
    published_version: Mapped[int | None] = mapped_column(Integer)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    header_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class InvoiceOrderLabelRecord(Base):
    """An active shipment occurrence, never a rewritten source ORDER NO."""

    __tablename__ = "invoice_order_labels"
    __table_args__ = (
        UniqueConstraint("invoice_batch_id", "customer_id", "order_key", name="uq_invoice_order_label_batch"),
        UniqueConstraint("customer_id", "order_key", "ordinal", name="uq_invoice_order_label_ordinal"),
        UniqueConstraint("customer_id", "display_order_no", name="uq_invoice_order_label_display"),
        CheckConstraint("ordinal > 0", name="ck_invoice_order_label_ordinal"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(ForeignKey("invoice_batches.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    order_key: Mapped[str] = mapped_column(String(64), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    display_order_no: Mapped[str] = mapped_column(String(128))


class InvoiceDraftLineRecord(Base):
    __tablename__ = "invoice_draft_lines"
    __table_args__ = (
        UniqueConstraint(
            "invoice_batch_id",
            "shipment_allocation_id",
            name="uq_invoice_draft_line_shipment_allocation",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(ForeignKey("invoice_batches.id"), index=True)
    shipment_allocation_id: Mapped[str] = mapped_column(ForeignKey("shipment_allocations.id"), index=True)
    source_worklist_row_id: Mapped[str] = mapped_column(ForeignKey("shipment_worklist_rows.id"), index=True)
    source_pi_line_id: Mapped[str | None] = mapped_column(String(128), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    customer_name: Mapped[str] = mapped_column(String(255), index=True)
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    pi_sequence: Mapped[int] = mapped_column(Integer, default=0)
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    product_name: Mapped[str | None] = mapped_column(String(255))
    specification: Mapped[str | None] = mapped_column(Text)
    packing: Mapped[str | None] = mapped_column(Text)
    image_path: Mapped[str | None] = mapped_column(String(512))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    purchase_unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    sales_unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    packages: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    gross_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    net_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cbm: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class InvoiceFileSlotRecord(Base):
    __tablename__ = "invoice_file_slots"
    __table_args__ = (
        UniqueConstraint(
            "invoice_batch_id",
            "version_number",
            "scope_key",
            "output_kind",
            name="uq_invoice_file_slot_version_scope_kind",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(ForeignKey("invoice_batches.id"), index=True)
    version_number: Mapped[int] = mapped_column(Integer, index=True)
    scope_key: Mapped[str] = mapped_column(String(128), index=True)
    customer_id: Mapped[str | None] = mapped_column(ForeignKey("customers.id"), index=True)
    output_kind: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    generated_file_id: Mapped[str | None] = mapped_column(ForeignKey("generated_files.id"), index=True)
    error_message: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class InvoiceCustomerFreightRecord(Base):
    __tablename__ = "invoice_customer_freight"
    __table_args__ = (
        UniqueConstraint(
            "invoice_batch_id",
            "customer_id",
            name="uq_invoice_customer_freight_batch_customer",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_batch_id: Mapped[str] = mapped_column(ForeignKey("invoice_batches.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    cbm: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    freight_allocation: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    manually_adjusted: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)


class InvoiceSet(Base):
    __tablename__ = "invoice_sets"
    __table_args__ = (
        UniqueConstraint(
            "invoice_batch_id",
            "scope_key",
            name="uq_invoice_set_batch_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_number: Mapped[str] = mapped_column(String(64), index=True)
    invoice_batch_id: Mapped[str | None] = mapped_column(ForeignKey("invoice_batches.id"), index=True)
    scope_key: Mapped[str | None] = mapped_column(String(128), index=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1, index=True)
    shipment_id: Mapped[str | None] = mapped_column(ForeignKey("shipments.id"), index=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class InvoiceLineRecord(Base):
    __tablename__ = "invoice_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_set_id: Mapped[str] = mapped_column(ForeignKey("invoice_sets.id"), index=True)
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(32))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    currency: Mapped[str] = mapped_column(String(8))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))


class PackingListLineRecord(Base):
    __tablename__ = "packing_list_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_set_id: Mapped[str] = mapped_column(ForeignKey("invoice_sets.id"), index=True)
    item_no: Mapped[str] = mapped_column(String(64), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    packages: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    gross_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    net_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cbm: Mapped[Decimal] = mapped_column(Numeric(14, 6))


class PackingDetailFileRecord(Base):
    __tablename__ = "packing_detail_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_set_id: Mapped[str] = mapped_column(ForeignKey("invoice_sets.id"), unique=True, index=True)
    file_name: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(512))
    storage_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_objects.id", ondelete="SET NULL"), index=True
    )
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("storage_file_versions.id", ondelete="SET NULL"), index=True
    )
    file_size: Mapped[int] = mapped_column(Integer)
    file_hash: Mapped[str] = mapped_column(String(128), index=True)


class PackingDetailReplacementAuditRecord(Base):
    __tablename__ = "packing_detail_replacement_audits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    invoice_set_id: Mapped[str] = mapped_column(ForeignKey("invoice_sets.id"), index=True)
    old_file_name: Mapped[str] = mapped_column(String(255))
    old_storage_path: Mapped[str] = mapped_column(String(512))
    old_file_size: Mapped[int] = mapped_column(Integer)
    old_file_hash: Mapped[str] = mapped_column(String(128), index=True)
    replaced_by_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    replaced_at: Mapped[str] = mapped_column(String(64), index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    deleted_old_file: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerFreightAllocationRecord(Base):
    __tablename__ = "customer_freight_allocations"
    __table_args__ = (
        UniqueConstraint(
            "shipment_id",
            "customer_id",
            name="uq_customer_freight_allocations_shipment_customer",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    shipment_id: Mapped[str] = mapped_column(ForeignKey("shipments.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    contract_ids: Mapped[list[str]] = mapped_column(JSON)
    package_count: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    cbm: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    space: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    freight_allocation: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    remarks: Mapped[str | None] = mapped_column(Text)


class ShipmentWorklistRowRecord(Base):
    __tablename__ = "shipment_worklist_rows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_kind: Mapped[str] = mapped_column(String(32), default="attachment", index=True)
    manual_sequence: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    source_attachment_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("contract_attachment_batches.id"),
        index=True,
        nullable=True,
    )
    source_attachment_file_id: Mapped[str | None] = mapped_column(
        ForeignKey("contract_attachment_files.id"),
        index=True,
    )
    purchase_order_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id"), index=True, nullable=True)
    source_purchase_order_line_id: Mapped[str | None] = mapped_column(
        ForeignKey("purchase_order_lines.id"),
        index=True,
        nullable=True,
    )
    source_pi_line_id: Mapped[str | None] = mapped_column(String(128), index=True)
    source_pi_sequence: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    customer_id: Mapped[str | None] = mapped_column(
        ForeignKey("customers.id"),
        index=True,
        nullable=True,
    )
    product_id: Mapped[str | None] = mapped_column(
        ForeignKey("products.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    order_no: Mapped[str] = mapped_column(String(64), index=True)
    factory: Mapped[str] = mapped_column(String(255), index=True)
    product_category: Mapped[str] = mapped_column(String(255), index=True)
    product_name: Mapped[str | None] = mapped_column(String(255))
    estimated_packages: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    estimated_volume: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    estimated_gross_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal("0"))
    estimated_net_weight: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal("0"))
    shipment_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4))
    pi_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        default=_worklist_quantity_default,
    )
    actual_quantity: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        default=_worklist_quantity_default,
    )
    actual_quantity_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    unit: Mapped[str] = mapped_column(String(32))
    actual_packages: Mapped[Decimal | None] = mapped_column(Numeric(14, 4))
    actual_packages_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    actual_gross_weight: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        default=_worklist_gross_weight_default,
    )
    actual_gross_weight_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    actual_net_weight: Mapped[Decimal] = mapped_column(
        Numeric(14, 4),
        default=_worklist_net_weight_default,
    )
    actual_net_weight_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    actual_volume: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    actual_volume_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), index=True)
    force_completed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    force_completed_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True)
    force_completed_at: Mapped[str | None] = mapped_column(String(64), index=True)
    production_completed: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=false(),
        nullable=False,
    )
    inbound_operation_no: Mapped[str | None] = mapped_column(Text, nullable=True)
    copied_from_row_id: Mapped[str | None] = mapped_column(
        ForeignKey("shipment_worklist_rows.id"),
        index=True,
        nullable=True,
    )
    row_version: Mapped[int] = mapped_column(Integer, default=1)
    packing_list: Mapped[str | None] = mapped_column(String(255))
    remarks: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(64), index=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class ShipmentWorklistGroupOrderRecord(Base):
    __tablename__ = "shipment_worklist_group_orders"

    group_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    entered_at: Mapped[str] = mapped_column(String(64), index=True)
    pinned_at: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    pinned_by_account_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    updated_at: Mapped[str] = mapped_column(String(64), index=True)
