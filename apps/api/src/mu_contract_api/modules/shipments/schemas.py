from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DetailStatus(StrEnum):
    PLANNED = "planned"
    IN_PRODUCTION = "in_production"
    READY = "ready"
    PARTIALLY_SHIPPED = "partially_shipped"
    SHIPPED = "shipped"
    INVOICED = "invoiced"
    CANCELLED = "cancelled"


class ShipmentWorklistStatus(StrEnum):
    IN_PRODUCTION = "生产中"
    COMPLETED = "完成"
    IN_WAREHOUSE = "进仓"
    REWORK = "返工"


class PackingScheme(BaseModel):
    id: str
    product_id: str | None
    customer_id: str | None = None
    supplier_id: str | None = None
    name: str
    is_product_default: bool = False
    conversion_value: Decimal
    carton_unit: str
    carton_length: Decimal
    carton_width: Decimal
    carton_height: Decimal
    carton_volume: Decimal
    carton_gross_weight: Decimal
    carton_net_weight: Decimal


class DetailRow(BaseModel):
    id: str
    contract_id: str
    customer_id: str
    product_id: str | None
    item_no: str
    planned_quantity: Decimal
    unit: str
    planned_cartons: Decimal | None = None
    status: str = DetailStatus.PLANNED
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ShipmentAllocationInput(BaseModel):
    detail: DetailRow
    packing_scheme: PackingScheme
    actual_quantity: Decimal | None = None
    actual_cartons: Decimal | None = None
    final_quantity_override: Decimal | None = None
    final_cartons_override: Decimal | None = None
    gross_weight_override: Decimal | None = None
    net_weight_override: Decimal | None = None
    cbm_override: Decimal | None = None
    remarks: str | None = None


class ShipmentAllocation(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    detail_id: str
    contract_id: str
    customer_id: str
    product_id: str | None
    item_no: str
    packing_scheme_id: str
    actual_quantity: Decimal
    actual_cartons: Decimal
    unit: str
    carton_unit: str
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal
    remarks: str | None = None
    used_overrides: bool


class InvoiceHeader(BaseModel):
    invoice_date: str
    currency: str
    trade_terms: str
    port: str
    route: str | None = None
    container_no: str | None = None


class InvoiceLine(BaseModel):
    item_no: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    currency: str
    amount: Decimal


class PackingListLine(BaseModel):
    item_no: str
    quantity: Decimal
    unit: str
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal


class PackingDetailFile(BaseModel):
    file_name: str
    storage_path: str
    file_size: int
    file_hash: str


class InvoiceSetSnapshot(BaseModel):
    invoice_number: str
    document_invoice_number: str | None = None
    contract_id: str
    contract_ids: list[str] = Field(default_factory=list)
    order_numbers: list[str] = Field(default_factory=list)
    customer_id: str
    header: InvoiceHeader
    invoice_lines: list[InvoiceLine]
    packing_list_lines: list[PackingListLine]
    invoice_total: Decimal
    packing_detail_file: PackingDetailFile | None = None


class CustomerAllocationInput(BaseModel):
    customer_id: str
    contract_ids: list[str]
    package_count: Decimal | None = None
    cbm: Decimal | None = None
    space: Decimal | None = None
    freight_allocation: Decimal | None = None
    confirmed: bool = False
    remarks: str | None = None


class CbmFreightAllocationRow(BaseModel):
    customer_id: str
    contract_ids: list[str]
    package_count: Decimal
    cbm: Decimal
    space: Decimal | None = None
    confirmed: bool = False
    remarks: str | None = None


class CbmFreightAllocationPreviewRequest(BaseModel):
    shipment_id: str
    total_freight: Decimal
    currency: str = "USD"
    rows: list[CbmFreightAllocationRow]


class CbmFreightAllocationPreviewRow(CbmFreightAllocationRow):
    cbm_share: Decimal
    freight_allocation: Decimal


class CbmFreightAllocationPreviewResult(BaseModel):
    shipment_id: str
    total_freight: Decimal
    currency: str
    total_cbm: Decimal
    rows: list[CbmFreightAllocationPreviewRow]
    can_execute: bool
    blockers: list[str] = Field(default_factory=list)


class CustomerFreightAllocation(BaseModel):
    id: str
    shipment_id: str
    customer_id: str
    contract_ids: list[str]
    package_count: Decimal
    cbm: Decimal
    space: Decimal
    freight_allocation: Decimal
    confirmed: bool = False
    remarks: str | None = None


class PersistedOfficialGateResult(BaseModel):
    shipment_id: str
    shipment_no: str
    can_generate_official_exports: bool
    expected_customer_count: int
    allocation_count: int
    confirmed_count: int
    allocations: list[CustomerFreightAllocation]
    blockers: list[str] = Field(default_factory=list)


class OfficialExportInvoiceChecklist(BaseModel):
    customer_id: str
    contract_id: str
    invoice_set_id: str | None = None
    invoice_number: str | None = None
    has_packing_detail_file: bool = False
    invoice_line_count: int = 0
    packing_list_line_count: int = 0
    invoice_total: Decimal | None = None
    can_generate_workbook: bool = False
    blockers: list[str] = Field(default_factory=list)


class OfficialExportChecklistResult(BaseModel):
    shipment_id: str
    shipment_no: str
    can_execute_official_export: bool
    gate: PersistedOfficialGateResult
    invoice_checklists: list[OfficialExportInvoiceChecklist]
    blockers: list[str] = Field(default_factory=list)


class PackingDetailReplacementAudit(BaseModel):
    old_file_name: str
    old_storage_path: str
    old_file_size: int
    old_file_hash: str
    replaced_by_account_id: str
    replaced_at: str
    reason: str | None = None
    deleted_old_file: bool


class PackingDetailReplacementResult(BaseModel):
    current: PackingDetailFile
    audit: PackingDetailReplacementAudit | None


class ShipmentWorklistRow(BaseModel):
    row_id: str
    source_attachment_batch_id: str
    source_attachment_batch_name: str | None = None
    source_attachment_file_id: str | None = None
    purchase_order_id: str
    order_no: str
    factory: str
    product_category: str
    product_name: str | None = None
    source_product_deleted: bool = False
    source_product_deleted_message: str | None = None
    estimated_packages: str
    estimated_volume: str
    estimated_gross_weight: str
    estimated_net_weight: str
    shipment_quantity: str
    unit: str
    actual_packages: str | None = None
    actual_volume: str | None = None
    status: ShipmentWorklistStatus
    packing_list: str | None = None
    remarks: str | None = None
    created_at: str
    updated_at: str
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ShipmentWorklistListRequest(BaseModel):
    purchase_order_id: str | None = None
    source_attachment_batch_id: str | None = None
    status: ShipmentWorklistStatus | None = None


class ShipmentWorklistListResult(BaseModel):
    rows: list[ShipmentWorklistRow]


class ShipmentWorklistRowUpdateRequest(BaseModel):
    row_id: str
    order_no: str | None = None
    factory: str | None = None
    product_category: str | None = None
    product_name: str | None = None
    estimated_packages: Decimal | None = None
    estimated_volume: Decimal | None = None
    estimated_gross_weight: Decimal | None = None
    estimated_net_weight: Decimal | None = None
    shipment_quantity: Decimal | None = None
    unit: str | None = None
    actual_packages: Decimal | None = None
    actual_volume: Decimal | None = None
    status: ShipmentWorklistStatus | None = None
    packing_list: str | None = None
    remarks: str | None = None


class ShipmentWorklistRowDuplicateRequest(BaseModel):
    row_id: str
    new_row_id: str | None = None
    remarks: str | None = None
