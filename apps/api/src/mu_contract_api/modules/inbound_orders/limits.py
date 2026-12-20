from __future__ import annotations

from dataclasses import dataclass
from tempfile import SpooledTemporaryFile
from typing import BinaryIO

from fastapi import UploadFile

from mu_contract_api.core.config import Settings


_UPLOAD_CHUNK_BYTES = 64 * 1024


class InboundOrderResourceLimitError(ValueError):
    pass


@dataclass(frozen=True)
class InboundOrderRuntimeLimits:
    max_upload_bytes: int
    max_import_rows: int
    max_supplied_rows: int
    max_documents: int
    max_output_bytes: int
    spool_memory_bytes: int
    generation_concurrency: int
    source_lock_retry_attempts: int
    source_lock_retry_seconds: float

    @classmethod
    def from_settings(cls, settings: Settings) -> InboundOrderRuntimeLimits:
        return cls(
            max_upload_bytes=settings.inbound_order_max_upload_bytes,
            max_import_rows=settings.inbound_order_max_import_rows,
            max_supplied_rows=settings.inbound_order_max_supplied_rows,
            max_documents=settings.inbound_order_max_documents,
            max_output_bytes=settings.inbound_order_max_output_bytes,
            spool_memory_bytes=settings.inbound_order_spool_memory_bytes,
            generation_concurrency=settings.inbound_order_generation_concurrency,
            source_lock_retry_attempts=settings.inbound_order_source_lock_retry_attempts,
            source_lock_retry_seconds=settings.inbound_order_source_lock_retry_seconds,
        )


def enforce_import_row_limit(row_count: int, *, max_rows: int) -> None:
    if row_count > max_rows:
        raise InboundOrderResourceLimitError(
            f"导入数据最多允许 {max_rows} 行，请拆分后重试"
        )


def enforce_supplied_row_limit(row_count: int, *, max_rows: int) -> None:
    if row_count > max_rows:
        raise InboundOrderResourceLimitError(
            f"手工或修订数据最多允许 {max_rows} 行，请拆分后重试"
        )


async def copy_bounded_upload(
    upload: UploadFile,
    *,
    max_bytes: int,
    spool_bytes: int,
) -> BinaryIO:
    output = SpooledTemporaryFile(max_size=spool_bytes, mode="w+b")
    total = 0
    try:
        while chunk := await upload.read(_UPLOAD_CHUNK_BYTES):
            total += len(chunk)
            if total > max_bytes:
                raise InboundOrderResourceLimitError(
                    f"上传文件超过允许的 {max_bytes} 字节，请缩小文件后重试"
                )
            output.write(chunk)
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise
