from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, Field, StrictBool, field_validator

from mu_contract_api.modules.file_storage.schemas import DurableFileReference
from mu_contract_api.modules.shipments.invoice_dates import normalize_invoice_date


Carrier = Literal["CMA", "MSK", "HPL", "COSCO"]
InvoiceOrderFee = Annotated[Decimal, Field(ge=Decimal("-999999999999.99"),
    le=Decimal("999999999999.99"), decimal_places=2, allow_inf_nan=False)]

T = TypeVar("T")


class CursorPage(BaseModel, Generic[T]):
    items: list[T]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: dict[str, Any] = Field(default_factory=dict)


class WorklistImportCandidateRequest(BaseModel):
    query: str | None = None
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)


class WorklistImportCandidateOutput(BaseModel):
    purchase_order_line_id: str
    purchase_order_id: str
    purchase_order_no: str
    order_no: str
    factory: str
    product_category: str
    product_name: str | None = None
    item_no: str
    quantity: str
    unit: str


class WorklistPageRequest(BaseModel):
    query: str | None = None
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    statuses: list[str] = Field(default_factory=list)


class WorklistGroupPageRequest(BaseModel):
    share_scope: Literal["all","mine","sent","received"] = "all"
    query: str | None = None
    cursor: str | None = None
    page_size: int = Field(default=20, ge=1, le=100)
    statuses: list[str] = Field(default_factory=list)
    include_completed_groups: bool = False


class WorklistSearchRequest(BaseModel):
    share_scope: Literal["all","mine","sent","received"] = "all"
    query: str
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    statuses: list[str] = Field(default_factory=list)
    include_completed_groups: bool = False


class WorklistGroupChildrenRequest(BaseModel):
    share_scope: Literal["all","mine","sent","received"] = "all"
    group_id: str | None = None
    purchase_order_id: str | None = None
    query: str | None = None
    statuses: list[str] = Field(default_factory=list)


class WorklistGroupDeleteRequest(BaseModel):
    group_id: str | None = None
    purchase_order_id: str | None = None
    actor_account_id: str | None = None


class WorklistGroupPinRequest(BaseModel):
    group_id: str | None = None
    purchase_order_id: str | None = None
    pinned: bool
    actor_account_id: str | None = None


class WorklistSelectionResolveRequest(BaseModel):
    share_scope: Literal["all","mine","sent","received"] = "all"
    group_ids: list[str] = Field(default_factory=list)
    query: str | None = None
    statuses: list[str] = Field(default_factory=list)
    mode: Literal["select", "manage"] = "select"


class WorklistSelectionResolvedRow(BaseModel):
    row_id: str
    group_id: str


class WorklistSelectionResolveResult(BaseModel):
    row_ids: list[str]
    rows: list[WorklistSelectionResolvedRow]
    group_counts: dict[str, int]
    total_count: int
    skipped_count: int


class WorklistImportRequest(BaseModel):
    purchase_order_line_ids: list[str]
    actor_account_id: str | None = None


class WorklistCustomerSearchRequest(BaseModel):
    query: str | None = None
    page_size: int = Field(default=20, ge=1, le=100)


class WorklistCustomerOption(BaseModel):
    customer_id: str
    label: str
    customer_code: str | None = None
    short_name: str | None = None
    legal_name: str | None = None


class WorklistManualCreateRequest(BaseModel):
    customer_profile_read_id: str | None = None
    customer_profile_target_id: str | None = None
    customer_name: str | None = None
    customer_address: str | None = None
    customer_phone: str | None = None
    consignee: str | None = None
    mark: str | None = None
    order_no: str
    customer_id: str | None = None
    muledger_customer_id: str | None = None
    product_id: str
    quantity: Decimal
    factory: str | None = None
    purchase_unit_price: Decimal | None = None
    sales_unit_price: Decimal | None = None
    product_category: str | None = None
    product_name: str | None = None
    item_no: str | None = None
    unit: str | None = None
    outer_capacity: Decimal | None = None
    outer_gross_weight: Decimal | None = None
    outer_net_weight: Decimal | None = None
    outer_volume: Decimal | None = None
    actor_account_id: str | None = None


class WorklistRowPatch(BaseModel):
    specification: str | None = Field(default=None, max_length=2000)
    packing: str | None = Field(default=None, max_length=2000)
    purchase_unit_price: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=4)
    sales_unit_price: Decimal | None = Field(default=None, ge=0, max_digits=16, decimal_places=4)
    row_id: str
    expected_version: int
    actual_quantity: Decimal | None = None
    actual_packages: Decimal | None = None
    actual_gross_weight: Decimal | None = None
    actual_net_weight: Decimal | None = None
    actual_cbm: Decimal | None = None
    production_completed: bool = False
    inbound_operation_no: str | None = None
    actor_account_id: str | None = None
    mark_actual_quantity_overridden: bool = False
    restore_fields: list[Literal["actual_quantity", "packages", "gross_weight", "net_weight", "cbm"]] = Field(
        default_factory=list
    )


class WorklistDuplicateRequest(BaseModel):
    row_id: str
    actor_account_id: str | None = None


class WorklistDeleteRequest(BaseModel):
    row_id: str
    expected_version: int
    actor_account_id: str | None = None


class WorklistForceCompleteRequest(BaseModel):
    row_id: str
    expected_version: int
    force_completed: bool
    actor_account_id: str | None = None


class WorklistForceToggleItem(BaseModel):
    row_id: str
    expected_version: int
    expected_force_completed: bool


class WorklistForceToggleBatchRequest(BaseModel):
    items: list[WorklistForceToggleItem] = Field(min_length=1)
    actor_account_id: str | None = None


class WorklistRowOutput(BaseModel):
    specification: str | None = None
    packing: str | None = None
    share_origin: str | None = None
    row_id: str
    source_kind: str = "attachment"
    manual_sequence: int | None = None
    source_attachment_batch_id: str | None = None
    source_attachment_file_id: str | None = None
    purchase_order_id: str | None = None
    source_purchase_order_line_id: str | None = None
    source_pi_line_id: str | None = None
    customer_id: str | None = None
    product_id: str | None = None
    order_no: str
    factory: str
    product_category: str
    product_name: str | None = None
    chinese_product_name: str | None = None
    purchase_contract_no: str = ""
    item_no: str | None = None
    pi_quantity: str
    actual_quantity: str
    remaining_quantity: str
    remaining_packages: str
    remaining_gross_weight: str
    remaining_net_weight: str
    remaining_cbm: str
    calculation_warnings: list[str] = Field(default_factory=list)
    calculation_alerts: list[str] = Field(default_factory=list)
    unit: str
    purchase_unit_price: str | None = None
    sales_unit_price: str | None = None
    unit_gross_weight: str | None = None
    unit_net_weight: str | None = None
    unit_cbm: str | None = None
    purchase_total: str
    sales_total: str
    actual_packages: str | None = None
    actual_gross_weight: str
    actual_net_weight: str
    actual_cbm: str | None = None
    actual_quantity_overridden: bool = False
    actual_packages_overridden: bool = False
    actual_gross_weight_overridden: bool = False
    actual_net_weight_overridden: bool = False
    actual_cbm_overridden: bool = False
    status: str
    force_completed: bool = False
    force_completed_by_account_id: str | None = None
    force_completed_at: str | None = None
    production_completed: bool = False
    inbound_operation_no: str | None = None
    copied_from_row_id: str | None = None
    row_version: int
    created_at: str
    updated_at: str
    snapshot: dict[str, Any] = Field(default_factory=dict)


class WorklistGroupSummary(BaseModel):
    group_id: str
    purchase_order_id: str | None = None
    order_no: str
    purchase_contract_no: str = ""
    first_attachment_generated_at: str
    entered_at: str
    pinned_at: str | None = None
    is_pinned: bool = False
    child_count: int
    selectable_count: int
    completed: bool = False
    production_completed: bool = False
    remaining_packages: str
    remaining_gross_weight: str
    remaining_net_weight: str
    remaining_cbm: str
    purchase_total: str
    sales_total: str
    status_counts: dict[str, int]
    calculation_warnings: list[str] = Field(default_factory=list)


class WorklistSearchGroupItem(BaseModel):
    kind: Literal["group"] = "group"
    group: WorklistGroupSummary
    child_mode: Literal["all", "matched"]
    matched_child_ids: list[str] = Field(default_factory=list)


class WorklistSearchRowItem(BaseModel):
    kind: Literal["row"] = "row"
    row: WorklistRowOutput
    group_id: str


WorklistSearchItem = WorklistSearchGroupItem | WorklistSearchRowItem


class WorklistSearchPage(BaseModel):
    items: list[WorklistSearchItem]
    nextCursor: str | None = None
    hasMore: bool = False
    cursorConsistency: Literal["live_cursor"] = "live_cursor"
    summary: dict[str, Any] = Field(default_factory=dict)


class WorklistForceToggleBatchResult(BaseModel):
    rows: list[WorklistRowOutput]


class WorklistImportResult(BaseModel):
    created_count: int
    skipped_count: int
    rows: list[WorklistRowOutput]


class MutationResult(BaseModel):
    deleted: bool


class ShipmentOrderPageRequest(BaseModel):
    query: str | None = None
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    statuses: list[str] = Field(default_factory=list)


class ShipmentOrderDetailRequest(BaseModel):
    shipment_id: str
    projection: Literal["full", "editor"] = "full"


class ShipmentAddLinesRequest(BaseModel):
    shipment_id: str | None = None
    worklist_row_ids: list[str]
    preserve_manual_metrics: bool = False
    invoice_no: str | None = None
    consignee: str | None = None
    actor_account_id: str | None = None


class ShipmentHeaderPatch(BaseModel):
    shipment_id: str
    expected_version: int
    invoice_no: str | None = None
    container_no: str | None = None
    bill_of_lading_no: str | None = None
    total_freight: Decimal | None = None
    freight_currency: str | None = None
    consignee: str | None = None
    remarks: str | None = None
    actor_account_id: str | None = None


class ShipmentGroupOrderPreview(BaseModel):
    shipment_id: str
    expected_version: int
    order_no_sequence: list[str]


class ShipmentGroupOrderPatch(ShipmentGroupOrderPreview):
    actor_account_id: str | None = None


class ShipmentLinePatch(BaseModel):
    shipment_line_id: str
    expected_version: int
    actor_account_id: str | None = None
    product_name: str | None = None
    unit: str | None = None
    factory: str | None = None
    purchase_unit_price: Decimal | None = None
    sales_unit_price: Decimal | None = None
    actual_quantity: Decimal | None = None
    packages: Decimal | None = None
    gross_weight: Decimal | None = None
    net_weight: Decimal | None = None
    cbm: Decimal | None = None
    projection: Literal["full", "editor"] = "full"


class ShipmentLineMutation(BaseModel):
    shipment_line_id: str
    expected_version: int
    actor_account_id: str | None = None


class ShipmentConfirmRequest(BaseModel):
    shipment_id: str
    expected_version: int
    actor_account_id: str


class ShipmentDeleteRequest(BaseModel):
    shipment_id: str
    expected_version: int
    actor_account_id: str | None = None


class ShipmentOrderSummary(BaseModel):
    id: str
    shipment_no: str
    invoice_no: str | None = None
    container_no: str | None = None
    bill_of_lading_no: str | None = None
    consignee: str | None = None
    total_freight: str | None = None
    freight_currency: str = "USD"
    status: str
    line_count: int
    packages: str
    purchase_total: str
    sales_total: str
    gross_weight: str
    net_weight: str
    cbm: str
    created_at: str | None = None
    row_version: int


class ShipmentLineOutput(BaseModel):
    shipment_line_id: str
    shipment_id: str
    worklist_row_id: str | None = None
    source_pi_line_id: str | None = None
    customer_id: str
    order_no: str
    item_no: str
    product_name: str | None = None
    actual_quantity: str
    reserved_quantity: str
    pending_return_quantity: str
    unit: str
    packages: str
    gross_weight: str
    net_weight: str
    cbm: str
    packages_overridden: bool
    gross_weight_overridden: bool
    net_weight_overridden: bool
    cbm_overridden: bool
    status: str
    row_version: int
    source_snapshot: dict[str, Any] = Field(default_factory=dict)


class ShipmentOrderDetail(BaseModel):
    shipment: ShipmentOrderSummary
    lines: list[ShipmentLineOutput]
    totals: dict[str, str]
    order_no_sequence: list[str] = Field(default_factory=list)


class ShipmentLineSaveOutput(ShipmentLineOutput):
    shipment_update: ShipmentOrderSummary
    shipment_totals: dict[str, str]


class ShipmentDeletePreview(BaseModel):
    shipment_id: str
    shipment_no: str
    status: str
    line_count: int
    invoice_batch_count: int
    invoice_line_count: int
    file_count: int


class InvoiceBatchSummary(BaseModel):
    id: str
    shipment_id: str
    invoice_number: str | None = None
    status: str
    edit_state: str
    line_count: int
    row_version: int


class InvoiceBatchPageRequest(BaseModel):
    query: str | None = None
    cursor: str | None = None
    page_size: int = Field(default=50, ge=1, le=200)
    statuses: list[str] = Field(default_factory=list)


class InvoiceBatchDetailRequest(BaseModel):
    invoice_batch_id: str


class InvoiceBillingOrderChange(BaseModel):
    source_order_no: str = Field(min_length=1, max_length=64)
    customer_id: str = Field(min_length=1, max_length=128)
    order_no: str = Field(min_length=1, max_length=128)


class InvoiceOrderLabelsPatch(BaseModel):
    billing_order: InvoiceBillingOrderChange | None = None
    invoice_batch_id: str
    expected_version: int
    order_display_numbers: dict[str, str] = Field(default_factory=dict)


class InvoiceBatchHeaderPatch(BaseModel):
    invoice_batch_id: str
    expected_version: int
    invoice_number: str | None = None
    invoice_date: str | None = None
    carrier: Carrier | None = None
    container_no: str | None = None
    bill_of_lading_no: str | None = None
    consignee: str | None = None
    departure_date: str | None = None
    estimated_arrival_date: str | None = None
    release_date: str | None = None
    total_freight: Decimal | None = Field(default=None, ge=0, le=Decimal("999999999999.99"), allow_inf_nan=False)
    volume_adjustment_enabled: bool | None = None
    volume_adjustment_target: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=6, allow_inf_nan=False)
    actor_account_id: str

    order_fees: dict[str, InvoiceOrderFee] | None = None
    prepayment_display: dict[str, StrictBool] | None = None
    order_display_numbers: dict[str, str] | None = None
    billing_order: InvoiceBillingOrderChange | None = None

    @field_validator("departure_date", "estimated_arrival_date", "release_date")
    @classmethod
    def validate_logistics_date(cls, value: str | None) -> str | None:
        from datetime import date
        import re
        if value is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("日期必须为 YYYY-MM-DD 或 null")
            date.fromisoformat(value)
        return value

    @field_validator("order_fees")
    @classmethod
    def validate_order_fees(cls, value):
        if value is not None and any(not key.strip() or key != key.strip() or len(key) > 64 for key in value):
            raise ValueError("费用必须指定有效的ORDER NO")
        return value

    @field_validator("invoice_date")
    @classmethod
    def validate_invoice_date(cls, value: str | None) -> str | None:
        return normalize_invoice_date(value)


class InvoiceLinePatch(BaseModel):
    customer_profile_read_id: str | None = None
    apply_customer_to_order: bool = False
    expected_batch_version: int | None = None
    invoice_batch_id: str
    line_id: str
    expected_version: int
    customer_id: str | None = None
    customer_name: str | None = None
    order_no: str | None = None
    product_name: str | None = None
    specification: str | None = None
    packing: str | None = None
    quantity: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    unit: str | None = None
    purchase_unit_price: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    sales_unit_price: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    packages: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    gross_weight: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    net_weight: Decimal | None = Field(default=None, ge=0, le=Decimal("9999999999.9999"), allow_inf_nan=False)
    cbm: Decimal | None = Field(default=None, ge=0, le=Decimal("99999999.999999"), allow_inf_nan=False)
    actor_account_id: str


class InvoiceOrderPatch(BaseModel):
    invoice_batch_id: str
    expected_version: int
    scope: Literal['group', 'line']
    line_ids: list[str]
    actor_account_id: str | None = None


class InvoiceCustomerFreightInput(BaseModel):
    customer_id: str
    cbm: Decimal = Field(ge=0, allow_inf_nan=False)
    freight_allocation: Decimal = Field(ge=0, decimal_places=2, allow_inf_nan=False)
    manually_adjusted: bool = False


class InvoiceConfirmRequest(BaseModel):
    invoice_batch_id: str
    expected_version: int
    writeback_quantities: bool
    reallocate_freight: bool
    expand_worklist_actual: bool
    freight_rows: list[InvoiceCustomerFreightInput] = Field(default_factory=list)
    actor_account_id: str


class InvoiceBatchDeleteRequest(BaseModel):
    supports_payment_returns: bool = Field(default=False, strict=True)
    confirmation: str | None = Field(default=None, max_length=4096)
    invoice_batch_id: str
    expected_version: int
    actor_account_id: str | None = None


class InvoiceProductRefreshRequest(BaseModel):
    invoice_batch_id: str
    expected_version: int
    actor_account_id: str | None = None


class InvoiceBatchOutput(BaseModel):
    deletion_pending: bool = False
    cancellation_task_id: str | None = None
    cancellation_state: str | None = None
    removal_pending: bool = False
    ledger_delivery: dict[str, Any] | None = None
    order_display_numbers: dict[str, str] = Field(default_factory=dict)
    bill_of_lading_copy: dict[str, Any] | None = None
    credit_insurance: dict[str, Any] | None = None
    departure_date: str | None = None
    estimated_arrival_date: str | None = None
    release_date: str | None = None
    order_fees: dict[str, str] = Field(default_factory=dict)
    prepayment_display: dict[str, bool] = Field(default_factory=dict)
    freight_summary_overrides: dict[str, dict[str, str]] = Field(default_factory=dict)
    volume_adjustment: dict[str, Any] = Field(default_factory=dict)
    id: str
    shipment_id: str
    invoice_number: str | None = None
    invoice_date: str | None = None
    carrier: Carrier | None = None
    container_no: str | None = None
    bill_of_lading_no: str | None = None
    consignee: str | None = None
    total_freight: str | None = None
    freight_currency: str
    status: str
    edit_state: str
    working_version: int
    confirmed_version: int | None = None
    published_version: int | None = None
    row_version: int
    updated_at: str


class InvoiceLineOutput(BaseModel):
    muledger_customer_id: str | None = None
    line_id: str
    invoice_batch_id: str
    shipment_allocation_id: str
    source_worklist_row_id: str
    source_pi_line_id: str | None = None
    customer_id: str
    customer_name: str
    customer_match_type: str = "unmatched"
    customer_match_reason: str = ""
    customer_match_candidates: list[dict[str, Any]] = Field(default_factory=list)
    order_no: str
    pi_sequence: int
    item_no: str
    product_name: str | None = None
    specification: str | None = None
    packing: str | None = None
    quantity: str
    unit: str
    purchase_unit_price: str
    sales_unit_price: str
    packages: str
    gross_weight: str
    net_weight: str
    cbm: str
    row_version: int
    updated_at: str
    snapshot: dict[str, Any] = Field(default_factory=dict)


class InvoiceCustomerSummary(BaseModel):
    customer_id: str
    customer_name: str
    cbm: str
    freight_allocation: str | None = None
    manually_adjusted: bool = False


class InvoiceFileState(BaseModel):
    legacy_downloads_allowed: bool
    current_downloads_ready: bool


class InvoiceBatchDetail(BaseModel):
    editable_billing_orders: list[str] = Field(default_factory=list)
    mark_sync: dict[str, dict] = Field(default_factory=dict)
    customer_profiles: dict[str, Any] = Field(default_factory=dict)
    customer_profiles_required: bool = False
    batch: InvoiceBatchOutput
    shipment_status: str
    lines: list[InvoiceLineOutput]
    customer_summaries: list[InvoiceCustomerSummary]
    files: InvoiceFileState
    shipment_writeback_available: bool = False
    freight_reallocation_required: bool = False


class InvoiceProductRefreshResult(BaseModel):
    detail: InvoiceBatchDetail
    refreshed_count: int
    skipped_count: int
    skipped_messages: list[str] = Field(default_factory=list)


class InvoiceConfirmResult(InvoiceBatchDetail):
    pass


class InvoiceBatchGenerateRequest(BaseModel):
    invoice_batch_id: str
    actor_account_id: str | None = None
    background: bool = False
    scope_key: str | None = Field(default=None, min_length=1, max_length=36)
    confirmed_version: int | None = Field(default=None, ge=1)


class InvoiceBatchFileListRequest(BaseModel):
    invoice_batch_id: str


class InvoiceBatchFileDownloadRequest(BaseModel):
    file_slot_id: str


class InvoiceBatchPackingDetailReplaceRequest(BaseModel):
    invoice_batch_id: str = Field(min_length=1, max_length=36)
    customer_id: str = Field(min_length=1, max_length=36)
    confirmed_version: int = Field(ge=1)
    durable_file_ref: DurableFileReference


class InvoiceBatchFileOutput(BaseModel):
    stale: bool = False
    file_slot_id: str
    invoice_batch_id: str
    version_number: int
    scope_key: str
    customer_id: str | None = None
    output_kind: str
    status: str
    file_name: str | None = None
    mime_type: str | None = None
    file_size: int | None = None
    storage_object_id: str | None = None
    version_id: str | None = None
    error_message: str | None = None
    attempt_count: int
    is_placeholder: bool = False


class InvoiceBatchGenerationResult(BaseModel):
    files: list[InvoiceBatchFileOutput]
    batch_status: str
    task: dict[str, Any] | None = None


class InvoiceBatchFileList(BaseModel):
    files: list[InvoiceBatchFileOutput]


class InvoiceBatchFileDownload(BaseModel):
    file_name: str
    mime_type: str
    content: str | None = None
    storage_object_id: str | None = None
    version_id: str | None = None


WorklistPage = CursorPage[WorklistRowOutput]
WorklistImportCandidatePage = CursorPage[WorklistImportCandidateOutput]
ShipmentOrderPage = CursorPage[ShipmentOrderSummary]
InvoiceBatchPage = CursorPage[InvoiceBatchOutput]
