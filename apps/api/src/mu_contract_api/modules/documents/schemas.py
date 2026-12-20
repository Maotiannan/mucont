from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field


class RenderedDocument(BaseModel):
    file_name: str
    storage_path: str
    mime_type: str
    content: bytes
    file_size: int
    file_hash: str
    snapshot: dict[str, Any]


class ContractDocumentItem(BaseModel):
    item_no: str
    product_id: str | None = None
    product_name: str
    specification: str | None = None
    quantity: Decimal
    unit: str
    unit_price: Decimal
    packing: str | None = None
    visible_remark: str | None = None
    internal_note: str | None = None


class ContractDocumentInput(BaseModel):
    contract_id: str
    contract_no: str
    customer_name: str
    issue_date: str
    delivery_date: str
    payment_terms: str
    trade_terms: str
    port: str
    currency: str = "USD"
    items: list[ContractDocumentItem]
    remarks: str | None = None


AttachmentTemplateCategory = Literal[
    "standard_items",
    "color_size_matrix",
    "accessory_pack",
    "mixed_carton",
    "custom_terms",
]


class AttachmentDocumentInput(BaseModel):
    contract_id: str
    contract_no: str
    supplier_name: str
    customer_name: str
    template_category: AttachmentTemplateCategory
    items: list[ContractDocumentItem]
    generated_by_account_id: str | None = None
    signed_contract_required: bool = True


class InvoiceWorkbookLine(BaseModel):
    item_no: str
    product_name: str
    packing: str | None = None
    quantity: Decimal
    unit: str
    unit_price: Decimal
    amount: Decimal
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal


class InvoiceFreightAllocationSummary(BaseModel):
    order: str
    freight_charge: Decimal
    volume: Decimal
    packages: Decimal


class InvoiceWorkbookInput(BaseModel):
    invoice_set_id: str
    invoice_number: str
    customer_name: str
    invoice_date: str
    currency: str
    trade_terms: str
    port: str
    order_numbers: list[str] = Field(default_factory=list)
    container_no: str | None = None
    consignee: str | None = None
    shipping_mark: str | None = None
    lines: list[InvoiceWorkbookLine]
    packing_detail_file_name: str | None = None
    paid_amount: Decimal | None = None
    paid_currency: str | None = None
    freight_charge: Decimal | None = None
    freight_allocations: list[InvoiceFreightAllocationSummary] = Field(default_factory=list)


class TotalPackingListLine(BaseModel):
    order_no: str
    item_no: str
    product_name: str
    packing: str | None = None
    quantity: Decimal
    unit: str
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal


class TotalPackingListCustomerGroup(BaseModel):
    customer_id: str
    customer_name: str
    order_numbers: list[str]
    package_total: Decimal
    gross_weight_total: Decimal
    net_weight_total: Decimal
    cbm_total: Decimal
    lines: list[TotalPackingListLine]


class TotalPackingListWorkbookInput(BaseModel):
    shipment_id: str
    invoice_number: str
    invoice_date: str
    currency: str
    container_no: str | None = None
    consignee: str | None = None
    customers: list[TotalPackingListCustomerGroup]


class GenerateDocumentRequest(BaseModel):
    output_kind: Literal[
        "contract_html",
        "attachment_docx",
        "attachment_pdf",
        "invoice_xlsx",
        "inv_xlsx",
        "pl_xlsx",
        "pd_xlsx",
        "customer_combined_pdf",
        "general_pl_xlsx",
        "general_pl_pdf",
        "total_packing_list_xlsx",
        "official_export_zip",
        "product_template_xlsx",
        "product_template_pdf_preview",
    ]
    object_type: str
    object_id: str
    version_number: int = 1
    requested_by_account_id: str | None = None
    now: str
    contract: ContractDocumentInput | None = None
    attachment: AttachmentDocumentInput | None = None
    invoice: InvoiceWorkbookInput | None = None
    total_packing_list: TotalPackingListWorkbookInput | None = None
    official_export: dict[str, Any] | None = None
    product_template: dict[str, Any] | None = None


class GeneratedFileMetadata(BaseModel):
    output_kind: str
    object_type: str
    object_id: str
    version_number: int
    file_name: str
    storage_path: str
    mime_type: str
    file_size: int
    file_hash: str
    document_job_id: str
    snapshot: dict[str, Any]
    created_by_account_id: str | None = None
    created_at: str
    storage_object_id: str | None = None
    version_id: str | None = None
    first_replica: Literal["r2", "nas"] | None = None
    synchronization_state: str | None = None


class GenerationResult(BaseModel):
    generated_file: GeneratedFileMetadata
    document_job: dict[str, Any]
    content_base64: str | None = Field(default=None)


class DocumentQualityPreviewRequest(BaseModel):
    generated_file_id: str | None = None
    file_name: str | None = None
    content_base64: str | None = None
    required_font_name: str = "Arial"
    require_total_rows_bold: bool = True
    require_images: bool = False


class DocumentQualityIssue(BaseModel):
    check: str
    message: str
    next_action: str
    details: dict[str, Any] = Field(default_factory=dict)


class DocumentQualityCheck(BaseModel):
    check: str
    status: Literal["pass", "warning", "error"]
    message: str
    count: int = 0
    details: dict[str, Any] = Field(default_factory=dict)


class DocumentQualityPreviewResult(BaseModel):
    status: Literal["pass", "needs_attention"]
    checks: list[DocumentQualityCheck]
    errors: list[DocumentQualityIssue]
    warnings: list[DocumentQualityIssue]
    next_actions: list[str]
    summary: dict[str, Any]
