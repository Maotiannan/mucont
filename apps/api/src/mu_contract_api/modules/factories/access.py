"""Factory directory boundaries. A purchase may bind an ID without viewing the directory."""

from fastapi import HTTPException
from sqlalchemy import false, or_, select

from ..accounts.models import Account, BusinessOwnership, StaffGrant
from .models import FactoryProfileRecord

KIND = "factory_profiles"


def readable_factories(staff):
    # Use Core aliases so loader criteria on directory queries cannot recurse.
    f = FactoryProfileRecord.__table__.alias()
    a = Account.__table__.alias()
    o = BusinessOwnership.__table__.alias()
    query = select(f.c.id).where(f.c.status != "deleted").correlate(None)
    if not staff.allows("factory"):
        return query.where(false())
    if staff.root_admin:
        return query
    owner = a.c.muledger_user_id
    branch = [uid for uid, b in staff.branchIdsByOwner.items() if b and b == staff.branchId]
    shared = select(StaffGrant.object_id).where(
        StaffGrant.kind == KIND, StaffGrant.recipient == staff.userId
    )
    allowed = or_(
        owner.in_(staff.ownerVisibleIds),
        f.c.share_scope == "ALL",
        (f.c.share_scope == "BRANCH") & owner.in_(branch),
        (f.c.share_scope == "TREE") & owner.in_(staff.ancestorIds),
        (f.c.share_scope == "SELECTED") & f.c.id.in_(shared),
    )
    if "factory" in staff.visibility:
        known = set(staff.ownerVisibleIds + staff.ancestorIds) | set(staff.branchIdsByOwner)
        allowed &= owner.in_([uid for uid in known if staff.visible("factory", uid)])
    return query.select_from(
        f.join(o, (o.c.kind == KIND) & (o.c.object_id == f.c.id)).join(a, a.c.id == o.c.owner_id)
    ).where(allowed)


def can_manage(staff, owner):
    return (
        not staff
        or staff.allows("factory")
        and (
            staff.root_admin
            or (
                staff.visible("factory", owner)
                and (
                    owner == staff.userId
                    or staff.manages(owner)
                    and staff.allows("factory", "write")
                )
            )
        )
    )


def require_manager(session, key):
    staff = session.info.get("staff")
    if not staff:
        return
    row = session.get(
        BusinessOwnership,
        (KIND, key),
        with_for_update=not session.info.get("declared_read"),
        populate_existing=True,
    )
    owner = session.get(Account, row.owner_id) if row else None
    if not owner or not can_manage(staff, owner.muledger_user_id):
        raise HTTPException(403, "只能维护本人负责或获准管理的工厂")


def profile_labels(session, records):
    ids = [row.id for row in records]
    if not ids:
        return {}
    a = Account.__table__
    creator = a.alias()
    f = FactoryProfileRecord.__table__
    o = BusinessOwnership.__table__
    return {
        row.id: {
            "creator_name": row.creator,
            "owner_name": row.owner,
            "can_manage": can_manage(session.info.get("staff"), row.uid),
        }
        for row in session.execute(
            select(
                f.c.id,
                creator.c.name.label("creator"),
                a.c.name.label("owner"),
                a.c.muledger_user_id.label("uid"),
            )
            .select_from(f)
            .outerjoin(creator, creator.c.id == f.c.created_by_account_id)
            .outerjoin(o, (o.c.kind == KIND) & (o.c.object_id == f.c.id))
            .outerjoin(a, a.c.id == o.c.owner_id)
            .where(f.c.id.in_(ids))
        )
    }


def has_references(session, profile):
    from ..collaboration.models import (
        CollaborationCredentialRecord,
        CollaborationPackingClaimRecord,
    )
    from ..inbound_orders.models import InboundOrderDocumentResultRecord
    from ..orders.models import (
        ContractAttachmentBatchRecord,
        ContractAttachmentDraftRecord,
        ContractAttachmentFileRecord,
        PurchaseOrderLineRecord,
    )
    from .identity import name_key

    key = profile.id
    # Check all owners without exposing other accounts' documents, even to a branch manager.
    lines = PurchaseOrderLineRecord.__table__.c
    if session.scalar(select(lines.id).where(lines.factory_profile_id == key).limit(1)):
        return True
    claims = CollaborationPackingClaimRecord.__table__.c
    if session.scalar(select(claims.packing_list_id).where(claims.factory_id == key).limit(1)):
        return True
    if any(
        key in (ids or [])
        for ids in session.scalars(select(CollaborationCredentialRecord.__table__.c.factory_ids))
    ):
        return True
    names = {name_key(profile.short_name), name_key(profile.full_name)} - {""}

    def references(value):
        if isinstance(value, list):
            return any(references(item) for item in value)
        if not isinstance(value, dict):
            return False
        return any(
            (
                field
                in ("collaboration_factory_id", "factory_profile_id", "factoryId", "factory_id")
                and item == key
            )
            or (
                field
                in ("supplier_name", "factory", "production_factory", "__factory_binding_name__")
                and isinstance(item, str)
                and name_key(item) in names
            )
            or (isinstance(item, (dict, list)) and references(item))
            for field, item in value.items()
        )

    if any(
        references(s)
        for s in session.scalars(
            select(lines.snapshot).where(
                or_(lines.factory_profile_id.is_(None), lines.factory_profile_id == "")
            )
        )
    ):
        return True
    inbound = InboundOrderDocumentResultRecord.__table__.c
    if any(
        name_key(name) in names or references(snapshot)
        for name, snapshot in session.execute(
            select(inbound.factory, inbound.source_snapshot).execution_options(yield_per=50)
        )
    ):
        return True
    for cls in (
        ContractAttachmentDraftRecord,
        ContractAttachmentBatchRecord,
        ContractAttachmentFileRecord,
    ):
        fields = cls.__table__.c
        snapshot = fields.draft_payload if "draft_payload" in fields else fields.snapshot
        if "supplier_name" in fields and any(
            name_key(n) in names for n in session.scalars(select(fields.supplier_name).distinct())
        ):
            return True
        if any(
            references(s) for s in session.scalars(select(snapshot).execution_options(yield_per=50))
        ):
            return True
    return False
