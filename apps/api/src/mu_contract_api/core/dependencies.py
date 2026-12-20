from functools import lru_cache
from pathlib import Path

import boto3
from botocore.config import Config as BotoConfig
from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.database import create_session_factory
from mu_contract_api.modules.file_storage.nas import NasReplicaAdapter
from mu_contract_api.modules.file_storage.r2 import R2ReplicaAdapter
from mu_contract_api.modules.file_storage.runtime import FileStorageRuntime
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.platform.storage_runtime import StorageAccess, StorageRuntime


@lru_cache(maxsize=16)
def _cached_session_factory(database_url: str, declared_read: bool) -> sessionmaker[Session]:
    return create_session_factory(database_url, declared_read=declared_read)


def get_database_session_factory(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> sessionmaker[Session]:
    factory = _cached_session_factory(
        settings.database_url,
        request_storage_access(request) in {"database_read", "file_read"},
    )

    if getattr(request.state, "staff", None):
        from ..modules.accounts.customer_workflow import CustomerWorkflow, workflow_for
        from ..modules.accounts.scope import scoped_factory
        from ..modules.customers.staff_profiles import detail, match_order
        flow = workflow_for(factory, request.state.staff, settings, request.state.staff_handle)
        quote_scope = flow
        if request.state.staff.root_admin and request.state.staff.allows("customer"):
            quote_scope = CustomerWorkflow(settings, request.state.staff_handle, factory.kw["bind"].dialect.name)
        scoped = scoped_factory(factory, request.state.staff, request.state.operator.account_id,
                                flow=flow, quote_scope=quote_scope)
        from ..modules.customers.staff_profiles import capture
        scoped.kw["info"]["capture_customer"] = lambda payload: capture(
            factory, settings, request.state.staff, request.state.staff_handle, request.state.operator.account_id, payload)
        scoped.kw["info"]["verify_customer"] = lambda key: detail(settings,request.state.staff_handle,key)
        scoped.kw["info"]["match_order_customer"] = lambda order: match_order(settings, request.state.staff_handle, order)
        scoped.kw["info"]["credit_selection"] = getattr(request.state, "credit_selection", False)
        scoped.kw["info"]["inbound_issue"] = getattr(request.state, "inbound_issue", False)
        scoped.kw["info"]["settings_write"] = getattr(request.state, "settings_write", False)
        scoped.kw["info"]["factory_write"] = getattr(request.state, "factory_write", False)
        scoped.kw["info"]["staff_session_digest"] = request.state.staff_session_digest
        if getattr(request.state, "finance_preview", False):
            scoped.kw["info"]["finance_handle"] = request.state.staff_handle
        if scoped.kw["info"]["credit_selection"]:
            scoped.kw["info"]["staff_handle"] = request.state.staff_handle
            scoped.kw["info"]["verify_customer"] = lambda key: detail(
                settings,request.state.staff_handle,key,include_authority=True)
        scoped.kw["info"]["attachment_issue"] = getattr(request.state, "attachment_issue", False)
        scoped.kw["info"]["attachment_upload"] = getattr(request.state, "attachment_upload", False)
        scoped.kw["info"]["pi_issue"] = getattr(request.state, "pi_issue", False)
        if scoped.kw["info"]["pi_issue"]:
            from ..modules.products.contract_graphics import get_contract_graphic_asset_reference_map
            from ..modules.real_flow.service import DEFAULT_PI_SELLER_SIGNATURE_REFERENCE

            def configured_signature():
                name = settings.pi_seller_signature_reference.strip().lstrip("/").strip() or DEFAULT_PI_SELLER_SIGNATURE_REFERENCE
                with factory() as lookup:
                    return get_contract_graphic_asset_reference_map(lookup, {name}).get(name)

            scoped.kw["info"]["pi_signature_lookup"] = configured_signature
        scoped.kw["info"]["invoice_issue"] = getattr(request.state, "invoice_issue", False)
        scoped.kw["info"]["staff_actor"] = request.state.staff_actor
        return scoped
    return factory


def request_storage_access(request: Request) -> StorageAccess:
    endpoint = request.scope.get("endpoint")
    declared = getattr(endpoint, "__storage_access__", None)
    if declared in {"database_read", "database_write", "file_read", "file_write"}:
        return declared
    return (
        "database_read"
        if request.method.upper() in {"GET", "HEAD", "OPTIONS"}
        else "database_write"
    )


def get_storage_runtime(request: Request) -> StorageRuntime:
    runtime = getattr(request.app.state, "storage_runtime", None)
    if not isinstance(runtime, StorageRuntime):
        raise RuntimeError("storage runtime is not initialized")
    return runtime


def get_file_storage_runtime(request: Request) -> FileStorageRuntime:
    runtime = getattr(request.app.state, "file_storage_runtime", None)
    if not isinstance(runtime, FileStorageRuntime):
        raise RuntimeError("file storage runtime is not initialized")
    return runtime


def get_storage_service(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> LocalStorageService:
    runtime = getattr(request.app.state, "storage_runtime", None)
    return LocalStorageService(
        root=settings.storage_root,
        runtime=runtime if isinstance(runtime, StorageRuntime) else None,
    )


def get_durable_file_service(
    request: Request,
    settings: Settings = Depends(get_settings),
    storage: LocalStorageService = Depends(get_storage_service),
) -> DurableFileService:
    runtime = getattr(request.app.state, "storage_runtime", None)
    return build_durable_file_service(
        settings,
        runtime=runtime if isinstance(runtime, StorageRuntime) else None,
        storage_root=storage.root,
    )


def build_durable_file_service(
    settings: Settings,
    *,
    runtime: StorageRuntime | None = None,
    storage_root: Path | str | None = None,
) -> DurableFileService:
    nas = NasReplicaAdapter(
        storage_root=storage_root or settings.storage_root,
        project_root=settings.project_root,
        runtime=runtime,
    )
    r2 = None
    if settings.r2_enabled:
        r2 = _cached_r2_adapter(
            settings.r2_endpoint_url,
            settings.r2_bucket,
            settings.r2_access_key_id,
            settings.r2_secret_access_key,
            settings.r2_connect_timeout_seconds,
            settings.r2_read_timeout_seconds,
        )
    return DurableFileService(mode=settings.file_storage_mode, nas=nas, r2=r2)


@lru_cache(maxsize=8)
def _cached_r2_adapter(
    endpoint_url: str,
    bucket: str,
    access_key_id: str,
    secret_access_key: str,
    connect_timeout: float,
    read_timeout: float,
) -> R2ReplicaAdapter:
    client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name="auto",
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        config=BotoConfig(
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            retries={"max_attempts": 1, "mode": "standard"},
            signature_version="s3v4",
            s3={"addressing_style": "path"},
        ),
    )
    return R2ReplicaAdapter(client=client, bucket=bucket)
