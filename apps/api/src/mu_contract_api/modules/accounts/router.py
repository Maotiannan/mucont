"""Host-only sessions, staff self-service and authenticated handovers."""

from collections import OrderedDict
from datetime import UTC, datetime
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic, time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete

from mu_contract_api.core.dependencies import _cached_session_factory, get_database_session_factory
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.platform.auth import AuthSessionOutput
from mu_contract_api.modules.platform.permissions import ExecutionActor
from mu_contract_api.modules.platform.storage_access import storage_access

from ..shipments.shared_rows import (
    BillingSelection,
    ConfirmBilling,
    ConfirmTake,
    Take,
    authorize_billing,
    take,
)
from .models import Account, AccountKind, StaffSession
from .ownership import Execute, Transfer, handover, mapped_accounts, receipt
from .revocations import revoke
from .service import map_muledger_role
from .sharing import ConfirmShare, Share, apply_sharing
from .staff import parse_staff, staff_call

router = APIRouter()
DB_FACTORY = Depends(get_database_session_factory)
BASE = "/platform/auth/staff"
HANDOVER = "/integrations/muledger/v1/handovers"
PUBLIC = {
    BASE + "/login",
    HANDOVER + "/preview",
    HANDOVER + "/execute",
    HANDOVER + "/status",
}
SESSION = "__Host-mucont-staff"
HEADERS = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


def key(value):
    return sha256(value.encode()).hexdigest()


def enabled(request):
    settings = request.app.state.settings
    if not settings.staff_enabled:
        raise HTTPException(404)
    return settings


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=4096, repr=False)


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    oldPassword: str = Field(min_length=1, max_length=4096, repr=False)
    newPassword: str = Field(min_length=8, max_length=4096, repr=False)


class CredentialLimits:
    """Bound work per API process. Never trust client-supplied forwarding headers."""

    def __init__(self):
        self.lock = Lock()
        self.windows = OrderedDict()

    def check(self, source, subject):
        now = monotonic()
        with self.lock:
            for bucket, limit in ((source, 240), ((source, key(subject)), 12)):
                start, count = self.windows.get(bucket, (now, 0))
                if now - start >= 60:
                    start, count = now, 0
                if count >= limit:
                    raise HTTPException(429, "操作过于频繁，请稍后重试")
                self.windows[bucket] = (start, count + 1)
                self.windows.move_to_end(bucket)
                if len(self.windows) > 4096:
                    self.windows.popitem(last=False)


def check_origin(request):
    # The TLS gateway preserves Host, but the last proxy hop can be plain HTTP.
    if (
        request.headers.get("origin") != "https://" + request.headers.get("host", "")
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        raise HTTPException(403, "请从本站操作")


def check_workspace(request):
    if request.headers.get("X-MuCont-Workspace") != request.state.workspace_context:
        raise HTTPException(401, "会话已变更，请重新登录")


@router.post(BASE + "/login")
@storage_access("database_write")
def login(request: Request, payload: LoginInput, factory=DB_FACTORY):
    settings = enabled(request)
    check_origin(request)
    email = payload.email.strip()
    if not email or "@" not in email:
        raise HTTPException(400, "请输入注册邮箱")
    request.app.state.credential_limits.check(request.client.host, email.casefold())
    result = staff_call(settings, "login", {"email": email, "password": payload.password})
    try:
        staff = parse_staff(result["snapshot"])
        handle = result["session"]
        expiry = datetime.fromisoformat(result["expiresAt"])
        if (
            not expiry.tzinfo
            or not isinstance(handle, str)
            or not 1 <= len(handle) <= 1024
            or not handle.isascii()
            or not handle.isprintable()
        ):
            raise ValueError
        ttl = min(int(expiry.timestamp() - time()), settings.auth_token_ttl_seconds)
        if ttl <= 0:
            raise ValueError
    except (KeyError, ValueError, TypeError, OverflowError):
        raise HTTPException(503, "登录服务响应异常，请稍后重试") from None
    local = token_urlsafe(32)
    if attempt := request.headers.get("X-MuCont-Login-Attempt"):
        local += "." + key(attempt)
    with factory.begin() as db:
        db.execute(delete(StaffSession).where(StaffSession.expires_at <= int(time())))
        accounts = mapped_accounts(db, {staff.userId, *staff.ancestorIds}, lock=True)
        account = accounts.get(staff.userId)
        if account is None:
            account = Account(
                id=new_compact_id("staff"),
                muledger_user_id=staff.userId,
                email=key(staff.userId) + "@staff.invalid",
                account_kind=AccountKind.INTERNAL,
            )
            db.add(account)
        elif not account.is_active:
            raise HTTPException(403, "账号不可用")
        account.name = staff.displayName
        account.internal_role = map_muledger_role(staff.role, staff.level)
        account.hierarchy_level = staff.level
        account.parent_id = accounts[staff.parentId].id if staff.parentId in accounts else None
        db.add(
            StaffSession(
                digest=key(local),
                purpose="session",
                secret=handle,
                user_id=staff.userId,
                session_version=staff.sessionVersion,
                expires_at=int(time()) + ttl,
            )
        )
        db.flush()
        from .ownership import mark_cutover

        from ..orders.personal_colors import seed_login
        seed_login(db, account.id)
        mark_cutover(db, account.id)
        if previous := request.cookies.get(SESSION):
            revoke(db, key(previous))
    response = JSONResponse({"authenticated": True}, headers=HEADERS)
    response.set_cookie(
        SESSION, local, max_age=ttl, secure=True, httponly=True, samesite="lax", path="/"
    )
    return response


def authenticate(request, settings):
    if getattr(request.state, "staff", None):
        return request.state.operator
    cookie = request.cookies.get(SESSION)
    if not cookie:
        raise HTTPException(401, "请登录", headers={"X-MuCont-Auth": "staff"})
    attempt = request.headers.get("X-MuCont-Login-Attempt")
    if attempt and not cookie.endswith("." + key(attempt)):
        raise HTTPException(401, "未确认本次登录")
    factory = _cached_session_factory(settings.database_url, True)
    with factory() as db:
        entry = db.get(StaffSession, key(cookie))
        if not entry or entry.purpose != "session" or entry.expires_at <= time():
            raise HTTPException(401, "登录已失效", headers={"X-MuCont-Auth": "staff"})
    staff = parse_staff(staff_call(settings, "introspect", {}, entry.secret))
    if (staff.userId, staff.sessionVersion) != (entry.user_id, entry.session_version):
        raise HTTPException(401, "登录已失效")
    with factory() as db:
        current = db.get(StaffSession, entry.digest)
        if not current or current.purpose != "session" or current.expires_at <= time():
            raise HTTPException(401, "登录已失效")
        account = mapped_accounts(db, [staff.userId]).get(staff.userId)
        if not account or not account.is_active:
            raise HTTPException(403, "账号不可用")
    context = key(f"workspace-v1:{entry.digest}:{staff.directoryRevision}")
    supplied = request.headers.get("X-MuCont-Workspace")
    if supplied is not None and supplied != context:
        raise HTTPException(401, "当前标签页的账号或权限已变更，请重新进入")
    request.state.workspace_context = context
    request.state.staff = staff
    request.state.staff_handle = entry.secret
    request.state.staff_session_digest = entry.digest
    request.state.operator = AuthSessionOutput(
        authenticated=True,
        account=staff.displayName,
        account_id=account.id,
        expires_at=datetime.fromtimestamp(entry.expires_at, UTC).isoformat(),
    )
    request.state.staff_actor = ExecutionActor(
        account_id=account.id,
        account_kind=AccountKind.INTERNAL,
        internal_role=map_muledger_role(staff.role, staff.level),
        permissions=staff.features,
        staff_authorized=True,
    )
    return request.state.operator


def logout_binding(cookie):
    return key("logout-v1:" + key(cookie))


def sign_out(request, response, settings):
    check_origin(request)
    if cookie := request.cookies.get(SESSION):
        if request.headers.get("X-MuCont-Logout") != logout_binding(cookie):
            raise HTTPException(401, "当前标签页会话已变更，请刷新")
        with _cached_session_factory(settings.database_url, False).begin() as db:
            revoke(db, key(cookie))
        response.delete_cookie(SESSION, secure=True, httponly=True)
    return {"authenticated": False}


@router.post(BASE + "/password")
@storage_access("database_write")
def password(request: Request, payload: PasswordInput):
    settings = enabled(request)
    check_origin(request)
    check_workspace(request)
    user = request.state.staff.userId
    request.app.state.credential_limits.check(request.client.host, "password:" + user)
    result = staff_call(settings, "password", payload.model_dump(), request.state.staff_handle)
    if result.get("success") is not True:
        raise HTTPException(503, "暂时无法确认密码修改结果，请重新登录")
    with _cached_session_factory(settings.database_url, False).begin() as db:
        db.execute(
            delete(StaffSession).where(
                StaffSession.user_id == user,
                StaffSession.session_version == request.state.staff.sessionVersion,
            )
        )
    response = JSONResponse({"success": True}, headers=HEADERS)
    response.delete_cookie(SESSION, secure=True, httponly=True)
    return response


def service(request: Request):
    settings = enabled(request)
    token = settings.handover_service_token
    if (
        len(token) < 32
        or token == settings.staff_service_token
        or not compare_digest(
            request.headers.get("authorization", "").encode(), ("Bearer " + token).encode()
        )
    ):
        raise HTTPException(401, "服务身份无效")
    return settings


HANDOVER_AUTH = Depends(service)


def transfer(settings, payload, factory):
    authority = staff_call(
        settings,
        "handoverAuthority",
        payload.model_dump(include={"actorUserId", "fromUserId", "toUserId"}),
    )
    if authority.get("allowed") is not True:
        raise HTTPException(403, "交接权限不足")
    if authority.get("directoryRevision") != payload.directoryRevision:
        raise HTTPException(409, "账号关系已更新，请重新预览")
    with factory.begin() as db:
        return handover(db, payload)


@router.post(HANDOVER + "/preview")
@storage_access("database_read")
def preview_transfer(payload: Transfer, settings=HANDOVER_AUTH, factory=DB_FACTORY):
    return transfer(settings, payload, factory)


@router.post(HANDOVER + "/execute")
@storage_access("database_write")
def execute_transfer(payload: Execute, settings=HANDOVER_AUTH, factory=DB_FACTORY):
    return transfer(settings, payload, factory)


class Status(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transferId: str = Field(min_length=1, max_length=128)


@router.post(HANDOVER + "/status")
@storage_access("database_read")
def transfer_status(payload: Status, settings=HANDOVER_AUTH, factory=DB_FACTORY):
    with factory() as db:
        record = receipt(db, payload.transferId)
        if (
            not record
            or record.action != "staff.handover"
            or record.correlation_id != payload.transferId
        ):
            raise HTTPException(404, "未找到交接回执")
        return record.after


def guard_route(request):
    # Deny unclassified endpoints until their row, projection and file policies are audited.
    path = request.url.path
    if path in {BASE + "/password", "/platform/version", "/platform/storage/capabilities"}:
        return
    from ..products.standards import can_edit, can_use
    if path in {BASE + "/shares/preview", BASE + "/shares/execute"} and (
        request.state.staff.allows("factory") or can_edit(request.state.staff)
    ):
        return
    if path in {BASE + "/directory", BASE + "/shares/preview", BASE + "/shares/execute"} and any(
        request.state.staff.allows(kind, "write") for kind in ("product", "worklist", "contract")
    ):
        return
    if (
        path == "/customers/profile-reads"
        and request.method == "POST"
        and request.state.staff.allows("customer")
        and any(request.state.staff.allows(kind, "write") for kind in ("pi", "invoice", "worklist"))
    ):
        return
    if (
        path in {"/customers/options", "/customers/master-data"}
        and request.method == "GET"
        and request.state.staff.allows("customer")
    ):
        return
    from re import fullmatch

    staff = request.state.staff
    if (
        request.method == "POST"
        and path == "/customers/order-profile/preview"
        and staff.allows("pi")
        and staff.allows("pi", "write")
        and staff.allows("customer")
    ):
        return
    if (
        fullmatch(r"/products/category-display-preferences/[^/]+", path)
        and staff.visible("productCategory", None)
        and (
            request.method == "GET"
            or (request.method == "PUT" and staff.allows("productCategory", "write"))
        )
    ):
        return
    if (staff.allows("factory") or any(
        staff.allows(k) and staff.allows(k, "write")
        for k in ("pi", "contract", "shipment", "packing", "product", "productCategory")
    )) and fullmatch(
        {
            "POST": r"/files/upload-sessions(?:/[^/]+/(?:parts/[0-9]+/authorize|complete|nas-fallback|cancel))?",
            "GET": r"/files/upload-sessions/[^/]+",
        }.get(request.method, r"(?!)"),
        path,
    ):
        request.state.attachment_upload = True
        return
    if request.method == "GET" and path in {
        "/platform/document-image-quality/config",
        "/platform/document-image-quality/sample",
    }:
        return
    if (
        staff.allows("customer")
        and staff.allows("finance")
        and staff.allows("invoice")
        and staff.allows("invoice", "write")
    ):
        credit_base = r"/platform/collaboration/invoices/[^/]+/credit-insurance/"
        if (
            request.method == "GET"
            and (
                path == "/platform/collaboration/credit-records"
                or fullmatch(credit_base + r"requests/[^/]+", path)
            )
        ) or (request.method == "POST" and fullmatch(credit_base + r"(preview|save)", path)):
            request.state.credit_selection = True
            return
    if request.method in {"POST", "GET"} and path == "/platform/operation-events":
        return
    if request.method == "GET" and path == "/marks/image" and staff.allows("contract"):
        return
    if (
        request.method == "GET"
        and staff.allows("invoice")
        and staff.allows("billOfLading")
        and fullmatch(
            r"/platform/collaboration/invoices/[^/]+/bill-of-lading/versions(?:/[^/]+/content)?",
            path,
        )
    ):
        return
    if staff.allows("worklist") and path.startswith("/inbound-orders/"):
        if request.method == "GET" and fullmatch(
            r"/inbound-orders/templates(?:/[^/]+/preview\.(?:pdf|png))?", path
        ):
            return
        if request.method == "POST":
            action = path.removeprefix("/inbound-orders/")
            if action in {
                "records/page",
                "manual/preview",
                "import/preview",
                "import/rows/preview",
            }:
                return
            if action in {"worklist/states", "worklist/preview"} and staff.allows("customer"):
                return
            if (
                action in {"manual/execute", "import/execute", "worklist/execute"}
                and staff.allows("worklist", "issue")
                and staff.allows("worklist", "write")
                and (action != "worklist/execute" or staff.allows("customer"))
            ):
                request.state.inbound_issue = True
                return
    if (
        request.method == "POST"
        and path == "/platform/document-image-quality/preview"
        and staff.allows("pi")
    ):
        return
    if (
        request.method == "PUT"
        and path == "/platform/exchange-rates/usd-cny"
        and staff.level == 1
        and staff.allows("pi", "write")
    ):
        request.state.settings_write = True
        return
    if (
        staff.factory_settings
        and (
            (request.method, path)
            in {
                ("GET", "/platform/ai-vision-settings"),
                ("PUT", "/platform/ai-vision-settings"),
                ("POST", "/platform/ai-vision-settings/test"),
                ("GET", "/platform/external-api-credentials"),
                ("POST", "/platform/external-api-credentials"),
            }
            or (
                request.method == "POST"
                and fullmatch(r"/platform/external-api-credentials/[^/]+/(disable|rotate)", path)
            )
        )
    ):
        request.state.settings_write = request.method != "GET"
        return
    if staff.level == 1 and (
        (request.method == "GET" and path == "/files/deleted")
        or (request.method == "POST" and fullmatch(r"/files/[^/]+/restore", path))
    ):
        from .files import recoverable_types

        if recoverable_types(staff):
            return
    if staff.root_admin and request.method == "GET" and path == "/platform/storage/status":
        return
    if staff.root_admin and request.method == "POST" and path == "/platform/storage/recheck":
        return
    if (
        request.method == "PUT"
        and path == "/platform/business-settings"
        and staff.level == 1
        and all(
            staff.allows(k, "write") for k in ("piTemplate", "contractTemplate", "packingTemplate")
        )
    ):
        request.state.settings_write = True
        return
    if request.method == "PUT" and path == "/platform/business-settings" and staff.allows("worklist"):
        request.state.settings_write = True
        return
    if staff.allows("pi"):
        if request.method == "POST" and staff.allows("customer") and staff.allows("pi", "write"):
            if path == "/real-flow/pi/pdf-preview":
                return
            if path == "/real-flow/pi/generate" and staff.allows("pi", "issue"):
                request.state.pi_issue = True
                return
        if request.method == "GET" and path == "/real-flow/pi-records/product-images":
            return
        if staff.allows("pi", "write"):
            if request.method == "DELETE" and fullmatch(r"/real-flow/pi-records/[^/]+", path):
                return
            if request.method == "POST" and fullmatch(
                r"/real-flow/pi-records/[^/]+/lines/[^/]+/images/attach", path
            ):
                return
            if request.method == "PATCH" and fullmatch(
                r"/real-flow/pi-records/[^/]+/(directory-fields|lines/[^/]+/prices)", path
            ):
                return
            if (
                request.method == "POST"
                and staff.allows("product")
                and fullmatch(
                    r"/real-flow/pi-records/[^/]+/lines/[^/]+/refresh-product-source", path
                )
            ):
                return
    if (
        request.method == "GET"
        and path in {"/products/attachment-assets/file", "/products/attachment-assets/thumbnail"}
        and (any(staff.allows(resource) for resource in ("product", "pi", "contract")) or can_use(staff))
    ):
        return
    if staff.allows("factory"):
        if request.method == "GET" and fullmatch(
            r"/factories(?:/[^/]+(?:/attachments/[^/]+/download)?)?", path
        ):
            return
        if fullmatch(
            {
                "POST": r"/factories(?:/[^/]+/(?:enable|disable|attachments(?:/[^/]+/recognize)?|recognition-runs/[^/]+/apply))?",
                "PUT": r"/factories/[^/]+",
                "DELETE": r"/factories/[^/]+(?:/attachments/[^/]+)?",
            }.get(request.method, r"(?!)"),
            path,
        ):
            request.state.factory_write = True
            return
    if path == "/products/attachment-standards" and request.method == "GET" and can_edit(staff):
        return
    if path == "/orders/contract-attachments/color-rules" and staff.allows("contract") and (
        request.method == "GET" or (request.method == "PUT" and staff.allows("contract", "write"))
    ):
        request.state.settings_write = request.method == "PUT"
        return
    if can_use(staff):
        if fullmatch(r"/products/contract-attachment-category-defaults/[^/]+", path) and (
            request.method == "GET"
            or (request.method == "PUT" and can_edit(staff))
        ):
            return
        if (
            request.method == "POST"
            and staff.allows("contract")
            and (
                path == "/orders/contract-attachments/category-defaults/get"
                or (
                    path == "/orders/contract-attachments/category-defaults/save"
                    and staff.allows("contract", "write")
                )
            )
        ):
            return
    if staff.allows("contract"):
        graphics = "/products/contract-graphic-assets"
        if (request.method == "GET" and path in {graphics, graphics + "/file"}) or (
            request.method == "POST" and path == graphics + "/candidates"
        ):
            return
        if staff.allows("contract", "write") and (
            (request.method == "POST" and path == graphics + "/upsert")
            or (request.method == "DELETE" and fullmatch(graphics + r"/[^/]+", path))
        ):
            return
    if request.method == "POST" and staff.allows("contract"):
        if path in {
            "/orders/contract-attachments/files/download",
            "/orders/contract-attachments/files/docx-download",
            "/orders/contract-attachments/files/pdf-preview",
            "/orders/contract-attachments/files/snapshot",
            "/orders/contract-attachments/batches/list",
            "/orders/contract-attachments/batches/download",
            "/orders/contract-attachments/drafts/list",
            "/orders/contract-attachments/drafts/detail",
            "/orders/contract-attachments/from-purchase-order/preview",
            "/orders/contract-attachments/from-purchase-lines/preview",
        }:
            return
        if staff.allows("contract", "write"):
            if (
                staff.allows("product")
                and (
                    path == "/orders/contract-attachments/product-defaults/save"
                    or (
                        path == "/orders/contract-attachments/customer-field-defaults/save"
                        and staff.allows("customer")
                    )
                )
            ):
                return
            if (
                path == "/orders/contract-attachments/purchase-contract-nos/refresh"
                and staff.allows("pi")
            ):
                return
            if path == "/orders/contract-attachments/links/refresh" and all(
                staff.allows(k) for k in ("customer", "product", "pi")
            ):
                return
            if (
                path == "/orders/contract-attachments/directories/batch-delete"
                and staff.allows("worklist")
                and staff.allows("worklist", "write")
            ):
                return
            if path in {
                "/orders/contract-attachments/drafts/save",
                "/orders/contract-attachments/drafts/delete",
                "/orders/contract-attachments/batches/update",
                "/orders/contract-attachments/from-purchase-lines/queue",
            }:
                return
            if (
                path == "/orders/contract-attachments/from-purchase-order/generate"
                and staff.allows("contract", "issue")
                and staff.allows("worklist", "write")
            ):
                request.state.attachment_issue = True
                return
    if staff.allows("contract") and staff.allows("contract", "write"):
        if (
            request.method == "DELETE"
            and fullmatch(r"/orders/(?:purchase-orders|purchase-order-lines)/[^/]+", path)
            and all(staff.allows(k) and staff.allows(k, "write") for k in ("pi", "worklist"))
        ):
            return
        if request.method == "PATCH" and fullmatch(r"/orders/purchase-order-lines/[^/]+", path):
            return
        if (
            request.method == "POST"
            and path
            in {
                "/orders/purchase-orders/from-pi/preview",
                "/orders/purchase-orders/from-pi/execute",
            }
            and staff.allows("pi")
        ):
            return
    if (
        request.method in {"PUT", "PATCH"}
        and fullmatch(r"/real-flow/pi-records/[^/]+", path)
        and request.state.staff.allows("pi")
        and request.state.staff.allows("pi", "write")
    ):
        return
    if request.state.staff.allows("product"):
        if staff.allows("product", "write") and (
            (
                request.method == "POST"
                and path in {"/products/delete/preview", "/products/delete/execute"}
            )
            or (
                request.method == "DELETE"
                and fullmatch(r"/products/[^/]+(?:/attachment-customizations)?", path)
            )
        ):
            return
        if (
            request.method == "GET"
            and staff.allows("pi")
            and staff.allows("contract")
            and fullmatch(r"/products/[^/]+/transaction-history", path)
        ):
            return
        if (
            request.method == "POST"
            and staff.allows("product", "write")
            and fullmatch(r"/products/[^/]+/copy", path)
        ):
            return
        if request.method == "GET" and fullmatch(
            r"/products/[^/]+/attachment-customizations", path
        ):
            return
        if request.method == "GET" and fullmatch(r"/products/[^/]+/maintenance", path):
            return
        if (
            request.method == "PUT"
            and fullmatch(r"/products/[^/]+/(maintenance|business-defaults)", path)
            and request.state.staff.allows("product", "write")
        ):
            return
    if (
        path in {"/products/new", "/products/kaiyue/preview", "/products/kaiyue/execute"}
        and request.method == "POST"
        and request.state.staff.allows("product", "write")
        and request.state.staff.allows("product")
    ):
        return
    if request.method == "GET":
        if (
            path == "/real-flow/order-trace"
            and staff.allows("shipment")
            and (staff.allows("pi") or staff.allows("invoice"))
        ):
            return
        if path in {
            "/platform/business-settings",
            "/platform/exchange-rates/usd-cny",
            "/platform/document-jobs",
        } or fullmatch(r"/platform/document-jobs/[^/]+", path):
            return
        if fullmatch(r"/files/[^/]+/versions/[^/]+/content", path):
            return
        if request.state.staff.allows("product") and fullmatch(
            r"/products/(catalog(/(page|categories|summary))?|field-dictionary|photos/[^/]+(/thumbnail)?|photo-(thumbnail-)?file)",
            path,
        ):
            return
        if request.state.staff.allows("contract") and fullmatch(
            r"/orders/(purchase-orders(/[^/]+)?|purchase-order-lines/pool(/(page|children))?)", path
        ):
            return
    if request.method == "POST":
        if path in {
            "/shipments/workflow/orders/lines/save",
            "/shipments/workflow/orders/lines/delete",
        } and request.state.staff.allows("shipment", "write"):
            return
        if path == "/shipments/workflow/worklist/rows/save" and request.state.staff.allows(
            "worklist", "write"
        ):
            return
        if path in {
            "/shipments/workflow/shared/preview",
            "/shipments/workflow/shared/execute",
            "/shipments/workflow/shared/billing/preview",
            "/shipments/workflow/shared/billing/execute",
        }:
            return
        if path == "/platform/exchange-rates/usd-cny/refresh" and request.state.staff.allows("pi"):
            return
        if path in {
            "/shipments/workflow/worklist/selection/resolve",
            "/shipments/workflow/worklist/groups/page",
            "/shipments/workflow/worklist/groups/children",
            "/shipments/workflow/worklist/search",
        } and request.state.staff.allows("worklist"):
            return
        workflow = "/shipments/workflow/"
        if path in {
            workflow + "carton-settings/" + action for action in ("detail", "preview", "save")
        } and (staff.allows("worklist") or staff.allows("shipment")):
            return
        if staff.allows("worklist"):
            if path == workflow + "worklist/page":
                return
            if staff.allows("contract") and path == workflow + "worklist/import-candidates":
                return
            if staff.allows("worklist", "write"):
                if path in {workflow + "worklist/groups/pin", workflow + "worklist/groups/delete"}:
                    return
                if path == workflow + "worklist/import" and staff.allows("contract"):
                    return
                if (
                    path == workflow + "worklist/rows/manual-create"
                    and staff.allows("customer")
                    and staff.allows("product")
                ):
                    return
                if path in {
                    workflow + "worklist/rows/" + action
                    for action in ("duplicate", "delete", "force-complete", "force-toggle-batch")
                }:
                    return
        if staff.allows("shipment"):
            if path in {
                workflow + "orders/group-order/preview",
                workflow + "orders/delete-preview",
            }:
                return
            if path == workflow + "orders/lines/images":
                return
            if staff.allows("shipment", "write"):
                if path in {
                    workflow + "orders/lines/images/" + action for action in ("preview", "save")
                }:
                    return
                if (
                    path == workflow + "orders/delete"
                    and staff.allows("worklist")
                    and staff.allows("worklist", "write")
                ):
                    return
                if path in {workflow + "orders/header/save", workflow + "orders/group-order/save"}:
                    return
                if (
                    path == workflow + "orders/confirm"
                    and staff.allows("worklist", "write")
                    and staff.allows("worklist")
                    and staff.allows("customer")
                    and staff.allows("invoice")
                    and staff.allows("invoice", "write")
                ):
                    return
                if (
                    path == workflow + "orders/add-lines"
                    and staff.allows("worklist")
                    and staff.allows("worklist", "write")
                ):
                    return
        invoice_base = "/shipments/workflow/invoice-batches/"
        if staff.allows("invoice"):
            if (
                path == invoice_base + "packing-details/replace"
                and staff.allows("invoice", "write")
                and staff.allows("packing")
                and staff.allows("packing", "write")
            ):
                return
            if path in {
                invoice_base + "order-conflicts/preview",
                invoice_base + "prepayments/preview",
            }:
                if not staff.allows("finance") or not staff.allows("customer"):
                    raise HTTPException(403, "缺少账务核对权限")
                request.state.finance_preview = True
                return
            if path in {
                invoice_base + action
                for action in (
                    "files",
                    "files/download",
                    "order/preview",
                    "order-labels/preview",
                    "freight-table/preview",
                )
            }:
                return
            if path in {
                invoice_base + "general-documents/preview",
                invoice_base + "general-documents/generate",
            }:
                if not staff.allows("finance") or not staff.allows("customer"):
                    raise HTTPException(403, "无权访问含信保客户资料的文件")
                if path.endswith("/preview"):
                    return
            if staff.allows("invoice", "write") and staff.allows("shipment", "write"):
                if path in {invoice_base + "delete", invoice_base + "delete-preview"} and staff.allows("shipment"):
                    return
                if (
                    path in {invoice_base + "lines/delete", invoice_base + "lines/delete-preview"}
                    and staff.allows("shipment")
                    and staff.allows("worklist")
                    and staff.allows("worklist", "write")
                ):
                    return
                if staff.allows("product") and path == invoice_base + "lines/refresh-products":
                    return
                if staff.allows("customer") and path in {
                    invoice_base + "customers/prepare",
                    invoice_base + "customers/text",
                }:
                    return
                if path in {
                    invoice_base + action
                    for action in ("header/save", "lines/save", "order/save", "freight-table/save")
                }:
                    return
                if staff.allows("invoice", "issue"):
                    if path == invoice_base + "confirm":
                        return
                    if path in {
                        invoice_base + "generate",
                        invoice_base + "general-documents/generate",
                    } and staff.allows("customer"):
                        request.state.invoice_issue = True
                        return
        resource = {
            "/shipments/workflow/invoice-batches/page": "invoice",
            "/shipments/workflow/invoice-batches/detail": "invoice",
            "/shipments/workflow/orders/page": "shipment",
            "/shipments/workflow/orders/detail": "shipment",
            "/orders/contract-attachments/directory/page": "contract",
        }.get(path)
        if resource and request.state.staff.allows(resource):
            return
    if request.method == "GET" and request.state.staff.allows("pi"):
        if fullmatch(r"/real-flow/pi-records/[^/]+/(pdf|files/(pdf|xlsx))", path):
            return
        prefix = "/real-flow/pi-records"
        if path == prefix or (
            path.startswith(prefix + "/")
            and "/" not in path[len(prefix) + 1 :]
            and path != prefix + "/product-images"
        ):
            return
    raise HTTPException(403, "当前账号尚无该功能权限")


def recipients(request, search="", managed_owner_id=None):
    from pydantic import ValidationError

    from .sharing import Recipient

    data = staff_call(
        enabled(request),
        "directory",
        {"search": search, **({"managedOwnerId": managed_owner_id} if managed_owner_id else {})},
        request.state.staff_handle,
    )
    try:
        return [Recipient.model_validate(row) for row in data["users"]]
    except (TypeError, KeyError, ValidationError):
        raise HTTPException(503, "无法核实接收人") from None


@router.get(BASE + "/directory")
@storage_access("database_read")
def directory(request: Request, search: str = ""):
    from .sharing import product_filters

    users = recipients(request, search)
    with _cached_session_factory(enabled(request).database_url, True)() as db:
        return {"users": users, "options": product_filters(db, request.state.staff)}


def process_share(request, payload):
    settings = enabled(request)
    users = recipients(request)
    execute = isinstance(payload, ConfirmShare)
    with _cached_session_factory(settings.database_url, not execute).begin() as db:
        return apply_sharing(
            db,
            payload,
            request.state.staff,
            request.state.operator.account_id,
            users,
            managed_directory=lambda uid: recipients(request, managed_owner_id=uid),
        )


@router.post(BASE + "/shares/preview")
@storage_access("database_read")
def preview_share(request: Request, payload: Share):
    return process_share(request, payload)


@router.post(BASE + "/shares/execute")
@storage_access("database_write")
def execute_share(request: Request, payload: ConfirmShare):
    return process_share(request, payload)


def _allocation_factory(request, settings, read_only):
    # These two workflows lock unprojected stock in their own transactions.
    # Pass the customer scope separately, without changing the shared factory.
    from sqlalchemy.orm import sessionmaker

    from ...core.database import GuardedSession
    from .customer_workflow import workflow_for

    factory = _cached_session_factory(settings.database_url, read_only)
    flow = workflow_for(factory, request.state.staff, settings, request.state.staff_handle)
    return sessionmaker(class_=GuardedSession, **{**factory.kw, "info": {
        **factory.kw.get("info", {}), "customer_workflow": flow,
    }})


def process_take(request, payload):
    settings = enabled(request)
    with _allocation_factory(request, settings, not isinstance(payload, ConfirmTake)).begin() as db:
        return take(db, request.state.staff, request.state.operator.account_id, payload)


@router.post("/shipments/workflow/shared/preview")
@storage_access("database_read")
def preview_take(request: Request, payload: Take):
    return process_take(request, payload)


@router.post("/shipments/workflow/shared/execute")
@storage_access("database_write")
def execute_take(request: Request, payload: ConfirmTake):
    return process_take(request, payload)


def process_billing(request, payload):
    from ..customers.staff_profiles import document_detail
    from ..shipments.shipment_orders import confirm_shipment_order
    from ..shipments.workflow_router import _call
    from ..shipments.workflow_schemas import ShipmentConfirmRequest

    settings = enabled(request)
    staff = request.state.staff
    actor = request.state.operator.account_id
    if not staff.allows("customer") or not staff.allows("invoice", "write"):
        raise HTTPException(403, "无开票权限")
    profiles = {
        code: document_detail(settings, request.state.staff_handle, code)
        for code in set(payload.customers.values())
    }
    execute = isinstance(payload, ConfirmBilling)
    factory = _allocation_factory(request, settings, not execute)
    if not execute:
        from ..shipments.invoice_numbers import InvoiceNumberConflictError

        try:
            with factory() as db:
                return authorize_billing(db, staff, actor, payload, profiles)
        except InvoiceNumberConflictError as exc:
            raise HTTPException(409, "该发票号已被使用") from exc
    return _call(
        lambda: confirm_shipment_order(
            ShipmentConfirmRequest(
                shipment_id=payload.shipmentId,
                expected_version=payload.expectedVersion,
                actor_account_id=actor,
            ),
            session_factory=factory,
            shared_billing=(staff, payload, profiles),
        )
    )


@router.post("/shipments/workflow/shared/billing/preview")
@storage_access("database_read")
def preview_billing(request: Request, payload: BillingSelection):
    return process_billing(request, payload)


@router.post("/shipments/workflow/shared/billing/execute")
@storage_access("database_write")
def execute_billing(request: Request, payload: ConfirmBilling):
    return process_billing(request, payload)
