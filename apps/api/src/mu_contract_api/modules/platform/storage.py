import hashlib
import os
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from uuid import uuid4

from mu_contract_api.modules.platform.schemas import (
    DeletedFileAudit,
    FileReplacementResult,
    StoredFile,
)
from mu_contract_api.modules.platform.storage_runtime import (
    StorageRuntime,
    StorageUnavailableError,
)


class LocalStorageService:
    def __init__(self, *, root: Path | str, runtime: StorageRuntime | None = None) -> None:
        self.root = Path(root).resolve()
        self.runtime = runtime

    def write_file(self, relative_path: str, content: bytes, *, file_name: str) -> StoredFile:
        return self.write_stream(
            relative_path,
            BytesIO(content),
            file_name=file_name,
            expected_size=len(content),
            expected_sha256=hashlib.sha256(content).hexdigest(),
        )

    def write_stream(
        self,
        relative_path: str,
        source: BinaryIO,
        *,
        file_name: str,
        expected_size: int,
        expected_sha256: str,
        chunk_size: int = 1024 * 1024,
    ) -> StoredFile:
        storage_path = normalize_storage_path(relative_path)
        full_path = self._full_path(storage_path)
        incoming_root = self._full_path(".incoming")
        temporary_path = incoming_root / f"{uuid4().hex}.partial"
        write_scope = self.runtime.track_write() if self.runtime is not None else nullcontext()
        digest = hashlib.sha256()
        file_size = 0
        with write_scope:
            try:
                incoming_root.mkdir(parents=True, exist_ok=True)
                with temporary_path.open("xb") as handle:
                    while True:
                        try:
                            chunk = source.read(chunk_size)
                        except OSError as exc:
                            raise _SourceStreamError(exc) from exc
                        if not chunk:
                            break
                        handle.write(chunk)
                        digest.update(chunk)
                        file_size += len(chunk)
                    handle.flush()
                    os.fsync(handle.fileno())
                if file_size != expected_size or digest.hexdigest() != expected_sha256:
                    raise ValueError("streamed file does not match expected size or SHA-256")
                full_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(temporary_path, full_path)
            except _SourceStreamError as exc:
                temporary_path.unlink(missing_ok=True)
                raise exc.source_error
            except OSError as exc:
                temporary_path.unlink(missing_ok=True)
                if self.runtime is not None:
                    self.runtime.mark_io_failure(exc)
                raise StorageUnavailableError.public() from exc
            finally:
                temporary_path.unlink(missing_ok=True)
                self._remove_if_empty(incoming_root)
        return StoredFile(
            file_name=file_name,
            storage_path=storage_path,
            file_size=file_size,
            file_hash=digest.hexdigest(),
        )

    def read_file(self, relative_path: str) -> bytes:
        storage_path = normalize_storage_path(relative_path)
        if self.runtime is not None:
            self.runtime.assert_access("file_read")
        try:
            return self._full_path(storage_path).read_bytes()
        except FileNotFoundError:
            # A missing individual business file remains a domain-level 404.
            # Runtime probes, rather than one absent object, determine NAS availability.
            raise
        except OSError as exc:
            if self.runtime is not None:
                self.runtime.mark_io_failure(exc)
            raise StorageUnavailableError.public() from exc

    def open_file(self, relative_path: str) -> BinaryIO:
        storage_path = normalize_storage_path(relative_path)
        if self.runtime is not None:
            self.runtime.assert_access("file_read")
        try:
            return self._full_path(storage_path).open("rb")
        except FileNotFoundError:
            raise
        except OSError as exc:
            if self.runtime is not None:
                self.runtime.mark_io_failure(exc)
            raise StorageUnavailableError.public() from exc

    def path_for(self, relative_path: str) -> Path:
        return self._full_path(normalize_storage_path(relative_path))

    def delete_file(
        self,
        stored_file: StoredFile,
        *,
        deleted_by_account_id: str | None,
        deleted_at: str,
        reason: str | None,
    ) -> DeletedFileAudit:
        storage_path = normalize_storage_path(stored_file.storage_path)
        physically_deleted = self.delete_path(storage_path)
        return DeletedFileAudit(
            file_name=stored_file.file_name,
            storage_path=storage_path,
            file_size=stored_file.file_size,
            file_hash=stored_file.file_hash,
            deleted_by_account_id=deleted_by_account_id,
            deleted_at=deleted_at,
            reason=reason,
            physically_deleted=physically_deleted,
        )

    def delete_path(self, relative_path: str) -> bool:
        storage_path = normalize_storage_path(relative_path)
        full_path = self._full_path(storage_path)
        physically_deleted = False
        write_scope = self.runtime.track_write() if self.runtime is not None else nullcontext()
        with write_scope:
            try:
                if full_path.exists():
                    full_path.unlink()
                    self._prune_empty_parents(full_path.parent)
                    physically_deleted = True
            except OSError as exc:
                if self.runtime is not None:
                    self.runtime.mark_io_failure(exc)
                raise StorageUnavailableError.public() from exc
        return physically_deleted

    def replace_single_file(
        self,
        *,
        previous_file: StoredFile | None,
        new_relative_path: str,
        new_content: bytes,
        new_file_name: str,
        deleted_by_account_id: str | None,
        deleted_at: str,
        reason: str | None,
    ) -> FileReplacementResult:
        current_file = self.write_file(
            new_relative_path,
            new_content,
            file_name=new_file_name,
        )
        deleted_file = None
        if previous_file is not None:
            deleted_file = self.delete_file(
                previous_file,
                deleted_by_account_id=deleted_by_account_id,
                deleted_at=deleted_at,
                reason=reason,
            )
        return FileReplacementResult(current_file=current_file, deleted_file=deleted_file)

    def _full_path(self, storage_path: str) -> Path:
        full_path = (self.root / storage_path).resolve()
        if not full_path.is_relative_to(self.root):
            raise ValueError("storage path escapes configured root")
        return full_path

    def _prune_empty_parents(self, directory: Path) -> None:
        current = directory.resolve()
        while current != self.root and current.is_relative_to(self.root):
            try:
                current.rmdir()
            except OSError:
                break
            current = current.parent

    @staticmethod
    def _remove_if_empty(directory: Path) -> None:
        try:
            directory.rmdir()
        except OSError:
            pass


def normalize_storage_path(relative_path: str) -> str:
    path = PurePosixPath(relative_path)
    if path.is_absolute():
        raise ValueError("storage path must be a relative storage path")
    if not path.parts:
        raise ValueError("storage path must not be empty")
    if any(part == ".." for part in path.parts):
        raise ValueError("storage path contains path traversal")
    if any(part in {"", "."} for part in path.parts):
        raise ValueError("storage path contains invalid empty segment")
    return path.as_posix()


class _SourceStreamError(RuntimeError):
    def __init__(self, source_error: OSError) -> None:
        super().__init__(str(source_error))
        self.source_error = source_error
