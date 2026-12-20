from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class BusinessCustomerInput(BaseModel):
    mark_sync: dict[str, Any] | None = None
    name: str
    customer_id: str = ""
    customer_key: str = ""
    muledger_customer_id: str | None = None
    profile_read_id: str | None = None
    profile_snapshot: dict[str, Any] | None = None
    address: str = ""
    phone: str = ""
    consignee: str = ""
    mark: str = ""


class BusinessPiDraftLineInput(BaseModel):
    sequence: int
    enabled: bool | None = None
    line_id: str | None = None
    product_id: str | None = None
    item_no: str = ""
    product_name: str = ""
    chinese_name: str = ""
    specification: str = ""
    display_specification: str = ""
    english_specification: str = ""
    chinese_specification: str = ""
    chinese_packing: str = ""
    specification_packing: str = ""
    color_detail: str = ""
    order_quantity: Decimal = Field(default=Decimal("0"), ge=0)
    unit: str = ""
    purchase_unit: str = ""
    english_unit: str = ""
    unit_price: Decimal = Field(default=Decimal("0"), ge=0)
    outer_capacity: Decimal = Decimal("0")
    outer_length: Decimal = Decimal("0")
    outer_width: Decimal = Decimal("0")
    outer_height: Decimal = Decimal("0")
    carton_volume: Decimal = Decimal("0")
    carton_gross_weight: Decimal = Decimal("0")
    carton_net_weight: Decimal = Decimal("0")
    package_unit: str = "packages"
    packages: Decimal | None = None
    volume: Decimal | None = None
    gross_weight: Decimal | None = None
    net_weight: Decimal | None = None
    amount: Decimal | None = None
    image_paths: list[str] = Field(default_factory=list)
    large_image: bool = False
    moq_remark: str = ""
    factory: str = ""
    purchase_unit_price: Decimal | None = None
    product_category: str = ""
    product_fact_baseline: dict[str, str] = Field(default_factory=dict)
    source_product_deleted: bool = False
    source_product_deleted_message: str | None = None
    locked: bool = False
    locked_reason: str | None = None
    price_editable: bool = True
    price_locked_reason: str | None = None


class BusinessPiLineInput(BusinessPiDraftLineInput):
    product_name: str
    specification_packing: str
    order_quantity: Decimal = Field(gt=0)
    unit: str


class BusinessPiDraftInput(BaseModel):
    order_no: str = ""
    pi_number: str = ""
    pi_date: str = ""
    delivery_date: str = ""
    customer: BusinessCustomerInput
    payment_terms: str = "100% PAID BEFORE ARRIVAL"
    trade_terms: str = "FOB NINGBO"
    port_of_departure: str = "NINGBO CHINA"
    port_of_destination: str = ""
    shipment: str = "By sea"
    currency: str = "USD"
    discount_amount: Decimal = Decimal("0")
    detail_remark: str = ""
    lines: list[BusinessPiDraftLineInput] = Field(default_factory=list)


class BusinessPiInput(BusinessPiDraftInput):
    order_no: str
    pi_number: str = ""
    pi_date: str
    delivery_date: str
    customer: BusinessCustomerInput
    payment_terms: str = "100% PAID BEFORE ARRIVAL"
    trade_terms: str = "FOB NINGBO"
    port_of_departure: str = "NINGBO CHINA"
    port_of_destination: str = ""
    shipment: str = "By sea"
    currency: str = "USD"
    lines: list[BusinessPiLineInput]


class BusinessComputedLine(BaseModel):
    sequence: int
    product_id: str | None = None
    item_no: str
    product_name: str
    chinese_name: str = ""
    specification: str = ""
    display_specification: str = ""
    english_specification: str = ""
    chinese_specification: str = ""
    chinese_packing: str = ""
    specification_packing: str
    color_detail: str
    order_quantity: Decimal
    unit: str
    unit_price: Decimal
    amount: Decimal
    packages: Decimal
    volume: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    package_unit: str
    image_paths: list[str]
    large_image: bool = False
    moq_remark: str
    factory: str
    purchase_unit_price: Decimal | None = None
    product_category: str


class BusinessGeneratedFile(BaseModel):
    file_name: str
    storage_path: str
    mime_type: str
    file_size: int
    file_hash: str
    source_content_hash: str | None = None
    document_image_profile: dict[str, Any] | None = None
    storage_object_id: str | None = None
    version_id: str | None = None
    first_replica: Literal["r2", "nas"] | None = None
    synchronization_state: str | None = None
    content_base64: str | None = None


class BusinessFileGenerateRequest(BaseModel):
    background: bool = False
    expected_source_updated_at: str | None = None
    workflow_run_id: str
    requested_by_account_id: str | None = None
    now: str
    include_content_base64: bool = False
    pi: BusinessPiInput


class BusinessFileGenerateResult(BaseModel):
    task: dict[str, Any] | None = None
    workflow_run_id: str
    workflow_kind: Literal["pi"]
    business_key: str
    status: str
    snapshot: dict[str, Any]
    files: list[BusinessGeneratedFile]


class BusinessPiRecordSaveRequest(BaseModel):
    expected_source_updated_at: str | None = None
    pi_id: str
    pi: BusinessPiDraftInput
    status: str = "编辑中"
    requested_by_account_id: str | None = None
    generated_files: list[BusinessGeneratedFile] = Field(default_factory=list)
    purchase_contract_no: str | None = None
    remark: str | None = None


class BusinessPiLinePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line_id: str = Field(min_length=1, max_length=128)
    fields: dict[str, Any]


class BusinessPiRecordPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_source_updated_at: str = Field(min_length=1, max_length=128)
    status: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    customer: dict[str, Any] = Field(default_factory=dict)
    lines: list[BusinessPiLinePatch] = Field(default_factory=list, max_length=2000)
    requested_by_account_id: str | None = None


class BusinessPiRecordDirectoryFieldsUpdate(BaseModel):
    purchase_contract_no: str | None = None
    remark: str | None = None


class BusinessPiLineImagesAttachRequest(BaseModel):
    storage_paths: list[str] = Field(min_length=1, max_length=20)


class BusinessPiLineImagesAttachResult(BaseModel):
    pi_id: str
    line_id: str
    image_paths: list[str]
    updated_at: str
    generated_files_stale: bool


class BusinessPiRecordSummary(BaseModel):
    pi_id: str
    order_no: str
    customer_name: str | None = None
    status: str
    total_amount: str
    total_volume: str = "0"
    purchase_contract_no: str = ""
    remark: str = ""
    price_changed_since_generation: bool = False
    created_at: str
    updated_at: str


class BusinessPiRecordDetail(BusinessPiRecordSummary):
    save_baseline: dict[str, Any] | None = None
    pi: dict[str, Any]
    snapshot: dict[str, Any]
    generated_files: list[dict[str, Any]] = Field(default_factory=list)
    generated_files_stale: bool = False
    price_modified_after_handoff: bool = False


class BusinessPiLinePriceUpdate(BaseModel):
    unit_price: Decimal | None = Field(default=None, ge=0)
    purchase_unit_price: Decimal | None = Field(default=None, ge=0)
    actor_account_id: str


class BusinessPiLinePriceUpdateResult(BaseModel):
    record: BusinessPiRecordDetail
    updated_counts: dict[str, int] = Field(default_factory=dict)
    preserved_manual_counts: dict[str, int] = Field(default_factory=dict)


class BusinessPiLineProductSourceRefreshResult(BaseModel):
    record: BusinessPiRecordDetail
    refreshed_fields: list[str] = Field(default_factory=list)


class BusinessPiRecordListResult(BaseModel):
    records: list[BusinessPiRecordSummary]


class BusinessPiRecordListSummary(BaseModel):
    total: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)


class BusinessPiRecordCursorPage(BaseModel):
    items: list[BusinessPiRecordSummary]
    nextCursor: str | None = None
    hasMore: bool = False
    summary: BusinessPiRecordListSummary


class BusinessPiRecordIdentity(BaseModel):
    pi_id: str = ""
    order_no: str = ""
    exists: bool = False


class BusinessPiProductImage(BaseModel):
    path: str
    url: str


class BusinessPiProductImageGroup(BaseModel):
    pi_id: str
    order_no: str
    created_at: str
    images: list[BusinessPiProductImage]
    source_kind: str = "pi"
    invoice_no: str | None = None


class BusinessPiProductImagesResult(BaseModel):
    groups: list[BusinessPiProductImageGroup]
    page: int
    page_size: int
    has_more: bool
    total_pi_count: int


class BusinessPiRecordDeleteResult(BaseModel):
    deleted: bool
    pi_id: str
    deleted_files: int = 0
