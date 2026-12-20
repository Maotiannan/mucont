from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePath
import re
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, field_validator


class FileOwner(BaseModel):
    object_type: str = Field(min_length=1, max_length=64)
    object_id: str = Field(min_length=1, max_length=128)
    role: str = Field(min_length=1, max_length=64)
    link_key: str = Field(default="current", min_length=1, max_length=128)
    link_kind: Literal["current", "snapshot"] = "current"

    @field_validator("object_type", "object_id", "role", "link_key")
    @classmethod
    def normalize_identity(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("file owner identity must not be blank")
        return normalized


class PublishRequest(BaseModel):
    logical_path: str
    storage_object_id: str | None = Field(default=None, min_length=1, max_length=36)
    file_name: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)
    operation_scope: str = Field(min_length=1, max_length=191)
    idempotency_key: str = Field(min_length=1, max_length=191)
    actor_account_id: str | None = Field(default=None, max_length=36)
    owner: FileOwner

    @field_validator("logical_path")
    @classmethod
    def validate_logical_path(cls, value: str) -> str:
        return normalize_logical_path(value)

    @field_validator("file_name", "operation_scope", "idempotency_key")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("file publication fields must not be blank")
        return normalized


class DurableFileReference(BaseModel):
    storage_object_id: str = Field(min_length=1, max_length=36)
    version_id: str = Field(min_length=1, max_length=36)
    logical_path: str

    @field_validator("logical_path")
    @classmethod
    def validate_logical_path(cls, value: str) -> str:
        return normalize_logical_path(value)


@dataclass(frozen=True)
class FileMetadata:
    file_name: str
    content_type: str | None
    byte_size: int
    sha256: str
    content_md5: str | None


@dataclass(frozen=True)
class ReplicaReceipt:
    key: str
    byte_size: int
    sha256: str
    etag: str | None = None


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 0 or self.end < self.start:
            raise ValueError("invalid byte range")


def build_content_disposition(
    disposition: Literal["inline", "attachment"],
    file_name: str,
) -> str:
    if disposition not in {"inline", "attachment"}:
        raise ValueError("invalid content disposition")
    normalized = PurePath(file_name.replace("\\", "/")).name.replace("\r", "").replace("\n", "")
    if not normalized:
        normalized = "download"
    ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]+', "_", ascii_name).strip(" .") or "download"
    return (
        f'{disposition}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(normalized, safe='')}"
    )


class ReplicaError(RuntimeError):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


class ReplicaUnavailableError(ReplicaError):
    pass


class ReplicaWriteUnknownError(ReplicaError):
    pass


class ReplicaIntegrityError(ReplicaError):
    pass


def normalize_logical_path(value: str) -> str:
    normalized = value.strip().replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or normalized.startswith("/")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("logical file path must be a normalized relative path")
    return "/".join(parts)
