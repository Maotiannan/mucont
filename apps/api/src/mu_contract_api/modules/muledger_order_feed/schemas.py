import re
from datetime import UTC, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


MAX_SOURCE_VERSION = 2_147_483_647
MAX_CURSOR = 9_223_372_036_854_775_807
UTC_TIMESTAMP_PATTERN = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-5][0-9](?:\.[0-9]{1,3})?Z$"
)
SNAPSHOT_CURSOR_PATTERN = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")


def _to_camel(value: str) -> str:
    head, *tail = value.split("_")
    return head + "".join(part.capitalize() for part in tail)


class _StrictContractModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=_to_camel,
        extra="forbid",
        strict=True,
    )


def utc_z(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("UTC serialization requires a timezone-aware datetime")
    normalized = value.astimezone(UTC)
    timespec = "milliseconds" if normalized.microsecond else "seconds"
    return normalized.isoformat(timespec=timespec).replace("+00:00", "Z")


def validate_normal_pi_id(value: str) -> str:
    if not 1 <= len(value) <= 64:
        raise ValueError("PI ID must contain between 1 and 64 characters")
    if value != value.strip():
        raise ValueError("PI ID must not start or end with whitespace")
    return value


def validate_normal_order_no(value: str) -> str:
    if not 1 <= len(value) <= 191:
        raise ValueError("ORDER NO must contain between 1 and 191 characters")
    if not any(not character.isspace() for character in value):
        raise ValueError("ORDER NO must contain a non-whitespace character")
    return value


def _validate_utc_timestamp(value: str) -> str:
    if UTC_TIMESTAMP_PATTERN.fullmatch(value) is None:
        raise ValueError("timestamp must use the UTC Z contract format")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise ValueError("timestamp must be a valid UTC datetime") from exc
    return value


def _validate_cursor(value: str) -> str:
    if not value.isascii() or not value.isdigit():
        raise ValueError("cursor must be an unsigned decimal string")
    if len(value) > 1 and value.startswith("0"):
        raise ValueError("cursor must use canonical decimal notation")
    if int(value) > MAX_CURSOR:
        raise ValueError("cursor exceeds signed BIGINT range")
    return value


def _validate_uuid(value: str) -> str:
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError) as exc:
        raise ValueError("event ID must be a UUID") from exc
    if str(parsed) != value.lower():
        raise ValueError("event ID must use canonical UUID notation")
    return value


def _validate_schema_version(value: object) -> int:
    if type(value) is not int or value != 1:
        raise ValueError("schemaVersion must be the integer 1")
    return value


class MuLedgerOrderSource(_StrictContractModel):
    system: Literal["MU_CONTRACT"]
    pi_id: str
    version: int = Field(ge=1, le=MAX_SOURCE_VERSION)

    _validate_pi_id = field_validator("pi_id")(validate_normal_pi_id)


class MuLedgerOrderState(_StrictContractModel):
    order_no: str
    previous_order_no: str | None
    pi_created_at: str
    active: bool
    deleted_at: str | None

    _validate_order_no = field_validator("order_no")(validate_normal_order_no)
    _validate_previous_order_no = field_validator("previous_order_no")(
        lambda value: None if value is None else validate_normal_order_no(value)
    )
    _validate_pi_created_at = field_validator("pi_created_at")(_validate_utc_timestamp)
    _validate_deleted_at = field_validator("deleted_at")(
        lambda value: None if value is None else _validate_utc_timestamp(value)
    )

    @model_validator(mode="after")
    def validate_active_state(self) -> Self:
        if self.active and self.deleted_at is not None:
            raise ValueError("active orders cannot have deletedAt")
        if not self.active and self.deleted_at is None:
            raise ValueError("inactive orders require deletedAt")
        return self


class MuLedgerOfficialAmount(_StrictContractModel):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    value: str = Field(max_length=19, pattern=r"^(?:0|[1-9][0-9]{0,15})\.[0-9]{2}$")
    generated_at: str
    generation_run_id: str = Field(min_length=1, max_length=64)

    _validate_generated_at = field_validator("generated_at")(_validate_utc_timestamp)

    @field_validator("generation_run_id")
    @classmethod
    def validate_generation_run_id(cls, value: str) -> str:
        if not any(not character.isspace() for character in value):
            raise ValueError("generationRunId must contain a non-whitespace character")
        return value


EventType = Literal[
    "PI_ORDER_LINKED",
    "PI_ORDER_RENAMED",
    "PI_FORMAL_PDF_GENERATED",
    "PI_SOURCE_DEACTIVATED",
]
EventReason = Literal[
    "ORDER_ASSIGNED",
    "ORDER_CHANGED",
    "FORMAL_PDF_GENERATED",
    "FORMAL_PDF_REGENERATED",
    "PI_DELETED",
    "ORDER_UNLINKED",
]


class MuLedgerOrderEventPayload(_StrictContractModel):
    cursor: str = Field(max_length=19)
    event_id: str = Field(min_length=36, max_length=36)
    event_type: EventType
    reason: EventReason
    occurred_at: str
    source: MuLedgerOrderSource
    order: MuLedgerOrderState
    official_amount: MuLedgerOfficialAmount | None

    _validate_event_cursor = field_validator("cursor")(_validate_cursor)
    _validate_event_id = field_validator("event_id")(_validate_uuid)
    _validate_occurred_at = field_validator("occurred_at")(_validate_utc_timestamp)

    @model_validator(mode="after")
    def validate_event_combination(self) -> Self:
        if self.event_type == "PI_ORDER_LINKED":
            valid = (
                self.reason == "ORDER_ASSIGNED"
                and self.order.active
                and self.order.previous_order_no is None
            )
        elif self.event_type == "PI_ORDER_RENAMED":
            valid = (
                self.reason == "ORDER_CHANGED"
                and self.order.active
                and self.order.previous_order_no is not None
            )
        elif self.event_type == "PI_FORMAL_PDF_GENERATED":
            valid = (
                self.reason in {"FORMAL_PDF_GENERATED", "FORMAL_PDF_REGENERATED"}
                and self.order.active
                and self.order.previous_order_no is None
                and self.official_amount is not None
            )
        else:
            valid = (
                self.reason in {"PI_DELETED", "ORDER_UNLINKED"}
                and not self.order.active
                and self.order.previous_order_no is None
            )
        if not valid:
            raise ValueError("event fields do not form a valid MULEDGER v1 event")
        return self


class MuLedgerOrderSnapshotItem(_StrictContractModel):
    source: MuLedgerOrderSource
    order: MuLedgerOrderState
    official_amount: MuLedgerOfficialAmount | None

    @model_validator(mode="after")
    def validate_current_order_state(self) -> Self:
        if self.order.previous_order_no is not None:
            raise ValueError("snapshot orders cannot contain previousOrderNo")
        return self


class MuLedgerOrderEventPage(_StrictContractModel):
    schema_version: Literal[1]
    events: list[MuLedgerOrderEventPayload] = Field(max_length=500)
    next_cursor: str | None
    has_more: bool

    _validate_exact_schema_version = field_validator("schema_version", mode="before")(
        _validate_schema_version
    )
    _validate_next_cursor = field_validator("next_cursor")(
        lambda value: None if value is None else _validate_cursor(value)
    )


class MuLedgerOrderSnapshotPage(_StrictContractModel):
    schema_version: Literal[1]
    items: list[MuLedgerOrderSnapshotItem] = Field(max_length=500)
    event_high_watermark: str = Field(max_length=19)
    next_after: str | None
    has_more: bool

    _validate_exact_schema_version = field_validator("schema_version", mode="before")(
        _validate_schema_version
    )
    _validate_event_high_watermark = field_validator("event_high_watermark")(_validate_cursor)

    @field_validator("next_after")
    @classmethod
    def validate_next_after(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not 1 <= len(value) <= 256 or SNAPSHOT_CURSOR_PATTERN.fullmatch(value) is None:
            raise ValueError("nextAfter must be a compact payload.signature token")
        return value
