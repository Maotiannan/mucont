"""Management ownership, independent of original creator and customer identity."""

from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from mu_contract_api.core.database import Base
from mu_contract_api.modules.invoice_sync.snapshot import digest
from mu_contract_api.modules.platform.models import AuditLogRecord

from .models import Account, AccountKind, BusinessOwnership, InternalRole, StaffGrant

RESOURCES = {
    "product": "products product_photos product_overrides product_attachment_defaults product_import_records product_import_runs pi_product_field_memory product_deletion_markers",
    "pi": "business_pi_records business_pi_generation_versions business_workflow_runs inquiries inquiry_items quote_versions quote_items quote_comments",
    "contract": "contract_graphic_assets contract_graphic_asset_versions purchase_orders purchase_order_lines contract_attachment_batches contract_attachment_files contract_attachment_file_lines contract_attachment_drafts contracts contract_files contract_items contract_signatures",
    "worklist": "shipment_worklist_rows shipment_worklist_group_orders inbound_order_generation_batches inbound_order_document_results",
    "shipment": "shipments shipment_allocations details packing_schemes",
    "packing": "packing_list_lines packing_detail_files packing_detail_replacement_audits",
    "invoice": "invoice_batches invoice_draft_lines invoice_file_slots invoice_customer_freight invoice_lines invoice_order_labels invoice_sets customer_freight_allocations invoice_generation_publications",
    "customer": "customers customer_addresses customer_contacts customer_marks customer_profile_reads product_customer_quote_prices",
    "document": "document_jobs generated_files storage_objects storage_file_versions storage_object_links storage_upload_sessions",
}
KINDS = {kind: resource for resource, names in RESOURCES.items() for kind in names.split()}


class Transfer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    schemaVersion: int = Field(ge=1, le=1)
    transferId: str = Field(min_length=1, max_length=128)
    fromUserId: str = Field(min_length=1, max_length=64)
    toUserId: str = Field(min_length=1, max_length=64)
    actorUserId: str = Field(min_length=1, max_length=64)
    directoryRevision: str = Field(min_length=1, max_length=256)


class Execute(Transfer):
    previewHash: str = Field(pattern="^[0-9a-f]{64}$")


def mapped_accounts(session, ids, *, lock=False):
    stmt = (
        select(Account)
        .where(Account.muledger_user_id.in_(ids), Account.account_kind == AccountKind.INTERNAL)
        .order_by(Account.id)
    )
    return {
        a.muledger_user_id: a for a in session.scalars(stmt.with_for_update() if lock else stmt)
    }


def historical_preview(session, target, *, apply_hash=None):
    """Run offline in a quiescent, migrated database. Never resolve by name or customer."""
    owner = mapped_accounts(session, [target], lock=bool(apply_hash)).get(target)
    if (
        not owner
        or not owner.is_active
        or owner.internal_role != InternalRole.BRANCH_ADMIN
        or owner.hierarchy_level != 2
    ):
        raise ValueError("historical_owner_not_verified")
    root = session.get(Account, owner.parent_id) if owner.parent_id else None
    if (
        not root
        or not root.is_active
        or root.internal_role != InternalRole.ROOT_ADMIN
        or not root.muledger_user_id
    ):
        raise ValueError("root_admin_not_verified")
    pending, counts = [], {}
    for name in sorted(KINDS):
        table = Base.metadata.tables[name]
        (pk,) = table.primary_key.columns
        owned = select(BusinessOwnership.object_id).where(BusinessOwnership.kind == name)
        ids = session.scalars(select(pk).where(~pk.in_(owned)).order_by(pk)).all()
        counts[name] = len(ids)
        pending.extend((name, key) for key in ids)
    fingerprint = digest([owner.id, target, root.id, pending])
    if apply_hash is not None:
        if fingerprint != apply_hash:
            raise ValueError("migration_preview_changed")
        mark_cutover(session, owner.id)
        session.add_all(
            BusinessOwnership(kind=k, object_id=i, owner_id=owner.id) for k, i in pending
        )
        session.flush()
    return {"previewHash": fingerprint, "counts": counts, "total": len(pending)}


def receipt(session, transfer_id):
    return session.get(AuditLogRecord, "xfer-" + sha256(transfer_id.encode()).hexdigest()[:30])


def handover(session, request: Transfer):
    execute = isinstance(request, Execute)
    if request.fromUserId == request.toUserId:
        raise HTTPException(409, "交接双方不能相同")
    ids = {request.actorUserId, request.fromUserId, request.toUserId}
    users = mapped_accounts(session, ids, lock=execute)
    if set(users) != ids:
        raise HTTPException(409, "交接账号尚未绑定")
    actor, source, target = (
        users[k] for k in (request.actorUserId, request.fromUserId, request.toUserId)
    )
    if (
        not target.is_active
        or not actor.is_active
        or actor.internal_role not in (InternalRole.ROOT_ADMIN, InternalRole.BRANCH_ADMIN)
    ):
        raise HTTPException(403, "无交接权限")
    existing = receipt(session, request.transferId)
    body = request.model_dump(exclude={"previewHash"})
    if existing:
        if (
            existing.action != "staff.handover"
            or existing.event_metadata["request"] != digest(body)
            or (execute and request.previewHash != existing.event_metadata["previewHash"])
        ):
            raise HTTPException(409, "交接请求已变化")
        if execute:
            return existing.after
        return {
            "transferId": request.transferId,
            "previewHash": existing.event_metadata["previewHash"],
            "counts": existing.after["counts"],
        }
    stmt = (
        select(BusinessOwnership)
        .where(BusinessOwnership.owner_id == source.id)
        .order_by(BusinessOwnership.kind, BusinessOwnership.object_id)
    )
    rows = session.scalars(stmt.with_for_update() if execute else stmt).all()
    from ..products.standards import transfer_plan, Standard
    rows,transfers,decisions=transfer_plan(session,source,target,rows,execute)
    counts = dict(Counter("factory" if row.kind == "factory_profiles" else KINDS[row.kind] for row in rows))
    facts = [(r.kind, r.object_id, r.revision) for r in rows]
    if decisions:
        counts["categoryStandards"] = sum(isinstance(row,Standard) for row in transfers)
        counts["retainedStandards"] = len(decisions)-len(transfers)
    fingerprint = digest([body, facts, decisions] if decisions else [body, facts])
    if not execute:
        return {"transferId": request.transferId, "previewHash": fingerprint, "counts": counts}
    if request.previewHash != fingerprint:
        raise HTTPException(409, "交接预览已过期")
    for standard in transfers:
        standard.owner_account_id = target.id
        if isinstance(standard,Standard) and standard.audience.get("mode") in {"TREE","BRANCH"}:
            # A different branch/tree must not inherit the previous owner's sharing.
            standard.audience={"mode":"OWNER_UP","started":datetime.now(UTC).isoformat()}
    for row in rows:
        row.owner_id = target.id
        row.revision += 1
        if row.kind == "factory_profiles":
            session.execute(delete(StaffGrant).where(
                StaffGrant.kind == row.kind, StaffGrant.object_id == row.object_id,
                StaffGrant.recipient == request.toUserId,
            ))
        if row.kind in ("products", "shipment_worklist_rows"):
            session.execute(
                delete(StaffGrant).where(
                    StaffGrant.kind == row.kind, StaffGrant.object_id == row.object_id
                )
            )
    result = {
        "schemaVersion": 1,
        "transferId": request.transferId,
        "status": "APPLIED",
        "counts": counts,
    }
    session.add(
        AuditLogRecord(
            id="xfer-" + sha256(request.transferId.encode()).hexdigest()[:30],
            actor_account_id=actor.id,
            action="staff.handover",
            object_type="account",
            object_id=source.id,
            before={"owner": source.id},
            after=result,
            event_metadata={
                "request": digest(body),
                "previewHash": fingerprint,
                "target": target.id,
                "objects": facts,
                "standards": decisions,
            },
            correlation_id=request.transferId,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    session.flush()
    return result


CUTOVER_ID = "staff-auth-required-v1"


def require_staff_after_cutover(session):
    if session.get(AuditLogRecord, CUTOVER_ID):
        raise RuntimeError("Ledger staff authorization is required for this installation")


def mark_cutover(session, actor_id):
    if not session.get(AuditLogRecord, CUTOVER_ID):
        session.add(
            AuditLogRecord(
                id=CUTOVER_ID,
                actor_account_id=actor_id,
                action="staff.authorization.required",
                object_type="installation",
                object_id="staff.v1",
                event_metadata={},
                correlation_id=CUTOVER_ID,
                created_at=datetime.now(UTC).isoformat(),
            )
        )
