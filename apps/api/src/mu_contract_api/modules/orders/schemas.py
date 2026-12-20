from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from mu_contract_api.modules.file_storage.schemas import DurableFileReference
from mu_contract_api.modules.platform.permissions import ExecutionActor


class SourcePiLine(BaseModel):
    sequence: int | None = None
    line_id: str | None = None
    product_id: str
    item_no: str
    product_name: str | None = None
    quantity: Decimal = Field(gt=0)
    unit: str
    unit_price: Decimal = Field(ge=0)
    packing: str | None = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    source_product_deleted: bool = False
    source_product_deleted_message: str | None = None


class SourcePiSnapshot(BaseModel):
    pi_id: str
    customer_id: str
    muledger_customer_id: str | None = None
    customer_merge_key: str | None = None
    customer_name: str | None = None
    customer_address: str | None = None
    customer_phone: str | None = None
    consignee: str | None = None
    order_no: str | None = None
    mark: str | None = None
    mark_image_url: str | None = None
    mark_image_path: str | None = None
    shipment: str | None = None
    destination_port: str | None = None
    paid_amount: str | None = None
    paid_currency: str | None = None
    ledger_defaults: dict[str, Any] = Field(default_factory=dict)
    purchase_contract_no: str | None = None
    currency: str
    trade_terms: str
    payment_terms: str
    delivery_date: str | None = None
    pi_file_id: str | None = None
    items: list[SourcePiLine]


class PurchaseOrderPreviewRequest(BaseModel):
    purchase_order_id: str
    purchase_order_no: str
    source_pi: SourcePiSnapshot
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    remarks: str | None = None


class PurchaseOrderExecuteRequest(PurchaseOrderPreviewRequest):
    actor: ExecutionActor
    requested_by_account_id: str
    remember_product_defaults: bool = False
    expected_source_updated_at: str | None = None
    expected_source_order_no: str | None = None


class PurchaseOrderLineOutput(BaseModel):
    id: str
    product_id: str
    item_no: str
    product_name: str | None = None
    quantity: str
    unit: str
    unit_price: str
    currency: str
    amount: str
    packing: str | None = None
    snapshot: dict[str, Any]
    row_version: int = 1


class PurchaseOrderOutput(BaseModel):
    purchase_order_id: str
    purchase_order_no: str
    source_pi_id: str
    source_pi_file_id: str | None = None
    customer_id: str
    customer_name: str | None = None
    status: str
    currency: str
    trade_terms: str
    payment_terms: str
    delivery_date: str | None = None
    total_amount: str
    confirmed_by_account_id: str | None = None
    confirmed_at: str
    remarks: str | None = None
    lines: list[PurchaseOrderLineOutput]
    snapshot: dict[str, Any]


class PurchaseOrderSummary(BaseModel):
    purchase_order_id: str
    source_pi_id: str
    source_pi_exists: bool = True
    order_no: str
    purchase_total: str
    total_amount: str
    mark: str
    status: str
    confirmed_at: str


class PurchaseOrderListResult(BaseModel):
    orders: list[PurchaseOrderSummary]


class PurchaseOrderLinePoolRow(BaseModel):
    line_id: str
    purchase_order_id: str
    purchase_order_no: str
    source_pi_id: str
    source_pi_exists: bool = True
    order_no: str
    line_created_at: str = ""
    source_pi_sequence: int = 0
    readded_at: str = ""
    english_product_name: str = ""
    chinese_product_name: str = ""
    product_name: str
    factory: str
    specification: str
    quantity: str
    unit: str
    purchase_unit_price: str
    purchase_total: str
    color_detail: str
    product_requirement: str = ""
    mark: str
    mark_image_path: str
    product_id: str = ""
    source_product_deleted: bool = False
    source_product_deleted_message: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    ready_for_attachment: bool = True
    status: str
    status_rank: int
    attachment_file_id: str | None = None
    attachment_file_name: str | None = None
    attachment_batch_id: str | None = None
    attachment_batch_name: str | None = None
    row_version: int = 1
    edit_baseline: str | None = None
    edit_context: str | None = None


class PurchaseOrderLinePoolOrderSummary(BaseModel):
    missing_line_count: int = 0
    order_no: str
    earliest_line_created_at: str = ""
    line_count: int = 0
    purchase_total: str = "0.00"
    mark: str = ""
    mark_image_path: str = ""
    mark_inconsistent: bool = False
    status: str
    status_rank: int
    selectable_count: int = 0


class PurchaseOrderLinePoolListResult(BaseModel):
    rows: list[PurchaseOrderLinePoolRow]
    order_summaries: list[PurchaseOrderLinePoolOrderSummary] = Field(default_factory=list)


class PurchaseOrderLinePoolSummary(BaseModel):
    missing_line_count: int = 0
    total: int = 0
    order_count: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)


class PurchaseOrderLinePoolCursorPage(BaseModel):
    items: list[PurchaseOrderLinePoolOrderSummary]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: PurchaseOrderLinePoolSummary = Field(default_factory=PurchaseOrderLinePoolSummary)


class PurchaseOrderLinePoolChildrenResult(BaseModel):
    order_no: str
    rows: list[PurchaseOrderLinePoolRow]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: PurchaseOrderLinePoolOrderSummary | None = None


class PurchaseOrderLineUpdateRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    edit_baseline: str | None = Field(default=None, max_length=65536)
    product_name: str | None = None
    chinese_product_name: str | None = None
    factory: str | None = None
    specification: str | None = None
    quantity: Decimal | None = Field(default=None, gt=0)
    purchase_unit_price: Decimal | None = Field(default=None, ge=0)
    color_detail: str | None = None
    product_requirement: str | None = None
    mark: str | None = None


class PurchaseOrderDeleteResult(BaseModel):
    deleted: bool
    purchase_order_id: str
    deleted_lines: int = 0
    deleted_attachment_batches: int = 0
    deleted_attachment_files: int = 0
    deleted_shipment_rows: int = 0
    deleted_files: int = 0


class PurchaseOrderLineDeleteResult(BaseModel):
    deleted: bool
    line_id: str
    purchase_order_id: str
    purchase_order_deleted: bool = False
    remaining_lines: int = 0
    deleted_attachment_batches: int = 0
    deleted_attachment_files: int = 0
    deleted_attachment_drafts: int = 0
    deleted_shipment_rows: int = 0
    deleted_files: int = 0


class ContractAttachmentFromPurchaseOrderPreviewRequest(BaseModel):
    purchase_order_id: str
    document_number: str
    supplier_name: str
    special_terms: list[str] = Field(default_factory=list)


class ContractAttachmentFromPurchaseLinesPreviewRequest(BaseModel):
    line_ids: list[str] = Field(min_length=1)
    document_number: str
    special_terms: list[str] = Field(default_factory=list)


class ContractAttachmentQueueRequest(ContractAttachmentFromPurchaseLinesPreviewRequest):
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentFromPurchaseOrderItem(BaseModel):
    line_id: str = ""
    purchase_order_id: str = ""
    purchase_order_no: str = ""
    order_no: str = ""
    product_id: str
    item_no: str
    product_name: str | None = None
    quantity: str
    unit: str
    unit_price: str
    currency: str
    amount: str
    packing: str | None = None
    source_pi_sequence: int = 0
    readded_at: str = ""


class ContractAttachmentRequirementRow(BaseModel):
    text: str
    font_size: int = 10
    bold: bool = False
    alignment: str = "left"


class ContractAttachmentSpecificationLine(BaseModel):
    line_id: str
    purchase_order_id: str = ""
    purchase_order_no: str = ""
    order_no: str = ""
    product_id: str
    item_no: str
    specification: str
    chinese_packing: str = ""
    quantity: str
    unit: str
    outer_count: str = ""
    mark: str = ""
    mark_from_master: bool = False
    mark_image_path: str = ""
    image_paths: list[str] = Field(default_factory=list)
    image_urls: list[str] = Field(default_factory=list)
    requirements: list[ContractAttachmentRequirementRow] = Field(default_factory=list)
    color_detail: str = ""
    subtotal_text: str
    moq_remark: str = ""
    estimated_gross_weight: str = ""
    estimated_net_weight: str = ""
    source_pi_sequence: int = 0
    readded_at: str = ""
    edited_fields: list[str] = Field(default_factory=list)


class ContractAttachmentProductGroup(BaseModel):
    group_id: str
    factory: str
    product_name: str
    product_category: str = ""
    delivery_date: str = ""
    delivery_place: str = ""
    color_quantity_note: str = ""
    show_color_quantity_note: bool = False
    mark_text: str = ""
    mark_image_path: str = ""
    mark_image_paths: list[str] = Field(default_factory=list)
    side_mark_image_path: str = ""
    side_mark_text: str = ""
    side_mark_candidates: list[str] = Field(default_factory=list)
    side_mark_selected: str = ""
    side_mark_image_candidates: list[str] = Field(default_factory=list)
    side_mark_image_selected: str = ""
    total_quantity: str
    unit: str
    subtotal_text: str
    lines: list[ContractAttachmentSpecificationLine]
    packing_text: str
    packing_image_paths: list[str] = Field(default_factory=list)
    quality_text: str
    other_requirements: list[ContractAttachmentRequirementRow] = Field(default_factory=list)
    source_baseline: dict[str, Any] = Field(default_factory=dict)
    edited_fields: list[str] = Field(default_factory=list)


class ContractAttachmentDeliverySection(BaseModel):
    delivery_date: str = ""
    delivery_place: str = ""


class ContractAttachmentMarkSection(BaseModel):
    mark_text: str = ""
    mark_image_path: str = ""
    cache_key: str = ""


class ContractAttachmentFromPurchaseOrderOutput(BaseModel):
    mark_sync: dict[str, dict] = Field(default_factory=dict)
    purchase_order_id: str
    purchase_order_no: str
    document_number: str
    document_kind: str
    supplier_name: str
    customer_id: str
    customer_name: str | None = None
    currency: str
    trade_terms: str
    payment_terms: str
    delivery_date: str | None = None
    special_terms: list[str]
    items: list[ContractAttachmentFromPurchaseOrderItem]
    title: str
    delivery: ContractAttachmentDeliverySection
    goods_name: str
    color_quantity_note: str
    groups: list[ContractAttachmentProductGroup]
    mark_section: ContractAttachmentMarkSection
    manual_review_required: bool
    manual_review_reason: str
    show_purchase_contract_no_in_header: bool = False
    document_other_requirements: list[ContractAttachmentRequirementRow] = Field(default_factory=list)
    durable_file_refs: list[DurableFileReference] = Field(default_factory=list)
    snapshot: dict[str, Any]


class ContractAttachmentGeneratedFile(BaseModel):
    file_name: str
    storage_path: str
    mime_type: str
    file_size: int
    file_hash: str
    storage_object_id: str | None = None
    version_id: str | None = None
    first_replica: Literal["r2", "nas"] | None = None
    synchronization_state: str | None = None
    content_base64: str | None = None


class ContractAttachmentGenerateRequest(BaseModel):
    request_id: str | None = Field(default=None, min_length=1, max_length=128)
    draft: ContractAttachmentFromPurchaseOrderOutput
    requested_by_account_id: str | None = None
    now: str
    include_content_base64: bool = False
    batch_id: str | None = None
    batch_name: str | None = None
    is_collapsed: bool = False
    draft_id: str | None = None


class ContractAttachmentDirectorySummary(BaseModel):
    purchase_order_id: str = ""
    purchase_order_no: str = ""
    document_number: str = ""
    entered_at: str = ""
    first_line_created_at: str = ""
    supplier_name: str = ""
    batch_name: str = ""
    factory: str = ""
    order_nos: list[str] = Field(default_factory=list)
    purchase_contract_nos: list[str] = Field(default_factory=list)
    product_category: str = ""
    has_uncategorized_category: bool = False
    goods_name: str = ""
    mark_text: str = ""
    mark_image_path: str = ""
    mark_image_paths: list[str] = Field(default_factory=list)
    group_count: int = 0
    line_count: int = 0
    group_ids: list[str] = Field(default_factory=list)
    line_ids: list[str] = Field(default_factory=list)
    source_pi_sequences: list[int] = Field(default_factory=list)
    readded_at: str = ""
    side_mark_candidates: list[str] = Field(default_factory=list)
    side_mark_selected: str = ""
    side_mark_image_candidates: list[str] = Field(default_factory=list)
    side_mark_image_selected: str = ""


class ContractAttachmentBatchFileOutput(BaseModel):
    file_id: str
    document_number: str
    file_name: str
    storage_path: str
    mime_type: str
    file_size: int
    file_hash: str
    storage_object_id: str | None = None
    version_id: str | None = None
    docx_storage_object_id: str | None = None
    docx_version_id: str | None = None
    created_at: str
    status: str = "最新有效"
    invalidated_at: str | None = None
    snapshot: dict[str, Any] = Field(default_factory=dict)
    directory_summary: ContractAttachmentDirectorySummary = Field(default_factory=ContractAttachmentDirectorySummary)
    shipment_statuses: list[str] = Field(default_factory=list)
    shipment_delete_locked: bool = False
    shipment_delete_locked_reason: str | None = None


class ContractAttachmentBatchOutput(BaseModel):
    batch_id: str
    batch_name: str
    purchase_order_id: str
    purchase_order_no: str
    supplier_name: str
    status: str
    is_collapsed: bool
    file_count: int
    created_by_account_id: str | None = None
    created_at: str
    updated_at: str
    archive_storage_object_id: str | None = None
    archive_version_id: str | None = None
    files: list[ContractAttachmentBatchFileOutput] = Field(default_factory=list)
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ContractAttachmentBatchListRequest(BaseModel):
    purchase_order_id: str | None = None
    batch_name_contains: str | None = None


class ContractAttachmentBatchListResult(BaseModel):
    batches: list[ContractAttachmentBatchOutput]


class ContractAttachmentDirectoryPageRequest(BaseModel):
    purchase_order_id: str | None = None
    batch_name_contains: str | None = None
    status: str | None = None
    query: str | None = None
    statuses: list[str] = Field(default_factory=list)
    include_generated: bool = True
    include_drafts: bool = True
    limit: int = Field(default=50, ge=1, le=200)
    cursor: str | None = None


class ContractAttachmentDirectoryPageItem(BaseModel):
    kind: str
    id: str
    purchase_order_id: str
    purchase_order_no: str
    document_number: str
    batch_name: str | None = None
    supplier_name: str
    status: str
    created_at: str
    updated_at: str
    line_ids: list[str] = Field(default_factory=list)
    directory_key: str
    directory_summary: ContractAttachmentDirectorySummary = Field(default_factory=ContractAttachmentDirectorySummary)
    batch_id: str | None = None
    file_id: str | None = None
    file_name: str | None = None
    storage_object_id: str | None = None
    version_id: str | None = None
    docx_storage_object_id: str | None = None
    docx_version_id: str | None = None
    pdf_download_error: str | None = None
    docx_download_error: str | None = None
    draft_id: str | None = None
    shipment_statuses: list[str] = Field(default_factory=list)
    shipment_delete_locked: bool = False
    shipment_delete_locked_reason: str | None = None


class ContractAttachmentDirectoryPageSummary(BaseModel):
    total: int = 0
    generated_count: int = 0
    draft_count: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)


class ContractAttachmentDirectoryPageResult(BaseModel):
    items: list[ContractAttachmentDirectoryPageItem]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: ContractAttachmentDirectoryPageSummary = Field(default_factory=ContractAttachmentDirectoryPageSummary)


class ContractAttachmentPurchaseContractNoRefreshRequest(BaseModel):
    line_ids: list[str] = Field(default_factory=list)
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentPurchaseContractNoRefreshResult(BaseModel):
    line_ids: list[str] = Field(default_factory=list)
    updated_line_ids: list[str] = Field(default_factory=list)
    purchase_contract_no_by_order_no: dict[str, str] = Field(default_factory=dict)
    purchase_contract_nos: list[str] = Field(default_factory=list)


class ContractAttachmentBatchUpdateRequest(BaseModel):
    batch_id: str
    batch_name: str | None = None
    supplier_name: str | None = None
    is_collapsed: bool | None = None


class ContractAttachmentDownloadFileRequest(BaseModel):
    file_id: str


class ContractAttachmentFileSnapshotResult(BaseModel):
    file_id: str
    snapshot: dict[str, Any] = Field(default_factory=dict)


class ContractAttachmentRegenerateFileRequest(BaseModel):
    file_id: str
    requested_by_account_id: str | None = None
    now: str
    include_content_base64: bool = False


class ContractAttachmentDeleteFileRequest(BaseModel):
    file_id: str


class ContractAttachmentDownloadBatchRequest(BaseModel):
    batch_id: str


class ContractAttachmentDownloadResult(BaseModel):
    file_name: str
    mime_type: str
    content_base64: str | None = None
    file_size: int
    file_hash: str
    storage_object_id: str | None = None
    version_id: str | None = None


class ContractAttachmentGenerateResult(BaseModel):
    purchase_order_id: str
    purchase_order_no: str
    document_number: str
    status: str
    snapshot: dict[str, Any]
    file: ContractAttachmentGeneratedFile
    docx_file: ContractAttachmentGeneratedFile
    batch_archive: ContractAttachmentGeneratedFile
    batch: ContractAttachmentBatchOutput
    shipment_rows: list[Any] = Field(default_factory=list)
    task: dict[str, Any] | None = None


class ContractAttachmentDraftSaveRequest(BaseModel):
    draft: ContractAttachmentFromPurchaseOrderOutput
    draft_id: str | None = None
    draft_key: str | None = None
    selected_directory_key: str | None = None
    batch_name: str | None = None
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentCategoryDefaultSaveRequest(BaseModel):
    draft: ContractAttachmentFromPurchaseOrderOutput
    group_id: str
    customer_key: str | None = None
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentCategoryDefaultSaveResult(BaseModel):
    group_id: str
    product_ids: list[str]
    customer_key: str | None = None
    updated_at: str


class ContractAttachmentCategoryDefaultGetRequest(BaseModel):
    category: str


class ContractAttachmentCategoryDefaultOutput(BaseModel):
    category: str
    delivery_place: str = ""
    color_quantity_note: str = ""
    show_color_quantity_note: bool = True
    packing_text: str = ""
    packing_image_paths: list[str] = Field(default_factory=list)
    quality_text: str = ""
    other_requirements: list[ContractAttachmentRequirementRow] = Field(default_factory=list)
    side_mark_text: str = ""
    side_mark_image_path: str = ""
    show_purchase_contract_no_in_header: bool = False
    updated_by_account_id: str | None = None
    created_at: str
    updated_at: str


class ContractAttachmentCategoryDefaultGetResult(BaseModel):
    category: str
    found: bool = False
    default: ContractAttachmentCategoryDefaultOutput | None = None


class ContractAttachmentCustomerFieldDefaultSaveRequest(BaseModel):
    purchase_line_ids: list[str] = Field(default_factory=list)
    product_id: str
    customer_key: str
    field: str
    value: str
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentCustomerFieldDefaultSaveResult(BaseModel):
    product_id: str
    customer_key: str
    field: str
    updated_at: str


class ContractAttachmentDraftListRequest(BaseModel):
    purchase_order_id: str | None = None
    status: str | None = None
    include_generated: bool = False


class ContractAttachmentDraftDetailRequest(BaseModel):
    draft_id: str


class ContractAttachmentDraftDeleteRequest(BaseModel):
    draft_id: str


class ContractAttachmentDraftOutput(BaseModel):
    draft_id: str
    draft_key: str
    purchase_order_id: str
    purchase_order_no: str
    document_number: str
    batch_name: str | None = None
    supplier_name: str
    status: str
    selected_directory_key: str | None = None
    line_ids: list[str]
    draft: ContractAttachmentFromPurchaseOrderOutput
    generated_batch_id: str | None = None
    generated_file_id: str | None = None
    updated_by_account_id: str | None = None
    created_at: str
    updated_at: str


class ContractAttachmentDraftListResult(BaseModel):
    drafts: list[ContractAttachmentDraftOutput]


class ContractAttachmentDraftDeleteResult(BaseModel):
    deleted: bool
    draft_id: str


class ContractAttachmentDeleteResult(BaseModel):
    deleted: bool
    file_id: str
    batch_deleted: bool = False
    deleted_shipment_rows: int = 0
    deleted_files: int = 0


class ContractAttachmentDraftGroupRemoval(BaseModel):
    draft_id: str
    group_ids: list[str] = Field(min_length=1)


class ContractAttachmentBatchDeleteDirectoriesRequest(BaseModel):
    file_ids: list[str] = Field(default_factory=list)
    draft_group_removals: list[ContractAttachmentDraftGroupRemoval] = Field(default_factory=list)
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentBatchDeleteDirectoriesResult(BaseModel):
    deleted_files: int = 0
    deleted_file_ids: list[str] = Field(default_factory=list)
    deleted_drafts: int = 0
    deleted_draft_ids: list[str] = Field(default_factory=list)
    updated_drafts: int = 0
    updated_draft_ids: list[str] = Field(default_factory=list)
    locked_skipped: int = 0
    locked_file_ids: list[str] = Field(default_factory=list)
    affected_line_ids: list[str] = Field(default_factory=list)
    deleted_shipment_rows: int = 0
    deleted_storage_files: int = 0


class ContractAttachmentRefreshLinksRequest(BaseModel):
    draft_id: str | None = None
    file_id: str | None = None
    batch_id: str | None = None
    requested_by_account_id: str | None = None
    now: str | None = None


class ContractAttachmentRefreshLinksResult(BaseModel):
    drafts: list[ContractAttachmentDraftOutput] = Field(default_factory=list)
    refreshed_draft_ids: list[str] = Field(default_factory=list)
    refreshed_file_ids: list[str] = Field(default_factory=list)
    refreshed_batch_ids: list[str] = Field(default_factory=list)
    updated_fields: int = 0
    preserved_fields: int = 0
    updated_field_labels: list[str] = Field(default_factory=list)
    preserved_field_labels: list[str] = Field(default_factory=list)
