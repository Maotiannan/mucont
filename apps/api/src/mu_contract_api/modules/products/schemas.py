from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mu_contract_api.modules.file_storage.schemas import DurableFileReference


SHARED_ATTACHMENT_FIELDS = (
    "delivery_place",
    "color_quantity_note",
    "show_color_quantity_note",
    "packing_text",
    "packing_image_paths",
    "quality_text",
    "other_requirements",
    "side_mark_text",
    "side_mark_image_path",
)


class ProductSourceDraft(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    source_record_id: str
    item_no: str
    customer_item_no: str | None = None
    customer_no: str | None = None
    customer_short_name: str | None = None
    chinese_name: str | None = None
    english_name: str
    product_type: str = "unclassified"
    chinese_specification: str | None = None
    english_specification: str | None = None
    material: str | None = None
    unit: str | None = None
    packing: str | None = None
    outer_capacity: Decimal = Field(default=Decimal("0"))
    carton_unit: str | None = None
    outer_length: Decimal = Field(default=Decimal("0"))
    outer_width: Decimal = Field(default=Decimal("0"))
    outer_height: Decimal = Field(default=Decimal("0"))
    outer_volume: Decimal = Field(default=Decimal("0"))
    outer_gross_weight: Decimal = Field(default=Decimal("0"))
    outer_net_weight: Decimal = Field(default=Decimal("0"))
    raw_snapshot: dict[str, Any]


class ProductOverrideInput(BaseModel):
    display_name: str | None = None
    display_specification: str | None = None
    english_specification: str | None = None
    chinese_name: str | None = None
    chinese_specification: str | None = None
    chinese_packing: str | None = None
    material: str | None = None
    packing: str | None = None
    outer_capacity: Decimal | None = None
    outer_length: Decimal | None = None
    outer_width: Decimal | None = None
    outer_height: Decimal | None = None
    outer_volume: Decimal | None = None
    outer_gross_weight: Decimal | None = None
    outer_net_weight: Decimal | None = None
    visible_by_default: bool | None = None
    category: str | None = None
    default_factory: str | None = None
    default_purchase_unit_price: Decimal | None = None
    purchase_unit: str | None = None
    english_unit: str | None = None
    purchase_currency: str | None = None
    default_quote_unit_price: Decimal | None = None
    english_packing: str | None = None
    pending_english_packing: str | None = None
    english_packing_confirmed: bool | None = None
    moq_remark: str | None = None
    pi_large_image_override: bool | None = None

    @field_validator(
        "outer_capacity",
        "outer_length",
        "outer_width",
        "outer_height",
        "outer_volume",
        "outer_gross_weight",
        "outer_net_weight",
        "default_purchase_unit_price",
        "default_quote_unit_price",
        mode="before",
    )
    @classmethod
    def _blank_decimal_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class ProductAttachmentDefaultInput(BaseModel):
    customer_key: str | None = None
    override_fields: list[str] = Field(default_factory=list)
    delivery_place: str | None = None
    color_quantity_note: str | None = None
    show_color_quantity_note: bool = True
    product_image_paths: list[str] = Field(default_factory=list)
    packing_text: str | None = None
    packing_image_paths: list[str] = Field(default_factory=list)
    quality_text: str | None = None
    product_requirements: list[dict[str, Any]] = Field(default_factory=list)
    other_requirements: list[dict[str, Any]] = Field(default_factory=list)
    mark_image_path: str | None = None
    side_mark_image_path: str | None = None
    side_mark_text: str | None = None
    durable_file_refs: list[DurableFileReference] = Field(default_factory=list)

    @field_validator("override_fields")
    @classmethod
    def _validate_override_fields(cls, value: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(field.strip() for field in value if field.strip()))
        unsupported = sorted(set(normalized) - set(SHARED_ATTACHMENT_FIELDS))
        if unsupported:
            raise ValueError(f"不支持的合同附页专属字段：{', '.join(unsupported)}")
        return [field for field in SHARED_ATTACHMENT_FIELDS if field in normalized]


class ProductMaintenanceReviewInput(BaseModel):
    maintenance_status: str = "draft"
    maintenance_note: str | None = None
    maintenance_reviewed_by_account_id: str | None = None


class ProductMaintenanceUpdateInput(BaseModel):
    item_no: str | None = None
    business_defaults: ProductOverrideInput = Field(default_factory=ProductOverrideInput)
    attachment_defaults: ProductAttachmentDefaultInput = Field(default_factory=ProductAttachmentDefaultInput)
    review: ProductMaintenanceReviewInput = Field(default_factory=ProductMaintenanceReviewInput)
    bulk_target_product_ids: list[str] = Field(default_factory=list)
    updated_at: str | None = None


class ProductCategoryAttachmentDefaultInput(BaseModel):
    delivery_place: str | None = None
    color_quantity_note: str | None = None
    show_color_quantity_note: bool = True
    packing_text: str | None = None
    packing_image_paths: list[str] = Field(default_factory=list)
    quality_text: str | None = None
    other_requirements: list[dict[str, Any]] = Field(default_factory=list)
    side_mark_text: str | None = None
    side_mark_image_path: str | None = None
    show_purchase_contract_no_in_header: bool = False
    updated_by_account_id: str | None = None
    updated_at: str | None = None
    durable_file_refs: list[DurableFileReference] = Field(default_factory=list)


class ProductCategoryAttachmentDefaultOutput(ProductCategoryAttachmentDefaultInput):
    category: str
    created_at: str | None = None


class ProductCategoryDisplayPreferenceInput(BaseModel):
    pi_large_image_default: bool = False
    updated_by_account_id: str | None = None
    updated_at: str | None = None


class ProductCategoryDisplayPreferenceOutput(ProductCategoryDisplayPreferenceInput):
    category: str
    created_at: str | None = None


class ProductDeleteBatchRequest(BaseModel):
    product_ids: list[str] = Field(min_length=1)
    requested_by_account_id: str | None = None


class ProductDeleteImpact(BaseModel):
    product_id: str
    item_no: str
    pi_line_count: int = 0
    purchase_line_count: int = 0
    attachment_file_count: int = 0
    worklist_row_count: int = 0
    downstream_row_count: int = 0
    historical_photo_count: int = 0


class ProductDeletePreview(BaseModel):
    impacts: list[ProductDeleteImpact]


class ProductDeleteResult(BaseModel):
    deleted_product_ids: list[str]
    released_item_nos: list[str]
    retained_photo_count: int


class ContractGraphicAssetVersionOutput(BaseModel):
    version_id: str
    version_no: int
    file_name: str
    content_type: str
    original_storage_path: str
    preview_storage_path: str
    file_size: int
    file_hash: str
    conversion_status: str
    created_at: str
    preview_url: str


class ContractGraphicAssetOutput(BaseModel):
    share_count: int | None = None
    shared_read_only: bool = False
    asset_id: str
    reference_name: str
    display_name: str
    asset_type: str
    categories: list[str] = Field(default_factory=list)
    product_ids: list[str] = Field(default_factory=list)
    item_nos: list[str] = Field(default_factory=list)
    customer_keys: list[str] = Field(default_factory=list)
    is_active: bool = True
    notes: str | None = None
    match_level: str | None = None
    created_at: str
    updated_at: str
    active_version: ContractGraphicAssetVersionOutput | None = None
    conversion_status: str = "metadata-only"


class ContractGraphicAssetUpsertInput(BaseModel):
    asset_id: str | None = None
    reference_name: str
    display_name: str | None = None
    asset_type: str
    categories: list[str]
    product_ids: list[str] = Field(default_factory=list)
    item_nos: list[str] = Field(default_factory=list)
    customer_keys: list[str] = Field(default_factory=list)
    is_active: bool = True
    notes: str | None = None
    file_name: str | None = None
    content_base64: str | None = None
    content_type: str | None = None
    durable_file_ref: DurableFileReference | None = None


class ContractGraphicAssetListOutput(BaseModel):
    assets: list[ContractGraphicAssetOutput]


class ContractGraphicCandidateContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=128)
    customer_key: str = Field(default="", max_length=255)
    product_id: str = Field(default="", max_length=128)
    item_no: str = Field(default="", max_length=255)
    category: str = Field(default="", max_length=255)


class ContractGraphicCandidatesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contexts: list[ContractGraphicCandidateContext] = Field(max_length=100)
    modules: list[Literal["packing", "quality", "other", "side_mark"]] = Field(min_length=1, max_length=4)
    include_globals: bool = False

    @model_validator(mode="after")
    def unique_keys(self):
        if len({item.key for item in self.contexts}) != len(self.contexts):
            raise ValueError("candidate context keys must be unique")
        if len(set(self.modules)) != len(self.modules):
            raise ValueError("candidate modules must be unique")
        return self


class ContractAttachmentTemplateInput(BaseModel):
    product_id: str | None = None
    category: str
    customer_key: str | None = None
    customer_exclusive: bool = False
    delivery_place: str | None = None
    color_quantity_note: str | None = None
    show_color_quantity_note: bool = True
    packing_text: str | None = None
    quality_text: str | None = None
    other_requirements_text: str | None = None
    side_mark_text: str | None = None
    is_active: bool = True
    updated_at: str | None = None


class ContractAttachmentTemplateOutput(ContractAttachmentTemplateInput):
    template_id: str
    scope: str
    updated_at: str


class ProductTransactionRow(BaseModel):
    order_no: str = ""
    factory: str = ""
    unit_price: str = ""
    purchase_unit_price: str = ""
    unit: str = ""
    specification: str = ""
    english_packing: str = ""
    order_quantity: str = ""


class ProductTransactionHistoryResult(BaseModel):
    sales: list[ProductTransactionRow] = Field(default_factory=list)
    purchases: list[ProductTransactionRow] = Field(default_factory=list)
