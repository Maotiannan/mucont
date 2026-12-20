import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import create_status_session_factory
from mu_contract_api.core.request_metrics import RequestMetricsMiddleware
from mu_contract_api.modules.accounts import router as staff_routes
from mu_contract_api.modules.business.router import router as business_router
from mu_contract_api.modules.collaboration.auth import PREFIX as COLLABORATION_PREFIX
from mu_contract_api.modules.collaboration.credential_router import (
    PREFIX as CREDENTIAL_MANAGEMENT_PREFIX,
)
from mu_contract_api.modules.collaboration.credential_router import (
    router as collaboration_credential_router,
)
from mu_contract_api.modules.collaboration.internal_router import (
    router as collaboration_internal_router,
)
from mu_contract_api.modules.collaboration.router import router as collaboration_router
from mu_contract_api.modules.customers.router import router as customers_router
from mu_contract_api.modules.documents.router import router as documents_router
from mu_contract_api.modules.factories.router import FACTORY_CREDENTIAL_ROUTES
from mu_contract_api.modules.factories.router import router as factories_router
from mu_contract_api.modules.file_storage.router import router as file_storage_router
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.file_storage.schemas import ReplicaUnavailableError
from mu_contract_api.modules.inbound_orders.router import router as inbound_orders_router
from mu_contract_api.modules.invoice_sync.auth import is_invoice_feed_path
from mu_contract_api.modules.invoice_sync.router import router as invoice_sync_router
from mu_contract_api.modules.marks.router import router as marks_router
from mu_contract_api.modules.muledger_order_feed.router import (
    ORDER_FEED_PATHS,
)
from mu_contract_api.modules.muledger_order_feed.router import (
    router as muledger_order_feed_router,
)
from mu_contract_api.modules.orders.router import router as orders_router
from mu_contract_api.modules.platform.auth_dependency import (
    auth_enforcement_enabled,
    authenticate_operator_request,
    load_configured_operator_actor,
)
from mu_contract_api.modules.platform.router import router as platform_router
from mu_contract_api.modules.platform.storage_access import enforce_storage_access
from mu_contract_api.modules.platform.storage_runtime import (
    StorageRuntime,
    StorageUnavailableError,
)
from mu_contract_api.modules.products.router import router as products_router
from mu_contract_api.modules.real_flow.router import router as real_flow_router
from mu_contract_api.modules.reference_cases.router import router as reference_cases_router
from mu_contract_api.modules.sales.router import router as sales_router
from mu_contract_api.modules.shipments.router import router as shipments_router
from mu_contract_api.modules.shipments.workflow_router import router as shipment_workflow_router


def create_app(settings: Settings | None = None) -> FastAPI:
    app_settings = settings or get_settings()
    storage_runtime = _storage_runtime(app_settings)
    runtime_session_factory = create_status_session_factory(app_settings)
    file_storage_runtime = FileStorageRuntime(
        nas_runtime=storage_runtime,
        r2_enabled=app_settings.r2_enabled,
        session_factory=runtime_session_factory,
        cache_seconds=app_settings.file_status_cache_seconds,
        retry_seconds=app_settings.file_status_retry_seconds,
        lock_timeout_seconds=app_settings.file_status_lock_timeout_seconds,
        worker_observation_seconds=app_settings.file_worker_observation_seconds,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        api.state.product_sync_bootstrap_result = None
        api.state.product_sync_bootstrap_error = None
        if auth_enforcement_enabled(app_settings) and not app_settings.staff_enabled:
            api.state.operator_execution_actor = await asyncio.to_thread(
                load_configured_operator_actor,
                app_settings,
            )
        probe_task: asyncio.Task[None] | None = None
        if storage_runtime.enabled:
            await asyncio.to_thread(storage_runtime.check_now, force=True)
            probe_task = asyncio.create_task(
                _storage_probe_loop(
                    storage_runtime,
                    interval_seconds=app_settings.storage_probe_interval_seconds,
                )
            )
        backup_channel = None
        try:
            if app_settings.staff_enabled and storage_runtime.enabled:
                from mu_contract_api.modules.file_storage.backup_channel import start_backup_channel

                backup_channel = await start_backup_channel(file_storage_runtime)
            if app_settings.staff_enabled:
                from mu_contract_api.modules.accounts.revocations import compensate
                from mu_contract_api.modules.accounts.staff_transport import staff_pool

                with staff_pool(app_settings):
                    stop = asyncio.Event()
                    worker = (asyncio.create_task(compensate(app_settings, stop))
                              if app_settings.env != "test" else None)
                    try:
                        yield
                    finally:
                        stop.set()
                        if worker:
                            await worker
            else:
                yield
        finally:
            if backup_channel is not None:
                backup_channel.close()
                await backup_channel.wait_closed()
            if probe_task is not None:
                probe_task.cancel()
                try:
                    await probe_task
                except asyncio.CancelledError:
                    pass
            storage_runtime.close()
            runtime_session_factory.kw["bind"].dispose()

    production = app_settings.env == "production"
    api = FastAPI(
        title="MU Contract API",
        version=app_settings.version,
        lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    if settings is not None:
        api.dependency_overrides[get_settings] = lambda: app_settings
    api.state.product_sync_scheduler = None
    api.state.settings = app_settings
    api.state.storage_runtime = storage_runtime
    api.state.file_storage_runtime = file_storage_runtime
    api.state.credential_limits = staff_routes.CredentialLimits()
    api.state.operator_execution_actor = None

    @api.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/platform/auth/"):
            return JSONResponse(status_code=400, content={"detail": "请核对登录或改密信息"})
        if request.url.path.startswith(COLLABORATION_PREFIX + "/"):
            # Do not echo fields, file data or credentials from external input.
            return JSONResponse(status_code=422, content={"detail":{
                "code":"validation_failed", "message":"请求字段不符合协作接口契约"}})
        return await request_validation_exception_handler(request, exc)

    cors_origins = _allowed_cors_origins(app_settings)
    if cors_origins:
        api.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[
                "X-MuCont-Auth",
                "X-MuCont-Customer-Scope",
                "X-MuCont-Logout",
                "X-MuCont-Storage",
                "Content-Disposition",
                "X-Request-ID",
                "Server-Timing",
                "X-Inbound-Order-Batch-Id",
                "X-Inbound-Order-Document-Count",
            ],
        )

    guarded = [Depends(enforce_storage_access)]
    api.include_router(staff_routes.router, dependencies=guarded)
    api.include_router(business_router, dependencies=guarded)
    api.include_router(customers_router, dependencies=guarded)
    api.include_router(documents_router, dependencies=guarded)
    api.include_router(factories_router, dependencies=guarded)
    api.include_router(file_storage_router, dependencies=guarded)
    api.include_router(inbound_orders_router, dependencies=guarded)
    api.include_router(marks_router, dependencies=guarded)
    api.include_router(orders_router, dependencies=guarded)
    api.include_router(platform_router, dependencies=guarded)
    api.include_router(products_router, dependencies=guarded)
    api.include_router(real_flow_router, dependencies=guarded)
    api.include_router(reference_cases_router, dependencies=guarded)
    api.include_router(sales_router, dependencies=guarded)
    api.include_router(shipments_router, dependencies=guarded)
    api.include_router(shipment_workflow_router, dependencies=guarded)
    api.include_router(muledger_order_feed_router)
    api.include_router(invoice_sync_router, dependencies=guarded)
    api.include_router(collaboration_router, dependencies=guarded)
    api.include_router(collaboration_internal_router, dependencies=guarded)
    api.include_router(collaboration_credential_router, dependencies=guarded)

    from .modules.customers.local_directory import router as local_directory
    api.include_router(local_directory, dependencies=guarded)

    public_auth_paths = frozenset(
        {
            "/health",
            "/platform/version",
            "/platform/auth/login",
            "/platform/auth/verify",
            "/platform/auth/logout",
        }
    )

    @api.middleware("http")
    async def enforce_operator_authentication(request: Request, call_next):
        path = request.url.path
        disabled_staff = not app_settings.staff_enabled and path.startswith(
            ("/platform/auth/staff/", "/integrations/muledger/v1/handovers/")
        )
        disabled_collaboration = not app_settings.collaboration_enabled and path.startswith(
            (COLLABORATION_PREFIX + "/", "/platform/collaboration/")
        )
        disabled_feed = not (app_settings.muledger_base_url or app_settings.staff_enabled) and (
            path in ORDER_FEED_PATHS or is_invoice_feed_path(path)
        )
        if disabled_staff or disabled_collaboration or disabled_feed:
            return JSONResponse(status_code=404, content={"detail": "接口未启用"})
        if (
            app_settings.env == "production"
            and request.method not in {"GET", "HEAD", "OPTIONS"}
            and not path.startswith("/integrations/")
            and (request.method, path) not in FACTORY_CREDENTIAL_ROUTES
            and (request.headers.get("origin") != app_settings.public_base_url.rstrip("/")
                 or request.headers.get("sec-fetch-site", "same-origin") != "same-origin")
        ):
            return JSONResponse(status_code=403, content={"detail": "请从本站操作"})
        if request.method == "POST" and path in {"/products/kaiyue/preview", "/products/kaiyue/execute"}:
            from .modules.products.kaiyue_zip import MAX_UPLOAD, MIB
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 10 or int(length) > MAX_UPLOAD + MIB:
                return JSONResponse(status_code=413, content={"detail": "请上传不超过 96 MiB 的 ZIP 文件"})
        if request.method == "POST" and path.startswith(COLLABORATION_PREFIX + "/invoices/") and path.endswith("/bill-of-lading"):
            length=request.headers.get("content-length", "")
            if not length.isdigit() or int(length)>21*1024*1024:
                return JSONResponse(status_code=413 if length.isdigit() else 411,
                    content={"detail":{"code":"invalid_upload_size","message":"B/L上传必须提供Content-Length且不超过21MiB"}})
        if (
            request.method.upper() == "OPTIONS"
            or (request.method, path) in FACTORY_CREDENTIAL_ROUTES
            or path in staff_routes.PUBLIC
            or path in public_auth_paths
            or path in ORDER_FEED_PATHS
            or is_invoice_feed_path(path)
            or path.startswith(COLLABORATION_PREFIX + "/")
            or path in {"/docs", "/redoc", "/openapi.json"}
            or not auth_enforcement_enabled(app_settings)
        ):
            return await call_next(request)
        try:
            if app_settings.staff_enabled:
                await asyncio.to_thread(staff_routes.authenticate, request, app_settings)
                staff_routes.guard_route(request)
            else:
                authenticate_operator_request(request, app_settings)
        except HTTPException as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content={"detail": exc.detail},
                headers=(
                    {"X-MuCont-Auth": "staff"}
                    if app_settings.staff_enabled and not getattr(request.state, "staff", None)
                    else exc.headers
                ),
            )
        return await call_next(request)

    @api.middleware("http")
    async def prevent_order_feed_caching(request: Request, call_next):
        response = await call_next(request)
        if app_settings.staff_enabled and request.url.path == "/platform/auth/verify":
            response.headers["X-MuCont-Auth"] = "staff"
            if cookie := request.cookies.get(staff_routes.SESSION):
                response.headers["X-MuCont-Logout"] = staff_routes.logout_binding(cookie)
        if (app_settings.staff_enabled or (request.method, request.url.path) in FACTORY_CREDENTIAL_ROUTES
            or request.url.path in ORDER_FEED_PATHS
            or is_invoice_feed_path(request.url.path)
            or request.url.path.startswith(COLLABORATION_PREFIX + "/")
            or request.url.path == CREDENTIAL_MANAGEMENT_PREFIX
            or request.url.path.startswith(CREDENTIAL_MANAGEMENT_PREFIX + "/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @api.exception_handler(StorageUnavailableError)
    async def storage_unavailable(
        _request: Request,
        exc: StorageUnavailableError,
    ) -> JSONResponse:
        status = storage_runtime.status()
        return JSONResponse(
            status_code=503,
            headers={"X-MuCont-Storage": "unavailable"},
            content={
                "code": "storage_read_only",
                "detail": exc.detail,
                "storage": {
                    "mode": status.mode,
                    "reason_code": status.reason_code,
                    "writes_available": status.writes_available,
                    "files_available": status.files_available,
                },
            },
        )

    @api.exception_handler(ReplicaUnavailableError)
    async def file_replica_unavailable(
        _request: Request,
        _exc: ReplicaUnavailableError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            headers={"X-MuCont-Storage": "unavailable"},
            content={
                "code": "file_replica_unavailable",
                "detail": "文件副本暂时不可用，请稍后重试",
            },
        )

    @api.get("/health")
    def health() -> dict[str, str | None]:
        storage = storage_runtime.status()
        return {
            "service": "mu-contract-api",
            "status": "ok",
            "version": app_settings.version,
            "storage_mode": storage.mode,
            "storage_reason_code": storage.reason_code,
            "storage_last_success_at": storage.last_success_at,
        }

    api.add_middleware(RequestMetricsMiddleware)
    return api


def _allowed_cors_origins(settings: Settings) -> list[str]:
    configured = [origin.strip() for origin in settings.cors_allowed_origins.split(",") if origin.strip()]
    origins = [settings.public_base_url.strip(), *configured]
    return list(dict.fromkeys(origin for origin in origins if origin.startswith(("http://", "https://"))))


def _storage_runtime(settings: Settings) -> StorageRuntime:
    return StorageRuntime(
        enabled=settings.storage_guard_enabled,
        storage_root=settings.storage_root,
        marker_path=settings.storage_marker_path,
        operations_root=settings.storage_operations_root,
        expected_project=settings.storage_expected_project,
        expected_installation_id=settings.storage_expected_installation_id,
        recovery_successes=settings.storage_recovery_successes,
        scheduled_failure_threshold=settings.storage_scheduled_failure_threshold,
        min_free_bytes=settings.storage_min_free_bytes,
        probe_timeout_seconds=settings.storage_probe_timeout_seconds,
        backup_stale_hours=settings.storage_backup_stale_hours,
    )


async def _storage_probe_loop(
    runtime: StorageRuntime,
    *,
    interval_seconds: float,
) -> None:
    while True:
        await asyncio.sleep(interval_seconds)
        await asyncio.to_thread(runtime.check_now, force=True, scheduled=True)


app = create_app()
