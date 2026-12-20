"""Dynamic factory audiences. Only explicit recipients are persisted as grants."""

from collections import Counter
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, select

from mu_contract_api.core.ids import new_compact_id

from ..accounts.models import Account, BusinessOwnership, StaffGrant
from ..invoice_sync.snapshot import digest
from ..platform.models import AuditLogRecord
from .access import KIND, can_manage
from .identity import lock_factory_directory
from .models import FactoryProfileRecord as Profile


def share_factories(db, request, staff, actor, directory, managed_directory, execute):
    if not staff.allows("factory"):
        raise HTTPException(403, "无工厂共享权限")
    ids = set(request.ids)
    if execute:
        lock_factory_directory(db)
    stmt = (
        select(Profile, BusinessOwnership, Account.muledger_user_id)
        .join_from(
            Profile,
            BusinessOwnership,
            (BusinessOwnership.kind == KIND) & (BusinessOwnership.object_id == Profile.id),
        )
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .where(Profile.id.in_(ids), Profile.status == "active")
        .order_by(Profile.id)
    )
    rows = db.execute(stmt.with_for_update(of=BusinessOwnership) if execute else stmt).all()
    if not ids or len(rows) != len(ids) or any(not can_manage(staff, uid) for _, _, uid in rows):
        raise HTTPException(404, "未找到可共享的工厂")
    recipients = {key: set() for key in ids}
    for grant in db.scalars(
        select(StaffGrant).where(StaffGrant.kind == KIND, StaffGrant.object_id.in_(ids))
    ):
        recipients[grant.object_id].add(grant.recipient)
    owners = {uid for _, _, uid in rows}
    eligible = {u.userId for u in directory if u.eligible}
    selectable = eligible - owners - {staff.userId}
    if request.operation == "inspect":
        counts = Counter(user for users in recipients.values() for user in users)
        return {
            "count": len(ids),
            "assigned": dict(counts),
            "eligible": sorted(selectable),
            "scopes": dict(Counter(p.share_scope for p, _, _ in rows)),
            "users": [
                u.model_dump() for u in directory if u.userId in selectable or u.userId in counts
            ],
        }
    selected = set(request.recipients)
    scope = request.audience or "SELECTED"
    if (
        request.operation != "replace"
        or not request.audience
        or (scope == "SELECTED" and not selected)
    ):
        raise HTTPException(422, "请明确选择新的工厂共享范围或指定账号")
    if not selected.issubset(selectable):
        raise HTTPException(409, "接收人已变化，请重新选择")
    tree = {}

    def expanded(mode, uid, users):
        if mode == "SELECTED":
            return users
        if mode == "OWNER_UP":
            return set()
        if mode == "TREE":
            if uid not in tree:
                tree[uid] = {x.userId for x in managed_directory(uid) if x.eligible}
            return tree[uid] & eligible
        if mode == "BRANCH":
            branch = staff.branchIdsByOwner.get(uid)
            if not branch:
                raise HTTPException(409, "无法核实工厂所属分支")
            return {u for u in eligible if staff.branchIdsByOwner.get(u) == branch} - {
                uid,
                staff.userId,
            }
        if mode != "ALL":
            raise HTTPException(409, "共享范围不可识别")
        return eligible - {uid, staff.userId}

    facts = []
    added = removed = changed = 0
    for p, ownership, uid in rows:
        old = recipients[p.id]
        new = selected if scope == "SELECTED" else set()
        before = expanded(p.share_scope, uid, old)
        after = expanded(scope, uid, new)
        added += len(after - before)
        removed += len(before - after)
        changed += int(p.share_scope != scope or new != old)
        facts.append(
            [
                p.id,
                ownership.revision,
                uid,
                p.share_scope,
                sorted(old),
                scope,
                sorted(new),
                sorted(before),
                sorted(after),
            ]
        )
    fingerprint = digest(
        [actor, staff.directoryRevision, request.model_dump(exclude={"previewHash"}), facts]
    )
    result = {
        "previewHash": fingerprint,
        "count": len(rows),
        "added": added,
        "removed": removed,
        "changed": changed,
    }
    if not execute:
        return result
    if request.previewHash != fingerprint:
        raise HTTPException(409, "工厂共享范围已变化，请重新预览")
    for (p, ownership, _), fact in zip(rows, facts, strict=True):
        old, new = set(fact[4]), set(fact[6])
        if old == new and p.share_scope == scope:
            continue
        p.share_scope = scope
        ownership.revision += 1
        db.execute(
            delete(StaffGrant).where(
                StaffGrant.kind == KIND,
                StaffGrant.object_id == p.id,
                StaffGrant.recipient.in_(old - new),
            )
        )
        db.add_all(
            StaffGrant(kind=KIND, object_id=p.id, recipient=u, granted_by=actor) for u in new - old
        )
    db.add(
        AuditLogRecord(
            id=new_compact_id("grant"),
            actor_account_id=actor,
            action="staff.share",
            object_type=KIND,
            object_id=fingerprint,
            event_metadata={"changes": [f[:7] for f in facts]},
            correlation_id=fingerprint,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    return result
