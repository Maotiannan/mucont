from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Query, Request, HTTPException
from asyncio import to_thread
from ..accounts.staff import staff_call
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, func, or_, select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.dependencies import get_database_session_factory
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.customers.document_identity import formal_code
from mu_contract_api.modules.customers.models import Customer
from .local_directory import LocalDirectory
from mu_contract_api.modules.customers.profiles import (
    CustomerOptions, CustomerProfileError, CustomerProfileReadRequest, capture_customer_profile, source_error,
)
from mu_contract_api.modules.customers.order_matching import resolve_order_customer
from mu_contract_api.modules.customers.schemas import ExistingCustomerSnapshot, OrderCustomerMatchRequest
from mu_contract_api.modules.customers.service import (
    customer_payload_from_order_profile_source,
    summarize_customer_sync_page,
    upsert_customer_from_muledger_payload,
)
from mu_contract_api.modules.customers.visibility import (
    ProductVisibilityContext,
    ProductVisibilityMode,
    ProductVisibilityRule,
    is_product_visible_for_customer,
)
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.sync.muledger_client import MULEDGERClient
from mu_contract_api.modules.sync.service import map_muledger_order_profile_payload

router = APIRouter(prefix="/customers", tags=["customers"])

ORDER_PROFILE_EDITABLE_FIELDS = [
    "customer_name",
    "customer_address",
    "customer_phone",
    "consignee",
    "mark_text",
    "trade_terms",
    "payment_terms",
    "pi_number",
    "delivery_days",
    "shipment",
    "destination_port",
    "paid",
]


class CustomerSyncPreviewRequest(BaseModel):
    rows: list[dict[str, Any]]
    existing: dict[str, ExistingCustomerSnapshot] = Field(default_factory=dict)
    next_cursor: str | None = None


class VisibilityContextPayload(BaseModel):
    customer_id: str
    customer_group_ids: list[str] = Field(default_factory=list)
    product_id: str
    product_category_tags: list[str] = Field(default_factory=list)


class VisibilityRulePayload(BaseModel):
    mode: ProductVisibilityMode
    customer_ids: list[str] = Field(default_factory=list)
    customer_group_ids: list[str] = Field(default_factory=list)
    category_tags: list[str] = Field(default_factory=list)
    product_ids: list[str] = Field(default_factory=list)


class VisibilityPreviewRequest(BaseModel):
    context: VisibilityContextPayload
    rules: list[VisibilityRulePayload]


class OrderProfilePreviewRequest(BaseModel):
    order_no: str
    source_payload: dict[str, Any] | None = None


class OrderConsigneeWriteRequest(BaseModel):
    order_no: str
    consignee: str


async def get_muledger_order_client(
    settings: Settings = Depends(get_settings), factory=Depends(get_database_session_factory),
) -> AsyncIterator[MULEDGERClient | LocalDirectory]:
    if not settings.muledger_base_url:
        yield LocalDirectory(factory)
        return
    default_headers: dict[str, str] = {}
    if settings.muledger_host_header.strip():
        default_headers["Host"] = settings.muledger_host_header.strip()
    if settings.muledger_forwarded_proto.strip():
        default_headers["X-Forwarded-Proto"] = settings.muledger_forwarded_proto.strip()
    async with httpx.AsyncClient(
        base_url=settings.muledger_base_url,
        timeout=5.0,
        trust_env=False,
        verify=settings.muledger_tls_verify,
    ) as http_client:
        yield MULEDGERClient(
            http_client=http_client,
            token=settings.muledger_sync_token,
            default_headers=default_headers,
            order_lookup_path=settings.muledger_order_lookup_path,
            order_batch_lookup_path=settings.muledger_order_batch_lookup_path,
            order_consignee_write_path=settings.muledger_order_consignee_write_path,
        )


async def get_muledger_customer_client(
    settings: Settings = Depends(get_settings), factory=Depends(get_database_session_factory),
) -> AsyncIterator[MULEDGERClient | LocalDirectory]:
    if not settings.muledger_base_url:
        yield LocalDirectory(factory)
        return
    headers = {}
    if settings.muledger_host_header.strip():
        headers["Host"] = settings.muledger_host_header.strip()
    if settings.muledger_forwarded_proto.strip():
        headers["X-Forwarded-Proto"] = settings.muledger_forwarded_proto.strip()
    async with httpx.AsyncClient(base_url=settings.muledger_base_url, timeout=10.0, trust_env=False,
                                 verify=settings.muledger_tls_verify) as http_client:
        yield MULEDGERClient(http_client, settings.muledger_customers_read_token, default_headers=headers)


@router.get("/options")
@storage_access("database_read")
async def customer_options(
    request: Request,
    q: str = Query(default="", max_length=200), limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = None, client: MULEDGERClient = Depends(get_muledger_customer_client),
) -> Any:
    try:
        if request.app.state.settings.staff_enabled:
            args = {"search": q, "limit": limit, "view": "picker"}
            if cursor:
                args["cursor"] = cursor
            data = await to_thread(staff_call, request.app.state.settings, "customers", args, request.state.staff_handle)
            rows = data.get("customers")
            if not isinstance(rows, list) or len(rows) > limit or any(not isinstance(row, dict) for row in rows):
                raise HTTPException(503, "客户授权结果异常")
            result = CustomerOptions(items=[
                dict(customerId=row.get("id"), mark=row.get("mark"), name=row.get("name"), companyName=row.get("companyName"),
                     orderNames=row.get("orderNames", []))
                for row in rows
            ], nextCursor=data.get("nextCursor"), hasMore=bool(data.get("nextCursor")))
        else:
            result = CustomerOptions.model_validate(await client.fetch_customer_options(q=q, limit=limit, cursor=cursor))
        if result.hasMore != bool(result.nextCursor) or (result.hasMore and not result.items):
            raise ValueError("Invalid cursor response")
        return JSONResponse(result.model_dump(mode="json", exclude_unset=True), headers={"Cache-Control": "no-store"})
    except (httpx.HTTPError, ValidationError, ValueError, TypeError) as exc:
        error = source_error(exc)
        return JSONResponse({"error": error.error}, status_code=error.status, headers={"Cache-Control": "no-store"})


@router.post("/profile-reads")
@storage_access("database_write")
async def customer_profile_read(
    request: Request,
    payload: CustomerProfileReadRequest, client: MULEDGERClient = Depends(get_muledger_customer_client),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> Any:
    try:
        if request.app.state.settings.staff_enabled:
            from .staff_profiles import capture
            from ...core.dependencies import _cached_session_factory
            settings=request.app.state.settings
            result=await to_thread(capture, _cached_session_factory(settings.database_url, False),
                settings, request.state.staff, request.state.staff_handle, request.state.operator.account_id, payload)
        else:
            result = await capture_customer_profile(payload, client=client, session_factory=session_factory)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except CustomerProfileError as exc:
        return JSONResponse({"error": exc.error}, status_code=exc.status, headers={"Cache-Control": "no-store"})


@router.post("/sync/preview")
@storage_access("database_read")
def customer_sync_preview(payload: CustomerSyncPreviewRequest) -> dict[str, Any]:
    summary = summarize_customer_sync_page(payload.rows, payload.existing, payload.next_cursor)
    return {
        "added_count": summary.added_count,
        "updated_count": summary.updated_count,
        "unchanged_count": summary.unchanged_count,
        "disabled_count": summary.disabled_count,
        "changed_customer_ids": summary.changed_customer_ids,
        "next_cursor": summary.next_cursor,
    }


@router.post("/product-visibility/preview")
@storage_access("database_read")
def product_visibility_preview(payload: VisibilityPreviewRequest) -> dict[str, bool]:
    context = ProductVisibilityContext(
        customer_id=payload.context.customer_id,
        customer_group_ids=set(payload.context.customer_group_ids),
        product_id=payload.context.product_id,
        product_category_tags=set(payload.context.product_category_tags),
    )
    rules = [
        ProductVisibilityRule(
            mode=rule.mode,
            customer_ids=set(rule.customer_ids),
            customer_group_ids=set(rule.customer_group_ids),
            category_tags=set(rule.category_tags),
            product_ids=set(rule.product_ids),
        )
        for rule in payload.rules
    ]
    return {"visible": is_product_visible_for_customer(context, rules)}


@router.get("/master-data")
def customer_master_data(
    request: Request,
    query: str | None = None,
    page_size: int = 100,
    cursor: str | None = None,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    normalized_query = (query or "").strip()
    limited_page_size = max(1, min(page_size, 200))
    if request.app.state.settings.staff_enabled:
        # A visible historical document does not grant access to the live master.
        args = {"search": normalized_query, "limit": min(100, limited_page_size), "view": "settings"}
        if cursor:
            args["cursor"] = cursor
        page = staff_call(request.app.state.settings, "customers", args, request.state.staff_handle)
        rows = page.get("customers")
        if not isinstance(rows, list) or len(rows) > args["limit"]:
            raise HTTPException(503,"客户授权结果异常")
        items = []
        for row in rows:
            if not isinstance(row, dict) or not formal_code(row.get("id")):
                raise HTTPException(503,"客户授权结果异常")
            items.append({
                "customer_id":row["id"],"muledger_customer_id":row["id"],
                "has_formal_ledger_code":True,"customer_code":None,
                "display_name":row.get("name") or "",
                "legal_name":row.get("companyName") or "",
                "phone":row.get("phone"),"billing_address":row.get("companyAddress"),
                "shipping_address":None,"source_updated_at":None,"is_active":True,
                "order_names":row.get("orderNames") or ([row["orderName"]] if row.get("orderName") else []),
                "marks":[row["mark"]] if row.get("mark") else [],
            })
        return {"items":items,"nextCursor":page.get("nextCursor"),"hasMore":bool(page.get("nextCursor"))}
    with session_scope(session_factory) as session:
        sort_keys = (Customer.short_name.is_(None), func.coalesce(Customer.short_name, ""), Customer.legal_name, Customer.id)
        statement = select(Customer).order_by(*sort_keys)
        if normalized_query:
            like = f"%{normalized_query}%"
            statement = statement.where(
                or_(
                    Customer.id.ilike(like),
                    Customer.muledger_customer_id.ilike(like),
                    Customer.customer_code.ilike(like),
                    Customer.short_name.ilike(like),
                    Customer.legal_name.ilike(like),
                    Customer.phone.ilike(like),
                    Customer.billing_address.ilike(like),
                    Customer.shipping_address.ilike(like),
                    cast(Customer.source_payload, Text).ilike(like),
                )
            )
        marker = decode_cursor(cursor)
        if marker.get("id"):
            statement = statement.where(tuple_(*sort_keys) > (
                marker.get("unnamed") == "1", marker.get("short", ""), marker.get("legal", ""), marker["id"],
            ))
        rows, next_cursor, has_more = cursor_page(
            session.scalars(statement.limit(limited_page_size + 1)).all(), page_size=limited_page_size,
            cursor_factory=lambda row: {"unnamed": int(row.short_name is None), "short": row.short_name,
                                        "legal": row.legal_name, "id": row.id},
        )
        return {"items": [_customer_master_row(row) for row in rows], "nextCursor": next_cursor, "hasMore": has_more}


@router.get("/order-match")
@storage_access("database_read")
def customer_order_match(
    order_no: str,
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    with session_scope(session_factory) as session:
        customers = session.scalars(select(Customer).where(Customer.is_active.is_(True))).all()
        decision = resolve_order_customer(order_no, customers)
        return {
            "order_no": order_no,
            "found": decision.customer is not None,
            "match_type": decision.match_type,
            "reason": decision.reason,
            "customer_id": decision.customer.id if decision.customer is not None else None,
            "muledger_customer_id": (
                decision.customer.muledger_customer_id if decision.customer is not None else None
            ),
            "customer_name": decision.customer.legal_name if decision.customer is not None else None,
            "candidates": [
                {
                    "customer_id": candidate.id,
                    "muledger_customer_id": candidate.muledger_customer_id,
                    "customer_name": candidate.legal_name,
                }
                for candidate in decision.candidates
            ],
        }


@router.post("/order-profile/preview")
@storage_access("database_read")
async def order_profile_preview(
    request: Request,
    payload: OrderProfilePreviewRequest,
    client: MULEDGERClient = Depends(get_muledger_order_client),
) -> dict[str, Any]:
    order_no = payload.order_no.strip()
    if not order_no:
        return _order_profile_manual_response("请输入客户 ORDER NO 后再查询 客户目录。")

    if request.app.state.settings.staff_enabled:
        if payload.source_payload is not None:
            raise HTTPException(403, "员工模式仅允许使用授权客户匹配")
        result = await to_thread(
            staff_call, request.app.state.settings, "customers", {"orderNo": order_no},
            request.state.staff_handle,
        )
        from .staff_profiles import parse_order_match
        _, row = parse_order_match(result)
        if row is None:
            return _order_profile_manual_response("ORDER NO 未匹配到唯一获准客户，请手动选择客户。")
        return _order_profile_found_response(
            {"orderNo": order_no, "customerId": row["id"], "customerName": row.get("name"),
             "mark": row.get("mark")}, source="local" if isinstance(client, LocalDirectory) else "mu-ledger",
        )

    if payload.source_payload is not None and not isinstance(client, LocalDirectory):
        source_payload = dict(payload.source_payload)
        source_payload.setdefault("orderNo", order_no)
        return _order_profile_found_response(source_payload, source="local-payload")

    try:
        source_payload = await client.fetch_order_profile(order_no)
        return _order_profile_found_response(source_payload, source="local" if isinstance(client, LocalDirectory) else "mu-ledger")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return _order_profile_manual_response(
                "客户目录 未查到此 ORDER NO，请手动填写客户、唛头、条款和定金信息。"
            )
        return _order_profile_manual_response(
            "客户目录 暂时无法返回此 ORDER NO，请手动填写客户、唛头、条款和定金信息。"
        )
    except (httpx.RequestError, ValueError):
        return _order_profile_manual_response(
            "未找到唯一客户，请在客户信息中维护订单别名或手动选择客户。"
        )


@router.post("/order-profile/match")
@storage_access("database_write")
async def order_profile_match(
    payload: OrderCustomerMatchRequest,
    client: MULEDGERClient = Depends(get_muledger_order_client),
    session_factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, Any]:
    order_no = payload.order_no.strip()
    if not order_no:
        response = _order_profile_manual_response("请输入客户 ORDER NO 后再查询 客户目录。")
        return {**response, "customer_id": None, "muledger_customer_id": None, "customer_name": None}

    try:
        if isinstance(client, LocalDirectory):
            source_payload = await client.fetch_order_profile(order_no)
            source = "local"
        elif payload.source_payload is not None:
            source_payload = dict(payload.source_payload)
            source_payload.setdefault("orderNo", order_no)
            source = "local-payload"
        else:
            source_payload = await client.fetch_order_profile(order_no)
            source = "mu-ledger"
        response = _order_profile_found_response(source_payload, source=source)
        profile = dict(response["profile"])
        customer_payload = customer_payload_from_order_profile_source(source_payload, profile)
        with session_scope(session_factory) as session:
            if isinstance(client, LocalDirectory):
                customer = session.scalar(select(Customer).where(
                    Customer.muledger_customer_id == source_payload["customerId"], Customer.is_active.is_(True)))
                if not customer:
                    raise HTTPException(409, "客户已变更，请重新选择")
            else:
                customer = upsert_customer_from_muledger_payload(session, customer_payload)
            profile["customer_id"] = customer.id
            profile["muledger_customer_id"] = customer.muledger_customer_id
            profile["customer_name"] = customer.legal_name
            return {
                **response,
                "profile": profile,
                "customer_id": customer.id,
                "muledger_customer_id": customer.muledger_customer_id,
                "customer_name": customer.legal_name,
            }
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            message = "客户目录 未查到此 ORDER NO，请手动填写客户、唛头、条款和定金信息。"
        else:
            message = "客户目录 暂时无法返回此 ORDER NO，请手动填写客户、唛头、条款和定金信息。"
    except (httpx.RequestError, ValueError):
        message = "未找到唯一客户，请在客户信息中维护订单别名或手动选择客户。"
    response = _order_profile_manual_response(message)
    return {**response, "customer_id": None, "muledger_customer_id": None, "customer_name": None}


@router.post("/order-consignee/write")
async def order_consignee_write(
    payload: OrderConsigneeWriteRequest,
    client: MULEDGERClient = Depends(get_muledger_order_client),
) -> dict[str, Any]:
    order_no = payload.order_no.strip()
    consignee = payload.consignee.strip()
    if not order_no:
        return _order_consignee_write_response(
            written=False,
            source="manual",
            message="请先填写客户 ORDER NO，再写入 CONSIGNEE。",
            order_no=order_no,
            consignee=consignee,
        )
    if not consignee:
        return _order_consignee_write_response(
            written=False,
            source="manual",
            message="CONSIGNEE 为空，本地可继续保存，但不会写入客户目录。",
            order_no=order_no,
            consignee=consignee,
        )
    try:
        source_payload = await client.write_order_consignee(order_no=order_no, consignee=consignee)
        return _order_consignee_write_response(
            written=True,
            source="local" if isinstance(client, LocalDirectory) else "mu-ledger",
            message="CONSIGNEE 已写入客户目录；本地出货草稿也会继续保留可修改值。",
            order_no=order_no,
            consignee=consignee,
            source_payload=source_payload,
        )
    except ValueError:
        return _order_consignee_write_response(
            written=False,
            source="manual",
            message="客户目录 CONSIGNEE 写入接口未配置，已保存在本地出货草稿。",
            order_no=order_no,
            consignee=consignee,
        )
    except (httpx.HTTPStatusError, httpx.RequestError):
        return _order_consignee_write_response(
            written=False,
            source="manual",
            message="客户目录 CONSIGNEE 写入失败，已保存在本地出货草稿，不影响继续生成发票。",
            order_no=order_no,
            consignee=consignee,
        )


def _order_profile_found_response(source_payload: dict[str, Any], *, source: str) -> dict[str, Any]:
    profile = map_muledger_order_profile_payload(source_payload)
    return {
        "found": True,
        "source": source,
        "message": "已读取客户资料，页面字段仍可手动修改。",
        "profile": asdict(profile),
        "editable_fields": ORDER_PROFILE_EDITABLE_FIELDS,
    }


def _customer_master_row(customer: Customer) -> dict[str, Any]:
    payload = customer.source_payload if isinstance(customer.source_payload, dict) else {}
    order_names = payload.get("orderNames")
    if not isinstance(order_names, list):
        order_name = payload.get("orderName") or payload.get("orderNo")
        order_names = [order_name] if order_name else []
    marks = [payload.get(key) for key in ("mark", "markText", "mark_text", "shippingMark", "shipping_marks")]
    marks = [str(value).strip() for value in marks if isinstance(value, str) and value.strip()]
    return {
        "marks": marks,
        "has_formal_ledger_code": bool(formal_code(customer.muledger_customer_id)),
        "customer_id": customer.id,
        "muledger_customer_id": customer.muledger_customer_id,
        "customer_code": customer.customer_code,
        "display_name": customer.short_name or customer.legal_name,
        "legal_name": customer.legal_name,
        "phone": customer.phone,
        "billing_address": customer.billing_address,
        "shipping_address": customer.shipping_address,
        "source_updated_at": customer.source_updated_at,
        "is_active": customer.is_active,
        "order_names": [str(value).strip() for value in order_names if str(value or "").strip()],
    }


def _order_consignee_write_response(
    *,
    written: bool,
    source: str,
    message: str,
    order_no: str,
    consignee: str,
    source_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "written": written,
        "source": source,
        "message": message,
        "profile": {
            "order_no": order_no,
            "consignee": consignee,
            "source_payload": source_payload or {},
        },
    }


def _order_profile_manual_response(message: str) -> dict[str, Any]:
    return {
        "found": False,
        "source": "manual",
        "message": message,
        "profile": None,
        "editable_fields": ORDER_PROFILE_EDITABLE_FIELDS,
    }
