from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
)
from mu_contract_api.modules.file_storage.schemas import ReplicaIntegrityError
from mu_contract_api.modules.platform.models import StorageObjectRecord

NasPlacementKind = Literal["current", "archive", "none"]


@dataclass(frozen=True)
class NasPlacement:
    kind: NasPlacementKind
    locator: str | None


def archive_nas_locator(
    storage_object_id: str,
    version_id: str,
    file_name: str,
) -> str:
    return f".versions/{storage_object_id}/{version_id}/{Path(file_name).name}"


def resolve_nas_placement(session: Session, version_id: str) -> NasPlacement:
    version = session.get(StorageFileVersionRecord, version_id)
    if version is None:
        raise ReplicaIntegrityError("nas_version_missing")
    storage_object = session.get(StorageObjectRecord, version.storage_object_id)
    if storage_object is None:
        raise ReplicaIntegrityError("nas_storage_object_missing")

    live_link_count = int(
        session.scalar(
            select(func.count()).select_from(StorageObjectLinkRecord).where(
                StorageObjectLinkRecord.version_id == version.id,
                StorageObjectLinkRecord.deleted_at.is_(None),
            )
        )
        or 0
    )
    if (
        storage_object.lifecycle_state == "active"
        and storage_object.active_version_id == version.id
        and live_link_count > 0
    ):
        return NasPlacement(kind="current", locator=storage_object.storage_path)
    if live_link_count > 0:
        return NasPlacement(
            kind="archive",
            locator=archive_nas_locator(
                storage_object.id,
                version.id,
                version.file_name,
            ),
        )
    return NasPlacement(kind="none", locator=None)
