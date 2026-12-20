from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


SettingValueType = Literal[
    "string",
    "integer",
    "decimal",
    "boolean",
    "json",
    "language",
    "string_list",
]


class SettingDefinition(BaseModel):
    key: str
    value_type: SettingValueType
    default_value: Any = None
    group: str
    description: str | None = None
    is_secret: bool = False


class SettingOverride(BaseModel):
    key: str
    value: Any = None
    scope_type: str = "global"
    scope_id: str | None = None
    updated_by_account_id: str | None = None


class ResolvedSetting(BaseModel):
    key: str
    value_type: SettingValueType
    value: Any = None
    source: Literal["default", "override"]
    group: str
    is_secret: bool = False


class AuditEventInput(BaseModel):
    actor_account_id: str | None = None
    action: str
    object_type: str
    object_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str | None = None


class AuditEvent(BaseModel):
    actor_account_id: str | None = None
    action: str
    object_type: str
    object_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str
    created_at: str


OperationEventResult = Literal["success", "failure", "warning", "partial"]


class OperationEventGroup(BaseModel):
    label: str = Field(min_length=1, max_length=128)
    items: list[str] = Field(default_factory=list, max_length=200)


class OperationEventInput(BaseModel):
    actor_account_id: str | None = None
    action: str = Field(min_length=1, max_length=128)
    object_type: str = Field(min_length=1, max_length=64)
    object_id: str | None = Field(default=None, max_length=64)
    result: OperationEventResult
    title: str = Field(min_length=1, max_length=255)
    summary: str | None = Field(default=None, max_length=2000)
    groups: list[OperationEventGroup] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("action")
    @classmethod
    def reject_non_mutating_actions(cls, value: str) -> str:
        normalized = value.strip()
        terminal = normalized.rsplit(".", 1)[-1].lower()
        if terminal in {"read", "search", "filter", "list", "open", "view"}:
            raise ValueError("普通读取、搜索和筛选不写入操作记录")
        return normalized


class OperationEvent(BaseModel):
    id: str
    actor_account_id: str | None = None
    action: str
    object_type: str
    object_id: str | None = None
    result: OperationEventResult
    title: str
    summary: str | None = None
    groups: list[OperationEventGroup] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    correlation_id: str
    created_at: str


class OperationEventPage(BaseModel):
    items: list[OperationEvent]
    total: int
    page: int
    page_size: int
    days: int


class StoredFile(BaseModel):
    file_name: str
    storage_path: str
    file_size: int
    file_hash: str


class DeletedFileAudit(BaseModel):
    file_name: str
    storage_path: str
    file_size: int
    file_hash: str
    deleted_by_account_id: str | None = None
    deleted_at: str
    reason: str | None = None
    physically_deleted: bool


class FileReplacementResult(BaseModel):
    current_file: StoredFile
    deleted_file: DeletedFileAudit | None = None


class DocumentJobInput(BaseModel):
    job_type: str
    object_type: str
    object_id: str
    payload_snapshot: dict[str, Any]
    requested_by_account_id: str | None = None
    max_attempts: int = 3
    idempotency_key: str | None = None
    input_version: str | None = None
    execution_mode: Literal["inline", "background"] = "inline"


class DocumentJob(BaseModel):
    id: str
    job_type: str
    object_type: str
    object_id: str
    status: Literal[
        "queued",
        "running",
        "partial_success",
        "succeeded",
        "failed",
        "cancelled",
        "needs_regeneration",
    ]
    payload_snapshot: dict[str, Any]
    requested_by_account_id: str | None = None
    attempts: int = 0
    max_attempts: int = 3
    result_file_path: str | None = None
    result_storage_object_id: str | None = None
    result_version_id: str | None = None
    error_message: str | None = None
    can_retry: bool = False
    idempotency_key: str | None = None
    input_version: str | None = None
    execution_mode: Literal["inline", "background"] = "inline"
    created_at: str
    updated_at: str


NotificationChannel = Literal["in_app", "email"]


class NotificationTemplate(BaseModel):
    key: str
    channel: NotificationChannel
    language: str
    subject_template: str | None = None
    body_template: str
    required_variables: list[str] = Field(default_factory=list)
    enabled: bool = True


class NotificationRenderRequest(BaseModel):
    template_key: str
    channel: NotificationChannel
    preferred_language: str
    fallback_language: str = "en"
    variables: dict[str, Any] = Field(default_factory=dict)
    templates: list[NotificationTemplate]
    channel_switches: dict[NotificationChannel, bool] = Field(default_factory=dict)
    recipient_account_id: str | None = None
    object_type: str | None = None
    object_id: str | None = None


class NotificationEvent(BaseModel):
    template_key: str
    channel: NotificationChannel
    language: str
    subject: str | None = None
    body: str
    recipient_account_id: str | None = None
    object_type: str | None = None
    object_id: str | None = None
    status: Literal["queued", "skipped"]
    skip_reason: str | None = None


JsonReady = str | int | float | bool | None | Decimal | list[Any] | dict[str, Any]
