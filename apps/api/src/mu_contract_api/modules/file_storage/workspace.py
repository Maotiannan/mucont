from __future__ import annotations

import hashlib
import os
from contextlib import AbstractContextManager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, Callable

from mu_contract_api.modules.file_storage.schemas import FileMetadata, ReplicaIntegrityError


STREAM_CHUNK_BYTES = 1024 * 1024


class PreparedContent(AbstractContextManager["PreparedContent"]):
    def __init__(
        self,
        *,
        temporary: TemporaryDirectory[str],
        path: Path,
        metadata: FileMetadata,
    ) -> None:
        self._temporary = temporary
        self.path = path
        self.metadata = metadata

    @classmethod
    def from_stream(
        cls,
        source: BinaryIO,
        *,
        file_name: str,
        content_type: str | None,
        root: Path | str | None = None,
    ) -> "PreparedContent":
        temporary = TemporaryDirectory(prefix="mucontract-file-", dir=root)
        path = Path(temporary.name) / "content.bin"
        sha256 = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        byte_size = 0
        try:
            with path.open("xb") as target:
                while chunk := source.read(STREAM_CHUNK_BYTES):
                    if not isinstance(chunk, bytes):
                        raise TypeError("file stream must return bytes")
                    target.write(chunk)
                    sha256.update(chunk)
                    md5.update(chunk)
                    byte_size += len(chunk)
                target.flush()
                os.fsync(target.fileno())
        except BaseException:
            temporary.cleanup()
            raise
        return cls(
            temporary=temporary,
            path=path,
            metadata=FileMetadata(
                file_name=file_name,
                content_type=content_type,
                byte_size=byte_size,
                sha256=sha256.hexdigest(),
                content_md5=md5.hexdigest(),
            ),
        )

    def open(self) -> BinaryIO:
        return self.path.open("rb")

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._temporary.cleanup()


class MaterializedWorkspace(AbstractContextManager["MaterializedWorkspace"]):
    def __init__(self, *, root: Path | str | None = None) -> None:
        self._temporary = TemporaryDirectory(prefix="mucontract-materialized-", dir=root)
        self.root = Path(self._temporary.name)
        self._paths: dict[tuple[str, str], Path] = {}

    def materialize(
        self,
        *,
        version_id: str,
        file_name: str,
        metadata: FileMetadata,
        source_factory: Callable[[], AbstractContextManager[BinaryIO]],
        logical_path: str | None = None,
    ) -> Path:
        normalized_path = _normalized_relative_path(logical_path) if logical_path else ""
        cache_key = (version_id, normalized_path)
        existing = self._paths.get(cache_key)
        if existing is not None:
            return existing
        target = (
            self.root.joinpath(*normalized_path.split("/"))
            if normalized_path
            else self.root / f"{version_id}-{Path(file_name).name}"
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        sha256 = hashlib.sha256()
        byte_size = 0
        with source_factory() as source, target.open("xb") as handle:
            while chunk := source.read(STREAM_CHUNK_BYTES):
                handle.write(chunk)
                sha256.update(chunk)
                byte_size += len(chunk)
        if byte_size != metadata.byte_size or sha256.hexdigest() != metadata.sha256:
            target.unlink(missing_ok=True)
            raise ReplicaIntegrityError("materialized_content_mismatch")
        self._paths[cache_key] = target
        return target

    def write_derived_bytes(self, *, logical_path: str, content: bytes) -> Path:
        normalized_path = _normalized_relative_path(logical_path)
        target = self.root.joinpath(*normalized_path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(content)
        return target

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._temporary.cleanup()


def _normalized_relative_path(value: str) -> str:
    normalized = value.strip().replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or normalized.startswith("/")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("materialized logical path must be a normalized relative path")
    return "/".join(parts)
