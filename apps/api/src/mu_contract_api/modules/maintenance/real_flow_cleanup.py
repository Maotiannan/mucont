from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
)
from mu_contract_api.modules.file_storage.repository import soft_delete_link
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.platform.models import (
    AuditLogRecord,
    DocumentJobRecord,
    NotificationEventRecord,
    StorageObjectRecord,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord, BusinessWorkflowRun
from mu_contract_api.modules.shipments.models import (
    CustomerFreightAllocationRecord,
    DetailRecord,
    InvoiceLineRecord,
    InvoiceSet,
    PackingDetailFileRecord,
    PackingDetailReplacementAuditRecord,
    PackingListLineRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)

BUSINESS_OBJECT_TYPES = {
    "business_workflow",
    "business_pi",
    "purchase_order",
    "contract_attachment",
    "contract_attachment_batch",
    "shipment",
    "shipment_allocation",
    "shipment_worklist",
    "invoice_set",
    "commercial_invoice",
    "invoice_batch",
    "invoice_batch_customer",
    "official_export_zip",
    "packing_detail",
    "pi_line",
    "total_packing_list",
}

BUSINESS_OUTPUT_KINDS = {
    "business_pi_xlsx",
    "business_pi_pdf",
    "contract_attachment",
    "contract_attachment_pdf",
    "contract_attachment_docx",
    "invoice_workbook",
    "official_export_zip",
    "packing_detail",
    "packing_list",
    "total_packing_list",
}

DELETE_ORDER = (
    PackingDetailReplacementAuditRecord,
    PackingDetailFileRecord,
    PackingListLineRecord,
    InvoiceLineRecord,
    CustomerFreightAllocationRecord,
    ShipmentAllocationRecord,
    InvoiceSet,
    ShipmentWorklistRowRecord,
    DetailRecord,
    ShipmentRecord,
    ContractAttachmentFileRecord,
    ContractAttachmentBatchRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
    BusinessPiRecord,
    BusinessWorkflowRun,
)


@dataclass(frozen=True)
class RealFlowCleanupSummary:
    executed: bool
    tables: dict[str, int]
    deleted_tables: dict[str, int]
    files: list[str]
    deleted_files: list[str]

    def as_dict(self) -> dict[str, object]:
        return {
            "executed": self.executed,
            "tables": self.tables,
            "deleted_tables": self.deleted_tables,
            "files": self.files,
            "deleted_files": self.deleted_files,
        }


def cleanup_real_flow_data(
    *,
    session_factory: sessionmaker[Session],
    storage_root: Path,
    execute: bool = False,
    recovery_days: int = 30,
) -> RealFlowCleanupSummary:
    """Clean only real-flow business drafts and generated artifacts.

    Product master data, product photos, product overrides, customer quote prices,
    template profiles, and template rules are intentionally not included.
    """

    storage_root = storage_root.resolve()
    with session_scope(session_factory) as session:
        table_counts = _table_counts(session)
        files = _business_file_paths(session)
        deleted_tables = dict.fromkeys(table_counts, 0)
        deleted_files: list[str] = []

        if execute:
            managed_paths = _ledger_managed_business_paths(session)
            _tombstone_business_file_links(session, recovery_days=recovery_days)
            deleted_files = _delete_files(
                storage_root=storage_root,
                storage_paths=[path for path in files if path not in managed_paths],
            )
            _delete_generated_file_records(session)
            _delete_storage_objects(session)
            _delete_document_jobs(session)
            _delete_audit_logs(session)
            _delete_notification_events(session)
            for model in DELETE_ORDER:
                deleted_tables[model.__tablename__] = int(session.execute(delete(model)).rowcount or 0)

        return RealFlowCleanupSummary(
            executed=execute,
            tables=table_counts,
            deleted_tables=deleted_tables,
            files=files,
            deleted_files=deleted_files,
        )


def _table_counts(session: Session) -> dict[str, int]:
    return {
        model.__tablename__: int(session.scalar(select(func.count()).select_from(model)) or 0)
        for model in DELETE_ORDER
    }


def _business_file_paths(session: Session) -> list[str]:
    paths: set[str] = set()
    paths.update(
        row
        for row in session.scalars(select(ContractAttachmentFileRecord.storage_path)).all()
        if row
    )
    generated_files = session.scalars(
        select(GeneratedFileRecord.storage_path).where(
            (GeneratedFileRecord.object_type.in_(BUSINESS_OBJECT_TYPES))
            | (GeneratedFileRecord.output_kind.in_(BUSINESS_OUTPUT_KINDS))
        )
    ).all()
    paths.update(row for row in generated_files if row)
    storage_objects = session.scalars(
        select(StorageObjectRecord.storage_path).where(StorageObjectRecord.linked_object_type.in_(BUSINESS_OBJECT_TYPES))
    ).all()
    paths.update(row for row in storage_objects if row)
    return sorted(paths)


def _delete_generated_file_records(session: Session) -> None:
    session.execute(
        delete(GeneratedFileRecord).where(
            (GeneratedFileRecord.object_type.in_(BUSINESS_OBJECT_TYPES))
            | (GeneratedFileRecord.output_kind.in_(BUSINESS_OUTPUT_KINDS))
        )
    )


def _delete_storage_objects(session: Session) -> None:
    records = session.scalars(
        select(StorageObjectRecord).where(
            StorageObjectRecord.linked_object_type.in_(BUSINESS_OBJECT_TYPES)
        )
    ).all()
    for record in records:
        has_versions = session.scalar(
            select(StorageFileVersionRecord.id).where(
                StorageFileVersionRecord.storage_object_id == record.id
            )
        )
        if not has_versions:
            session.delete(record)


def _ledger_managed_business_paths(session: Session) -> set[str]:
    generated_object_ids = {
        value
        for value in session.scalars(
            select(GeneratedFileRecord.storage_object_id).where(
                (GeneratedFileRecord.object_type.in_(BUSINESS_OBJECT_TYPES))
                | (GeneratedFileRecord.output_kind.in_(BUSINESS_OUTPUT_KINDS))
            )
        ).all()
        if value
    }
    object_ids = generated_object_ids | {
        value
        for value in session.scalars(
            select(StorageObjectRecord.id).where(
                StorageObjectRecord.linked_object_type.in_(BUSINESS_OBJECT_TYPES)
            )
        ).all()
        if value
    }
    if not object_ids:
        return set()
    versioned_object_ids = set(
        session.scalars(
            select(StorageFileVersionRecord.storage_object_id).where(
                StorageFileVersionRecord.storage_object_id.in_(object_ids)
            )
        ).all()
    )
    return set(
        session.scalars(
            select(StorageObjectRecord.storage_path).where(
                StorageObjectRecord.id.in_(versioned_object_ids)
            )
        ).all()
    )


def _tombstone_business_file_links(session: Session, *, recovery_days: int) -> None:
    deleted_at = datetime.now(UTC)
    links = session.scalars(
        select(StorageObjectLinkRecord).where(
            StorageObjectLinkRecord.owner_type.in_(BUSINESS_OBJECT_TYPES),
            StorageObjectLinkRecord.deleted_at.is_(None),
        )
    ).all()
    for link in links:
        soft_delete_link(
            session,
            link.id,
            now=deleted_at,
            recovery_days=recovery_days,
        )


def _delete_document_jobs(session: Session) -> None:
    session.execute(delete(DocumentJobRecord).where(DocumentJobRecord.object_type.in_(BUSINESS_OBJECT_TYPES)))


def _delete_audit_logs(session: Session) -> None:
    session.execute(delete(AuditLogRecord).where(AuditLogRecord.object_type.in_(BUSINESS_OBJECT_TYPES)))


def _delete_notification_events(session: Session) -> None:
    session.execute(delete(NotificationEventRecord).where(NotificationEventRecord.object_type.in_(BUSINESS_OBJECT_TYPES)))


def _delete_files(*, storage_root: Path, storage_paths: list[str]) -> list[str]:
    deleted: list[str] = []
    for storage_path in storage_paths:
        path = _safe_storage_path(storage_root=storage_root, storage_path=storage_path)
        if path is None or not path.is_file():
            continue
        path.unlink()
        deleted.append(storage_path)
        _remove_empty_parents(path.parent, stop_at=storage_root)
    return deleted


def _safe_storage_path(*, storage_root: Path, storage_path: str) -> Path | None:
    candidate = Path(storage_path)
    if not candidate.is_absolute():
        candidate = storage_root / candidate
    resolved = candidate.resolve()
    try:
        resolved.relative_to(storage_root)
    except ValueError:
        return None
    return resolved


def _remove_empty_parents(path: Path, *, stop_at: Path) -> None:
    while path != stop_at and path.exists():
        try:
            path.rmdir()
        except OSError:
            return
        path = path.parent
