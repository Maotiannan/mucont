from __future__ import annotations

from dataclasses import asdict
import json
import subprocess

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session, sessionmaker
from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from mu_contract_api.core.config import Settings, get_settings
from mu_contract_api.core.dependencies import (
    get_database_session_factory,
    get_durable_file_service,
)
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
)
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.storage_access import storage_access
from mu_contract_api.modules.inbound_orders.repository import InboundOrderRepository
from mu_contract_api.modules.inbound_orders.imports import parse_inbound_order_file
from mu_contract_api.modules.inbound_orders.limits import (
    InboundOrderResourceLimitError,
    InboundOrderRuntimeLimits,
    copy_bounded_upload,
    enforce_import_row_limit,
    enforce_supplied_row_limit,
)
from mu_contract_api.modules.inbound_orders.schemas import (
    InboundOrderHistoryPageInput,
    SuppliedInboundOrderExecuteInput,
    SuppliedInboundOrderPreviewInput,
    WorklistInboundOrderExecuteInput,
    WorklistInboundOrderStatesInput,
    WorklistInboundOrderTargetInput,
)
from mu_contract_api.modules.inbound_orders.service import (
    InboundOrderAttemptResourceLimitError,
    InboundOrderDownload,
    InboundOrderGenerationBusyError,
    InboundOrderGenerationError,
    InboundOrderStalePlanError,
    InboundOrderSourceBusyError,
    InboundOrderValidationError,
    execute_worklist_inbound_orders,
    execute_supplied_inbound_orders,
    plan_output,
    preview_worklist_inbound_order_batch,
    preview_worklist_inbound_orders,
    preview_supplied_inbound_orders,
)
from mu_contract_api.modules.customers.master_marks import MasterMarkUnavailable
from mu_contract_api.modules.inbound_orders.sources import InboundOrderSourceNotFoundError
from mu_contract_api.modules.inbound_orders.catalog import (
    template_catalog,
    template_preview_pdf,
)
from mu_contract_api.modules.inbound_orders.template import template_preview_png


router = APIRouter(prefix="/inbound-orders", tags=["inbound-orders"])


@router.get("/templates")
@storage_access("database_read")
def templates() -> dict[str, object]:
    return template_catalog()


def _template_pdf(template_id, factory):
    from ..platform.business_settings import inbound_order_setting_values_from_session
    with factory() as session:
        name, phone, _ = inbound_order_setting_values_from_session(session)
    return template_preview_pdf(template_id, name, phone)


@router.get("/templates/{template_id}/preview.png")
@storage_access("database_read")
def template_image_preview(template_id: str, factory: sessionmaker[Session] = Depends(get_database_session_factory)) -> Response:
    try:
        if factory.kw.get("info", {}).get("staff"):
            # Poppler ships in the API runtime. Keep personal contact details in memory.
            try:
                content = subprocess.run(
                    ["pdftoppm", "-singlefile", "-png", "-r", "120", "-"],
                    input=_template_pdf(template_id, factory),
                    capture_output=True, check=True, timeout=12,
                ).stdout
            except (OSError, subprocess.SubprocessError):
                raise HTTPException(status_code=503, detail="模板缩略图暂不可用，请重试或打开 PDF") from None
        else:
            content = template_preview_png(template_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return Response(content, media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.get("/templates/{template_id}/preview.pdf")
@storage_access("database_read")
def template_pdf_preview(template_id: str, factory: sessionmaker[Session] = Depends(get_database_session_factory)) -> Response:
    try:
        content = _template_pdf(template_id, factory) if factory.kw.get("info", {}).get("staff") else template_preview_pdf(template_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return Response(content, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="inbound-{template_id}.pdf"',
        "Cache-Control": "private, no-store",
    })


@router.post("/worklist/preview")
@storage_access("database_read")
def worklist_preview(
    payload: WorklistInboundOrderTargetInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    try:
        with factory() as session:
            plan = preview_worklist_inbound_orders(
                session=session,
                trigger_kind=payload.trigger_kind,
                trigger_id=payload.trigger_id,
                configured_default_customer_address=settings.business_default_customer_address,
                master_mark_state={"strict": True},
            )
        return plan_output(plan)
    except MasterMarkUnavailable as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except InboundOrderSourceNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/worklist/execute")
@storage_access("file_write")
def worklist_execute(
    payload: WorklistInboundOrderExecuteInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    limits = InboundOrderRuntimeLimits.from_settings(settings)
    try:
        download = execute_worklist_inbound_orders(
            session_factory=factory,
            trigger_kind=payload.trigger_kind,
            trigger_id=payload.trigger_id,
            expected_fingerprint=payload.expected_fingerprint,
            actor_account_id=payload.actor_account_id,
            request_id=payload.request_id,
            file_service=file_service,
            configured_default_customer_address=settings.business_default_customer_address,
            limits=limits,
        )
    except InboundOrderStalePlanError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderSourceBusyError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderValidationError as error:
        raise HTTPException(
            status_code=400,
            detail={
                "message": str(error),
                "issues": plan_output(error.plan)["issues"],
                "batch_id": error.batch_id,
            },
        ) from error
    except MasterMarkUnavailable as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except InboundOrderSourceNotFoundError as error:
        raise HTTPException(
            status_code=404,
            detail={"message": str(error), "batch_id": getattr(error, "batch_id", None)},
        ) from error
    except InboundOrderGenerationBusyError as error:
        raise HTTPException(
            status_code=429,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderAttemptResourceLimitError as error:
        raise HTTPException(
            status_code=413,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderGenerationError as error:
        raise HTTPException(
            status_code=500,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    return _stream_download(download)


@router.post("/worklist/states")
@storage_access("database_read")
def worklist_states(
    payload: WorklistInboundOrderStatesInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    items: list[dict[str, object]] = []
    with factory() as session:
        repository = InboundOrderRepository(session)
        targets = [(target.trigger_kind, target.trigger_id) for target in payload.targets]
        plans = preview_worklist_inbound_order_batch(
            session=session,
            targets=targets,
            configured_default_customer_address=settings.business_default_customer_address,
        )
        latest_by_key = repository.latest_successes_for_triggers(
            (f"worklist_{trigger_kind}", trigger_id)
            for trigger_kind, trigger_id in targets
        )
        for target in payload.targets:
            plan = plans.get((target.trigger_kind, target.trigger_id))
            latest = latest_by_key.get((f"worklist_{target.trigger_kind}", target.trigger_id))
            if plan is not None:
                items.append(
                    {
                        "trigger_kind": target.trigger_kind,
                        "trigger_id": target.trigger_id,
                        "green": bool(latest and latest.input_fingerprint == plan.fingerprint and not plan.issues),
                        "current_fingerprint": plan.fingerprint,
                        "latest_batch_id": latest.id if latest else None,
                        "latest_generated_at": latest.completed_at if latest else None,
                    }
                )
            else:
                items.append(
                    {
                        "trigger_kind": target.trigger_kind,
                        "trigger_id": target.trigger_id,
                        "green": False,
                        "current_fingerprint": None,
                        "latest_batch_id": None,
                        "latest_generated_at": None,
                    }
                )
    return {"items": items}


@router.post("/records/page")
@storage_access("database_read")
def records_page(
    payload: InboundOrderHistoryPageInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
) -> dict[str, object]:
    with factory() as session:
        return InboundOrderRepository(session).page_attempts(
            cursor=payload.cursor,
            page_size=payload.page_size,
            query=payload.query,
            statuses=payload.statuses,
            source_kinds=payload.source_kinds,
        )


@router.post("/import/preview")
@storage_access("database_read")
async def import_preview(
    file: UploadFile = File(...),
    mapping: str | None = Form(default=None),
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    limits = InboundOrderRuntimeLimits.from_settings(settings)
    upload = None
    try:
        upload = await copy_bounded_upload(
            file,
            max_bytes=limits.max_upload_bytes,
            spool_bytes=limits.spool_memory_bytes,
        )
        mapping_override = json.loads(mapping) if mapping else None
        if mapping_override is not None and not isinstance(mapping_override, dict):
            raise ValueError("列映射格式无效")
        imported = parse_inbound_order_file(
            upload,
            file.filename or "",
            max_rows=limits.max_import_rows,
            mapping_override=mapping_override,
        )
    except InboundOrderResourceLimitError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    except (json.JSONDecodeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    finally:
        if upload is not None:
            upload.close()
    with factory() as session:
        plan = preview_supplied_inbound_orders(
            session=session,
            source_kind="import",
            rows=list(imported.normalized_rows),
            trigger_id=None,
            configured_default_customer_address=settings.business_default_customer_address,
        )
    return {
        "file_name": imported.file_name,
        "sheet_name": imported.sheet_name,
        "headers": list(imported.headers),
        "sample_rows": list(imported.rows[:20]),
        "mapping": imported.mapping,
        "missing_required": list(imported.missing_required),
        "normalized_rows": [row.model_dump(mode="json") for row in imported.normalized_rows],
        **plan_output(plan),
    }


@router.post("/manual/preview")
@storage_access("database_read")
def manual_preview(
    payload: SuppliedInboundOrderPreviewInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    limits = InboundOrderRuntimeLimits.from_settings(settings)
    try:
        enforce_supplied_row_limit(len(payload.rows), max_rows=limits.max_supplied_rows)
    except InboundOrderResourceLimitError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    with factory() as session:
        plan = preview_supplied_inbound_orders(
            session=session,
            source_kind="manual",
            rows=payload.rows,
            trigger_id=payload.trigger_id,
            configured_default_customer_address=settings.business_default_customer_address,
        )
    return plan_output(plan)


@router.post("/import/rows/preview")
@storage_access("database_read")
def import_rows_preview(
    payload: SuppliedInboundOrderPreviewInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    limits = InboundOrderRuntimeLimits.from_settings(settings)
    try:
        enforce_import_row_limit(len(payload.rows), max_rows=limits.max_import_rows)
    except InboundOrderResourceLimitError as error:
        raise HTTPException(status_code=413, detail=str(error)) from error
    with factory() as session:
        plan = preview_supplied_inbound_orders(
            session=session,
            source_kind="import",
            rows=payload.rows,
            trigger_id=payload.trigger_id,
            configured_default_customer_address=settings.business_default_customer_address,
        )
    return plan_output(plan)


@router.post("/import/execute")
@storage_access("file_write")
def import_execute(
    payload: SuppliedInboundOrderExecuteInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    return _execute_supplied_response(payload, "import", factory, file_service, settings)


@router.post("/manual/execute")
@storage_access("file_write")
def manual_execute(
    payload: SuppliedInboundOrderExecuteInput,
    factory: sessionmaker[Session] = Depends(get_database_session_factory),
    file_service: DurableFileService = Depends(get_durable_file_service),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    return _execute_supplied_response(payload, "manual", factory, file_service, settings)


def _execute_supplied_response(
    payload: SuppliedInboundOrderExecuteInput,
    source_kind: str,
    factory: sessionmaker[Session],
    file_service: DurableFileService,
    settings: Settings,
) -> StreamingResponse:
    limits = InboundOrderRuntimeLimits.from_settings(settings)
    try:
        download = execute_supplied_inbound_orders(
            session_factory=factory,
            source_kind=source_kind,
            rows=payload.rows,
            trigger_id=payload.trigger_id,
            expected_fingerprint=payload.expected_fingerprint,
            actor_account_id=payload.actor_account_id,
            request_id=payload.request_id,
            file_service=file_service,
            configured_default_customer_address=settings.business_default_customer_address,
            limits=limits,
            source_file_ref=payload.source_file_ref,
        )
    except InboundOrderStalePlanError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderSourceBusyError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderValidationError as error:
        raise HTTPException(
            status_code=400,
            detail={
                "message": str(error),
                "issues": [asdict(issue) for issue in error.plan.issues],
                "batch_id": error.batch_id,
            },
        ) from error
    except InboundOrderGenerationBusyError as error:
        raise HTTPException(
            status_code=429,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderAttemptResourceLimitError as error:
        raise HTTPException(
            status_code=413,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except InboundOrderGenerationError as error:
        raise HTTPException(
            status_code=500,
            detail={"message": str(error), "batch_id": error.batch_id},
        ) from error
    except FileLedgerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FileUploadOwnershipError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except FileUploadStateConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _stream_download(download)


def _stream_download(download: InboundOrderDownload) -> StreamingResponse:
    return StreamingResponse(
        download.artifact.iter_chunks(),
        media_type=download.media_type,
        headers={
            "Content-Disposition": download.content_disposition,
            "X-Inbound-Order-Batch-Id": download.batch_id,
            "X-Inbound-Order-Document-Count": str(download.document_count),
            "Content-Length": str(download.content_length),
        },
        background=BackgroundTask(download.artifact.close),
    )
