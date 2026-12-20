"""Share existing rows. Grants never copy inventory or change document ownership."""

from collections import Counter
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, select

from mu_contract_api.core.ids import new_compact_id

from ..invoice_sync.snapshot import digest
from ..platform.models import AuditLogRecord
from ..products.models import ContractGraphicAsset, Product, ProductOverride
from ..shipments.models import ShipmentWorklistRowRecord
from .models import Account, BusinessOwnership, StaffGrant

KINDS = {"graphic": "contract_graphic_assets", "product": "products", "worklist": "shipment_worklist_rows"}


class Share(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    resource: Literal["product", "worklist", "graphic", "factory", "standard"]
    audience: Literal["SELECTED", "OWNER_UP", "TREE", "BRANCH", "ALL"] | None = None
    ids: list[str] = Field(default_factory=list, max_length=500)
    category: str | None = Field(None, min_length=1, max_length=128)
    factory: str | None = Field(None, min_length=1, max_length=255)
    recipients: list[str] = Field(max_length=200)
    operation: Literal["add", "remove", "replace", "inspect"]

    @model_validator(mode="after")
    def validate_selection(self):
        if (
            sum(map(bool, (self.ids, self.category, self.factory))) != 1
            or self.resource == "worklist" and self.audience is not None
            or self.audience not in (None, "SELECTED") and (self.operation != "replace" or self.recipients)
            or self.resource != "product"
            and not self.ids
            or self.operation not in {"inspect", "replace"}
            and not self.recipients
            or any(not x.strip() or len(x) > 64 for x in self.ids + self.recipients)
        ):
            raise ValueError("请选择有效的资料和接收人")
        return self


class ConfirmShare(Share):
    previewHash: str = Field(pattern="^[0-9a-f]{64}$")


class Recipient(BaseModel):
    model_config = ConfigDict(strict=True)
    userId: str = Field(min_length=1, max_length=64)
    displayName: str = Field(min_length=1, max_length=255)
    eligible: bool


def product_filters(db, staff):
    if not staff.allows("product") or not staff.allows("product", "write"):
        return {}
    query = (
        select(category_label(), func.trim(ProductOverride.default_factory))
        .select_from(Product)
        .outerjoin(ProductOverride, ProductOverride.product_id == Product.id)
        .join(
            BusinessOwnership,
            (BusinessOwnership.kind == "products") & (BusinessOwnership.object_id == Product.id),
        )
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .where(
            Product.is_active.is_(True),
            Account.muledger_user_id.in_(
                [u for u in staff.ownerVisibleIds if staff.visible("product", u)]
            ),
        )
    )
    rows = db.execute(query.distinct()).all()
    return {"category": sorted({c for c, _ in rows}), "factory": sorted({f for _, f in rows if f})}


def category_label():
    return func.coalesce(func.nullif(func.trim(ProductOverride.category), ""), "未分类")


def apply_sharing(db, request, staff, actor_id, directory, *, managed_directory=None):
    execute = isinstance(request, ConfirmShare)
    if request.operation == "inspect" and (execute or request.recipients):
        raise HTTPException(400, "仅可查看当前共享范围")
    if request.resource == "standard":
        from ..products.standards import share_standards
        return share_standards(db, request, staff, actor_id, directory, managed_directory, execute)
    if request.resource == "factory":
        from ..factories.sharing import share_factories
        return share_factories(db,request,staff,actor_id,directory,managed_directory,execute)
    kind = KINDS[request.resource]
    feature = "contract" if request.resource == "graphic" else request.resource
    if not staff.allows(feature, "write") or not staff.allows(feature):
        raise HTTPException(403, "无共享权限")
    target = set(request.recipients)
    eligible = {x.userId for x in directory if x.eligible}
    if request.operation != "remove" and (not target.issubset(eligible) or staff.userId in target):
        raise HTTPException(409, "所选接收人已不可用")
    if (
        request.resource == "product" and request.audience is None
        and request.operation != "remove"
        and not target.issubset(staff.ownerVisibleIds)
    ):
        raise HTTPException(403, "产品只能开放给下属")
    stmt = (
        select(BusinessOwnership, Account.muledger_user_id)
        .join(Account, Account.id == BusinessOwnership.owner_id)
        .where(BusinessOwnership.kind == kind)
    )
    if staff.level != 1:
        stmt = stmt.where(Account.muledger_user_id.in_(staff.ownerVisibleIds))
    if request.ids:
        stmt = stmt.where(BusinessOwnership.object_id.in_(set(request.ids)))
    if request.resource == "product":
        stmt = stmt.join(Product, Product.id == BusinessOwnership.object_id).where(
            Product.is_active.is_(True)
        )
        if request.category or request.factory:
            stmt = stmt.outerjoin(ProductOverride, ProductOverride.product_id == Product.id)
            stmt = stmt.where(
                category_label() == request.category
                if request.category
                else func.trim(ProductOverride.default_factory) == request.factory
            )
    elif request.resource == "graphic":
        stmt = stmt.join(ContractGraphicAsset, ContractGraphicAsset.id == BusinessOwnership.object_id).where(
            ContractGraphicAsset.is_active.is_(True)
        )
    else:
        stmt = stmt.join(
            ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.id == BusinessOwnership.object_id
        )
    stmt = stmt.order_by(BusinessOwnership.object_id)
    rows = db.execute(stmt).all()
    if not rows or request.ids and len(rows) != len(set(request.ids)):
        raise HTTPException(404, "未找到可共享的资料")
    ownership_keys = [(item.object_id, uid, item.revision) for item, uid in rows]
    by_id = {row.object_id: set() for row, _ in rows}
    for grant in db.scalars(
        select(StaffGrant).where(StaffGrant.kind == kind, StaffGrant.object_id.in_(by_id.keys()))
    ):
        by_id[grant.object_id].add(grant.recipient)
    owners = {user for _, user in rows}
    if not all(staff.visible(feature, user) and staff.manages(user) for user in owners):
        raise HTTPException(403, "无共享权限")
    if (
        request.resource == "product" and request.audience is None
        and request.operation != "remove"
        and (target or request.operation == "inspect")
    ):
        for uid in sorted(owners):
            if managed_directory is not None:
                eligible.intersection_update(
                    person.userId for person in managed_directory(uid) if person.eligible
                )
            elif uid == staff.userId:
                eligible.intersection_update(staff.ownerVisibleIds)
            else:
                eligible.clear()
        if not target.issubset(eligible):
            raise HTTPException(403, "所选接收人必须是每项产品负责人的下属")
    if execute:
        rows = db.execute(
            stmt.with_for_update(of=BusinessOwnership).execution_options(populate_existing=True)
        ).all()
        if [(item.object_id, uid, item.revision) for item, uid in rows] != ownership_keys:
            raise HTTPException(409, "负责人或共享范围已变化，请重新预览")
    # Expand each scope against the current directory, independently for each owner.
    # Grants are a confirmed snapshot. Ownership and superior rights are never grants.
    targets = {}
    for uid in owners:
        if request.audience == "TREE":
            if managed_directory is None:
                raise HTTPException(503, "无法核实管理树")
            targets[uid] = eligible & {p.userId for p in managed_directory(uid) if p.eligible}
        elif request.audience == "BRANCH":
            branch = staff.branchIdsByOwner.get(uid)
            if not branch:
                raise HTTPException(409, "无法核实资料所属分支")
            targets[uid] = {u for u in eligible if staff.branchIdsByOwner.get(u) == branch}
        elif request.audience == "ALL":
            targets[uid] = eligible
        elif request.audience == "OWNER_UP":
            targets[uid] = set()
        else:
            targets[uid] = target
    facts = []
    for row, user in rows:
        before = by_id[row.object_id]
        target = targets[user]
        if request.audience not in (None, "SELECTED"):
            target = target - {user, staff.userId}
        after = (
            before
            if request.operation == "inspect"
            else before | target
            if request.operation == "add"
            else before - target
            if request.operation == "remove"
            else target
        )
        if user in after:
            raise HTTPException(409, "接收人不能是资料负责人")
        facts.append([row.object_id, row.revision, sorted(before), sorted(after)])
    if request.operation == "inspect":
        counts = Counter(uid for grants in by_id.values() for uid in grants)
        return {
            "count": len(rows),
            "assigned": dict(counts),
            **({"users": [person.model_dump() for person in directory
                          if person.userId in counts or (person.userId in eligible
                          and person.userId not in owners and person.userId != staff.userId)]}
               if request.resource == "graphic" else {}),
            "eligible": [uid for uid in eligible if uid not in owners and uid != staff.userId],
        }
    fingerprint = digest(
        [
            actor_id,
            staff.directoryRevision,
            kind,
            request.model_dump(exclude={"previewHash"}),
            facts,
        ]
    )
    result = {
        "previewHash": fingerprint,
        "count": len(rows),
        "added": sum(len(set(after) - set(before)) for _, _, before, after in facts),
        "removed": sum(len(set(before) - set(after)) for _, _, before, after in facts),
        "changed": sum(a != b for _, _, a, b in facts),
        "recipients": sorted(set.intersection(*(set(x[3]) for x in facts))),
    }
    if not execute:
        return result
    if fingerprint != request.previewHash:
        raise HTTPException(409, "共享范围已变化，请重新预览")
    for (row, _), (_, _, before, after) in zip(rows, facts, strict=True):
        if before == after:
            continue
        row.revision += 1
        db.execute(
            delete(StaffGrant).where(
                StaffGrant.kind == kind,
                StaffGrant.object_id == row.object_id,
                StaffGrant.recipient.in_(set(before) - set(after)),
            )
        )
        db.add_all(
            StaffGrant(kind=kind, object_id=row.object_id, recipient=user, granted_by=actor_id)
            for user in set(after) - set(before)
        )
    db.add(
        AuditLogRecord(
            id=new_compact_id("grant"),
            actor_account_id=actor_id,
            action="staff.share",
            object_type=kind,
            object_id=fingerprint,
            event_metadata={"changes": facts},
            correlation_id=fingerprint,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    return result
