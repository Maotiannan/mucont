"""Explicit, immutable customer reads. No network call holds a DB transaction."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal
from weakref import WeakValueDictionary

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.customers.models import Customer, CustomerProfileReadRecord
from mu_contract_api.modules.customers.service import upsert_customer_from_muledger_payload
from mu_contract_api.modules.sync.muledger_client import MULEDGERClient


class CustomerProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None
    companyName: str | None
    companyAddress: str | None
    phone: str | None
    city: str | None
    mark: str | None
    orderNames: list[str]
    consignee: str | None
    consignees: list[str]


class CustomerDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customerId: str = Field(min_length=1)
    capturedAt: datetime
    completeness: Literal["MASTER_FULL"]
    profile: CustomerProfile


class CustomerOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customerId: str = Field(min_length=1)
    mark: str | None
    name: str | None
    companyName: str | None
    orderNames: list[str] = Field(default_factory=list)


class CustomerOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CustomerOption] = Field(max_length=50)
    nextCursor: str | None
    hasMore: bool


class CustomerProfileReadRequest(BaseModel):
    customer_id: str = Field(min_length=1, max_length=64)
    request_id: str = Field(min_length=1, max_length=128)
    purpose: Literal["INITIAL", "INVOICE"] = "INITIAL"
    target_kind: Literal["pi", "manual_worklist", "invoice_line", "invoice"]
    target_id: str = Field(min_length=1, max_length=64)
    expected_version: str | int | None = None
    allow_rebind: bool = False

    @model_validator(mode="after")
    def validate_purpose(self):
        expected = "INVOICE" if self.target_kind in {"invoice", "invoice_line"} else "INITIAL"
        if self.purpose != expected:
            raise ValueError("客户资料读取用途与业务对象不一致")
        return self


class CustomerProfileError(ValueError):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message, **extra}


def conflict(message: str) -> CustomerProfileError:
    return CustomerProfileError(409, "PROFILE_READ_CONFLICT", message)


def source_error(exc: Exception) -> CustomerProfileError:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in {400, 401, 404, 429, 503}:
            try:
                error = exc.response.json()["error"]
                return CustomerProfileError(
                    status,
                    error["code"],
                    error["message"],
                    **{key: error[key] for key in ("customerId", "retryAfterMs") if key in error},
                )
            except (ValueError, KeyError, TypeError):
                defaults = {
                    400: ("INVALID_REQUEST", "Ledger 客户查询参数无效，请重新搜索"),
                    401: ("INVALID_CREDENTIAL", "Ledger 客户读取凭证无效，请联系维护人员"),
                    404: ("CUSTOMER_NOT_FOUND", "Ledger 客户已删除或不存在，已有绑定保持不变"),
                    429: ("RATE_LIMITED", "Ledger 客户读取过于频繁，请稍后重试"),
                    503: ("SERVICE_UNAVAILABLE", "Ledger 客户服务暂时不可用，请稍后重试"),
                }
                return CustomerProfileError(status, *defaults[status])
    return CustomerProfileError(
        503, "SERVICE_UNAVAILABLE", "暂时无法读取 Ledger 客户资料，已保存的身份和资料保持不变"
    )


def customer_text(detail: dict[str, Any]) -> dict[str, str]:
    profile = detail["profile"]
    return {
        "name": (profile.get("companyName") or "").strip() or (profile.get("name") or "").strip(),
        "address": profile.get("companyAddress") or "",
        "phone": profile.get("phone") or "",
        "mark": profile.get("mark") or "",
        "consignee": profile.get("consignee") or "",
    }


def read_output(record: CustomerProfileReadRecord) -> dict[str, Any]:
    data = record.payload
    if not isinstance(data, dict) or not data.get("capturedAt") or not isinstance(data.get("profile"), dict):
        raise conflict("原客户读取记录不完整，请重新选择客户")
    return {
        "read_id": record.id,
        "customer_id": record.customer_id,
        "muledger_customer_id": record.muledger_customer_id,
        "purpose": record.purpose,
        "target_kind": record.target_kind,
        "target_id": record.target_id,
        "captured_at": record.payload["capturedAt"],
        "profile": record.payload["profile"],
        "customer_text": customer_text(record.payload),
    }


def _existing(session: Session, request: CustomerProfileReadRequest) -> dict[str, Any] | None:
    record = session.get(CustomerProfileReadRecord, request.request_id)
    if record is None:
        return None
    if (record.muledger_customer_id, record.purpose, record.target_kind, record.target_id) != (
        request.customer_id,
        request.purpose,
        request.target_kind,
        request.target_id,
    ):
        raise conflict("读取请求编号已用于其他客户或业务对象")
    return read_output(record)


def _version(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def target_revision(
    session: Session, request: CustomerProfileReadRequest, *, lock: bool = False
) -> dict[str, Any]:
    # These imports are local to keep the customer boundary independent of
    # business service imports and retain existing ownership of each model.
    from mu_contract_api.modules.real_flow.models import BusinessPiRecord
    from mu_contract_api.modules.shipments.models import (
        InvoiceBatchRecord,
        InvoiceDraftLineRecord,
        ShipmentWorklistRowRecord,
    )

    models = {
        "pi": BusinessPiRecord,
        "manual_worklist": ShipmentWorklistRowRecord,
        "invoice_line": InvoiceDraftLineRecord,
        "invoice": InvoiceBatchRecord,
    }
    model = models[request.target_kind]
    statement = select(model).where(model.id == request.target_id)
    target = session.scalar(statement.with_for_update() if lock else statement)
    if target is None:
        if request.target_kind not in {"pi", "manual_worklist"} or request.expected_version not in {
            None,
            "new",
        }:
            raise conflict("业务对象已不存在，请重新打开后选择客户")
        return {"version": "new"}
    version = _version(target.updated_at if request.target_kind == "pi" else target.row_version)
    if request.expected_version is None or version != str(request.expected_version):
        raise conflict("业务对象已更新，请重新打开后选择客户")
    result = {"version": version, "customer_id": getattr(target, "customer_id", None)}
    if request.target_kind == "pi":
        from .document_identity import saved_pi_ref
        result["customer_id"] = saved_pi_ref(target).customer_id or None
    # Compare the same persisted key in capture and scoped save, even when
    # the previous placeholder profile is hidden from this employee.
    c = Customer.__table__.c
    bound_id = session.connection().scalar(
        select(c.muledger_customer_id).where(c.id == result["customer_id"])
    ) if result.get("customer_id") else None
    result["ledger_id"] = bound_id
    if (
        bound_id
        and not bound_id.startswith("local:")
        and bound_id != request.customer_id
        and not request.allow_rebind
    ):
        raise conflict("本单已有客户绑定；更换客户需使用明确的改绑确认操作")
    if request.target_kind == "invoice":
        from mu_contract_api.modules.shipments.invoice_batches import _invoice_lines
        from mu_contract_api.modules.shipments.invoice_customer_profiles import _targets, resolved_customer_assignments

        rows = _invoice_lines(session, target.id)
        assignments = resolved_customer_assignments(session, rows)
        targets = _targets(session, target, rows, assignments=assignments)
        if request.customer_id not in targets.values():
            raise conflict("客户不属于本张发票的已绑定客户")
        result["customer_ids"] = sorted(targets)
        result["customer_bindings"] = [list(item) for item in sorted(assignments.items())]
    if request.target_kind == "invoice_line":
        batch = session.get(InvoiceBatchRecord, target.invoice_batch_id)
        result["batch_version"] = batch.row_version if batch else None
    return result


_locks: WeakValueDictionary = WeakValueDictionary()


@asynccontextmanager
async def profile_read_lock(factory: sessionmaker[Session], key: str):
    """Serialize retries; PG session locks span replicas without a transaction.

    The SQLite test adapter uses an event-loop lock. The durable unique key
    still chooses the canonical result if a separate process races a commit.
    """
    loop_key = (asyncio.get_running_loop(), key)
    lock = _locks.setdefault(loop_key, asyncio.Lock())
    async with lock:
        engine = factory.kw.get("bind")
        connection = None
        lock_id = int.from_bytes(sha256(key.encode()).digest()[:8], "big", signed=True)
        acquired = False
        try:
            if engine is not None and engine.dialect.name == "postgresql":
                connection = engine.connect()
                while not acquired:
                    acquired = bool(
                        connection.execute(
                            text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_id}
                        ).scalar()
                    )
                    connection.commit()
                    if not acquired:
                        await asyncio.sleep(0.05)
            yield
        finally:
            if connection is not None:
                try:
                    if acquired:
                        connection.execute(
                            text("SELECT pg_advisory_unlock(:key)"), {"key": lock_id}
                        )
                        connection.commit()
                finally:
                    connection.close()


async def capture_customer_profile(
    request: CustomerProfileReadRequest,
    *,
    client: MULEDGERClient,
    session_factory: sessionmaker[Session],
) -> dict[str, Any]:
    async with profile_read_lock(session_factory, "customer-read:" + request.request_id):
        with session_scope(session_factory) as session:
            existing = _existing(session, request)
            if existing is not None:
                return existing
            before = target_revision(session, request)
        try:
            raw = await client.fetch_customer_detail(request.customer_id)
            parsed = CustomerDetail.model_validate(raw)
            if parsed.customerId != request.customer_id:
                raise ValueError("Source customer identity mismatch")
            detail = parsed.model_dump(mode="json")
        except (httpx.HTTPError, ValidationError, ValueError, TypeError) as exc:
            raise source_error(exc) from exc
        try:
            with session_scope(session_factory) as session:
                existing = _existing(session, request)
                if existing is not None:
                    return existing
                if target_revision(session, request, lock=True) != before:
                    raise conflict("读取期间业务对象已改变，请重新选择客户")
                from .local_directory import LocalDirectory, _profile
                if isinstance(client, LocalDirectory):
                    customer = session.scalar(select(Customer).where(
                        Customer.muledger_customer_id == request.customer_id,
                        Customer.is_active.is_(True)).with_for_update())
                    if customer is None or _profile(customer) != detail["profile"]:
                        raise conflict("客户资料已变更，请重新选择")
                else:
                    customer = upsert_customer_from_muledger_payload(session, detail)
                record = CustomerProfileReadRecord(
                    id=request.request_id,
                    purpose=request.purpose,
                    target_kind=request.target_kind,
                    target_id=request.target_id,
                    target_revision=before,
                    customer_id=customer.id,
                    muledger_customer_id=request.customer_id,
                    payload=detail,
                    created_at=detail["capturedAt"],
                )
                session.add(record)
                session.flush()
                return read_output(record)
        except IntegrityError:
            # Unique source-ID registration or idempotency-key races cannot
            # replace the winner or silently attach a different identity.
            with session_scope(session_factory) as session:
                existing = _existing(session, request)
                if existing is not None:
                    return existing
            if isinstance(client, LocalDirectory):
                raise conflict("客户资料已变更，请重新选择") from None
            return await capture_customer_profile_unlocked_retry(
                request, detail, before, session_factory
            )


async def capture_customer_profile_unlocked_retry(request, detail, before, session_factory):
    # The remote success is reused after a mapping race; never fetch it again.
    with session_scope(session_factory) as session:
        if target_revision(session, request, lock=True) != before:
            raise conflict("读取期间业务对象已改变，请重新选择客户")
        customer = upsert_customer_from_muledger_payload(session, detail)
        record = CustomerProfileReadRecord(
            id=request.request_id,
            purpose=request.purpose,
            target_kind=request.target_kind,
            target_id=request.target_id,
            target_revision=before,
            customer_id=customer.id,
            muledger_customer_id=request.customer_id,
            payload=detail,
            created_at=detail["capturedAt"],
        )
        session.add(record)
        session.flush()
        return read_output(record)


def validate_profile_binding(
    session: Session,
    *,
    read_id: str,
    customer_id: str,
    ledger_id: str,
    target_kind: str,
    target_id: str,
    purpose: str = "INITIAL",
    current_revision: dict[str, Any] | None = None,
    already_applied: bool = False,
) -> dict[str, Any]:
    record = session.get(CustomerProfileReadRecord, read_id)
    if record is None or (
        record.customer_id,
        record.muledger_customer_id,
        record.target_kind,
        record.target_id,
        record.purpose,
    ) != (
        customer_id,
        ledger_id,
        target_kind,
        target_id,
        purpose,
    ):
        raise conflict("客户编码与本单已读取资料不一致，请重新选择客户")
    if (
        not already_applied
        and current_revision is not None
        and record.target_revision != current_revision
    ):
        raise conflict("客户资料读取后本单已被修改，请重新选择客户")
    return read_output(record)
