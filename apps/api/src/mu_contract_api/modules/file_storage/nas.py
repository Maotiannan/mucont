from __future__ import annotations

import hashlib
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Iterator

from mu_contract_api.modules.file_storage.schemas import (
    ByteRange,
    FileMetadata,
    ReplicaIntegrityError,
    ReplicaReceipt,
    ReplicaUnavailableError,
    normalize_logical_path,
)
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_runtime import StorageRuntime, StorageUnavailableError


REFERENCE_ROOTS = frozenset({"PI", "INV", "Contract attach", "PRODUCTS", "mark"})


class NasReplicaAdapter:
    def __init__(
        self,
        *,
        storage_root: Path | str,
        project_root: Path | str,
        runtime: StorageRuntime | None = None,
    ) -> None:
        self.storage = LocalStorageService(root=storage_root, runtime=runtime)
        self.references = LocalStorageService(root=project_root, runtime=runtime)

    def put(
        self,
        *,
        key: str,
        source: BinaryIO,
        size: int,
        metadata: FileMetadata,
    ) -> ReplicaReceipt:
        logical_path = normalize_logical_path(key)
        if size != metadata.byte_size:
            raise ReplicaIntegrityError("nas_expected_size_mismatch")
        service = self._service(logical_path)
        try:
            stored = service.write_stream(
                logical_path,
                source,
                file_name=metadata.file_name,
                expected_size=metadata.byte_size,
                expected_sha256=metadata.sha256,
            )
        except StorageUnavailableError as exc:
            raise ReplicaUnavailableError("nas_write_failed") from exc
        return ReplicaReceipt(
            key=logical_path,
            byte_size=stored.file_size,
            sha256=stored.file_hash,
        )

    def head(self, *, key: str) -> ReplicaReceipt | None:
        logical_path = normalize_logical_path(key)
        service = self._service(logical_path)
        try:
            digest = hashlib.sha256()
            byte_size = 0
            with service.open_file(logical_path) as handle:
                while chunk := handle.read(1024 * 1024):
                    digest.update(chunk)
                    byte_size += len(chunk)
        except FileNotFoundError:
            return None
        except StorageUnavailableError as exc:
            raise ReplicaUnavailableError("nas_head_failed") from exc
        except OSError as exc:
            if service.runtime is not None:
                service.runtime.mark_io_failure(exc)
            raise ReplicaUnavailableError("nas_head_failed") from exc
        return ReplicaReceipt(
            key=logical_path,
            byte_size=byte_size,
            sha256=digest.hexdigest(),
        )

    @contextmanager
    def open(
        self,
        *,
        key: str,
        byte_range: ByteRange | None = None,
    ) -> Iterator[BinaryIO]:
        logical_path = normalize_logical_path(key)
        try:
            handle = self._service(logical_path).open_file(logical_path)
        except StorageUnavailableError as exc:
            raise ReplicaUnavailableError("nas_read_failed") from exc
        service = self._service(logical_path)
        try:
            if byte_range is None:
                yield handle
                return
            handle.seek(byte_range.start)
            content = handle.read(byte_range.end - byte_range.start + 1)
            with BytesIO(content) as ranged:
                yield ranged
        except OSError as exc:
            if service.runtime is not None:
                service.runtime.mark_io_failure(exc)
            raise ReplicaUnavailableError("nas_read_failed") from exc
        finally:
            handle.close()

    def delete(self, *, key: str) -> None:
        logical_path = normalize_logical_path(key)
        try:
            self._service(logical_path).delete_path(logical_path)
        except StorageUnavailableError as exc:
            raise ReplicaUnavailableError("nas_delete_failed") from exc

    def _service(self, logical_path: str) -> LocalStorageService:
        first_part = logical_path.split("/", 1)[0]
        return self.references if first_part in REFERENCE_ROOTS else self.storage
