"""Authorize the current Ledger customer separately from the saved document."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select

from mu_contract_api.core.ids import new_compact_id

from ..accounts.customer_workflow import may_handle, workflow_for
from ..accounts.models import BusinessOwnership
from ..accounts.staff import staff_call
from .document_identity import formal_code
from .models import Customer, CustomerProfileReadRecord
from .profiles import CustomerProfile, _existing, read_output, target_revision

TARGETS = {
    "pi": ("business_pi_records", "pi"),
    "invoice": ("invoice_batches", "invoice"),
    "invoice_line": ("invoice_draft_lines", "invoice"),
    "manual_worklist": ("shipment_worklist_rows", "worklist"),
}


def parse_order_match(result):
    """Validate the same exact-match contract for explicit and legacy lookups."""
    if isinstance(result, dict) and "nextCursor" in result and result["nextCursor"] is None:
        rows = result.get("customers")
        if result.get("match") in ("NONE", "AMBIGUOUS") and rows == []:
            return ("ambiguous" if result["match"] == "AMBIGUOUS" else "no_match"), None
        if (result.get("match") == "UNIQUE" and isinstance(rows, list) and len(rows) == 1
                and isinstance(rows[0], dict) and formal_code(rows[0].get("id"))
                and rows[0]["id"] == rows[0]["id"].strip()):
            return "current", rows[0]
    raise HTTPException(503, "客户匹配结果异常，请重新匹配")


def match_order(settings, handle, order_no):
    state, buyer = parse_order_match(staff_call(settings, "customers", {"orderNo": order_no}, handle))
    return state, buyer["id"] if buyer else ""


def detail(settings, handle, customer_id, *, include_authority=False):
    if not customer_id or customer_id.startswith("local:"):
        raise HTTPException(403, "客户不可用")
    result = staff_call(settings, "customerDetail", {"customerId": customer_id}, handle).get(
        "customer"
    )
    if not isinstance(result, dict) or result.get("id") != customer_id:
        raise HTTPException(403, "客户不可用")
    # Null is an intentional clear. An omitted field is an incomplete wire response.
    missing = [label for key, label in (
        ("companyName", "公司名称"), ("companyAddress", "公司地址"), ("name", "姓名"),
        ("phone", "电话"), ("city", "城市"), ("orderNames", "订单别名"),
        ("consignee", "默认收货人"), ("consignees", "收货人列表"),
    ) if key not in result]
    order = result.get("orderName")
    try:
        profile = CustomerProfile(
            name=result.get("name"),
            companyName=result.get("companyName"),
            companyAddress=result.get("companyAddress"),
            phone=result.get("phone"),
            city=result.get("city"),
            mark=result["mark"],
            orderNames=result.get("orderNames", [order] if order else []),
            consignee=result.get("consignee"),
            consignees=result.get("consignees", []),
        )
    except (KeyError, ValueError):
        # Only an explicit null or empty string means the master mark is blank.
        raise HTTPException(503, "客户资料格式异常") from None
    if not (profile.companyName or profile.name):
        raise HTTPException(503, "缺少客户名称")
    return {
        "customerId": customer_id,
        **({"ownerUserId":result.get("ownerUserId"),"canWriteCredit":result.get("canWriteCredit") is True} if include_authority else {}),
        "capturedAt": datetime.now(UTC).isoformat(),
        "completeness": "STAFF_AUTHORIZED",
        **({"missingFields": missing} if missing else {}),
        "profile": profile.model_dump(),
    }


def document_detail(settings, handle, customer_id):
    """Require a complete response only when fixing a new document snapshot."""
    data = detail(settings, handle, customer_id)
    if data.get("missingFields"):
        fields = "、".join(data["missingFields"])
        raise HTTPException(503, f"客户资料未同步完整，缺少{fields}，请稍后重新匹配")
    return data


def authorized_customer(db, data, actor):
    # A partial, staff-visible projection must never clear the full master or change its owner.
    customer = db.scalar(
        select(Customer).where(Customer.muledger_customer_id == data["customerId"])
    )
    if customer is None:
        profile = data["profile"]
        customer = Customer(
            id=new_compact_id("buyer"),
            muledger_customer_id=data["customerId"],
            legal_name=profile["companyName"] or profile["name"],
            source_payload=data,
            is_active=True,
        )
        db.add(customer)
        db.add(BusinessOwnership(kind="customers", object_id=customer.id, owner_id=actor))
        db.flush()
    if not customer.is_active:
        raise HTTPException(403, "MuCont 本地客户档案已停用，请联系管理员核实或选择其他有效客户")
    return customer


def capture(factory, settings, staff, handle, actor, payload):
    kind, resource = TARGETS[payload.target_kind]
    if not (
        staff.allows("customer") and staff.allows(resource, "write") and staff.allows(resource)
    ):
        raise HTTPException(403, "无客户选择权限")
    data = document_detail(settings, handle, payload.customer_id)
    with factory.begin() as db:
        owner = db.get(BusinessOwnership, (kind, payload.target_id), with_for_update=True)
        if owner:
            flow = workflow_for(factory, staff, settings, handle)
            if not may_handle(db, owner, staff=staff, flow=flow):
                raise HTTPException(403, "无单据操作权限")
        else:
            from mu_contract_api.core.database import Base

            table = Base.metadata.tables[kind]
            if db.scalar(select(table.c.id).where(table.c.id == payload.target_id)) is not None:
                raise HTTPException(403, "单据尚未绑定负责人")
        existing = _existing(db, payload)
        if existing:
            binding = db.get(BusinessOwnership, ("customer_profile_reads", payload.request_id))
            if not binding or binding.owner_id != actor:
                raise HTTPException(409, "读取请求已失效")
            return existing
        revision = target_revision(db, payload, lock=True)
        customer = authorized_customer(db, data, actor)
        record = CustomerProfileReadRecord(
            id=payload.request_id,
            purpose=payload.purpose,
            target_kind=payload.target_kind,
            target_id=payload.target_id,
            target_revision=revision,
            customer_id=customer.id,
            muledger_customer_id=payload.customer_id,
            payload=data,
            created_at=data["capturedAt"],
        )
        db.add(record)
        db.add(
            BusinessOwnership(kind="customer_profile_reads", object_id=record.id, owner_id=actor)
        )
        db.flush()
        return read_output(record)
