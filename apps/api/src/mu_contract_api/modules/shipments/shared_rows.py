"""Only scalar merchandise facts may leave the supplying operator's worklist."""

from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from mu_contract_api.core.ids import new_compact_id

from ..accounts.customer_workflow import may_handle
from ..accounts.models import Account, BusinessOwnership, StaffGrant
from ..invoice_sync.snapshot import digest
from .models import ShipmentAllocationRecord, ShipmentRecord, ShipmentWorklistRowRecord

KIND = "shipment_worklist_rows"
FACTS = {
    "item_no",
    "product_name",
    "specification",
    "english_specification",
    "packing",
    "english_packing",
    "sales_unit_price",
    "purchase_unit_price",
    "unit",
    "english_unit",
    "product_category",
}
FACTORS = {
    "outer_capacity",
    "outer_volume",
    "outer_gross_weight",
    "outer_net_weight",
    "outer_length",
    "outer_width",
    "outer_height",
}


def goods(row):
    from .shipment_orders import _worklist_shipment_snapshot

    raw = _worklist_shipment_snapshot(row)
    facts = {k: v for k, v in raw.items() if k in FACTS and isinstance(v, (str, int, float))}
    factors = raw.get("calculation_factors")
    if isinstance(factors, dict):
        facts["calculation_factors"] = {
            k: v for k, v in factors.items() if k in FACTORS and isinstance(v, (str, int, float))
        }
    return {**facts, "order_no": row.order_no, "unit": row.unit}


class Take(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    rowId: str = Field(min_length=1, max_length=36)
    rowVersion: int = Field(ge=1)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=4)
    destinationCountry: str = Field(pattern="^[A-Z]{2}$")
    shipmentId: str | None = Field(default=None, min_length=1, max_length=36)


class ConfirmTake(Take):
    previewHash: str = Field(pattern="^[0-9a-f]{64}$")


def take(db, staff, actor_id, request):
    from .shipment_orders import (
        ShipmentAddLinesRequest,
        ShipmentOrderStatus,
        _allocation_from_row,
        _get_or_create_shipment,
        _recalculate_line_metrics,
        _worklist_remaining_values,
        audit_workflow_change,
    )

    if not staff.allows("worklist") or not staff.allows("shipment", "write"):
        raise HTTPException(403, "无出货权限")
    execute = isinstance(request, ConfirmTake)
    shipment = None
    target_actor = actor_id
    if request.shipmentId:
        target = db.get(BusinessOwnership, ("shipments", request.shipmentId), with_for_update=execute)
        if not target or (target.owner_id != actor_id and not may_handle(db, target, staff=staff)):
            raise HTTPException(409, "请选择有权编辑的出货单")
        target_actor = target.owner_id
        query = (
            select(ShipmentRecord)
            .join(
                BusinessOwnership,
                (BusinessOwnership.kind == "shipments")
                & (BusinessOwnership.object_id == ShipmentRecord.id),
            )
            .where(ShipmentRecord.id == request.shipmentId, BusinessOwnership.owner_id == target_actor)
        )
        shipment = db.scalar(query.with_for_update() if execute else query)
        if not shipment or shipment.status != ShipmentOrderStatus.SHIPPING.value:
            raise HTTPException(409, "请选择本人可编辑的出货单")
        countries = {
            s.get("destination_country")
            for s in db.scalars(
                select(ShipmentAllocationRecord.source_snapshot).where(
                    ShipmentAllocationRecord.shipment_id == shipment.id
                )
            )
        }
        if countries != {request.destinationCountry}:
            raise HTTPException(409, "同柜目的国必须明确且一致")
    ownership = db.get(BusinessOwnership, (KIND, request.rowId), with_for_update=execute)
    own = bool(ownership and ownership.owner_id == actor_id)
    # Explicit stock use is a sale by the recipient, even if the same
    # employee can separately maintain the source customer's documents.
    received = not own and db.get(StaffGrant, (KIND, request.rowId, staff.userId))
    full_access = own or (not received and may_handle(db, ownership, staff=staff))
    if not ownership or (not full_access and not received):
        raise HTTPException(404, "该配货行不可用")
    owner = db.get(Account, ownership.owner_id)
    if own and (staff.userId != owner.muledger_user_id or not staff.visible("worklist", staff.userId)):
        raise HTTPException(403, "无权使用该配货行")
    row = db.get(ShipmentWorklistRowRecord, request.rowId, with_for_update=execute)
    if (
        not row
        or row.force_completed
        or row.row_version != request.rowVersion
        or not owner.muledger_user_id
    ):
        raise HTTPException(409, "配货行已变化，请刷新")
    source_actor = ownership.owner_id if full_access else actor_id
    if shipment and target_actor != source_actor:
        raise HTTPException(409, "收款归属不同，请选择同一负责人的出货单或新建出货单")
    target_actor = source_actor
    remaining = _worklist_remaining_values(db, row)
    if request.quantity > remaining.quantity:
        raise HTTPException(409, "超出配货剩余数量")
    if shipment and db.scalar(
        select(ShipmentAllocationRecord.id).where(
            ShipmentAllocationRecord.worklist_row_id == row.id,
            ShipmentAllocationRecord.shipment_id == shipment.id,
        )
    ):
        raise HTTPException(409, "本柜已存在该行，请修改已有数量")
    facts = goods(row)
    preview = digest(
        [
            staff.userId,
            owner.muledger_user_id,
            ownership.revision, target_actor, full_access,
            request.model_dump(mode="json", exclude={"previewHash"}),
            str(remaining.quantity),
            facts,
            shipment.row_version if shipment else None,
        ]
    )
    if not execute:
        return {"previewHash": preview, "remaining": str(remaining.quantity), "goods": facts}
    if request.previewHash != preview:
        raise HTTPException(409, "配货预览已过期")
    if shipment is None:
        shipment = _get_or_create_shipment(
            db, payload=ShipmentAddLinesRequest(worklist_row_ids=[row.id]), rows=[]
        )
        db.add(BusinessOwnership(kind="shipments", object_id=shipment.id, owner_id=target_actor))
    line = _allocation_from_row(row, shipment_id=shipment.id, remaining=remaining)
    line.customer_id = None
    line.product_id = None
    line.source_snapshot = {
        **facts,
        "destination_country": request.destinationCountry,
        "shared_source": {
            "receivableOwnerUserId": staff.userId,
            "sourceOwnerUserId": owner.muledger_user_id,
            "orderNo": row.order_no,
        },
    }
    if full_access:
        line.source_snapshot.pop("shared_source")
        line.source_snapshot["staff_owned_source"] = True
        line.product_id = row.product_id
    line.actual_quantity = line.reserved_quantity = request.quantity
    if request.quantity != remaining.quantity:
        line.packages_overridden = line.gross_weight_overridden = line.net_weight_overridden = (
            line.cbm_overridden
        ) = False
        _recalculate_line_metrics(line)
    db.add(line)
    db.add(BusinessOwnership(kind="shipment_allocations", object_id=line.id, owner_id=target_actor))
    row.row_version += 1
    shipment.row_version += 1
    audit_workflow_change(
        db,
        action="shipment.line.created",
        record=line,
        object_type="shipment_line",
        before=None,
        actor_account_id=actor_id,
        source="shared_worklist",
    )
    db.flush()
    return {
        "shipmentId": shipment.id,
        "allocationId": line.id,
        "remaining": str(remaining.quantity - request.quantity),
    }


class BillingSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    shipmentId: str = Field(min_length=1, max_length=36)
    expectedVersion: int = Field(ge=1)
    invoiceNo: str = Field(min_length=1, max_length=128)
    # Explicit allocation -> authorized buyer. Never match by printed order number.
    customers: dict[str, str] = Field(min_length=1, max_length=200)


class ConfirmBilling(BillingSelection):
    previewHash: str = Field(pattern="^[0-9a-f]{64}$")


def authorize_billing(db, staff, actor, selection, profiles):
    from .invoice_numbers import ensure_invoice_number_available
    from .shipment_orders import ShipmentOrderStatus

    execute = isinstance(selection, ConfirmBilling)
    if not all(
        staff.allows(r, a)
        for r, a in (
            ("shipment", "write"),
            ("shipment", "read"),
            ("customer", "read"),
            ("invoice", "write"),
        )
    ):
        raise HTTPException(403, "没有确认出货权限")
    owner = db.get(BusinessOwnership, ("shipments", selection.shipmentId), with_for_update=execute)
    if not owner or (owner.owner_id != actor and not may_handle(db, owner, staff=staff)):
        raise HTTPException(404, "出货单不可用")
    billing_owner = db.get(Account, owner.owner_id)
    if not billing_owner or not billing_owner.muledger_user_id:
        raise HTTPException(409, "收款归属不明确")
    if owner.owner_id != actor:
        db.info["billing_owner"] = (owner.owner_id, billing_owner.muledger_user_id)
    shipment = db.get(ShipmentRecord, selection.shipmentId, with_for_update=execute)
    if (
        not shipment
        or shipment.row_version != selection.expectedVersion
        or shipment.status != ShipmentOrderStatus.SHIPPING.value
    ):
        raise HTTPException(409, "出货单已变化")
    lines = db.scalars(
        select(ShipmentAllocationRecord)
        .where(ShipmentAllocationRecord.shipment_id == shipment.id)
        .order_by(ShipmentAllocationRecord.id)
    ).all()
    if {line.id for line in lines} != set(selection.customers):
        raise HTTPException(409, "请逐行确认本次出货的收款客户")
    countries = set()
    facts = []
    owned_rows = set(db.scalars(select(BusinessOwnership.object_id).where(
        BusinessOwnership.kind == KIND, BusinessOwnership.owner_id == owner.owner_id,
        BusinessOwnership.object_id.in_([line.worklist_row_id for line in lines]),
    )))
    owned_lines = set(db.scalars(select(BusinessOwnership.object_id).where(
        BusinessOwnership.kind == "shipment_allocations", BusinessOwnership.owner_id == owner.owner_id,
        BusinessOwnership.object_id.in_([line.id for line in lines]),
    )))
    if owned_lines != {line.id for line in lines}:
        raise HTTPException(409, "出货明细归属已变化")
    for line in lines:
        source = line.source_snapshot or {}
        origin = source.get("shared_source")
        if origin:
            valid = origin.get("receivableOwnerUserId") == billing_owner.muledger_user_id and origin.get("orderNo") == source.get("order_no")
        else:
            valid = source.get("staff_owned_source") and line.worklist_row_id in owned_rows
        if not valid or not source.get("destination_country"):
            raise HTTPException(409, "请核对共享出货来源及目的国")
        if line.actual_quantity <= 0 or line.actual_quantity != line.reserved_quantity:
            raise HTTPException(409, "请核对出货数量")
        countries.add(source["destination_country"])
        profile = profiles[selection.customers[line.id]]
        if profile["customerId"] != selection.customers[line.id]:
            raise HTTPException(403, "客户授权已变化")
        facts.append(
            [
                line.id,
                line.row_version,
                source["order_no"],
                str(line.actual_quantity),
                source.get("sales_unit_price"),
                profile["profile"],
            ]
        )
    if len(countries) != 1:
        raise HTTPException(409, "同柜目的国必须一致")
    ensure_invoice_number_available(db, selection.invoiceNo, shipment_id=shipment.id)
    fingerprint = digest(
        [
            staff.userId,
            staff.directoryRevision, billing_owner.muledger_user_id,
            selection.model_dump(exclude={"previewHash"}),
            facts,
        ]
    )
    if not execute:
        return {
            "previewHash": fingerprint,
            "country": next(iter(countries)),
            "items": [
                {
                    "id": f[0],
                    "orderNo": f[2],
                    "quantity": f[3],
                    "unitPrice": f[4],
                    "buyer": f[5]["companyName"] or f[5]["name"],
                }
                for f in facts
            ],
        }
    if selection.previewHash != fingerprint:
        raise HTTPException(409, "出货资料或客户已变化，请重新预览")
    from ..customers.staff_profiles import authorized_customer

    shipment.invoice_no = selection.invoiceNo
    for line in lines:
        profile = profiles[selection.customers[line.id]]
        customer = authorized_customer(db, profile, actor)
        line.customer_id = customer.id
        line.source_snapshot = {
            **line.source_snapshot,
            "customer_name": profile["profile"]["companyName"] or profile["profile"]["name"],
            "mark": profile["profile"]["mark"] or "",
            "invoice_customer_manual": True,
            "muledger_customer_id": profile["customerId"],
        }
    db.flush()


def freeze_bindings(db, batch, lines, staff, actor, profiles):
    from ..customers.models import CustomerProfileReadRecord
    from ..customers.profiles import customer_text, read_output

    captures = {}
    recipient, ledger_owner = db.info.get("billing_owner", (actor, staff.userId))
    db.add(BusinessOwnership(kind="invoice_batches", object_id=batch.id, owner_id=recipient))
    for line in lines:
        data = profiles[line.snapshot["muledger_customer_id"]]
        if line.customer_id not in captures:
            read = CustomerProfileReadRecord(
                id=new_compact_id("read"),
                purpose="INVOICE",
                target_kind="invoice",
                target_id=batch.id,
                target_revision={"version": batch.row_version},
                customer_id=line.customer_id,
                muledger_customer_id=data["customerId"],
                payload=data,
                created_at=data["capturedAt"],
            )
            db.add(read)
            db.add(
                BusinessOwnership(kind="customer_profile_reads", object_id=read.id, owner_id=actor)
            )
            captures[line.customer_id] = {
                **read_output(read),
                "text": customer_text(data),
                "refreshed_fields": ["mark"],
                "overridden_fields": [],
            }
        line.snapshot = {
            **line.snapshot,
            "invoice_customer_profile_read_id": captures[line.customer_id]["read_id"],
        }
        db.add(BusinessOwnership(kind="invoice_draft_lines", object_id=line.id, owner_id=recipient))
    batch.header_snapshot = {
        **batch.header_snapshot,
        "customer_profiles": captures,
        "customer_identity_v2": True,
        "receivable_owner_user_id": ledger_owner,
        "requires_shared_v3": any((line.snapshot or {}).get("shared_source") for line in lines),
    }


def directory_rows(session, scope="all", group_id=None):
    """Project grants before grouping, searching, computing totals or expanding rows."""
    from ..accounts.scope import readable_ids
    from .worklist_flow import _worklist_group_filter

    staff = session.info["staff"]
    grants = select(StaffGrant.object_id).where(StaffGrant.kind == KIND)
    received = grants.where(StaffGrant.recipient == staff.userId)
    row = ShipmentWorklistRowRecord
    permitted = row.id.in_(readable_ids(KIND, staff, flow=session.info.get("customer_workflow")))
    query = (
        select(
            row, Account.name, Account.muledger_user_id, row.id.in_(received), row.id.in_(grants),
        )
        .join(
            BusinessOwnership,
            (BusinessOwnership.kind == KIND) & (BusinessOwnership.object_id == row.id),
        )
        .join(Account, Account.id == BusinessOwnership.owner_id)
    )
    if group_id:
        query = query.where(_worklist_group_filter(group_id))
    own = Account.muledger_user_id == staff.userId
    predicate = {
        "all": permitted | row.id.in_(received),
        "mine": own & permitted,
        "received": row.id.in_(received),
        "sent": own & permitted & row.id.in_(grants),
    }[scope]
    # The parent session's generic worklist criteria intentionally exclude shares.
    # Use the same transaction for an explicit projection; never return these source ORM objects.
    from sqlalchemy.orm import Session

    result = []
    with Session(bind=session.connection(), join_transaction_mode="rollback_only") as reader:
        for original, name, user, shared, sent in reader.execute(
            query.where(predicate).order_by(row.created_at.desc(), row.id.desc())
        ):
            if shared and user != staff.userId:
                item = project_shared_row(original, name)
            else:
                item = original
                item.share_origin = "我共享的" if sent and user == staff.userId else name
            result.append(item)
    return result


def project_shared_row(original, name):
    fields = (
        "id",
        "order_no",
        "product_category",
        "product_name",
        "estimated_packages",
        "estimated_volume",
        "estimated_gross_weight",
        "estimated_net_weight",
        "shipment_quantity",
        "actual_quantity",
        "unit",
        "actual_packages",
        "actual_gross_weight",
        "actual_net_weight",
        "actual_volume",
        "status",
        "force_completed",
        "production_completed",
        "inbound_operation_no",
        "row_version",
        "created_at",
        "updated_at",
        "actual_quantity_overridden",
        "actual_packages_overridden",
        "actual_gross_weight_overridden",
        "actual_net_weight_overridden",
        "actual_volume_overridden",
    )
    item = ShipmentWorklistRowRecord(
        **{k: getattr(original, k) for k in fields},
        pi_quantity=original.actual_quantity,
        source_kind="shared",
        factory="",
        snapshot=goods(original),
    )
    item.share_origin = name or "共享配货"
    return item


def editable_row_owner(db, staff, row_id):
    from ..accounts.customer_workflow import may_handle
    if not staff.allows("worklist", "write") or not staff.allows("worklist"):
        raise HTTPException(403, "无配货编辑权限")
    ownership = db.get(BusinessOwnership, (KIND, row_id), with_for_update=True)
    owner = db.get(Account, ownership.owner_id) if ownership else None
    if may_handle(db, ownership, staff=staff):
        return None
    if not owner or not db.get(StaffGrant, (KIND, row_id, staff.userId)):
        raise HTTPException(404, "该配货行不可用")
    return owner
