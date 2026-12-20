"""Personal attachment standards. An explicit category save is the only fork point."""

from collections import Counter
from datetime import UTC, datetime
from fastapi import HTTPException
from sqlalchemy import select

from ...core.ids import new_compact_id
from ..accounts.models import Account
from ..invoice_sync.snapshot import digest
from ..orders.models import ContractAttachmentCategoryDefaultRecord as Standard
from ..platform.models import AuditLogRecord


def can_use(staff):
    return staff.allows("contract") or staff.visible("productCategory", None)


def can_edit(staff):
    return (staff.allows("contract") and staff.allows("contract", "write")) or (
        staff.visible("productCategory", None) and staff.allows("productCategory", "write")
    )


def actor(db):
    return db.info["actor_id"] if db.info.get("staff") else ""


def audience_since(row, uid, staff):
    if not uid or not can_use(staff):
        return None
    data = row.audience or {}
    mode = data.get("mode")
    branch = staff.branchIdsByOwner.get(uid)
    allowed = {
        "ALL": True,
        "SELECTED": staff.userId in data.get("selected", []),
        "OWNER_UP": staff.manages(uid),
        "TREE": staff.manages(uid) or uid in staff.ancestorIds,
        "BRANCH": bool(branch and branch == staff.branchId),
    }
    if not allowed.get(mode):
        return None
    return data.get("since", {}).get(staff.userId) or data.get("started") or row.created_at


def standards(db, categories):
    names = {key for key in categories if key}
    if not names:
        return {}
    staff = db.info.get("staff")
    if not staff:
        return {
            r.category: r
            for r in db.scalars(
                select(Standard).where(
                    Standard.category.in_(names), Standard.owner_account_id == ""
                )
            )
        }
    if not can_use(staff):
        return {}
    rows = db.execute(
        select(Standard, Account.muledger_user_id)
        .join(Account, Account.id == Standard.owner_account_id)
        .where(Standard.category.in_(names), Account.is_active.is_(True))
    )
    result = {}
    for row, uid in rows:
        own = row.owner_account_id == actor(db)
        since = "" if own else audience_since(row, uid, staff)
        if since is None:
            continue
        rank = (not own, since, row.id)
        if row.category not in result or result[row.category][0] > rank:
            result[row.category] = rank, row
    return {k: v[1] for k, v in result.items()}


def current(db, category):
    return standards(db, [category]).get(category)


def for_save(db, category, updated_at):
    owner = actor(db)
    if owner:
        if not can_edit(db.info["staff"]):
            raise HTTPException(403, "无权保存品类标准")
        db.get(Account, owner, with_for_update=True)
    row = db.scalar(
        select(Standard)
        .where(Standard.category == category, Standard.owner_account_id == owner)
        .with_for_update()
    )
    if row is None:
        row = Standard(
            id=new_compact_id("standard"),
            category=category,
            owner_account_id=owner,
            created_at=updated_at,
            updated_at=updated_at,
            audience={"mode": "ALL", "started": datetime.now(UTC).isoformat()},
        )
        db.add(row)
    return row


def share_standards(db, request, staff, actor_id, directory, managed, execute):
    if not can_edit(staff):
        raise HTTPException(403, "无权共享品类标准")
    ids = set(request.ids)
    query = (
        select(Standard)
        .where(Standard.owner_account_id == actor_id, Standard.id.in_(ids))
        .order_by(Standard.id)
    )
    rows = db.scalars(query.with_for_update() if execute else query).all()
    if not ids or len(rows) != len(ids):
        raise HTTPException(404, "只能管理自己的品类标准")
    eligible = {u.userId for u in directory if u.eligible} - {staff.userId}
    owned = {
        (name, uid)
        for name, uid in db.execute(
            select(Standard.category, Account.muledger_user_id)
            .join(Account, Account.id == Standard.owner_account_id)
            .where(
                Standard.category.in_([r.category for r in rows]),
                Account.muledger_user_id.in_(eligible),
            )
        )
    }
    if request.operation == "inspect":
        counts = Counter(u for row in rows for u in row.audience.get("selected", []))
        return dict(
            count=len(ids),
            scopes=dict(Counter(r.audience["mode"] for r in rows)),
            assigned=dict(counts),
            eligible=sorted(eligible - {uid for uid, n in Counter(u for _, u in owned).items() if n == len(rows)}),
            alreadyOwned=sorted({uid for _, uid in owned}),
            users=[u.model_dump() for u in directory if u.userId in eligible or u.userId in counts],
        )
    mode = request.audience
    chosen = set(request.recipients)
    if request.operation != "replace" or not mode or (mode == "SELECTED") != bool(chosen):
        raise HTTPException(422, "请选择共享范围或指定账号")
    if not chosen <= eligible:
        raise HTTPException(409, "接收人已变化，请重新选择")
    tree = None

    def expand(scope, users):
        nonlocal tree
        if scope == "ALL":
            return set(eligible)
        if scope == "SELECTED":
            return eligible.intersection(users)
        if scope == "BRANCH":
            if not staff.branchId:
                raise HTTPException(409, "无法核实所属分支")
            return {u for u in eligible if staff.branchIdsByOwner.get(u) == staff.branchId}
        if scope == "TREE" and tree is None:
            tree = {u.userId for u in managed(staff.userId) if u.eligible}
        if scope not in ("TREE", "OWNER_UP"):
            raise HTTPException(409, "共享范围已变化")
        return eligible.intersection(set(staff.ancestorIds) | (tree if scope == "TREE" else set()))

    facts, changes, skipped = [], [], []
    added = removed = 0
    timestamp = datetime.now(UTC).isoformat()
    for row in rows:
        data = row.audience
        unavailable = {u for name, u in owned if name == row.category}
        recipients = chosen - unavailable
        conflicts = sorted(chosen & unavailable)
        skipped.extend(dict(userId=uid, category=row.category) for uid in conflicts)
        before = expand(data["mode"], data.get("selected", [])) - unavailable
        # A wholly conflicting template is untouched, including its other recipients.
        skip_row = mode == "SELECTED" and not recipients
        after = before if skip_row else expand(mode, recipients) - unavailable
        facts.append([row.id, row.updated_at, data, sorted(before), sorted(after), conflicts])
        if skip_row or (data["mode"] == mode and set(data.get("selected", [])) == recipients):
            continue
        since = {
            u: data.get("since", {}).get(u, data.get("started", row.created_at))
            for u in before & after
        }
        changes.append(
            (row, dict(mode=mode, selected=sorted(recipients), started=timestamp, since=since))
        )
        added += len(after - before)
        removed += len(before - after)
    key = digest(
        [actor_id, staff.directoryRevision, request.model_dump(exclude={"previewHash"}), facts]
    )
    result = dict(
        previewHash=key, count=len(rows), added=added, removed=removed, changed=len(changes), skipped=skipped
    )
    if execute:
        if request.previewHash != key:
            raise HTTPException(409, "品类共享已变化，请重新预览")
        for row, data in changes:
            row.audience = data
        db.add(
            AuditLogRecord(
                id=new_compact_id("share"),
                actor_account_id=actor_id,
                action="staff.share",
                object_type=Standard.__tablename__,
                object_id=key,
                correlation_id=key,
                event_metadata={"before": facts, "mode": mode, "selected": sorted(chosen)},
                created_at=timestamp,
            )
        )
    return result


def transfer_plan(db, source, target, rows, execute):
    """Only transfer missing standards. Never make a private customer override transferable."""
    from ..accounts.models import BusinessOwnership, StaffGrant
    from .models import ProductAttachmentDefault as Personal

    def both(model):
        stmt = (
            select(model)
            .where(model.owner_account_id.in_([source.id, target.id]))
            .order_by(model.id)
        )
        return db.scalars(stmt.with_for_update() if execute else stmt).all()

    categories = both(Standard)
    personal = both(Personal)
    existing = {r.category for r in categories if r.owner_account_id == target.id}
    products = {
        r.product_id for r in personal if r.owner_account_id == target.id and not r.customer_key
    }
    allowed = set(
        db.scalars(
            select(BusinessOwnership.object_id).where(
                BusinessOwnership.kind == "products",
                BusinessOwnership.owner_id.in_([target.id, source.id]),
            )
        )
    )
    allowed.update(
        db.scalars(
            select(StaffGrant.object_id).where(
                StaffGrant.kind == "products", StaffGrant.recipient == target.muledger_user_id
            )
        )
    )
    decisions = []
    moves = []
    managed = {r.object_id for r in rows if r.kind == Personal.__tablename__}
    for row in [*categories, *personal]:
        if row.owner_account_id != source.id:
            continue
        category = isinstance(row, Standard)
        reason = "move"
        if category:
            if row.category in existing:
                reason = "conflict"
        elif row.customer_key:
            reason = "customer"
        elif row.product_id in products:
            reason = "conflict"
        elif row.product_id not in allowed or row.id not in managed:
            reason = "unverified"
        decisions.append(
            [row.__tablename__, row.id, reason, row.updated_at, row.audience if category else None]
        )
        if reason == "move":
            moves.append(row)
    moving_ids = {row.id for row in moves if isinstance(row, Personal)}
    filtered = [
        row for row in rows if row.kind != Personal.__tablename__ or row.object_id in moving_ids
    ]
    return filtered, moves, decisions


def public_marks(db, categories):
    """Completeness uses public evidence only. Do not expose the mark or use a personal override."""
    from .contract_graphics import extract_slash_asset_references, strip_slash_asset_references
    from .standard_images import confirmed, linked
    from .models import ContractGraphicAsset as Asset, ContractGraphicAssetVersion as AssetVersion

    if not categories:
        return set()
    rows = [
        r
        for r in db.scalars(
            select(Standard)
            .join(Account, Account.id == Standard.owner_account_id)
            .where(Standard.category.in_(categories), Account.is_active.is_(True))
            .order_by(Standard.created_at, Standard.id)
        )
        if r.audience.get("mode") == "ALL"
    ]
    pairs = confirmed(db, [r.side_mark_image_path for r in rows if r.side_mark_image_path])
    names = {name for r in rows for name in extract_slash_asset_references(r.side_mark_text)}
    active = (
        set(
            db.scalars(
                select(Asset.reference_name)
                .join(AssetVersion, AssetVersion.id == Asset.active_version_id)
                .where(
                    Asset.is_active.is_(True),
                    AssetVersion.asset_id == Asset.id,
                    Asset.reference_name.in_(names),
                )
            )
        )
        if names
        else set()
    )
    valid = set()
    for row in rows:
        references = extract_slash_asset_references(row.side_mark_text)
        image = row.side_mark_image_path
        if references and not set(references) <= active:
            continue
        if image and not linked(db, row, "side_mark_image", image, pairs.get(image)):
            continue
        if image or references or strip_slash_asset_references(row.side_mark_text).strip():
            valid.add(row.category)
    return valid
