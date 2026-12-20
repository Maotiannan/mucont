from datetime import datetime
from pathlib import PurePosixPath

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_version,
    link_version,
    soft_delete_matching_links,
)
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.manual_reviews import (
    ManualReviewEvidenceReference,
    ManualReviewEvidenceRequirement,
    require_manual_review_evidence,
)
from mu_contract_api.modules.platform.permissions import (
    ExecutionActor,
    PACKING_DETAIL_REPLACE_PERMISSION,
    require_document_execution_permission,
)
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput, StoredFile
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.shipments.models import (
    InvoiceSet,
    PackingDetailFileRecord,
    PackingDetailReplacementAuditRecord,
)
from mu_contract_api.modules.shipments.schemas import (
    PackingDetailFile,
    PackingDetailReplacementAudit,
)


class PackingDetailNotFoundError(LookupError):
    pass


class PackingDetailPersistenceError(ValueError):
    pass


class PersistedPackingDetailResult(BaseModel):
    invoice_set_id: str
    current: PackingDetailFile
    previous: PackingDetailFile | None = None
    replacement_audit_record_id: str | None = None
    replacement_audit: PackingDetailReplacementAudit | None = None
    audit_record_id: str
    audit_event: AuditEvent


def execute_packing_detail_replacement(
    *,
    invoice_set_id: str,
    file_name: str,
    content: bytes | None,
    uploaded_version_id: str | None = None,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService,
    actor: ExecutionActor,
    requested_by_account_id: str,
    now: str,
    manual_review_evidence_id: str | None = None,
    packing_detail_file_id: str | None = None,
    replacement_audit_record_id: str | None = None,
    audit_record_id: str | None = None,
    reason: str | None = None,
    recovery_days: int = 30,
) -> PersistedPackingDetailResult:
    if uploaded_version_id is None:
        safe_file_name = _validate_file(file_name=file_name, content=content or b"")
    else:
        safe_file_name = _validate_file_name(file_name)
    persisted_file_id = packing_detail_file_id or _new_id("packing-detail-file")

    with session_scope(session_factory) as session:
        invoice_set = session.get(InvoiceSet, invoice_set_id)
        if invoice_set is None:
            raise PackingDetailNotFoundError(f"Invoice set {invoice_set_id} was not found")

        require_document_execution_permission(
            actor=actor,
            requested_by_account_id=requested_by_account_id,
            action=PACKING_DETAIL_REPLACE_PERMISSION,
            target_customer_id=invoice_set.customer_id,
            object_type="invoice_set",
            object_id=invoice_set.id,
        )
        manual_review_evidence = require_manual_review_evidence(
            session,
            evidence_id=manual_review_evidence_id,
            requirement=ManualReviewEvidenceRequirement(
                gate_id="packing-details-final-layout",
                object_type="invoice_set",
                object_id=invoice_set.id,
                required_checkpoint_ids=["rendered-layout", "final-generated-file"],
            ),
        )

        previous_record = session.scalar(
            select(PackingDetailFileRecord).where(
                PackingDetailFileRecord.invoice_set_id == invoice_set.id
            )
        )
        if previous_record is not None and previous_record.id == persisted_file_id:
            raise PackingDetailPersistenceError(
                "packing_detail_file_id must be new when replacing an existing packing detail"
            )

        previous_file = _stored_file_from_record(previous_record) if previous_record else None
        deleted_old_file = False
        if previous_record is not None and previous_record.version_id:
            link_version(
                session,
                version_id=previous_record.version_id,
                owner=FileOwner(
                    object_type="invoice_set",
                    object_id=invoice_set.id,
                    role="packing_detail",
                    link_key=f"replaced:{previous_record.id}",
                    link_kind="snapshot",
                ),
            )
        if uploaded_version_id is not None:
            claimed = claim_confirmed_upload_version(
                session,
                version_id=uploaded_version_id,
                actor_account_id=requested_by_account_id,
                upload_kind="packing_detail",
                owner=FileOwner(
                    object_type="invoice_set",
                    object_id=invoice_set.id,
                    role="packing_detail",
                ),
            )
            if safe_file_name != claimed.version.file_name:
                raise PackingDetailPersistenceError(
                    "file_name must match the confirmed uploaded version"
                )
            current = PackingDetailFile(
                file_name=claimed.version.file_name,
                storage_path=claimed.object.storage_path,
                file_size=claimed.version.byte_size,
                file_hash=claimed.version.sha256,
            )
            storage_object_id = claimed.object.id
            version_id = claimed.version.id
        else:
            new_storage_path = (
                f"uploads/packing-details/{invoice_set.id}/{persisted_file_id}/{safe_file_name}"
            )
            published = file_service.publish_bytes(
                session,
                request=PublishRequest(
                    logical_path=new_storage_path,
                    file_name=safe_file_name,
                    content_type="application/octet-stream",
                    operation_scope=f"compat-packing-detail:{invoice_set.id}",
                    idempotency_key=persisted_file_id,
                    actor_account_id=requested_by_account_id,
                    owner=FileOwner(
                        object_type="invoice_set",
                        object_id=invoice_set.id,
                        role="packing_detail",
                    ),
                ),
                content=content or b"",
            )
            current = PackingDetailFile(
                file_name=published.version.file_name,
                storage_path=published.object.storage_path,
                file_size=published.version.byte_size,
                file_hash=published.version.sha256,
            )
            storage_object_id = published.object.id
            version_id = published.version.id
            if (
                previous_file is not None
                and previous_record is not None
                and not previous_record.version_id
                and published.first_replica == "nas"
            ):
                deleted_old_file = storage.delete_file(
                    previous_file,
                    deleted_by_account_id=requested_by_account_id,
                    deleted_at=now,
                    reason=reason,
                ).physically_deleted
        previous = _packing_detail_file_from_stored_file(previous_file) if previous_file else None

        if previous_record is not None:
            if previous_record.version_id:
                soft_delete_matching_links(
                    session,
                    version_ids={previous_record.version_id},
                    owner_type="invoice_set",
                    owner_id=invoice_set.id,
                    roles={"packing_detail"},
                    now=datetime.fromisoformat(now.replace("Z", "+00:00")),
                    recovery_days=recovery_days,
                )
            session.delete(previous_record)
            session.flush()

        session.add(
            PackingDetailFileRecord(
                id=persisted_file_id,
                invoice_set_id=invoice_set.id,
                file_name=current.file_name,
                storage_path=current.storage_path,
                storage_object_id=storage_object_id,
                version_id=version_id,
                file_size=current.file_size,
                file_hash=current.file_hash,
            )
        )

        persisted_replacement_audit_id = None
        replacement_audit = None
        if previous_file is not None:
            persisted_replacement_audit_id = replacement_audit_record_id or _new_id(
                "packing-detail-replacement"
            )
            replacement_audit = PackingDetailReplacementAudit(
                old_file_name=previous_file.file_name,
                old_storage_path=previous_file.storage_path,
                old_file_size=previous_file.file_size,
                old_file_hash=previous_file.file_hash,
                replaced_by_account_id=requested_by_account_id,
                replaced_at=now,
                reason=reason,
                deleted_old_file=deleted_old_file,
            )
            session.add(
                PackingDetailReplacementAuditRecord(
                    id=persisted_replacement_audit_id,
                    invoice_set_id=invoice_set.id,
                    old_file_name=replacement_audit.old_file_name,
                    old_storage_path=replacement_audit.old_storage_path,
                    old_file_size=replacement_audit.old_file_size,
                    old_file_hash=replacement_audit.old_file_hash,
                    replaced_by_account_id=replacement_audit.replaced_by_account_id,
                    replaced_at=replacement_audit.replaced_at,
                    reason=replacement_audit.reason,
                    deleted_old_file=replacement_audit.deleted_old_file,
                )
            )

        snapshot = dict(invoice_set.snapshot or {})
        snapshot["packing_detail_file"] = current.model_dump(mode="json")
        invoice_set.snapshot = snapshot

        persisted_audit_record_id = audit_record_id or _new_id("audit")
        audit_event = _packing_detail_audit_event(
            invoice_set=invoice_set,
            current=current,
            previous=previous,
            actor_account_id=requested_by_account_id,
            now=now,
            manual_review_evidence=manual_review_evidence,
        )
        persist_audit_event(session, audit_event, record_id=persisted_audit_record_id)

        return PersistedPackingDetailResult(
            invoice_set_id=invoice_set.id,
            current=current,
            previous=previous,
            replacement_audit_record_id=persisted_replacement_audit_id,
            replacement_audit=replacement_audit,
            audit_record_id=persisted_audit_record_id,
            audit_event=audit_event,
        )


def _validate_file(*, file_name: str, content: bytes) -> str:
    safe_file_name = _validate_file_name(file_name)
    if not content:
        raise PackingDetailPersistenceError("content must not be empty")
    return safe_file_name


def _validate_file_name(file_name: str) -> str:
    if not file_name or not file_name.strip():
        raise PackingDetailPersistenceError("file_name must not be empty")
    if "\\" in file_name:
        raise PackingDetailPersistenceError("file_name must not contain path separators")

    path = PurePosixPath(file_name)
    if path.name != file_name or path.name in {"", ".", ".."}:
        raise PackingDetailPersistenceError("file_name must be a plain file name")
    return file_name


def _stored_file_from_record(record: PackingDetailFileRecord) -> StoredFile:
    return StoredFile(
        file_name=record.file_name,
        storage_path=record.storage_path,
        file_size=record.file_size,
        file_hash=record.file_hash,
    )


def _packing_detail_file_from_stored_file(stored_file: StoredFile) -> PackingDetailFile:
    return PackingDetailFile(
        file_name=stored_file.file_name,
        storage_path=stored_file.storage_path,
        file_size=stored_file.file_size,
        file_hash=stored_file.file_hash,
    )


def _packing_detail_audit_event(
    *,
    invoice_set: InvoiceSet,
    current: PackingDetailFile,
    previous: PackingDetailFile | None,
    actor_account_id: str,
    now: str,
    manual_review_evidence: ManualReviewEvidenceReference | None = None,
) -> AuditEvent:
    metadata = {
        "invoice_set_id": invoice_set.id,
        "invoice_number": invoice_set.invoice_number,
        "shipment_id": invoice_set.shipment_id,
        "contract_id": invoice_set.contract_id,
        "customer_id": invoice_set.customer_id,
        "file_hash": current.file_hash,
        "replaced_old_file": previous is not None,
    }
    if manual_review_evidence is not None:
        metadata["manual_review_evidence"] = manual_review_evidence.model_dump(mode="json")
    return record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action="packing_detail.replaced",
            object_type="invoice_set",
            object_id=invoice_set.id,
            before=previous.model_dump(mode="json") if previous else None,
            after=current.model_dump(mode="json"),
            metadata=metadata,
        ),
        now=now,
    )


def _new_id(prefix: str) -> str:
    return new_compact_id(prefix)
