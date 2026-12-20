from pydantic import BaseModel, Field

from mu_contract_api.modules.file_storage.schemas import DurableFileReference


class FactoryProfileInput(BaseModel):
    short_name: str | None = Field(default=None, max_length=255)
    full_name: str | None = None
    production_address: str | None = None
    unified_social_credit_code: str | None = None
    payment_name: str | None = None
    bank_account: str | None = None
    bank_name: str | None = None
    invoice_product_name: str | None = None
    invoice_address: str | None = None
    invoice_unit: str | None = None


class FactoryProfileAttachmentInput(BaseModel):
    file_name: str | None = None
    content_base64: str | None = None
    content_type: str = "application/octet-stream"
    durable_file_ref: DurableFileReference | None = None


class ExternalFactoryProfileLookupInput(BaseModel):
    name: str
    field: str | None = None


class FactoryProfileAttachmentOutput(BaseModel):
    id: str
    file_name: str
    storage_path: str
    content_type: str | None = None
    file_size: int
    created_at: str
    recognition_status: str
    last_recognized_at: str | None = None
    last_recognition_run_id: str | None = None
    download_url: str


class FactoryProfileOutput(BaseModel):
    creator_name: str | None = None
    owner_name: str | None = None
    creator_backfilled: bool = False
    can_manage: bool = False
    can_disable: bool = False
    share_scope: str = "OWNER_UP"
    id: str
    short_name: str
    full_name: str | None = None
    production_address: str | None = None
    unified_social_credit_code: str | None = None
    payment_name: str | None = None
    bank_account: str | None = None
    bank_name: str | None = None
    invoice_product_name: str | None = None
    invoice_address: str | None = None
    invoice_unit: str | None = None
    status: str
    created_at: str
    updated_at: str
    attachments: list[FactoryProfileAttachmentOutput] = Field(default_factory=list)


class FactoryProfileListOutput(BaseModel):
    factories: list[FactoryProfileOutput]
    total: int


class ExternalFactoryProfileLookupOutput(BaseModel):
    id: str
    short_name: str
    full_name: str | None = None
    production_address: str | None = None
    unified_social_credit_code: str | None = None
    payment_name: str | None = None
    bank_account: str | None = None
    bank_name: str | None = None
    invoice_product_name: str | None = None
    invoice_address: str | None = None
    invoice_unit: str | None = None


class FactoryRecognitionConflictOutput(BaseModel):
    field: str
    label: str
    current_value: str
    recognized_value: str


class FactoryRecognitionApplyInput(BaseModel):
    fields: list[str] = Field(default_factory=list)


class FactoryRecognitionRunOutput(BaseModel):
    run_id: str
    status: str
    factory: FactoryProfileOutput
    attachment: FactoryProfileAttachmentOutput
    auto_applied_fields: dict[str, str] = Field(default_factory=dict)
    conflict_fields: list[FactoryRecognitionConflictOutput] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
