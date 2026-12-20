"""Local customer master. The stable external-key column is reused for portable document identities."""

from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text, cast, Text

from ...core.database import session_scope
from ...core.dependencies import get_database_session_factory
from ..platform.storage_access import storage_access
from .models import Customer
from .order_matching import order_aliases, resolve_order_customer
from .service import upsert_customer_from_muledger_payload

router = APIRouter(prefix="/customers/local", tags=["customers"])


class Edit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: str | None = Field(default=None, max_length=36)
    creation_id: UUID | None = None
    revision: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    company: str = Field(max_length=255)
    address: str = Field(max_length=2000)
    phone: str = Field(max_length=64)
    mark: str = Field(max_length=2000)
    aliases: list[str] = Field(max_length=50)


class Confirm(Edit):
    preview: str = Field(min_length=64, max_length=64)


def _local(request):
    settings = request.app.state.settings
    if settings.staff_enabled or settings.muledger_base_url:
        raise HTTPException(403, "外部客户目录已接管，不能在本站编辑")


def _rows(session):
    return session.scalars(
        select(Customer)
        .where(Customer.is_active.is_(True), Customer.muledger_customer_id.startswith("mc-"))
        .order_by(Customer.id)
    ).all()


def _check(data, customers):
    if not data.id and not data.creation_id:
        data.creation_id = uuid4()
    row = next((item for item in customers if item.id == data.id), None)
    if data.id and (row is None or data.revision != row.source_updated_at):
        raise HTTPException(409, "客户资料已变化，请刷新后重试")
    aliases = sorted({alias.strip().upper() for alias in data.aliases if alias.strip()})
    if any(len(alias) > 120 for alias in aliases):
        raise HTTPException(422, "订单别名过长")
    if any(set(aliases) & order_aliases(c) for c in customers if c.id != data.id):
        raise HTTPException(409, "订单别名已被其他客户使用")
    value = data.model_dump(mode="json", exclude={"preview"})
    value["aliases"] = aliases
    digest = sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return row, value, digest


@router.post("/preview")
@storage_access("database_read")
def preview(data: Edit, request: Request, factory=Depends(get_database_session_factory)):
    _local(request)
    with session_scope(factory) as session:
        _, value, digest = _check(data, _rows(session))
        return {"values": value, "preview": digest}


@router.post("/execute")
@storage_access("database_write")
def execute(data: Confirm, request: Request, factory=Depends(get_database_session_factory)):
    _local(request)
    with session_scope(factory) as session:
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text("LOCK TABLE customers IN SHARE ROW EXCLUSIVE MODE"))
        row, value, digest = _check(data, _rows(session))
        if digest != data.preview:
            raise HTTPException(409, "内容已修改，请重新预览")
        code = row.muledger_customer_id if row else "mc-" + data.creation_id.hex
        if not row and session.scalar(
            select(Customer.id).where(Customer.muledger_customer_id == code)
        ):
            raise HTTPException(409, "本次预览已保存，请刷新客户列表")
        payload = dict(row.source_payload or {}) if row else {}
        payload.update(
            id=code,
            name=data.name,
            shortName=data.name,
            companyName=data.company or data.name,
            legalName=data.company or data.name,
            mark=data.mark,
            orderNames=value["aliases"],
            phone=data.phone,
            billingAddress=data.address,
            shippingAddress=data.address,
            companyAddress=data.address,
            updatedAt=datetime.now(UTC).isoformat(),
            isActive=True,
        )
        for key in ("completeness", "orderNo", "orderName"):
            payload.pop(key, None)
        saved = upsert_customer_from_muledger_payload(session, payload)
        saved.source_updated_at = payload["updatedAt"]
        return {"id": saved.id, "revision": saved.source_updated_at}


def _profile(row):
    source = row.source_payload or {}
    return dict(
        name=row.short_name,
        companyName=row.legal_name,
        companyAddress=row.billing_address,
        phone=row.phone,
        city=source.get("city"),
        mark=source.get("mark"),
        orderNames=sorted(order_aliases(row)),
        consignee=source.get("consignee"),
        consignees=source.get("consignees") or [],
    )


class LocalDirectory:
    def __init__(self, factory):
        self.factory = factory

    async def fetch_customer_options(self, *, q, limit, cursor):
        with self.factory() as session:
            statement = select(Customer).where(
                Customer.is_active.is_(True), Customer.muledger_customer_id.startswith("mc-")
            )
            if q.strip():
                statement = statement.where(
                    cast(Customer.source_payload, Text).icontains(q.strip(), autoescape=True)
                )
            if cursor:
                statement = statement.where(Customer.id > cursor)
            rows = session.scalars(statement.order_by(Customer.id).limit(limit + 1)).all()
            more = len(rows) > limit
            return dict(
                items=[
                    dict(
                        customerId=r.muledger_customer_id,
                        mark=r.source_payload.get("mark"),
                        name=r.short_name,
                        companyName=r.legal_name,
                        orderNames=sorted(order_aliases(r)),
                    )
                    for r in rows[:limit]
                ],
                hasMore=more,
                nextCursor=rows[limit - 1].id if more else None,
            )

    async def fetch_customer_detail(self, customer_id):
        with self.factory() as session:
            row = session.scalar(
                select(Customer).where(
                    Customer.muledger_customer_id == customer_id, Customer.is_active.is_(True)
                )
            )
            if row is None or not customer_id.startswith("mc-"):
                raise ValueError("客户不存在或已停用")
            return dict(
                customerId=customer_id,
                capturedAt=datetime.now(UTC).isoformat(),
                completeness="MASTER_FULL",
                profile=_profile(row),
            )

    async def fetch_order_profile(self, order_no):
        with self.factory() as session:
            row = resolve_order_customer(order_no, _rows(session)).customer
            if not row:
                raise ValueError("无唯一匹配")
            return {
                **_profile(row),
                "orderNo": order_no,
                "customerId": row.muledger_customer_id,
                "customerName": row.legal_name,
                "customerPhone": row.phone,
                "customerAddress": row.billing_address,
            }

    async def write_order_consignee(self, *, order_no, consignee):
        with session_scope(self.factory) as session:
            if session.get_bind().dialect.name == "postgresql":
                session.execute(text("LOCK TABLE customers IN SHARE ROW EXCLUSIVE MODE"))
            row = resolve_order_customer(order_no, _rows(session)).customer
            if not row:
                raise ValueError("无唯一匹配")
            row.source_updated_at = datetime.now(UTC).isoformat()
            row.source_payload = {**row.source_payload, "consignee": consignee}
            return {"orderNo": order_no, "consignee": consignee}
