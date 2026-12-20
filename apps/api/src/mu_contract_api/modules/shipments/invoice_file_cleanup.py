from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.file_storage.repository import soft_delete_matching_links
from mu_contract_api.modules.file_storage.models import StorageObjectLinkRecord
from mu_contract_api.modules.platform.schemas import StoredFile
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.shipments.models import InvoiceFileSlotRecord


def check_deletion_files(session, batch_id):
    if not session.info.get("staff"):
        return
    from fastapi import HTTPException
    from ..accounts.deletion import allow_link_removal, checked_children, require_management

    require_management(session, "invoice_batches", batch_id)
    slots = checked_children(session, InvoiceFileSlotRecord, InvoiceFileSlotRecord.invoice_batch_id == batch_id)
    allow_link_removal(session, "invoice_batch", batch_id)
    for slot in slots:
        if not slot.generated_file_id:
            continue
        generated = session.get(GeneratedFileRecord, slot.generated_file_id)
        if not generated or generated.object_type != "invoice_batch" or generated.object_id != batch_id or not generated.version_id:
            raise HTTPException(409, "文件缺少可恢复的归属或版本，请先核对后再删除")
        session.info.setdefault("deleting_generated", set()).add(generated.id)
        customer = (generated.snapshot or {}).get("customer_id")
        if customer:
            allow_link_removal(session, "invoice_batch_customer", f"{batch_id}:{customer}", {"packing_detail"})


def delete_invoice_file_slots(
    session: Session,
    *,
    invoice_batch_id: str,
    storage: LocalStorageService,
    deleted_by_account_id: str | None,
    deleted_at: str,
    reason: str,
    recovery_days: int = 30,
) -> int:
    slots = session.scalars(
        select(InvoiceFileSlotRecord).where(InvoiceFileSlotRecord.invoice_batch_id == invoice_batch_id)
    ).all()
    deleted_generated_ids: set[str] = set()
    generated_files: list[GeneratedFileRecord] = []
    for slot in slots:
        generated_id = slot.generated_file_id
        if generated_id and generated_id not in deleted_generated_ids:
            generated = session.get(GeneratedFileRecord, generated_id)
            if generated is not None:
                if generated.version_id:
                    soft_delete_matching_links(
                        session,
                        version_ids={generated.version_id},
                        owner_type="invoice_batch",
                        owner_id=invoice_batch_id,
                        now=datetime.fromisoformat(deleted_at.replace("Z", "+00:00")),
                        recovery_days=recovery_days,
                    )
                    customer_id = str((generated.snapshot or {}).get("customer_id") or "").strip()
                    if customer_id:
                        soft_delete_matching_links(
                            session,
                            version_ids={generated.version_id},
                            owner_type="invoice_batch_customer",
                            owner_id=f"{invoice_batch_id}:{customer_id}",
                            roles={"packing_detail"},
                            now=datetime.fromisoformat(deleted_at.replace("Z", "+00:00")),
                            recovery_days=recovery_days,
                        )
                else:
                    storage.delete_file(
                        StoredFile(
                            file_name=generated.file_name,
                            storage_path=generated.storage_path,
                            file_size=generated.file_size,
                            file_hash=generated.file_hash,
                        ),
                        deleted_by_account_id=deleted_by_account_id,
                        deleted_at=deleted_at,
                        reason=reason,
                    )
                generated_files.append(generated)
            deleted_generated_ids.add(generated_id)
        session.delete(slot)
    session.flush()
    for generated in generated_files:
        session.delete(generated)
    # Collaboration originals and replaced versions are not necessarily the
    # current slot. Follow the same recoverable deletion policy for all of them.
    collaboration_versions=set(session.scalars(select(StorageObjectLinkRecord.version_id).where(
        StorageObjectLinkRecord.owner_type=="invoice_batch",StorageObjectLinkRecord.owner_id==invoice_batch_id,
        StorageObjectLinkRecord.role.in_(["bill_of_lading","packing_source","packing_detail"]),
        StorageObjectLinkRecord.deleted_at.is_(None))).all())
    if collaboration_versions:
        soft_delete_matching_links(session,version_ids=collaboration_versions,owner_type="invoice_batch",owner_id=invoice_batch_id,
            roles={"bill_of_lading","packing_source","packing_detail"},
            now=datetime.fromisoformat(deleted_at.replace("Z","+00:00")),recovery_days=recovery_days)
    return len(deleted_generated_ids)
