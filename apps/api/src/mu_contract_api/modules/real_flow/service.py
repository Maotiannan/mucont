from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from io import BytesIO
from pathlib import Path
from typing import Any, Iterator, Literal, TypeVar
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only, sessionmaker

from mu_contract_api.core.generation_metrics import emit_generation_timing
from mu_contract_api.core.config import Settings
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.core.request_metrics import measure_pi_save_stage
from mu_contract_api.modules.common.pagination import decode_cursor, encode_cursor
from mu_contract_api.modules.documents.image_pipeline import (
    DocumentImageProcessor,
    resolve_document_image_profile,
)
from mu_contract_api.modules.documents.pdf import (
    OfficePdfImageOptions,
    convert_office_document_to_pdf,
)
from mu_contract_api.modules.documents.schemas import RenderedDocument
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord,
    StorageObjectLinkRecord,
)
from mu_contract_api.modules.file_storage.nas import NasReplicaAdapter
from mu_contract_api.modules.file_storage.repository import (
    get_active_version_by_storage_path,
    link_version,
    soft_delete_matching_links,
)
from mu_contract_api.modules.file_storage.schemas import (
    FileOwner,
    PublishRequest,
    ReplicaIntegrityError,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.file_storage.service import (
    DurableFileService,
    PendingPublication,
    PublishedReplicaReceipt,
)
from mu_contract_api.modules.file_storage.workspace import MaterializedWorkspace
from mu_contract_api.modules.muledger_order_feed.service import (
    record_deactivation_best_effort,
    record_formal_generation_best_effort,
    record_order_change_best_effort,
)
from mu_contract_api.modules.platform.business_settings import get_business_settings
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.document_tasks import DocumentTaskFile, DocumentTaskSummary
from mu_contract_api.modules.platform.repository import (
    fail_document_task,
    persist_document_task_summary,
    register_document_task_summary,
    persist_audit_event,
)
from mu_contract_api.modules.platform.models import DocumentJobRecord, StorageObjectRecord
from mu_contract_api.modules.platform.schemas import AuditEventInput, StoredFile
from mu_contract_api.modules.platform.storage import LocalStorageService, normalize_storage_path
from mu_contract_api.modules.products.attachment_assets import ATTACHMENT_ASSET_ROOT
from mu_contract_api.modules.products.catalog import (
    ProductCatalogEntry,
    customer_quote_line_key,
    get_current_product_catalog_entry,
    upsert_product_customer_quote_price,
)
from mu_contract_api.modules.products.contract_graphics import (
    get_contract_graphic_asset_reference_map,
)
from mu_contract_api.modules.products.deletion_policy import PI_DELETED_PRODUCT_MESSAGE
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.products.units import translate_unit_to_english_seed
from mu_contract_api.modules.real_flow.errors import (
    BusinessPiConflictError,
    BusinessPiValidationError,
)
from mu_contract_api.modules.real_flow.models import (
    PI_ORDER_NO_UNIQUE_INDEX,
    BusinessPiGenerationVersion,
    BusinessPiRecord,
    BusinessWorkflowRun,
)
from mu_contract_api.modules.real_flow.pi_calculations import compute_pi_totals
from mu_contract_api.modules.real_flow.pi_price_propagation import (
    PiLinePriceChange,
    PiPricePropagationError,
    locked_pi_price_changes,
    pi_line_price_editability,
)
from mu_contract_api.modules.real_flow.pi_status import (
    build_pi_status_context,
    derive_and_store_pi_status,
    derive_pi_status,
)
from mu_contract_api.modules.real_flow.renderers import (
    PI_SELLER_SIGNATURE_PATH,
    render_sales_confirmation_xlsx,
)
from mu_contract_api.modules.real_flow.schemas import (
    BusinessFileGenerateRequest,
    BusinessFileGenerateResult,
    BusinessGeneratedFile,
    BusinessPiDraftInput,
    BusinessPiInput,
    BusinessPiLineImagesAttachRequest,
    BusinessPiLineImagesAttachResult,
    BusinessPiLineProductSourceRefreshResult,
    BusinessPiProductImage,
    BusinessPiProductImageGroup,
    BusinessPiProductImagesResult,
    BusinessPiRecordCursorPage,
    BusinessPiRecordDeleteResult,
    BusinessPiRecordDetail,
    BusinessPiRecordDirectoryFieldsUpdate,
    BusinessPiRecordIdentity,
    BusinessPiRecordListResult,
    BusinessPiRecordListSummary,
    BusinessPiRecordSaveRequest,
    BusinessPiRecordSummary,
)

BEIJING_TZ = ZoneInfo("Asia/Shanghai")
logger = logging.getLogger(__name__)
PI_LINE_LOCK_REASON = "已生成采购订单"
PI_LINE_LOCK_FIELDS = ("locked", "locked_reason", "price_editable", "price_locked_reason")
PI_LINE_LOCK_ERROR = "该 PI 行已生成采购订单，已锁定为只读；请先删除对应采购订单再修改"
PI_LINE_APPEND_ERROR = "新增 PI 行只能追加在现有明细末尾"
PI_FILE_MIME_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
DEFAULT_PI_SELLER_SIGNATURE_REFERENCE = "卖方签字图"
PI_PRODUCT_SOURCE_REFRESH_FIELDS = [
    "item_no",
    "product_name",
    "chinese_name",
    "product_category",
    "specification",
    "display_specification",
    "english_specification",
    "chinese_specification",
    "specification_packing",
    "chinese_packing",
    "unit",
    "purchase_unit",
    "english_unit",
    "purchase_unit_price",
    "factory",
    "outer_capacity",
    "outer_length",
    "outer_width",
    "outer_height",
    "carton_volume",
    "carton_gross_weight",
    "carton_net_weight",
    "moq_remark",
    "product_fact_baseline",
    "amount",
    "packages",
    "volume",
    "gross_weight",
    "net_weight",
]

PiDraftT = TypeVar("PiDraftT", bound=BusinessPiDraftInput)


def _pi_with_current_mark(payload, *, session_factory, settings):
    from mu_contract_api.modules.customers.mark_projections import pi_customer_mark

    info = session_factory.kw.get("info",{})
    if info.get("staff"):
        from fastapi import HTTPException

        from ..accounts.customer_workflow import may_handle
        from ..accounts.models import BusinessOwnership

        with session_factory() as session:
            key = payload.workflow_run_id
            owner = session.get(BusinessOwnership, ("business_pi_records",key))
            record = session.get(BusinessPiRecord, key)
            if not record or not may_handle(session, owner):
                raise HTTPException(403,"请先保存有权签发的 PI")
            clean = payload.pi.model_dump(mode="json")
            check = BusinessPiRecordSaveRequest(pi_id=key,pi=payload.pi)
            _check_staff_draft(session,check,record,clean)
            prior = record.pi_payload.get("customer") or {}
            if any((prior.get(k) or "") != (clean["customer"].get(k) or "")
                   for k in ("customer_id","muledger_customer_id","profile_read_id")):
                raise HTTPException(403,"客户变化后请先保存 PI")
            if payload.expected_source_updated_at and payload.expected_source_updated_at != record.updated_at.isoformat():
                raise BusinessPiConflictError("PI 已修改，请重新打开")
            from ..customers.document_identity import saved_pi_ref
            ref = saved_pi_ref(record)
            if ref.order_no != payload.pi.order_no.strip():
                raise BusinessPiConflictError("ORDER NO 变化后请先保存 PI")
            payload = payload.model_copy(update={"requested_by_account_id":info["actor_id"],"background":True,
                "expected_source_updated_at":record.updated_at.isoformat(),
                "pi":payload.pi.model_copy(update={"customer":payload.pi.customer.model_copy(
                    update={"profile_snapshot":prior.get("profile_snapshot")})})})
    customer = payload.pi.customer
    if info.get("staff"):
        from ..customers.master_marks import generation_marks
        mark = generation_marks({key: ref}, session_factory=session_factory)[key]
    else:
        mark = pi_customer_mark(payload.pi.order_no, customer.customer_id,
                                pi_id=payload.workflow_run_id, read_id=customer.profile_read_id,
                                ledger_id=customer.muledger_customer_id, session_factory=session_factory,
                                settings=settings, strict=True)
        if mark is None:
            return payload
    projected = customer.model_copy(update={"mark": mark.mark or "", "mark_sync": mark.metadata()})
    return payload.model_copy(update={"pi": payload.pi.model_copy(update={"customer": projected})})


def generate_pi_file(
    payload: BusinessFileGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    settings: Settings | None = None,
) -> BusinessFileGenerateResult:
    # Freeze the Beijing issue date before hashing and preparing the workbook, including queued jobs.
    issued = _beijing_date_stamp(payload.now)
    payload = payload.model_copy(update={"pi": payload.pi.model_copy(update={
        "pi_date": f"{issued[:4]}-{issued[4:6]}-{issued[6:]}"
    })})
    payload = _pi_with_current_mark(payload, session_factory=session_factory, settings=settings)
    payload = payload.model_copy(
        update={
            "pi": _normalize_pi_lines(
                payload.pi,
                identity_seed=payload.workflow_run_id,
            )
        }
    )
    _assert_pi_order_no_available_for_generation(
        payload,
        session_factory=session_factory,
    )
    source_content_hash = _pi_source_content_hash(payload.pi)
    task = DocumentTaskSummary(
        task_id=new_compact_id("docjob"), task_type="pi",
        object_type="business_pi", object_id=payload.workflow_run_id,
        input_version=source_content_hash,
        idempotency_key=f"pi:{payload.workflow_run_id}",
        status="queued" if payload.background else "running",
        execution_mode="background" if payload.background else "inline",
        current_phase="queued" if payload.background else "rendering",
        files=tuple(DocumentTaskFile(
            file_id=role, output_kind=role, file_name=f"{payload.pi.order_no}.{role}",
            status="queued" if payload.background else "running",
        ) for role in ("pdf", "xlsx")),
    )
    if payload.background:
        from mu_contract_api.modules.real_flow.pi_generation_queue import enqueue_pi_generation
        return enqueue_pi_generation(payload, task=task, session_factory=session_factory,
            storage=storage, file_service=file_service, settings=settings)
    with session_scope(session_factory) as session:
        record, created = register_document_task_summary(
            session, task, now=datetime.now(UTC).isoformat(),
            requested_by_account_id=payload.requested_by_account_id,
        )
        if not created:
            raise BusinessPiConflictError("该 PI 正在生成，请稍后再试")
    return _execute_pi_generation(payload, task=task, session_factory=session_factory,
        storage=storage, file_service=file_service, settings=settings)


def _execute_pi_generation(payload, *, task, session_factory, storage, file_service=None,
                           settings=None, frozen_xlsx=None, expected_source=None, expected_attempt=None,
                           verified_quote_customer=None):
    generation_started = time.perf_counter()
    now = _parse_datetime(payload.now)
    render_payload = _enabled_pi_generation_payload(payload)
    source_content_hash = _pi_source_content_hash(payload.pi)
    generation_timing: dict[str, Any] = {
        "order_no": payload.pi.order_no,
        "line_count": len(render_payload.pi.lines),
        "image_count": sum(len(line.image_paths) for line in render_payload.pi.lines),
        "xlsx_bytes": 0,
        "pdf_bytes": 0,
        "xlsx_render_seconds": 0.0,
        "libreoffice_seconds": 0.0,
        "storage_seconds": 0.0,
        "transaction_seconds": 0.0,
        "quote_update_seconds": 0.0,
        "image_prepare_seconds": 0.0,
        "image_cache_hits": 0,
        "image_cache_misses": 0,
        "total_seconds": 0.0,
    }
    try:
        service = file_service or _legacy_pi_file_service(storage)
        if frozen_xlsx is None:
            rendered_xlsx, rendered_pdf = _render_sales_confirmation_pdf(
                render_payload,
                storage=storage,
                settings=settings,
                session_factory=session_factory,
                file_service=service,
                snapshot_key="pdf_export",
                generation_timing=generation_timing,
            )
        else:
            rendered_xlsx, rendered_pdf = _convert_pi_xlsx(render_payload, frozen_xlsx,
                generation_timing=generation_timing)
        generation_timing["xlsx_bytes"] = len(rendered_xlsx.content)
        generation_timing["pdf_bytes"] = len(rendered_pdf.content)
        formal_xlsx = _formal_pi_xlsx(rendered_xlsx, payload.pi.order_no)
        stage_started = time.perf_counter()
        pdf_publication = _publish_formal_pi_file(
            rendered_pdf,
            role="pdf",
            payload=payload,
            source_content_hash=source_content_hash,
            file_service=service,
            session_factory=session_factory,
            include_content_base64=payload.include_content_base64,
        )
        generation_timing["pdf_publish_seconds"] = time.perf_counter() - stage_started
        xlsx_publish_started = time.perf_counter()
        xlsx_publication = _publish_formal_pi_file(
            formal_xlsx,
            role="xlsx",
            payload=payload,
            source_content_hash=source_content_hash,
            file_service=service,
            session_factory=session_factory,
            include_content_base64=payload.include_content_base64,
        )
        generation_timing["xlsx_publish_seconds"] = time.perf_counter() - xlsx_publish_started
        generation_timing["storage_seconds"] = time.perf_counter() - stage_started
        publications = [pdf_publication, xlsx_publication]
        files = [publication.file for publication in publications]
        record_request = BusinessPiRecordSaveRequest(
            pi_id=payload.workflow_run_id,
            pi=payload.pi,
            status="编辑中",
            requested_by_account_id=payload.requested_by_account_id,
            generated_files=files,
        )
        stage_started = time.perf_counter()
        task = _persist_formal_pi_generation(
            payload=payload,
            record_request=record_request,
            now=now,
            session_factory=session_factory,
            snapshot=rendered_pdf.snapshot,
            publications=publications,
            file_service=service,
            task=task,
            expected_source=expected_source, expected_attempt=expected_attempt,
        )
        generation_timing["transaction_seconds"] = time.perf_counter() - stage_started

        stage_started = time.perf_counter()
        try:
            _remember_pi_customer_quote_prices(
                render_payload.pi,
                verified_quote_customer=verified_quote_customer,
                workflow_run_id=payload.workflow_run_id,
                session_factory=session_factory,
                updated_at=now.isoformat(),
            )
        except Exception:
            # 报价记忆是可重试的派生优化；正式 PI 事务已经完成，不能把任务伪装成文件失败。
            logger.exception("PI customer quote memory update failed")
        finally:
            generation_timing["quote_update_seconds"] = time.perf_counter() - stage_started
    except Exception as exc:
        with session_factory() as session:
            job = session.get(DocumentJobRecord, task.task_id)
            owned = job is not None and (expected_attempt is None or job.attempts == expected_attempt)
        if owned:
            if expected_attempt is not None and isinstance(exc, BusinessPiConflictError):
                fail_document_task(session_factory, task.task_id, error_code="superseded",
                    error_summary="PI 在生成期间已修改或删除，请重新生成", expected_attempt=expected_attempt)
            else:
                fail_document_task(session_factory, task.task_id, expected_attempt=expected_attempt)
        elif expected_attempt is not None:
            raise PiGenerationLeaseLost("生成任务已由新的执行接管")
        generation_timing["total_seconds"] = time.perf_counter() - generation_started
        emit_generation_timing("pi", task.task_id, generation_timing, outcome="failed")
        logger.exception("PI generation failed")
        raise
    generation_timing["total_seconds"] = time.perf_counter() - generation_started
    emit_generation_timing("pi", task.task_id, generation_timing, outcome="succeeded")

    return BusinessFileGenerateResult(
        workflow_run_id=payload.workflow_run_id,
        workflow_kind="pi",
        business_key=payload.pi.order_no,
        status="generated",
        snapshot=rendered_pdf.snapshot,
        files=files,
        task=task.to_dict(),
    )


def generate_pi_pdf_preview(
    payload: BusinessFileGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    settings: Settings | None = None,
) -> BusinessFileGenerateResult:
    payload = _pi_with_current_mark(payload, session_factory=session_factory, settings=settings)
    payload = payload.model_copy(
        update={
            "pi": _normalize_pi_lines(
                payload.pi,
                identity_seed=payload.workflow_run_id,
            )
        }
    )
    render_payload = _enabled_pi_generation_payload(payload)
    _rendered_xlsx, rendered_pdf = _render_sales_confirmation_pdf(
        render_payload,
        storage=storage,
        settings=settings,
        session_factory=session_factory,
        snapshot_key="pdf_preview",
    )
    file_payload = _preview_rendered_file(
        rendered_pdf,
        include_content_base64=payload.include_content_base64,
    )

    return BusinessFileGenerateResult(
        workflow_run_id=payload.workflow_run_id,
        workflow_kind="pi",
        business_key=payload.pi.order_no,
        status="pdf_preview_generated",
        snapshot=rendered_pdf.snapshot,
        files=[file_payload],
    )


def _enabled_pi_generation_payload(
    payload: BusinessFileGenerateRequest,
) -> BusinessFileGenerateRequest:
    enabled_lines = [line for line in payload.pi.lines if line.enabled is not False]
    return payload.model_copy(update={"pi": payload.pi.model_copy(update={"lines": enabled_lines})})


def _render_sales_confirmation_pdf(
    payload: BusinessFileGenerateRequest,
    *,
    storage: LocalStorageService,
    settings: Settings | None,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService | None = None,
    snapshot_key: str,
    generation_timing: dict[str, Any] | None = None,
) -> tuple[RenderedDocument, RenderedDocument]:
    rendered_xlsx = _render_pi_xlsx(payload, storage=storage, settings=settings,
        session_factory=session_factory, file_service=file_service, generation_timing=generation_timing, preview=snapshot_key == "pdf_preview")
    return _convert_pi_xlsx(payload, rendered_xlsx, snapshot_key=snapshot_key, generation_timing=generation_timing)


def _render_pi_xlsx(payload, *, storage, settings, session_factory, file_service=None, generation_timing=None, preview=False):
    stage_started = time.perf_counter()
    business_settings = get_business_settings(
        session_factory=session_factory,
        configured_default_customer_address=(
            settings.business_default_customer_address if settings is not None else ""
        ),
    )
    image_profile = resolve_document_image_profile(
        "pi", business_settings.pi_document_image_quality
    )
    seller_signature = _resolve_pi_seller_signature(
        session_factory=session_factory,
        storage=storage,
        settings=settings,
    )
    if generation_timing is not None:
        generation_timing["settings_seconds"] = time.perf_counter() - stage_started
    materialize_started = time.perf_counter()
    with _materialized_pi_render_inputs(
        payload,
        seller_signature=seller_signature,
        session_factory=session_factory,
        file_service=file_service,
    ) as render_inputs:
        if generation_timing is not None:
            generation_timing["source_materialize_seconds"] = time.perf_counter() - materialize_started
        workbook_started = time.perf_counter()
        image_processor = DocumentImageProcessor(storage=storage)
        try:
            rendered_xlsx = render_sales_confirmation_xlsx(
                render_inputs.payload.pi,
                project_root=settings.project_root if settings is not None else None,
                storage_root=storage.root,
                brand_logo_path=settings.pi_brand_logo_path if settings is not None else None,
                seller_signature_path=render_inputs.seller_signature_path,
                seller_signature_missing_label=seller_signature.missing_label,
                require_signature=not preview,
                image_png_compression_level=(
                    settings.pi_image_png_compression_level if settings is not None else 3
                ),
                image_processor=image_processor,
                image_profile=image_profile,
            )
        finally:
            if generation_timing is not None:
                generation_timing.update(image_processor.metrics_snapshot())
                generation_timing["workbook_seconds"] = time.perf_counter() - workbook_started
    persistent_snapshot = _pi_snapshot_with_logical_image_paths(
        rendered_xlsx.snapshot,
        payload.pi,
    )
    rendered_xlsx = rendered_xlsx.model_copy(
        update={
            "snapshot": {
                **persistent_snapshot,
                "seller_signature_asset": seller_signature.snapshot,
                "document_image_profile": image_profile.to_snapshot(),
            }
        }
    )
    if generation_timing is not None:
        generation_timing["xlsx_render_seconds"] = time.perf_counter() - stage_started
    return rendered_xlsx


def _convert_pi_xlsx(payload, rendered_xlsx, *, snapshot_key="pdf_export", generation_timing=None):
    stage_started = time.perf_counter()
    rendered_pdf = convert_office_document_to_pdf(
        file_name=_dated_pi_source_file_name(rendered_xlsx.file_name, payload.now),
        content=rendered_xlsx.content,
        image_options=OfficePdfImageOptions(
            max_image_resolution=int(rendered_xlsx.snapshot["document_image_profile"]["target_dpi"]),
            jpeg_quality=int(rendered_xlsx.snapshot["document_image_profile"]["jpeg_quality"]),
        ),
    )
    if generation_timing is not None:
        generation_timing["libreoffice_seconds"] = time.perf_counter() - stage_started
    snapshot = {
        **rendered_xlsx.snapshot,
        snapshot_key: rendered_pdf.snapshot,
    }
    return rendered_xlsx, rendered_pdf.model_copy(
        update={
            "storage_path": f"generated/real-flow/pi/{payload.pi.order_no}/{rendered_pdf.file_name}",
            "snapshot": snapshot,
        }
    )


@dataclass(frozen=True)
class PiSellerSignatureSelection:
    image_path: Path | str
    missing_label: str
    snapshot: dict[str, Any]
    ledger_version_id: str | None = None


@dataclass(frozen=True)
class _PiRenderInputs:
    payload: BusinessFileGenerateRequest
    seller_signature_path: Path | str


def _pi_snapshot_with_logical_image_paths(
    snapshot: dict[str, Any],
    payload: BusinessPiInput,
) -> dict[str, Any]:
    persistent = deepcopy(snapshot)
    lines = persistent.get("lines")
    if not isinstance(lines, list) or len(lines) != len(payload.lines):
        return persistent
    for line_snapshot, source_line in zip(lines, payload.lines, strict=True):
        if isinstance(line_snapshot, dict):
            line_snapshot["image_paths"] = list(source_line.image_paths)
    return persistent


@contextmanager
def _materialized_pi_render_inputs(
    payload: BusinessFileGenerateRequest,
    *,
    seller_signature: PiSellerSignatureSelection,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService | None,
) -> Iterator[_PiRenderInputs]:
    if file_service is None:
        yield _PiRenderInputs(
            payload=payload,
            seller_signature_path=seller_signature.image_path,
        )
        return

    logical_paths = {
        path.strip() for line in payload.pi.lines for path in line.image_paths if path.strip()
    }
    signature_logical_path = str(seller_signature.image_path).strip()
    if signature_logical_path and seller_signature.ledger_version_id is None:
        logical_paths.add(signature_logical_path)

    with MaterializedWorkspace() as workspace:
        materialized_paths: dict[str, str] = {}
        with session_factory() as session:
            for logical_path in sorted(logical_paths):
                storage_object = session.scalar(
                    select(StorageObjectRecord).where(
                        StorageObjectRecord.storage_path == logical_path,
                        StorageObjectRecord.active_version_id.is_not(None),
                    )
                )
                if storage_object is None or storage_object.active_version_id is None:
                    continue
                materialized_paths[logical_path] = str(
                    _materialize_pi_version(
                        session,
                        file_service=file_service,
                        workspace=workspace,
                        version_id=storage_object.active_version_id,
                        input_label="公司卖方签字图" if logical_path == signature_logical_path else logical_path,
                    )
                )

            signature_path: Path | str = materialized_paths.get(
                signature_logical_path,
                seller_signature.image_path,
            )
            if seller_signature.ledger_version_id is not None:
                signature_path = _materialize_pi_version(
                    session,
                    file_service=file_service,
                    workspace=workspace,
                    version_id=seller_signature.ledger_version_id,
                    input_label="公司卖方签字图",
                )

        lines = [
            line.model_copy(
                update={
                    "image_paths": [materialized_paths.get(path, path) for path in line.image_paths]
                }
            )
            for line in payload.pi.lines
        ]
        yield _PiRenderInputs(
            payload=payload.model_copy(
                update={"pi": payload.pi.model_copy(update={"lines": lines})}
            ),
            seller_signature_path=signature_path,
        )


def _materialize_pi_version(
    session: Session,
    *,
    file_service: DurableFileService,
    workspace: MaterializedWorkspace,
    version_id: str,
    input_label: str,
) -> Path:
    version = session.get(StorageFileVersionRecord, version_id)
    if version is None or version.status != "confirmed":
        raise BusinessPiValidationError(f"PI 输入文件版本无效：{input_label}")
    try:
        return file_service.materialize_into_workspace(session, version.id, workspace)
    except (FileNotFoundError, OSError, ReplicaIntegrityError, ReplicaUnavailableError) as exc:
        raise BusinessPiValidationError(f"PI 输入文件暂时不可用：{input_label}") from exc


def _resolve_pi_seller_signature(
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    settings: Settings | None,
) -> PiSellerSignatureSelection:
    configured_reference = (
        settings.pi_seller_signature_reference
        if settings is not None
        else DEFAULT_PI_SELLER_SIGNATURE_REFERENCE
    )
    reference_name = (
        configured_reference.strip().lstrip("/").strip() or DEFAULT_PI_SELLER_SIGNATURE_REFERENCE
    )
    configured_path = (
        settings.pi_seller_signature_path if settings is not None else Settings(_env_file=None).pi_seller_signature_path
    )
    project_root = settings.project_root if settings is not None else None

    # Only the configured signature may be used outside the editor's graphic list.
    # The callback is installed solely for the authorized PI issue route.
    resolver = session_factory.kw.get("info", {}).get("pi_signature_lookup")
    with session_factory() as session:
        asset = resolver() if resolver else get_contract_graphic_asset_reference_map(session, {reference_name}).get(
            reference_name
        )
        ledger_link = (
            session.scalar(
                select(StorageObjectLinkRecord)
                .where(
                    StorageObjectLinkRecord.owner_type == "contract_graphic_asset",
                    StorageObjectLinkRecord.owner_id == str(asset.get("asset_id") or ""),
                    StorageObjectLinkRecord.role == "original",
                    StorageObjectLinkRecord.link_kind == "current",
                    StorageObjectLinkRecord.deleted_at.is_(None),
                )
                .order_by(StorageObjectLinkRecord.updated_at.desc())
            )
            if asset is not None
            else None
        )
    if asset is not None:
        storage_path = str(asset.get("preview_storage_path") or "").strip()
        if storage_path:
            preview_available = False
            try:
                storage.read_file(storage_path)
            except (OSError, ValueError):
                pass
            else:
                preview_available = True
            if preview_available or ledger_link is not None:
                return PiSellerSignatureSelection(
                    image_path=storage_path,
                    missing_label=f"图形资产 /{reference_name}",
                    snapshot={
                        "source": "contract_graphic_asset",
                        "reference_name": reference_name,
                        "asset_id": asset["asset_id"],
                        "version_id": asset["version_id"],
                        "version_no": asset["version_no"],
                        "storage_path": storage_path,
                    },
                    ledger_version_id=ledger_link.version_id if ledger_link is not None else None,
                )

    if _pi_signature_fallback_exists(
        configured_path,
        project_root=project_root,
        storage_root=storage.root,
    ):
        return PiSellerSignatureSelection(
            image_path=configured_path,
            missing_label=f"备用文件 {configured_path}",
            snapshot={
                "source": "configured_path",
                "reference_name": reference_name,
                "configured_path": str(configured_path),
            },
        )

    return PiSellerSignatureSelection(
        image_path=configured_path,
        missing_label=f"图形资产 /{reference_name}；备用文件 {configured_path}",
        snapshot={
            "source": "missing",
            "reference_name": reference_name,
            "configured_path": str(configured_path),
        },
    )


def _pi_signature_fallback_exists(
    configured_path: Path | str,
    *,
    project_root: Path | None,
    storage_root: Path,
) -> bool:
    path = Path(configured_path).expanduser()
    candidates = [path] if path.is_absolute() else []
    roots = [
        storage_root,
        project_root,
        project_root / "storage" if project_root is not None else None,
        Path.cwd(),
        Path.cwd().parent,
        Path.cwd().parent.parent,
    ]
    candidates.extend(root / path for root in roots if root is not None)
    return any(candidate.is_file() for candidate in candidates)


def _formal_pi_xlsx(rendered_xlsx: RenderedDocument, order_no: str) -> RenderedDocument:
    file_name = f"{order_no}.xlsx"
    return rendered_xlsx.model_copy(
        update={
            "file_name": file_name,
            "storage_path": f"generated/real-flow/pi/{order_no}/{file_name}",
        }
    )


def save_pi_record(
    payload: BusinessPiRecordSaveRequest,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
    snapshot: dict[str, Any] | None = None,
) -> BusinessPiRecordDetail:
    with measure_pi_save_stage("prepare"):
        payload = payload.model_copy(
            update={
                "pi": _normalize_pi_lines(
                    payload.pi,
                    identity_seed=payload.pi_id,
                )
            }
        )
        timestamp = now or datetime.now()
        computed_snapshot = snapshot or compute_pi_snapshot_for_record(payload.pi)
        generated_files = [
            file.model_dump(mode="json", exclude={"content_base64"}) for file in payload.generated_files
        ]
    try:
        with session_factory() as session:
            try:
                result = _save_pi_record_in_session(
                    payload, session=session, timestamp=timestamp,
                    computed_snapshot=computed_snapshot, generated_files=generated_files,
                )
                with measure_pi_save_stage("commit"):
                    session.commit()
                return result
            except Exception:
                session.rollback()
                raise
    except IntegrityError as exc:
        _raise_pi_order_no_integrity_conflict(exc, payload.pi.order_no)
        raise


def _normalize_pi_lines(
    pi: PiDraftT,
    *,
    identity_seed: str,
) -> PiDraftT:
    seen: set[str] = set()
    normalized_lines = []
    for index, line in enumerate(pi.lines, start=1):
        line_id = _text(line.line_id) or _fallback_pi_line_id(
            workflow_run_id=identity_seed,
            order_no=pi.order_no,
            sequence=index,
        )
        if line_id in seen:
            raise BusinessPiValidationError(f"PI 行身份重复：{line_id}")
        seen.add(line_id)
        normalized_lines.append(
            line.model_copy(
                update={
                    "line_id": line_id,
                    "sequence": index,
                }
            )
        )
    return pi.model_copy(
        update={
            "order_no": pi.order_no.strip(),
            "lines": normalized_lines,
        }
    )


class PiGenerationLeaseLost(BusinessPiConflictError):
    """An older renderer must not mutate a recovered PI task."""


def _pi_record_revision(record: BusinessPiRecord | None) -> dict:
    if record is None:
        return {"exists": False}
    return {"exists": True, "updated_at": record.updated_at.isoformat(),
            "payload_sha256": hashlib.sha256(json.dumps(record.pi_payload, sort_keys=True,
                ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()}


def _pi_source_content_hash(pi: BusinessPiDraftInput | dict[str, Any]) -> str:
    payload = pi.model_dump(mode="json") if isinstance(pi, BusinessPiDraftInput) else deepcopy(pi)
    canonical_payload = _pi_payload_without_line_lock_fields(payload)
    canonical_payload.pop("detail_remark", None)
    customer = canonical_payload.get("customer")
    if isinstance(customer, dict):
        customer.pop("mark_sync", None)
        customer.pop("muledger_customer_id", None)
        customer.pop("profile_read_id", None)
        customer.pop("profile_snapshot", None)
        customer.pop("muledgerCustomerId", None)
    canonical_json = json.dumps(
        canonical_payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _assert_pi_order_no_available_for_generation(
    payload: BusinessFileGenerateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _assert_pi_order_no_available(
            session,
            pi_id=payload.workflow_run_id,
            order_no=payload.pi.order_no,
            lock=False,
        )


def _assert_pi_order_no_available(
    session: Session,
    *,
    pi_id: str,
    order_no: str,
    lock: bool,
) -> None:
    normalized_order_no = _normalized_order_no(order_no)
    if not normalized_order_no:
        return
    statement = (
        select(BusinessPiRecord)
        .where(
            func.upper(func.trim(BusinessPiRecord.order_no)) == normalized_order_no,
            BusinessPiRecord.id != pi_id,
        )
        .order_by(desc(BusinessPiRecord.updated_at), desc(BusinessPiRecord.id))
        .limit(1)
    )
    if lock:
        statement = statement.with_for_update()
    conflicting_record = session.scalar(statement)
    if conflicting_record is not None:
        raise BusinessPiConflictError(
            "PI 保存失败：ORDER NO "
            f"{conflicting_record.order_no.strip()} 已被其他 PI 使用，请更换后再保存"
        )


def _check_staff_draft(session, payload, record, clean):
    from fastapi import HTTPException
    from ..accounts.files import check_product_path
    from ..accounts.models import BusinessOwnership
    staff=session.info["staff"]
    if not staff.allows("pi","write") or not staff.allows("pi"):
        raise HTTPException(403,"无 PI 编辑权限")
    existing=session.get(BusinessOwnership,("business_pi_records",payload.pi_id),with_for_update=True)
    if existing and not record:
        raise HTTPException(404,"PI 不可用")
    if ":" in payload.pi_id or payload.generated_files:
        raise HTTPException(400,"PI 草稿不能指定正式文件或无效编号")
    old=(record.pi_payload or {}) if record else {}
    buyer=clean["customer"]
    previous=old.get("customer") or {}
    keys=("customer_id","muledger_customer_id","profile_read_id")
    if any((buyer.get(k) or "")!=(previous.get(k) or "") for k in keys):
        if not staff.allows("customer") or not buyer.get("profile_read_id") or not buyer.get("muledger_customer_id"):
            raise HTTPException(403,"请从获准客户中选择")
        session.info["verify_customer"](buyer["muledger_customer_id"])
    buyer["profile_snapshot"]=previous.get("profile_snapshot")
    prior={line.get("line_id"):line for line in old.get("lines",[])}
    linked=set()
    product_ids=set()
    for line in clean["lines"]:
        before=prior.get(line["line_id"],{})
        if line.get("product_id") and line["product_id"]!=before.get("product_id"):
            product_ids.add(line["product_id"])
        for path in set(line["image_paths"])-set(before.get("image_paths",[])):
            check_product_path(session,staff,path)
        linked.add(payload.pi_id+":"+line["line_id"])
    if product_ids and set(session.scalars(select(Product.id).where(Product.id.in_(product_ids))))!=product_ids:
        raise HTTPException(403,"所选产品不可用")
    session.info["authorized_pi_lines"]=linked


def _save_pi_record_in_session(
    payload: BusinessPiRecordSaveRequest,
    *,
    session: Session,
    timestamp: datetime,
    computed_snapshot: dict[str, Any],
    generated_files: list[dict[str, Any]],
    publishing_pi: bool = False,
    return_record: bool = False,
) -> BusinessPiRecordDetail | BusinessPiRecord:
    display_order_no = _display_order_no(payload.pi.order_no)
    clean_pi_payload = _pi_payload_without_line_lock_fields(payload.pi.model_dump(mode="json"))
    clean_pi_payload["order_no"] = payload.pi.order_no.strip()
    record_snapshot = deepcopy(computed_snapshot)
    with measure_pi_save_stage("record_lock"):
        record = session.scalar(
            select(BusinessPiRecord).where(BusinessPiRecord.id == payload.pi_id).with_for_update()
        )
    if session.info.get("staff"):
        _check_staff_draft(session,payload,record,clean_pi_payload)
        payload=payload.model_copy(update={"requested_by_account_id":session.info["actor_id"]})
    with measure_pi_save_stage("identity"):
        _assert_pi_order_no_available(
            session,
            pi_id=payload.pi_id,
            order_no=payload.pi.order_no,
            lock=True,
        )
    current_version = record.updated_at.isoformat() if record is not None else "new"
    if payload.expected_source_updated_at is not None and payload.expected_source_updated_at != current_version:
        raise BusinessPiConflictError("PI 已被其他页面修改，请重新打开后保存")
    if record is not None and record.generated_files and not publishing_pi:
        # Both PUT and PATCH pass here. A handoff must not change the last successful issue date.
        clean_pi_payload["pi_date"] = record.pi_payload.get("pi_date", "")
        record_snapshot["pi_date"] = clean_pi_payload["pi_date"]
    old_customer = (record.pi_payload or {}).get("customer", {}) if record is not None else {}
    if record and not clean_pi_payload["customer"].get("customer_id") and (record.pi_payload or {}).get("customer_id"):
        # A historical top-level local key is not a field in the current PI input schema.
        clean_pi_payload["customer_id"] = record.pi_payload["customer_id"]
    if old_customer.get("profile_read_id") and not payload.pi.customer.profile_read_id:
        raise BusinessPiConflictError("已绑定 PI 需要保留客户读取记录，请重新打开后保存")
    if payload.pi.customer.profile_read_id:
        from mu_contract_api.modules.customers.profiles import CustomerProfileReadRequest, target_revision, validate_profile_binding

        current_version = record.updated_at.isoformat() if record is not None else "new"
        if payload.expected_source_updated_at is not None and payload.expected_source_updated_at != current_version:
            raise BusinessPiConflictError("PI 已被其他页面修改，请重新打开后保存")
        applied = (old_customer.get("profile_read_id") == payload.pi.customer.profile_read_id
                   and (old_customer.get("customer_id") or "") == payload.pi.customer.customer_id
                   and (old_customer.get("muledger_customer_id") or "") == (payload.pi.customer.muledger_customer_id or ""))
        if applied and payload.expected_source_updated_at is None and not generated_files:
            raise BusinessPiConflictError("保存已绑定 PI 需要当前版本，请重新打开后保存")
        local_id = payload.pi.customer.customer_id
        code = payload.pi.customer.muledger_customer_id
        if applied and (not local_id or not code):
            # Recheck the immutable read below with its full pair. Keep the
            # original fields intact; a newly submitted binding must be complete.
            from ..customers.models import CustomerProfileReadRecord
            read = session.get(CustomerProfileReadRecord, payload.pi.customer.profile_read_id)
            if read:
                local_id = local_id or (record.pi_payload or {}).get("customer_id") or read.customer_id
                code = code or read.muledger_customer_id
        if not local_id or not code:
            raise BusinessPiConflictError("客户读取记录不完整，请重新匹配客户")
        revision = target_revision(session, CustomerProfileReadRequest(
            customer_id=code, request_id=payload.pi.customer.profile_read_id,
            target_kind="pi", target_id=payload.pi_id, expected_version=current_version, allow_rebind=True,
        ))
        clean_pi_payload["customer"]["profile_snapshot"] = validate_profile_binding(
            session, read_id=payload.pi.customer.profile_read_id, customer_id=local_id,
            ledger_id=code, target_kind="pi", target_id=payload.pi_id,
            current_revision=revision, already_applied=applied,
        )
    previous_order_no = _source_order_no(record)
    price_changes: list[PiLinePriceChange] = []
    previously_modified_after_handoff = bool(
        isinstance(getattr(record, "snapshot", None), dict)
        and record.snapshot.get("price_modified_after_handoff")
    )
    if record is not None:
        with measure_pi_save_stage("line_guard"):
            price_changes = _ensure_locked_pi_lines_unchanged(record, clean_pi_payload, session=session)
        if price_changes:
            from mu_contract_api.modules.real_flow.pi_pricing import (
                propagate_linked_pi_prices_in_session,
            )

            with measure_pi_save_stage("price_propagation"):
                propagate_linked_pi_prices_in_session(
                    session, pi_id=record.id, changes=price_changes,
                )
    if publishing_pi:
        record_snapshot.pop("price_modified_after_handoff", None)
    elif price_changes or previously_modified_after_handoff:
        record_snapshot["price_modified_after_handoff"] = True
    if record is None:
        record = BusinessPiRecord(
            id=payload.pi_id,
            order_no=display_order_no,
            customer_name=payload.pi.customer.name,
            status=payload.status,
            total_amount=str(computed_snapshot["total_amount"]),
            purchase_contract_no=_nullable_text(payload.purchase_contract_no),
            remark=_nullable_text(payload.remark),
            pi_payload=clean_pi_payload,
            snapshot=record_snapshot,
            generated_files=generated_files,
            created_by_account_id=payload.requested_by_account_id,
            created_at=timestamp,
            updated_at=timestamp,
        )
        session.add(record)
    else:
        from mu_contract_api.modules.real_flow.pi_pricing import ensure_pi_discount_edit_allowed

        if price_changes:
            record.price_changed_since_generation = True
        with measure_pi_save_stage("discount_guard"):
            discount_changed = ensure_pi_discount_edit_allowed(
                record, record.pi_payload if isinstance(record.pi_payload, dict) else {},
                clean_pi_payload, session=session,
            )
        if discount_changed:
            record.price_changed_since_generation = True
        record.order_no = display_order_no
        record.customer_name = payload.pi.customer.name
        record.status = payload.status or record.status
        record.total_amount = str(computed_snapshot["total_amount"])
        if "purchase_contract_no" in payload.model_fields_set:
            record.purchase_contract_no = _nullable_text(payload.purchase_contract_no)
        if "remark" in payload.model_fields_set:
            record.remark = _nullable_text(payload.remark)
        record.pi_payload = clean_pi_payload
        record.snapshot = record_snapshot
        if generated_files and (publishing_pi or not record.generated_files):
            record.generated_files = generated_files
        if not session.info.get("staff"):
            record.created_by_account_id = payload.requested_by_account_id or record.created_by_account_id
        record.updated_at = timestamp
    with measure_pi_save_stage("write"):
        session.flush()
    if (payload.pi.customer.profile_read_id
            and old_customer.get("profile_read_id") != payload.pi.customer.profile_read_id):
        identity_fields = ("customer_id", "muledger_customer_id", "profile_read_id", "name")
        persist_audit_event(session, record_audit_event(AuditEventInput(
            actor_account_id=payload.requested_by_account_id, action="pi.customer.bound",
            object_type="business_pi", object_id=record.id,
            before={key: old_customer.get(key) for key in identity_fields},
            after={key: clean_pi_payload["customer"].get(key) for key in identity_fields},
            metadata={"source": "customer_profile_read"},
        ), now=timestamp.isoformat()), record_id=new_compact_id("audit"))
    with measure_pi_save_stage("image_links"):
        _link_pi_image_versions(
            session,
            pi_id=record.id,
            pi_payload=clean_pi_payload,
        )
    with measure_pi_save_stage("order_feed"):
        record_order_change_best_effort(
            session,
            pi_id=record.id,
            order_no=payload.pi.order_no,
            previous_order_no=previous_order_no,
            pi_created_at=_feed_datetime(record.created_at),
            occurred_at=_feed_datetime(timestamp),
        )
    if return_record:
        return record
    with measure_pi_save_stage("detail"):
        return _pi_record_detail(record)


def _link_pi_image_versions(
    session: Session,
    *,
    pi_id: str,
    pi_payload: dict[str, Any],
) -> None:
    for line in _payload_source_lines(pi_payload):
        line_id = _payload_text(line, "line_id", "lineId", "id")
        if not line_id:
            continue
        for storage_path in _pi_line_image_paths(line):
            storage_object = session.scalar(
                select(StorageObjectRecord).where(
                    StorageObjectRecord.storage_path == storage_path,
                    StorageObjectRecord.active_version_id.is_not(None),
                )
            )
            if storage_object is None or storage_object.active_version_id is None:
                continue
            version = session.get(StorageFileVersionRecord, storage_object.active_version_id)
            if version is None or version.status != "confirmed":
                continue
            link_version(
                session,
                version_id=version.id,
                owner=FileOwner(
                    object_type="pi_line",
                    object_id=f"{pi_id}:{line_id}",
                    role="image",
                    link_key=f"path:{hashlib.sha256(storage_path.encode('utf-8')).hexdigest()}",
                ),
            )


def _remember_pi_customer_quote_prices(
    pi: BusinessPiInput,
    *,
    workflow_run_id: str,
    session_factory: sessionmaker[Session],
    updated_at: str,
    verified_quote_customer: str | None = None,
) -> None:
    code = _text(verified_quote_customer) or _text(pi.customer.muledger_customer_id)
    customer_key = (
        code
        or _text(pi.customer.customer_key)
        or _text(pi.customer.name)
        or _text(pi.order_no)
    )
    if not customer_key:
        return
    currency = _text(pi.currency) or "USD"
    from ..accounts.models import BusinessOwnership

    with session_scope(session_factory) as session:
        source = session.get(BusinessOwnership, ("business_pi_records", workflow_run_id), with_for_update=True)
        if source and (not code or customer_key.startswith("local:")):
            return
        for line in pi.lines:
            if line.enabled is False:
                continue
            product_id = _text(line.product_id)
            if not product_id or session.get(Product, product_id) is None:
                continue
            pi_line_id = _text(line.line_id) or _fallback_pi_line_id(
                workflow_run_id=workflow_run_id,
                order_no=pi.order_no,
                sequence=line.sequence,
            )
            if source:
                pi_line_id = customer_quote_line_key(workflow_run_id, pi_line_id, product_id, customer_key)
            quote = upsert_product_customer_quote_price(
                session,
                product_id=product_id,
                customer_key=customer_key,
                pi_line_id=pi_line_id,
                unit_price=line.unit_price,
                currency=currency,
                updated_at=updated_at,
            )
            if quote and source and not session.info.get("staff"):
                key = ("product_customer_quote_prices", quote.id)
                if not session.get(BusinessOwnership, key):
                    session.add(BusinessOwnership(kind=key[0], object_id=key[1], owner_id=source.owner_id))


def _fallback_pi_line_id(*, workflow_run_id: str, order_no: str, sequence: int) -> str:
    base = _text(workflow_run_id) or _text(order_no) or "pi"
    return f"{base}-line-{sequence}"


def list_pi_records(
    *,
    session_factory: sessionmaker[Session],
    limit: int = 100,
    query: str | None = None,
    statuses: list[str] | None = None,
) -> BusinessPiRecordListResult:
    normalized_limit = max(1, min(limit, 500))
    with session_factory() as session:
        records = _ordered_pi_records(
            session,
            limit=None if _pi_filters_active(query=query, statuses=statuses) else normalized_limit,
        )
        status_map = _derive_pi_record_statuses_for_list(records, session=session)
        filtered = [
            row
            for row in records
            if _pi_record_matches_filters(
                row,
                status=status_map.get(row.id, row.status),
                query=query,
                statuses=statuses,
            )
        ][:normalized_limit]
        return BusinessPiRecordListResult(
            records=[
                _pi_record_summary(row, status=status_map.get(row.id, row.status))
                for row in filtered
            ]
        )


def list_pi_record_page(
    *,
    session_factory: sessionmaker[Session],
    limit: int = 50,
    cursor: str | None = None,
    query: str | None = None,
    statuses: list[str] | None = None,
) -> BusinessPiRecordCursorPage:
    normalized_limit = max(1, min(int(limit), 100))
    with session_factory() as session:
        return _pi_directory(session, limit=normalized_limit, cursor=cursor, query=query, statuses=statuses)


def get_pi_record_summary(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    statuses: list[str] | None = None,
) -> BusinessPiRecordListSummary:
    with session_factory() as session:
        return _pi_directory(session, limit=0, cursor=None, query=query, statuses=statuses).summary


def _pi_directory(
    session: Session, *, limit: int, cursor: str | None, query: str | None, statuses: list[str] | None,
) -> BusinessPiRecordCursorPage:
    from .pi_directory import directory_page

    counts, page, more = directory_page(
        session, limit=limit, boundary=_pi_directory_boundary(session, cursor),
        query=query, statuses=_status_filter_set(statuses), matches=_pi_record_matches_filters,
    )
    items = [_pi_record_summary(record, status=status) for record, status in page]
    return BusinessPiRecordCursorPage(
        items=items, hasMore=more,
        nextCursor=encode_cursor({"pi_id": items[-1].pi_id, "created_at": items[-1].created_at}) if more else None,
        summary=BusinessPiRecordListSummary(total=sum(counts.values()), status_counts=dict(counts)),
    )


def _pi_directory_boundary(session: Session, cursor: str | None) -> tuple[datetime, str] | None:
    fields = decode_cursor(cursor)
    pi_id = fields.get("pi_id", "").strip()
    if not pi_id:
        return None
    try:
        created = datetime.fromisoformat(fields.get("created_at", ""))
        if created.tzinfo is None:
            return created, pi_id
    except ValueError:
        pass
    # Older cursors identify only the last record.
    created = session.scalar(select(BusinessPiRecord.created_at).where(BusinessPiRecord.id == pi_id))
    return (created, pi_id) if created is not None else None


def pi_matching_order_no(session: Session, order_no: str | None) -> BusinessPiRecord | None:
    normalized = _normalized_order_no(order_no or "")
    if not normalized:
        return None
    return session.scalar(
        select(BusinessPiRecord)
        .options(load_only(BusinessPiRecord.id, BusinessPiRecord.order_no))
        .where(func.upper(BusinessPiRecord.order_no) == normalized)
        .order_by(desc(BusinessPiRecord.updated_at), desc(BusinessPiRecord.id))
        .limit(1)
    )


def get_pi_record_identity(
    *,
    session_factory: sessionmaker[Session],
    pi_id: str | None = None,
    order_no: str | None = None,
) -> BusinessPiRecordIdentity:
    normalized_pi_id = _text(pi_id)
    with session_factory() as session:
        record = pi_matching_order_no(session, order_no)
        if record is None and normalized_pi_id:
            record = session.get(BusinessPiRecord, normalized_pi_id, options=[load_only(BusinessPiRecord.id, BusinessPiRecord.order_no)])
        if record is not None:
            return BusinessPiRecordIdentity(pi_id=record.id, order_no=record.order_no, exists=True)
    return BusinessPiRecordIdentity(
        pi_id=normalized_pi_id,
        order_no=(order_no or "").strip() if not normalized_pi_id else "",
        exists=False,
    )


def _ordered_pi_records(session: Session, *, limit: int | None) -> list[BusinessPiRecord]:
    statement = select(BusinessPiRecord).order_by(
        desc(BusinessPiRecord.created_at), desc(BusinessPiRecord.id)
    )
    if limit is not None:
        statement = statement.limit(min(500, max(1, int(limit))))
    return list(session.scalars(statement).all())


def _pi_filters_active(*, query: str | None, statuses: list[str] | None) -> bool:
    return bool(_normalize_search_text(query) or _status_filter_set(statuses))


def _normalize_search_text(value: object) -> str:
    return str(value or "").strip().casefold()


def _status_filter_set(statuses: list[str] | None) -> set[str]:
    return {_text(status) for status in statuses or [] if _text(status)}


def _pi_record_matches_filters(
    record: BusinessPiRecord,
    *,
    status: str,
    query: str | None,
    statuses: list[str] | None,
) -> bool:
    status_filters = _status_filter_set(statuses)
    if status_filters and status not in status_filters:
        return False
    tokens = _normalize_search_text(query).split()
    if not tokens:
        return True
    search_text = _normalize_search_text(
        "\n".join(
            [
                record.order_no,
                record.customer_name or "",
                record.purchase_contract_no or "",
                record.remark or "",
                status,
            ]
        )
    )
    return all(token in search_text for token in tokens)


def list_recent_pi_product_images(
    product_id: str | None,
    item_no: str | None,
    page: int,
    page_size: int,
    *,
    session_factory: sessionmaker[Session],
    customer_id: str = "",
    muledger_customer_id: str = "",
) -> BusinessPiProductImagesResult:
    from mu_contract_api.modules.real_flow.image_history import customer_identity, matches_customer, shipment_image_groups
    normalized_product_id = _normalized_match_text(product_id or "")
    normalized_item_no = _normalized_match_text(item_no or "")
    normalized_page = max(1, int(page or 1))
    normalized_page_size = max(1, min(int(page_size or 10), 50))
    if not normalized_product_id and not normalized_item_no:
        return BusinessPiProductImagesResult(
            groups=[],
            page=normalized_page,
            page_size=normalized_page_size,
            has_more=False,
            total_pi_count=0,
        )

    matched_groups: list[BusinessPiProductImageGroup] = []
    with session_factory() as session:
        identity = customer_identity(session, customer_id=customer_id, muledger_customer_id=muledger_customer_id) if customer_id or muledger_customer_id else None
        records = session.scalars(
            select(BusinessPiRecord).order_by(
                desc(BusinessPiRecord.created_at), desc(BusinessPiRecord.updated_at)
            )
        ).all()
        for record in records:
            if identity is not None and not matches_customer(record.pi_payload, identity):
                continue
            images: list[str] = []
            for line in _pi_record_source_lines(record):
                if not _pi_product_image_line_matches(
                    line,
                    normalized_product_id=normalized_product_id,
                    normalized_item_no=normalized_item_no,
                ):
                    continue
                images.extend(_pi_line_image_paths(line))
            image_paths = _unique_texts_for_pi(images)
            if not image_paths:
                continue
            matched_groups.append(
                BusinessPiProductImageGroup(
                    pi_id=record.id,
                    order_no=record.order_no,
                    created_at=record.created_at.isoformat(),
                    images=[
                        BusinessPiProductImage(path=path, url=_business_pi_product_image_url(path))
                        for path in image_paths
                    ],
                )
            )

        for group in shipment_image_groups(session, product_id=(product_id or "").strip(), item_no=(item_no or "").strip(), identity=identity):
            paths = list(dict.fromkeys(group.pop("image_paths")))
            matched_groups.append(BusinessPiProductImageGroup(**group,
                images=[BusinessPiProductImage(path=path, url=_business_pi_product_image_url(path)) for path in paths]))

    # Immutable business dates, with deterministic identity tie-break; upload time
    # never promotes an old order. Normalize timezone suffixes for comparison.
    matched_groups.sort(key=lambda group: (datetime.fromisoformat(group.created_at.replace("Z", "+00:00")).replace(tzinfo=None), group.pi_id), reverse=True)

    total_count = len(matched_groups)
    offset = (normalized_page - 1) * normalized_page_size
    page_groups = matched_groups[offset : offset + normalized_page_size]
    return BusinessPiProductImagesResult(
        groups=page_groups,
        page=normalized_page,
        page_size=normalized_page_size,
        has_more=offset + normalized_page_size < total_count,
        total_pi_count=total_count,
    )


def get_pi_record(
    pi_id: str,
    *,
    session_factory: sessionmaker[Session],
) -> BusinessPiRecordDetail:
    with session_factory() as session:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} was not found")
        if session.info.get("staff"):
            # The saved document remains accessible even when the current Ledger buyer is private.
            return _pi_record_detail(record)
        result = _pi_record_detail(record, session=session)
        original = deepcopy(record.pi_payload)
    from mu_contract_api.modules.customers.mark_projections import pi_payload
    projected=pi_payload(result.pi, pi_id=pi_id, session_factory=session_factory)
    return result.model_copy(update={"pi":projected,"save_baseline":_pi_save_baseline(original,projected)})


def update_pi_record_directory_fields(
    pi_id: str,
    payload: BusinessPiRecordDirectoryFieldsUpdate,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
) -> BusinessPiRecordDetail:
    timestamp = now or datetime.now()
    with session_scope(session_factory) as session:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} was not found")
        if "purchase_contract_no" in payload.model_fields_set:
            record.purchase_contract_no = _nullable_text(payload.purchase_contract_no)
        if "remark" in payload.model_fields_set:
            record.remark = _nullable_text(payload.remark)
        record.updated_at = timestamp
        session.flush()
        return _pi_record_detail(record, session=session)


def refresh_pi_line_product_source(
    pi_id: str,
    line_id: str,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
) -> BusinessPiLineProductSourceRefreshResult:
    timestamp = now or datetime.now()
    normalized_line_id = _text(line_id)
    if not normalized_line_id:
        raise LookupError("PI 行不存在")
    with session_scope(session_factory) as session:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} was not found")
        current_payload = deepcopy(record.pi_payload if isinstance(record.pi_payload, dict) else {})
        line = _find_pi_payload_line_by_id(current_payload, normalized_line_id)
        if line is None:
            raise LookupError(f"PI 行不存在：{normalized_line_id}")
        locked_payload = _pi_payload_with_line_locks(record, current_payload, session=session)
        locked_line = _find_pi_payload_line_by_id(locked_payload, normalized_line_id)
        if isinstance(locked_line, dict) and locked_line.get("locked") is True:
            raise BusinessPiValidationError(PI_LINE_LOCK_ERROR)
        product_id = _line_product_id(line)
        if not product_id:
            raise BusinessPiValidationError(
                f"PI 行 {normalized_line_id} 没有关联产品库产品，不能刷新"
            )
        try:
            source = get_current_product_catalog_entry(session=session, product_id=product_id)
        except LookupError as exc:
            raise BusinessPiValidationError(str(exc)) from exc
        except ValueError as exc:
            raise BusinessPiValidationError(str(exc)) from exc

        _apply_pi_line_product_source(line, source)
        _recalculate_pi_line_totals(line)
        clean_payload = BusinessPiDraftInput.model_validate(current_payload).model_dump(mode="json")
        clean_payload = _pi_payload_without_line_lock_fields(clean_payload)
        draft = BusinessPiDraftInput.model_validate(clean_payload)
        snapshot = compute_pi_snapshot_for_record(draft)
        record.pi_payload = clean_payload
        record.snapshot = snapshot
        record.total_amount = str(snapshot["total_amount"])
        record.updated_at = timestamp
        session.flush()
        return BusinessPiLineProductSourceRefreshResult(
            record=_pi_record_detail(record, session=session),
            refreshed_fields=PI_PRODUCT_SOURCE_REFRESH_FIELDS,
        )


def attach_pi_line_images(
    pi_id: str,
    line_id: str,
    payload: BusinessPiLineImagesAttachRequest,
    *,
    session_factory: sessionmaker[Session],
    now: datetime | None = None,
) -> BusinessPiLineImagesAttachResult:
    normalized_line_id = _text(line_id)
    if not normalized_line_id:
        raise LookupError("PI 行不存在")
    timestamp = now or datetime.now()

    with session_scope(session_factory) as session:
        return attach_pi_line_images_in_session(
            session,
            pi_id=pi_id,
            line_id=normalized_line_id,
            storage_paths=payload.storage_paths,
            now=timestamp,
        )


def attach_pi_line_images_in_session(
    session: Session,
    *,
    pi_id: str,
    line_id: str,
    storage_paths: list[str],
    now: datetime,
) -> BusinessPiLineImagesAttachResult:
    record = session.scalar(
        select(BusinessPiRecord).where(BusinessPiRecord.id == pi_id).with_for_update()
    )
    if record is None:
        raise LookupError(f"PI {pi_id} was not found")
    current_payload = deepcopy(record.pi_payload if isinstance(record.pi_payload, dict) else {})
    line = _find_pi_payload_line_by_id(current_payload, line_id)
    if line is None:
        raise LookupError(f"PI 行不存在：{line_id}")
    locked_payload = _pi_payload_with_line_locks(record, current_payload, session=session)
    locked_line = _find_pi_payload_line_by_id(locked_payload, line_id)
    if isinstance(locked_line, dict) and locked_line.get("locked") is True:
        raise BusinessPiValidationError(PI_LINE_LOCK_ERROR)

    if session.info.get("staff"):
        from ..accounts.attachment_access import check_upload_target
        from ..file_storage.models import StorageObjectLinkRecord as Link
        from fastapi import HTTPException
        target = f"{pi_id}:{line_id}"
        check_upload_target(session,"pi_image","pi_line",target,"image")
        for path in storage_paths:
            active = get_active_version_by_storage_path(session,path)
            if not active or not session.scalar(select(Link.id).where(
                Link.owner_type=="pi_line",Link.owner_id==target,Link.role=="image",
                Link.version_id==active.version.id,Link.storage_object_id==active.object.id,Link.deleted_at.is_(None)
            )):
                raise HTTPException(403,"图片未绑定至当前 PI 明细")
        session.info["authorized_pi_lines"]={target}
    storage_paths = _validated_pi_image_asset_paths(storage_paths, session=session)
    current_paths = [_text(path) for path in line.get("image_paths", []) if _text(path)]
    next_paths = list(current_paths)
    for storage_path in storage_paths:
        if storage_path not in next_paths:
            next_paths.append(storage_path)
    if next_paths != current_paths:
        line["image_paths"] = next_paths
        clean_payload = BusinessPiDraftInput.model_validate(current_payload).model_dump(mode="json")
        clean_payload = _pi_payload_without_line_lock_fields(clean_payload)
        draft = BusinessPiDraftInput.model_validate(clean_payload)
        snapshot = compute_pi_snapshot_for_record(draft)
        record.pi_payload = clean_payload
        record.snapshot = snapshot
        record.total_amount = str(snapshot["total_amount"])
        record.updated_at = now
        session.flush()

    _link_pi_image_versions(session, pi_id=record.id, pi_payload=record.pi_payload)
    return BusinessPiLineImagesAttachResult(
        pi_id=record.id,
        line_id=line_id,
        image_paths=next_paths,
        updated_at=record.updated_at.isoformat(),
        generated_files_stale=_pi_generated_files_stale(record),
    )


def _validated_pi_image_asset_paths(
    storage_paths: list[str],
    *,
    session: Session,
) -> list[str]:
    normalized_paths: list[str] = []
    for storage_path in storage_paths:
        try:
            normalized = normalize_storage_path(_text(storage_path))
        except ValueError as exc:
            raise BusinessPiValidationError("不是有效的 PI 图片路径") from exc
        if not normalized.startswith(f"{ATTACHMENT_ASSET_ROOT}/"):
            raise BusinessPiValidationError("不是有效的 PI 图片路径")
        if get_active_version_by_storage_path(session, normalized) is None:
            raise BusinessPiValidationError(f"图片文件不存在：{normalized}")
        if normalized not in normalized_paths:
            normalized_paths.append(normalized)
    return normalized_paths


def get_pi_record_file(
    pi_id: str,
    kind: Literal["pdf", "xlsx"],
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
) -> BusinessGeneratedFile:
    with session_factory() as session:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} was not found")
        from ..accounts.files import permitted_pi_files
        file_payload = _current_pi_file(permitted_pi_files(session, record), kind)
        if file_payload is None:
            raise LookupError(f"PI {record.order_no} 尚未生成 {kind.upper()}")
        storage_path = str(file_payload.get("storage_path") or "")
        version_id = getattr(record, f"current_{kind}_version_id") or str(
            file_payload.get("version_id") or ""
        )
        storage_object_id = getattr(record, f"current_{kind}_storage_object_id") or str(
            file_payload.get("storage_object_id") or ""
        )
        if session.info.get("staff") and (storage_object_id or version_id):
            from ..file_storage.models import StorageObjectLinkRecord as Link
            from fastapi import HTTPException
            if not file_service or not version_id or not storage_object_id or not session.scalar(
                select(Link.id).where(Link.storage_object_id==storage_object_id,Link.version_id==version_id,
                Link.deleted_at.is_(None),Link.owner_type=="business_pi",Link.owner_id==record.id,Link.role==kind)):
                raise HTTPException(403,"PI 文件归属不匹配")
        if file_service is not None and version_id:
            with file_service.open_verified(session, version_id) as source:
                content = source.read()
        else:
            try:
                content = storage.read_file(storage_path)
            except FileNotFoundError as exc:
                raise LookupError(f"PI {kind.upper()} 文件不存在：{storage_path}") from exc
    return BusinessGeneratedFile(
        file_name=str(file_payload.get("file_name") or storage_path.rsplit("/", 1)[-1]),
        storage_path=storage_path,
        mime_type=str(file_payload.get("mime_type") or PI_FILE_MIME_TYPES[kind]),
        file_size=int(file_payload.get("file_size") or len(content)),
        file_hash=str(file_payload.get("file_hash") or hashlib.sha256(content).hexdigest()),
        storage_object_id=storage_object_id or None,
        version_id=version_id or None,
        content_base64=base64.b64encode(content).decode("ascii"),
    )


def get_pi_record_pdf(
    pi_id: str,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
) -> BusinessGeneratedFile:
    return get_pi_record_file(
        pi_id,
        "pdf",
        session_factory=session_factory,
        storage=storage,
        file_service=file_service,
    )


def delete_pi_record(
    pi_id: str,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService | None = None,
    requested_by_account_id: str | None = None,
    recovery_days: int = 30,
) -> BusinessPiRecordDeleteResult:
    with session_scope(session_factory) as session:
        record = session.get(BusinessPiRecord, pi_id)
        if record is None:
            raise LookupError(f"PI {pi_id} was not found")
        if session.info.get("staff"):
            from fastapi import HTTPException

            from ..accounts.customer_workflow import may_handle
            from ..accounts.models import BusinessOwnership
            owner = session.get(BusinessOwnership, ("business_pi_records",pi_id), with_for_update=True)
            if not may_handle(session, owner):
                raise HTTPException(403,"无权删除该 PI")
            from ..accounts.files import permitted_pi_files

            if len(permitted_pi_files(session, record)) != len(record.generated_files or []):
                raise HTTPException(403, "该 PI 含无权处理的历史客户文件")
            requested_by_account_id = session.info["actor_id"]
            session.info["deleting_pi"] = pi_id
        workflow_run = session.get(BusinessWorkflowRun, pi_id)
        generated_files = [
            *(record.generated_files or []),
            *(workflow_run.generated_files or [] if workflow_run is not None else []),
        ]
        ledger_version_ids = {
            str(file_payload.get("version_id") or "").strip()
            for file_payload in generated_files
            if str(file_payload.get("version_id") or "").strip()
        }
        soft_delete_matching_links(
            session,
            version_ids=ledger_version_ids,
            owner_type="business_pi",
            owner_id=pi_id,
            roles={"pdf", "xlsx"},
            now=datetime.now(UTC),
            recovery_days=recovery_days,
        )
        legacy_files = [
            file_payload
            for file_payload in generated_files
            if not str(file_payload.get("version_id") or "").strip()
        ]
        deleted_files = len(ledger_version_ids)
        if storage is not None and legacy_files:
            deleted_files += _delete_generated_files(
                storage=storage,
                generated_files=legacy_files,
                requested_by_account_id=requested_by_account_id,
            )
        if workflow_run is not None:
            session.delete(workflow_run)
        record_deactivation_best_effort(
            session,
            pi_id=record.id,
            reason="PI_DELETED",
            occurred_at=datetime.now(UTC),
        )
        session.delete(record)
    return BusinessPiRecordDeleteResult(deleted=True, pi_id=pi_id, deleted_files=deleted_files)


def set_pi_record_status(
    pi_id: str,
    status: str,
    *,
    session: Session,
) -> None:
    record = session.get(BusinessPiRecord, pi_id)
    if record is None:
        return
    record.status = status
    record.updated_at = datetime.now()


def derive_and_set_pi_record_status(
    pi_id: str,
    *,
    session: Session,
) -> str | None:
    return derive_and_store_pi_status(session, pi_id)


def source_pi_line_key_for_purchase_line(
    *,
    source_line: dict[str, Any],
    source_index: int,
) -> str:
    return _source_line_stable_key(source_line, source_index)


def compute_pi_snapshot_for_record(pi) -> dict[str, Any]:
    from mu_contract_api.modules.real_flow.renderers import compute_pi_snapshot

    return compute_pi_snapshot(pi)


def _pi_record_summary(
    record: BusinessPiRecord,
    *,
    session: Session | None = None,
    status: str | None = None,
) -> BusinessPiRecordSummary:
    return BusinessPiRecordSummary(
        pi_id=record.id,
        order_no=record.order_no,
        customer_name=record.customer_name,
        status=status
        if status is not None
        else (
            _derive_pi_record_status(record, session=session)
            if session is not None
            else record.status
        ),
        total_amount=record.total_amount,
        total_volume=_pi_record_total_volume(record),
        purchase_contract_no=_text(getattr(record, "purchase_contract_no", None)),
        remark=_text(getattr(record, "remark", None)),
        price_changed_since_generation=bool(record.price_changed_since_generation),
        created_at=record.created_at.isoformat(),
        updated_at=record.updated_at.isoformat(),
    )


def _pi_record_total_volume(record: BusinessPiRecord) -> str:
    """Read the persisted PI total, with a safe calculation for legacy rows."""

    snapshot = record.snapshot if isinstance(record.snapshot, dict) else {}
    raw_volume = snapshot.get("total_volume")
    if raw_volume is not None:
        try:
            parsed_volume = Decimal(str(raw_volume).strip())
            if parsed_volume.is_finite() and parsed_volume >= 0:
                return str(raw_volume).strip()
        except (ArithmeticError, TypeError, ValueError):
            pass

    try:
        payload = BusinessPiDraftInput.model_validate(record.pi_payload or {})
        return format(compute_pi_totals(payload).volume.normalize(), "f")
    except (
        ArithmeticError,
        BusinessPiValidationError,
        TypeError,
        ValidationError,
        ValueError,
    ) as exc:
        logger.warning(
            "Unable to calculate legacy PI directory volume",
            extra={"pi_id": record.id, "error_type": type(exc).__name__},
        )
        return "0"


def _pi_record_detail(
    record: BusinessPiRecord, *, session: Session | None = None
) -> BusinessPiRecordDetail:
    pi_payload = _pi_payload_without_line_lock_fields(
        record.pi_payload if isinstance(record.pi_payload, dict) else {}
    )
    pi_payload = _pi_payload_with_deleted_product_warnings(pi_payload)
    if session is not None:
        pi_payload = _pi_payload_with_current_product_fields(pi_payload, session=session)
        pi_payload = _pi_payload_with_line_locks(record, pi_payload, session=session)
    from sqlalchemy.orm import object_session

    from ..accounts.files import permitted_pi_files

    db = session or object_session(record)
    snapshot = record.snapshot
    staff = db is not None and db.info.get("staff")
    if staff and isinstance(snapshot, dict) and isinstance(snapshot.get("customer"), dict):
        # Rendered copies may describe an older binding. Never expose a second master via snapshot.
        snapshot = {**snapshot, "customer": {
            key: value for key, value in snapshot["customer"].items() if key != "profile_snapshot"
        }}
    buyer = pi_payload.get("customer") or {}
    frozen = buyer.get("profile_snapshot")
    if staff and frozen is not None:
        # Access to the document does not grant access to unselected master data.
        scope = db.info.get("quote_scope")
        code = buyer.get("muledger_customer_id")
        if not (scope and code and isinstance(frozen, dict)
                and frozen.get("muledger_customer_id") == code
                and buyer.get("profile_read_id") and frozen.get("read_id") == buyer["profile_read_id"]
                and code in scope.ids):
            buyer.pop("profile_snapshot", None)

    return BusinessPiRecordDetail(
        **_pi_record_summary(record, session=session).model_dump(mode="json"),
        pi=pi_payload,
        save_baseline=_pi_save_baseline(record.pi_payload, pi_payload),
        snapshot=snapshot,
        generated_files=permitted_pi_files(db, record),
        generated_files_stale=_pi_generated_files_stale(record),
        price_modified_after_handoff=bool(
            (record.snapshot or {}).get("price_modified_after_handoff")
        ),
    )


def _canonical_pi_save_payload(payload: dict) -> dict:
    normalized = BusinessPiDraftInput.model_validate(payload).model_dump(mode="json")
    normalized["customer"].pop("mark_sync", None)
    normalized["customer"].pop("profile_snapshot", None)  # server-managed binding evidence
    for line in normalized["lines"]:
        for key in PI_LINE_LOCK_FIELDS:
            line.pop(key, None)
    return normalized


def _pi_payload_delta(before: dict, after: dict) -> dict:
    fields = {key: value for key, value in after.items()
              if key not in {"lines", "customer"} and before.get(key) != value}
    customer = {key: value for key, value in after["customer"].items() if before["customer"].get(key) != value}
    old_lines = {line.get("line_id"): line for line in before["lines"]}
    lines = [{"line_id": line["line_id"], "fields": {
        key: value for key, value in line.items()
        if key != "line_id" and old_lines.get(line["line_id"], {}).get(key) != value
    }} for line in after["lines"]]
    return {"fields": fields, "customer": customer, "lines": [line for line in lines if line["fields"]]}


def _pi_save_baseline(raw: dict, displayed: dict) -> dict | None:
    try:
        persisted = _canonical_pi_save_payload(raw)
        projection = _canonical_pi_save_payload(displayed)
    except (ValidationError, TypeError, ValueError):
        return None
    ids = [line.get("line_id") for line in persisted["lines"]]
    if not all(ids) or len(set(ids)) != len(ids):
        return None
    defaults = _canonical_pi_save_payload({"customer": {"name": ""}, "lines": [{"sequence": 1}]})
    line_defaults = defaults.pop("lines")[0]
    customer_defaults = defaults.pop("customer")
    return {"schema": 1, "defaults": {"fields": defaults, "customer": customer_defaults, "line": line_defaults},
            "persisted": _pi_payload_delta(projection, persisted)}


def patch_pi_record(pi_id: str, payload, *, session_factory, now: datetime | None = None) -> dict:
    from mu_contract_api.modules.real_flow.schemas import BusinessPiDraftLineInput
    allowed_header = set(BusinessPiDraftInput.model_fields) - {"lines", "customer", "order_no"}
    allowed_customer = {"name", "address", "phone", "consignee", "mark"}
    allowed_line = set(BusinessPiDraftLineInput.model_fields) - set(PI_LINE_LOCK_FIELDS) - {
        "sequence", "line_id", "product_id", "enabled", "source_product_deleted", "source_product_deleted_message",
    }
    if set(payload.fields) - allowed_header or set(payload.customer) - allowed_customer:
        raise BusinessPiValidationError("PI 补丁包含未知字段或身份变更，请使用完整保存")
    ids = [line.line_id for line in payload.lines]
    if len(set(ids)) != len(ids) or any(set(line.fields) - allowed_line for line in payload.lines):
        raise BusinessPiValidationError("PI 补丁包含重复行、未知字段或结构变更")
    with session_factory() as session:
        try:
            record = session.scalar(select(BusinessPiRecord).where(BusinessPiRecord.id == pi_id)
                .with_for_update().execution_options(populate_existing=True))
            if record is None:
                raise LookupError("PI 不存在，请重新打开")
            if record.updated_at.isoformat() != payload.expected_source_updated_at:
                raise BusinessPiConflictError("PI 已被其他页面修改，请重新打开后保存")
            before = _canonical_pi_save_payload(record.pi_payload)
            target = deepcopy(before)
            target.update(payload.fields)
            target["customer"].update(payload.customer)
            lines = {line.get("line_id"): line for line in target["lines"]}
            if not all(lines) or len(lines) != len(target["lines"]) or any(line_id not in lines for line_id in ids):
                raise BusinessPiValidationError("PI 行身份不完整或已改变，请重新打开")
            for line in payload.lines:
                lines[line.line_id].update(line.fields)
            try:
                pi = BusinessPiDraftInput.model_validate(target)
            except ValidationError as exc:
                raise BusinessPiValidationError("PI 修改值无效，请检查数量、金额和字段格式") from exc
            request = BusinessPiRecordSaveRequest(pi_id=pi_id, pi=pi,
                status=payload.status if payload.status is not None else record.status,
                expected_source_updated_at=payload.expected_source_updated_at,
                requested_by_account_id=payload.requested_by_account_id)
            updated = _save_pi_record_in_session(request, session=session, timestamp=now or datetime.now(),
                computed_snapshot=compute_pi_snapshot_for_record(pi), generated_files=[], return_record=True)
            after = _canonical_pi_save_payload(updated.pi_payload)
            accepted = _pi_payload_delta(before, after)
            # A value may normalize back to its previous value. Still acknowledge every
            # requested field, so the client never treats an unaccepted spelling as saved.
            accepted["fields"].update({key: after[key] for key in payload.fields})
            accepted["customer"].update({key: after["customer"][key] for key in payload.customer})
            after_lines = {line["line_id"]: line for line in after["lines"]}
            accepted_lines = {line["line_id"]: line for line in accepted["lines"]}
            for change in payload.lines:
                item = accepted_lines.setdefault(change.line_id, {"line_id": change.line_id, "fields": {}})
                item["fields"].update({key: after_lines[change.line_id][key] for key in change.fields})
            accepted["lines"] = list(accepted_lines.values())
            result = {**_pi_record_summary(updated, session=session).model_dump(mode="json"),
                "kind": "delta", "accepted": accepted,
                "generated_files_stale": _pi_generated_files_stale(updated),
                "price_modified_after_handoff": bool((updated.snapshot or {}).get("price_modified_after_handoff"))}
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise


def get_pi_generation_result(session: Session, *, task: dict[str, Any]) -> dict[str, Any]:
    """Public read-only completion result, fenced by the PI's current file IDs.

    This skips product/price/line-lock detail hydration. It never opens file
    replicas or changes the saved draft, publication or task.
    """
    pi_id = task["object_id"]
    result = {"pi_id": pi_id, "task_id": task["task_id"], "state": "unavailable"}
    record = session.get(BusinessPiRecord, pi_id)
    if record is None:
        return result
    from ..accounts.files import permitted_pi_files
    available = permitted_pi_files(session, record)
    files = []
    for kind in ("pdf", "xlsx"):
        metadata = _current_pi_file(available, kind)
        task_file = next((item for item in task.get("files", []) if item.get("output_kind") == kind), None)
        if (not metadata or not task_file or task_file.get("status") != "succeeded"
            or task_file.get("downloadable") is not True
            or not metadata.get("version_id") or not metadata.get("storage_object_id")
            or metadata["version_id"] != task_file.get("version_id")
            or metadata["storage_object_id"] != task_file.get("storage_object_id")
            or metadata["version_id"] != getattr(record, f"current_{kind}_version_id")
            or metadata["storage_object_id"] != getattr(record, f"current_{kind}_storage_object_id")):
            return {**result, "state": "superseded"}
        files.append(BusinessGeneratedFile.model_validate(metadata).model_dump(mode="json", exclude={"content_base64"}))
    return {
        **result, "state": "current", "updated_at": record.updated_at.isoformat(),
        "generated_files": files, "generated_files_stale": _pi_generated_files_stale(record),
        "price_modified_after_handoff": bool((record.snapshot or {}).get("price_modified_after_handoff")),
        "price_changed_since_generation": bool(record.price_changed_since_generation),
    }


def _pi_generated_files_stale(record: BusinessPiRecord) -> bool:
    source_hashes = {
        str(file_payload.get("source_content_hash") or "").strip()
        for file_payload in (record.generated_files or [])
        if isinstance(file_payload, dict)
        and str(file_payload.get("source_content_hash") or "").strip()
    }
    if not source_hashes:
        return False
    pi_payload = record.pi_payload if isinstance(record.pi_payload, dict) else {}
    current_hash = _pi_source_content_hash(pi_payload)
    if source_hashes == {current_hash}:
        return False
    from .pi_print_identity import fingerprint, printed_baseline

    baseline = printed_baseline(record, record.generated_files)
    return not baseline or baseline != fingerprint(pi_payload)


def _pi_payload_with_deleted_product_warnings(pi_payload: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(pi_payload if isinstance(pi_payload, dict) else {})
    for lines in _pi_payload_line_groups(payload):
        for line in lines:
            if isinstance(line, dict) and line.get("source_product_deleted") is True:
                line["source_product_deleted_message"] = PI_DELETED_PRODUCT_MESSAGE
    return payload


def _pi_payload_without_line_lock_fields(pi_payload: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(pi_payload if isinstance(pi_payload, dict) else {})
    customer = payload.get("customer")
    if isinstance(customer, dict):
        for key in ("profile_read_id", "profile_snapshot"):
            if customer.get(key) is None:
                customer.pop(key, None)
    for lines in _pi_payload_line_groups(payload):
        for line in lines:
            if not isinstance(line, dict):
                continue
            for field in PI_LINE_LOCK_FIELDS:
                line.pop(field, None)
    return payload


def _ensure_locked_pi_lines_unchanged(
    record: BusinessPiRecord,
    next_pi_payload: dict[str, Any],
    *,
    session: Session,
) -> list[PiLinePriceChange]:
    current_payload = _pi_payload_with_current_product_fields(
        record.pi_payload if isinstance(record.pi_payload, dict) else {},
        session=session,
    )
    locked_payload = _pi_payload_with_line_locks(record, current_payload, session=session)
    locked_lines = [
        (index, line)
        for index, line in enumerate(_payload_source_lines(locked_payload))
        if isinstance(line, dict) and line.get("locked") is True
    ]
    if not locked_lines:
        return []

    locked_keys = {_source_line_stable_key(line, index) for index, line in locked_lines}
    _ensure_pi_line_lock_boundaries_unchanged(
        _payload_source_lines(locked_payload),
        _payload_source_lines(next_pi_payload),
        locked_keys=locked_keys,
    )
    comparable_next_payload = _pi_payload_with_current_product_fields(
        next_pi_payload, session=session
    )
    next_lines_by_key = _pi_lines_by_stable_key(comparable_next_payload)
    price_changes: list[PiLinePriceChange] = []
    for source_index, old_line in locked_lines:
        source_key = _source_line_stable_key(old_line, source_index)
        next_line = next_lines_by_key.get(source_key)
        if next_line is None:
            raise BusinessPiValidationError(PI_LINE_LOCK_ERROR)
        if old_line.get("enabled") is not False and next_line.get("enabled") is False:
            raise BusinessPiValidationError(PI_LINE_LOCK_ERROR)
        try:
            price_changes.extend(locked_pi_price_changes([old_line], [next_line]))
        except PiPricePropagationError as exc:
            raise BusinessPiValidationError(str(exc)) from exc
    return price_changes


def _ensure_pi_line_lock_boundaries_unchanged(
    current_lines: list[dict[str, Any]],
    next_lines: list[dict[str, Any]],
    *,
    locked_keys: set[str],
) -> None:
    current_keys = {
        _source_line_stable_key(line, index) for index, line in enumerate(current_lines)
    }
    reached_appended_tail = False
    for index, line in enumerate(next_lines):
        line_key = _source_line_stable_key(line, index)
        if line_key not in current_keys:
            reached_appended_tail = True
        elif reached_appended_tail:
            raise BusinessPiValidationError(PI_LINE_APPEND_ERROR)

    current_segments: dict[str, int] = {}
    segment = 0
    for index, line in enumerate(current_lines):
        line_key = _source_line_stable_key(line, index)
        if line_key in locked_keys:
            segment += 1
            continue
        current_segments[line_key] = segment

    segment = 0
    for index, line in enumerate(next_lines):
        line_key = _source_line_stable_key(line, index)
        if line_key in locked_keys:
            segment += 1
            continue
        current_segment = current_segments.get(line_key)
        if current_segment is not None and current_segment != segment:
            raise BusinessPiValidationError(PI_LINE_LOCK_ERROR)


def _pi_lines_by_stable_key(pi_payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for index, line in enumerate(
        _payload_source_lines(pi_payload if isinstance(pi_payload, dict) else {})
    ):
        if not isinstance(line, dict):
            continue
        key = _source_line_stable_key(line, index)
        if key:
            result[key] = line
    return result


def _pi_payload_with_line_locks(
    record: BusinessPiRecord,
    pi_payload: dict[str, Any],
    *,
    session: Session,
) -> dict[str, Any]:
    payload = deepcopy(pi_payload if isinstance(pi_payload, dict) else {})
    source_keys, source_line_ids, natural_keys = _pi_locked_line_references(record, session=session)
    line_groups = _pi_payload_line_groups(payload)
    locked_line_ids: set[str] = set()
    for lines in line_groups:
        natural_remaining = Counter(natural_keys)
        for index, line in enumerate(lines):
            if not isinstance(line, dict):
                continue
            locked = False
            source_key = _source_line_stable_key(line, index)
            source_line_id = _payload_text(line, "line_id", "lineId", "id")
            if source_key and source_key in source_keys:
                locked = True
            elif source_line_id and source_line_id in source_line_ids:
                locked = True
            else:
                natural_key = _source_line_natural_key(line)
                if natural_key and natural_remaining[natural_key] > 0:
                    natural_remaining[natural_key] -= 1
                    locked = True
            line["locked"] = locked
            line["locked_reason"] = PI_LINE_LOCK_REASON if locked else None
            if locked and source_line_id:
                locked_line_ids.add(source_line_id)
    price_editability = pi_line_price_editability(
        session,
        pi_id=record.id,
        line_ids=locked_line_ids,
    )
    for lines in line_groups:
        for line in lines:
            if not isinstance(line, dict):
                continue
            if line.get("locked") is not True:
                line["price_editable"] = True
                line["price_locked_reason"] = None
                continue
            line_id = _payload_text(line, "line_id", "lineId", "id")
            editability = price_editability.get(line_id)
            line["price_editable"] = bool(editability and editability.editable)
            line["price_locked_reason"] = (
                editability.reason
                if editability is not None
                else "该行缺少稳定的 PI 行关联，不能安全同步价格"
            )
    return payload


def _pi_payload_line_groups(payload: dict[str, Any]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    for key in ("lines", "items"):
        values = payload.get(key)
        if isinstance(values, list):
            groups.append([value for value in values if isinstance(value, dict)])
    source_pi = payload.get("source_pi")
    if isinstance(source_pi, dict):
        groups.extend(_pi_payload_line_groups(source_pi))
    pi = payload.get("pi")
    if isinstance(pi, dict):
        groups.extend(_pi_payload_line_groups(pi))
    return groups


def _pi_locked_line_references(
    record: BusinessPiRecord,
    *,
    session: Session,
) -> tuple[set[str], set[str], list[str]]:
    from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord

    order_ids = session.scalars(
        select(PurchaseOrderRecord.id).where(PurchaseOrderRecord.source_pi_id == record.id)
    ).all()
    if not order_ids:
        return set(), set(), []
    purchase_lines = session.scalars(
        select(PurchaseOrderLineRecord).where(
            PurchaseOrderLineRecord.purchase_order_id.in_(order_ids)
        )
    ).all()
    source_keys: set[str] = set()
    source_line_ids: set[str] = set()
    natural_keys: list[str] = []
    for line in purchase_lines:
        snapshot = line.snapshot if isinstance(getattr(line, "snapshot", None), dict) else {}
        source_key = _payload_text(snapshot, "source_pi_line_key", "pi_line_key", "line_key")
        source_line_id = _payload_text(snapshot, "source_pi_line_id", "line_id", "lineId", "id")
        if source_key:
            source_keys.add(source_key)
        if source_line_id:
            source_line_ids.add(source_line_id)
        if not source_key and not source_line_id:
            natural_key = _purchase_line_natural_key(line)
            if natural_key:
                natural_keys.append(natural_key)
    return source_keys, source_line_ids, natural_keys


def _current_pi_file(
    generated_files: list[dict[str, Any]],
    kind: Literal["pdf", "xlsx"],
) -> dict[str, Any] | None:
    mime_type = PI_FILE_MIME_TYPES[kind]
    for file_payload in generated_files:
        if str(file_payload.get("mime_type") or "").lower() == mime_type:
            return file_payload
    extension = f".{kind}"
    for file_payload in generated_files:
        file_name = str(file_payload.get("file_name") or "").lower()
        if file_name.endswith(extension):
            return file_payload
    return None


def _pi_payload_with_current_product_fields(
    pi_payload: dict[str, Any], *, session: Session
) -> dict[str, Any]:
    payload = deepcopy(pi_payload)
    line_groups = [
        payload.get("lines") if isinstance(payload.get("lines"), list) else [],
        payload.get("items") if isinstance(payload.get("items"), list) else [],
    ]
    product_ids = {
        product_id
        for lines in line_groups
        for line in lines
        if isinstance(line, dict)
        for product_id in [_line_product_id(line)]
        if product_id
    }
    if not product_ids:
        return payload
    products = {
        product.id: product
        for product in session.scalars(
            select(Product).where(Product.id.in_(sorted(product_ids)))
        ).all()
    }
    overrides = {
        override.product_id: override
        for override in session.scalars(
            select(ProductOverride).where(ProductOverride.product_id.in_(sorted(product_ids)))
        ).all()
    }
    for lines in line_groups:
        for line in lines:
            if not isinstance(line, dict):
                continue
            product_id = _line_product_id(line)
            if not product_id:
                continue
            product = products.get(product_id)
            override = overrides.get(product_id)
            display_specification = _product_display_specification(product, override)
            english_specification = _product_english_specification(product, override)
            chinese_specification = _product_chinese_specification(product, override)
            chinese_name = _product_chinese_name(product, override)
            purchase_unit = _product_purchase_unit(product, override)
            english_unit = _product_english_unit(product, override, purchase_unit=purchase_unit)
            if not _text(line.get("display_specification")) and display_specification:
                line["display_specification"] = display_specification
            if not _text(line.get("english_specification")) and english_specification:
                line["english_specification"] = english_specification
            if not _text(line.get("chinese_specification")) and chinese_specification:
                line["chinese_specification"] = chinese_specification
            if not _text(line.get("chinese_name")) and chinese_name:
                line["chinese_name"] = chinese_name
            if not _text(line.get("purchase_unit")) and purchase_unit:
                line["purchase_unit"] = purchase_unit
            if not _text(line.get("english_unit")) and english_unit:
                line["english_unit"] = english_unit
            if not _text(line.get("unit")) and english_unit:
                line["unit"] = english_unit
            if "specification" in line:
                existing_specification = _text(line.get("specification"))
                if (
                    not existing_specification
                    or existing_specification in _line_packing_values(line)
                ) and english_specification:
                    line["specification"] = english_specification
    return payload


def _find_pi_payload_line_by_id(payload: dict[str, Any], line_id: str) -> dict[str, Any] | None:
    normalized_line_id = _text(line_id)
    if not normalized_line_id:
        return None
    for lines in _pi_payload_line_groups(payload):
        for line in lines:
            if not isinstance(line, dict):
                continue
            if _payload_text(line, "line_id", "lineId", "id") == normalized_line_id:
                return line
    return None


def _apply_pi_line_product_source(line: dict[str, Any], source: ProductCatalogEntry) -> None:
    english_specification = _text(source.english_specification)
    display_specification = _text(source.chinese_specification)
    english_packing = _text(source.english_packing)
    purchase_unit = _text(source.purchase_unit) or _text(source.unit)
    english_unit = _text(source.english_unit) or _text(source.unit) or purchase_unit
    product_name = _text(source.display_name)

    line.update(
        {
            "item_no": _text(source.item_no),
            "product_name": product_name,
            "chinese_name": _text(source.chinese_name),
            "product_category": _text(source.category) or _text(source.product_type),
            "specification": english_specification,
            "display_specification": display_specification,
            "english_specification": english_specification,
            "chinese_specification": _text(source.chinese_specification),
            "specification_packing": english_packing,
            "chinese_packing": _text(source.chinese_packing),
            "unit": english_unit,
            "purchase_unit": purchase_unit,
            "english_unit": english_unit,
            "purchase_unit_price": (
                _compact_decimal_text(source.default_purchase_unit_price)
                if source.default_purchase_unit_price is not None
                else None
            ),
            "factory": _text(source.default_factory),
            "outer_capacity": _compact_decimal_text(source.outer_capacity),
            "outer_length": _compact_decimal_text(source.outer_length),
            "outer_width": _compact_decimal_text(source.outer_width),
            "outer_height": _compact_decimal_text(source.outer_height),
            "carton_volume": _fixed_decimal_text(source.outer_volume, Decimal("0.000001")),
            "carton_gross_weight": _compact_decimal_text(source.outer_gross_weight),
            "carton_net_weight": _compact_decimal_text(source.outer_net_weight),
            "moq_remark": _text(source.moq_remark),
            "product_fact_baseline": {
                "productName": product_name,
                "specification": english_specification,
                "englishPacking": english_packing,
                "cartonDimensions": _carton_dimensions_text(source),
                "moqRemark": _text(source.moq_remark),
            },
        }
    )


def _recalculate_pi_line_totals(line: dict[str, Any]) -> None:
    quantity = _line_decimal(line.get("order_quantity"))
    unit_price = _line_decimal(line.get("unit_price"))
    outer_capacity = _line_decimal(line.get("outer_capacity"))
    carton_volume = _line_decimal(line.get("carton_volume"))
    carton_gross_weight = _line_decimal(line.get("carton_gross_weight"))
    carton_net_weight = _line_decimal(line.get("carton_net_weight"))
    packages = Decimal("0")
    if outer_capacity > 0:
        packages = (quantity / outer_capacity).quantize(Decimal("1"), rounding=ROUND_CEILING)
    line["packages"] = packages
    line["amount"] = (quantity * unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    line["volume"] = (packages * carton_volume).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )
    line["gross_weight"] = (packages * carton_gross_weight).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_UP
    )
    line["net_weight"] = (packages * carton_net_weight).quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_UP
    )


def _line_decimal(value: Any) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value).strip())
    except Exception:
        return Decimal("0")


def _compact_decimal_text(value: Any) -> str:
    decimal_value = _line_decimal(value)
    normalized = decimal_value.normalize()
    if normalized == normalized.to_integral():
        return format(normalized.quantize(Decimal("1")), "f")
    return format(normalized, "f")


def _fixed_decimal_text(value: Any, quantizer: Decimal) -> str:
    return format(_line_decimal(value).quantize(quantizer, rounding=ROUND_HALF_UP), "f")


def _carton_dimensions_text(source: ProductCatalogEntry) -> str:
    values = [source.outer_length, source.outer_width, source.outer_height]
    if any(_line_decimal(value) <= 0 for value in values):
        return ""
    return "*".join(_compact_decimal_text(value) for value in values)


def _line_product_id(line: dict[str, Any]) -> str:
    return _text(line.get("product_id") or line.get("productId"))


def _line_packing_values(line: dict[str, Any]) -> set[str]:
    return {
        value
        for value in [
            _text(line.get("englishPacking")),
            _text(line.get("english_packing")),
            _text(line.get("specification_packing")),
            _text(line.get("packing")),
        ]
        if value
    }


def _product_display_specification(
    product: Product | None, override: ProductOverride | None
) -> str:
    return _product_chinese_specification(product, override)


def _product_english_specification(
    product: Product | None, override: ProductOverride | None
) -> str:
    return _text(
        override.english_specification if override is not None else None
    ) or _product_raw_text(product, "ENGSpecification")


def _product_chinese_specification(
    product: Product | None, override: ProductOverride | None
) -> str:
    return (
        _text(override.chinese_specification if override is not None else None)
        or _text(override.display_specification if override is not None else None)
        or _product_raw_text(product, "CHNSpecification")
    )


def _product_chinese_name(product: Product | None, override: ProductOverride | None) -> str:
    return _text(override.chinese_name if override is not None else None) or _text(
        product.chinese_name if product is not None else None
    )


def _product_purchase_unit(product: Product | None, override: ProductOverride | None) -> str:
    return _text(override.purchase_unit if override is not None else None) or _text(
        product.unit if product is not None else None
    )


def _product_english_unit(
    product: Product | None, override: ProductOverride | None, *, purchase_unit: str
) -> str:
    return _text(override.english_unit if override is not None else None) or _text(
        translate_unit_to_english_seed(
            purchase_unit or (product.unit if product is not None else None)
        )
    )


def _product_raw_text(product: Product | None, key: str) -> str:
    if product is None:
        return ""
    raw = product.raw_snapshot or {}
    return _text(raw.get(key))


def _text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.upper() == "NULL" else text


def _nullable_text(value: Any) -> str | None:
    text = _text(value)
    return text or None


def _derive_pi_record_statuses_for_list(
    records: list[BusinessPiRecord],
    *,
    session: Session,
) -> dict[str, str]:
    if not records:
        return {}
    context = build_pi_status_context(session, [record.id for record in records])
    return {record.id: derive_pi_status(record, context=context) for record in records}


def _derive_pi_record_status(record: BusinessPiRecord, *, session: Session) -> str:
    return derive_pi_status(record, context=build_pi_status_context(session, [record.id]))


def _base_pi_edit_status(record: BusinessPiRecord) -> str:
    status = record.status or "编辑中"
    downstream_prefixes = (
        "采购订单（",
        "合同附页（",
        "出货发票（",
        "部分出货发票（",
    )
    return "编辑中" if status.startswith(downstream_prefixes) else status


def _pi_record_source_lines(record: BusinessPiRecord) -> list[dict[str, Any]]:
    payload = record.pi_payload if isinstance(record.pi_payload, dict) else {}
    snapshot = record.snapshot if isinstance(record.snapshot, dict) else {}
    return _payload_source_lines(payload) or _payload_source_lines(snapshot)


def _pi_record_status_source_lines(record: BusinessPiRecord) -> list[dict[str, Any]]:
    return [line for line in _pi_record_source_lines(record) if line.get("enabled") is not False]


def _payload_source_lines(payload: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("lines", "items"):
        values = payload.get(key)
        if isinstance(values, list):
            return [value for value in values if isinstance(value, dict)]
    source_pi = payload.get("source_pi")
    if isinstance(source_pi, dict):
        return _payload_source_lines(source_pi)
    pi = payload.get("pi")
    if isinstance(pi, dict):
        return _payload_source_lines(pi)
    return []


def _pi_product_image_line_matches(
    line: dict[str, Any],
    *,
    normalized_product_id: str,
    normalized_item_no: str,
) -> bool:
    line_product_id = _normalized_match_text(_payload_text(line, "product_id", "productId"))
    line_item_no = _normalized_match_text(_payload_text(line, "item_no", "itemNo"))
    if normalized_product_id:
        if line_product_id:
            return line_product_id == normalized_product_id
        return bool(normalized_item_no and line_item_no == normalized_item_no)
    return bool(normalized_item_no and line_item_no == normalized_item_no)


def _pi_line_image_paths(line: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in (
        "image_paths",
        "imagePaths",
        "photos",
        "photo_urls",
        "photoUrls",
        "images",
        "photoPaths",
    ):
        value = line.get(key)
        if isinstance(value, list):
            paths.extend(str(item or "").strip() for item in value)
        elif isinstance(value, str):
            paths.append(value.strip())
    return _unique_texts_for_pi(paths)


def _business_pi_product_image_url(path: str) -> str:
    normalized = str(path or "").strip()
    if not normalized:
        return ""
    if normalized.startswith(("http://", "https://", "data:", "blob:", "/")):
        return normalized
    if normalized.startswith("generated/product-attachment-assets/"):
        return f"/products/attachment-assets/file?storage_path={quote(normalized, safe='')}"
    if normalized.startswith("generated/contract-graphic-assets/"):
        return f"/products/contract-graphic-assets/file?storage_path={quote(normalized, safe='')}"
    if normalized.startswith("generated/marks/"):
        return f"/marks/file?storage_path={quote(normalized, safe='')}"
    return f"/products/photo-file?storage_path={quote(normalized, safe='')}"


def _source_line_stable_key(line: dict[str, Any], index: int) -> str:
    explicit = _payload_text(line, "source_pi_line_key", "pi_line_key", "line_key", "line_id", "id")
    if explicit:
        return explicit
    sequence = _payload_text(line, "sequence", "seq") or str(index + 1)
    return "|".join(["seq", sequence, _source_line_natural_key(line)])


def _source_line_natural_key(line: dict[str, Any]) -> str:
    return "|".join(
        [
            _normalized_match_text(_payload_text(line, "product_id", "productId")),
            _normalized_match_text(_payload_text(line, "item_no", "itemNo")),
        ]
    )


def _purchase_line_natural_key(line: Any) -> str:
    snapshot = (
        getattr(line, "snapshot", None) if isinstance(getattr(line, "snapshot", None), dict) else {}
    )
    return "|".join(
        [
            _normalized_match_text(
                _payload_text(snapshot, "product_id", "productId")
                or str(getattr(line, "product_id", "") or "").strip()
            ),
            _normalized_match_text(
                _payload_text(snapshot, "item_no", "itemNo")
                or str(getattr(line, "item_no", "") or "").strip()
            ),
        ]
    )


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is None and isinstance(payload.get("snapshot"), dict):
            value = payload["snapshot"].get(key)
        text = str(value).strip() if value is not None else ""
        if text:
            return text
    return ""


def _normalized_match_text(value: str) -> str:
    return str(value or "").strip().casefold()


def _unique_texts_for_pi(values) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _normalized_order_no(value: str) -> str:
    return value.strip().upper()


def _display_order_no(value: str) -> str:
    return value.strip() or "未填写 ORDER NO"


def _dated_pi_source_file_name(source_file_name: str, generated_at: str) -> str:
    stamp = _beijing_date_stamp(generated_at)
    suffix = " SALES CONFIRMATION.xlsx"
    if source_file_name.endswith(suffix):
        return f"{source_file_name.removesuffix(suffix)} {stamp}.xlsx"
    stem = source_file_name.removesuffix(".xlsx")
    return f"{stem} {stamp}.xlsx"


def _beijing_date_stamp(value: str) -> str:
    generated_at = _parse_datetime(value)
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=BEIJING_TZ)
    return generated_at.astimezone(BEIJING_TZ).strftime("%Y%m%d")


def _preview_rendered_file(
    rendered: RenderedDocument,
    *,
    include_content_base64: bool,
) -> BusinessGeneratedFile:
    return BusinessGeneratedFile(
        file_name=rendered.file_name,
        storage_path=f"temporary/pi-previews/{rendered.file_name}",
        mime_type=rendered.mime_type,
        file_size=rendered.file_size,
        file_hash=rendered.file_hash,
        document_image_profile=(
            deepcopy(rendered.snapshot["document_image_profile"])
            if isinstance(rendered.snapshot.get("document_image_profile"), dict)
            else None
        ),
        content_base64=base64.b64encode(rendered.content).decode("ascii")
        if include_content_base64
        else None,
    )


@dataclass(frozen=True)
class _PiFilePublication:
    role: Literal["pdf", "xlsx"]
    file: BusinessGeneratedFile
    pending: PendingPublication
    receipt: PublishedReplicaReceipt


def _publish_formal_pi_file(
    rendered: RenderedDocument,
    *,
    role: Literal["pdf", "xlsx"],
    payload: BusinessFileGenerateRequest,
    source_content_hash: str,
    file_service: DurableFileService,
    session_factory: sessionmaker[Session],
    include_content_base64: bool,
) -> _PiFilePublication:
    request = PublishRequest(
        logical_path=rendered.storage_path,
        file_name=rendered.file_name,
        content_type=rendered.mime_type,
        operation_scope=f"business-pi:{payload.workflow_run_id}:{role}",
        idempotency_key=f"{payload.workflow_run_id}:{role}:{rendered.file_hash}",
        actor_account_id=payload.requested_by_account_id,
        owner=FileOwner(
            object_type="business_pi",
            object_id=payload.workflow_run_id,
            role=role,
            link_key="current",
        ),
    )
    with file_service.prepare_stream(request, BytesIO(rendered.content)) as prepared:
        with session_scope(session_factory) as session:
            pending = file_service.prepare_pending_version(
                session,
                request=request,
                prepared=prepared,
            )
        receipt = file_service.publish_pending(pending, prepared=prepared, prefer_local=True)
    file = BusinessGeneratedFile(
        file_name=rendered.file_name,
        storage_path=rendered.storage_path,
        mime_type=rendered.mime_type,
        file_size=rendered.file_size,
        file_hash=rendered.file_hash,
        source_content_hash=source_content_hash,
        document_image_profile=(
            deepcopy(rendered.snapshot["document_image_profile"])
            if isinstance(rendered.snapshot.get("document_image_profile"), dict)
            else None
        ),
        storage_object_id=pending.storage_object_id,
        version_id=pending.version_id,
        first_replica=receipt.first_replica,
        synchronization_state="pending",
        content_base64=(
            base64.b64encode(rendered.content).decode("ascii") if include_content_base64 else None
        ),
    )
    return _PiFilePublication(
        role=role,
        file=file,
        pending=pending,
        receipt=receipt,
    )


def _legacy_pi_file_service(storage: LocalStorageService) -> DurableFileService:
    nas = NasReplicaAdapter(
        storage_root=storage.root,
        project_root=storage.root,
        runtime=storage.runtime,
    )
    return DurableFileService(mode="legacy_nas", nas=nas, r2=None)


def _delete_generated_files(
    *,
    storage: LocalStorageService,
    generated_files: list[dict[str, Any]],
    requested_by_account_id: str | None,
    reason: str = "delete PI record",
) -> int:
    deleted = 0
    seen: set[str] = set()
    deleted_at = datetime.now().isoformat()
    for file_payload in generated_files:
        storage_path = str(file_payload.get("storage_path") or "")
        if not storage_path or storage_path in seen:
            continue
        seen.add(storage_path)
        stored_file = StoredFile(
            file_name=str(file_payload.get("file_name") or storage_path.rsplit("/", 1)[-1]),
            storage_path=storage_path,
            file_size=int(file_payload.get("file_size") or 0),
            file_hash=str(file_payload.get("file_hash") or ""),
        )
        storage.delete_file(
            stored_file,
            deleted_by_account_id=requested_by_account_id,
            deleted_at=deleted_at,
            reason=reason,
        )
        deleted += 1
    return deleted


def _delete_superseded_generated_files(
    *,
    storage: LocalStorageService,
    previous_files: list[dict[str, Any]],
    current_files: list[BusinessGeneratedFile],
    requested_by_account_id: str | None,
) -> None:
    current_paths = {file.storage_path for file in current_files}
    superseded = [
        file_payload
        for file_payload in previous_files
        if str(file_payload.get("storage_path") or "") not in current_paths
    ]
    _delete_generated_files(
        storage=storage,
        generated_files=superseded,
        requested_by_account_id=requested_by_account_id,
        reason="replace current PI files",
    )


def _delete_unreferenced_new_files(
    *,
    storage: LocalStorageService,
    new_files: list[BusinessGeneratedFile],
    previous_files: list[dict[str, Any]],
    requested_by_account_id: str | None,
) -> None:
    previous_paths = {
        str(file_payload.get("storage_path") or "") for file_payload in previous_files
    }
    unreferenced = [
        file.model_dump(mode="json", exclude={"content_base64"})
        for file in new_files
        if file.storage_path not in previous_paths
    ]
    _delete_generated_files(
        storage=storage,
        generated_files=unreferenced,
        requested_by_account_id=requested_by_account_id,
        reason="roll back failed PI generation",
    )


def _persist_formal_pi_generation(
    *,
    payload: BusinessFileGenerateRequest,
    record_request: BusinessPiRecordSaveRequest,
    now: datetime,
    session_factory: sessionmaker[Session],
    snapshot: dict[str, Any],
    publications: list[_PiFilePublication],
    file_service: DurableFileService,
    task: DocumentTaskSummary,
    expected_source: dict | None = None,
    expected_attempt: int | None = None,
) -> DocumentTaskSummary:
    files = [publication.file for publication in publications]
    generated_files = [file.model_dump(mode="json", exclude={"content_base64"}) for file in files]
    try:
        with session_scope(session_factory) as session:
            if expected_source is not None:
                job = session.scalar(select(DocumentJobRecord).where(DocumentJobRecord.id == task.task_id).with_for_update())
                current = session.scalar(select(BusinessPiRecord).where(BusinessPiRecord.id == payload.workflow_run_id).with_for_update())
                if job is None or job.status != "running" or job.attempts != expected_attempt:
                    raise PiGenerationLeaseLost("生成任务已由新的执行接管")
                if _pi_record_revision(current) != expected_source:
                    raise BusinessPiConflictError("PI 在生成期间已修改或删除，请重新生成")
            authority = None
            if expected_source is not None and (job.payload_snapshot or {}).get("pi_execution",{}).get("staff_session_digest"):
                from ..accounts.models import BusinessOwnership
                authority = session.get(BusinessOwnership, ("business_pi_records",payload.workflow_run_id), with_for_update=True)
                if not authority or not current:
                    raise BusinessPiConflictError("PI 归属已变化")
                original_creator = current.created_by_account_id
                previous_run = session.get(BusinessWorkflowRun,payload.workflow_run_id)
                run_creator = previous_run.created_by_account_id if previous_run else payload.requested_by_account_id
            finalized = {}
            for publication in publications:
                result = file_service.finalize_generated_version(
                    session,
                    pending=publication.pending,
                    receipt=publication.receipt,
                    business_writer=lambda confirmed: confirmed,
                )
                result.publication.object.linked_object_type = "business_pi"
                result.publication.object.linked_object_id = payload.workflow_run_id
                finalized[publication.role] = result.publication
            _persist_real_flow_run_in_session(
                payload=payload,
                now=now,
                session=session,
                status="generated",
                snapshot=snapshot,
                generated_files=generated_files,
            )
            saved_record = _save_pi_record_in_session(
                record_request,
                session=session,
                timestamp=now,
                computed_snapshot=snapshot,
                generated_files=generated_files,
                publishing_pi=True,
            )
            source_record = session.get(BusinessPiRecord, saved_record.pi_id)
            if source_record is not None:
                source_record.price_changed_since_generation = False
                source_record.current_pdf_storage_object_id = finalized["pdf"].object.id
                source_record.current_pdf_version_id = finalized["pdf"].version.id
                source_record.current_xlsx_storage_object_id = finalized["xlsx"].object.id
                source_record.current_xlsx_version_id = finalized["xlsx"].version.id
                version_key = str(uuid4())
                if authority:
                    source_record.created_by_account_id = original_creator
                    session.get(BusinessWorkflowRun,payload.workflow_run_id).created_by_account_id = run_creator
                    for kind, key in (("business_workflow_runs",source_record.id),("business_pi_generation_versions",version_key)):
                        if not session.get(BusinessOwnership,(kind,key)):
                            session.add(BusinessOwnership(kind=kind,object_id=key,owner_id=authority.owner_id))
                session.add(
                    BusinessPiGenerationVersion(
                        id=version_key,
                        pi_id=source_record.id,
                        order_no=source_record.order_no,
                        source_content_hash=_pi_source_content_hash(source_record.pi_payload),
                        pi_payload=deepcopy(source_record.pi_payload),
                        snapshot=deepcopy(snapshot),
                        generated_files=deepcopy(generated_files),
                        created_by_account_id=payload.requested_by_account_id,
                        generated_at=now,
                    )
                )
                record_formal_generation_best_effort(
                    session,
                    pi_id=source_record.id,
                    order_no=payload.pi.order_no,
                    pi_created_at=_feed_datetime(source_record.created_at),
                    amount=str(snapshot.get("total_amount") or ""),
                    currency=payload.pi.currency,
                    generation_run_id=payload.workflow_run_id,
                    generated_at=_feed_datetime(now),
                )
            for publication in publications:
                confirmed = finalized[publication.role]
                task = task.with_file(DocumentTaskFile(
                    file_id=publication.role, output_kind=publication.role,
                    file_name=publication.file.file_name, status="succeeded",
                    version_id=confirmed.version.id,
                    storage_object_id=confirmed.object.id, downloadable=True,
                ))
            persist_document_task_summary(
                session, task, now=datetime.now(UTC).isoformat(),
                requested_by_account_id=payload.requested_by_account_id,
            )
            if expected_source is not None:
                saved = dict(job.payload_snapshot.get("pi_execution", {}))
                saved["workbook"] = {key: value for key, value in saved.get("workbook", {}).items()
                                     if key != "content_base64"}
                job.payload_snapshot = {**job.payload_snapshot, "pi_execution": saved}

    except IntegrityError as exc:
        _raise_pi_order_no_integrity_conflict(exc, payload.pi.order_no)
        raise
    return task


def _raise_pi_order_no_integrity_conflict(exc: IntegrityError, order_no: str) -> None:
    diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
    constraint_name = getattr(diagnostic, "constraint_name", None)
    if constraint_name == PI_ORDER_NO_UNIQUE_INDEX or PI_ORDER_NO_UNIQUE_INDEX in str(exc.orig):
        normalized = _normalized_order_no(order_no)
        raise BusinessPiConflictError(
            f"PI 保存失败：ORDER NO {normalized} 已被其他 PI 使用，请更换后再保存"
        ) from exc


def _persist_real_flow_run(
    *,
    payload: BusinessFileGenerateRequest,
    now: datetime,
    session_factory: sessionmaker[Session],
    status: str,
    snapshot: dict[str, Any],
    files: list[BusinessGeneratedFile],
) -> None:
    generated_files = [file.model_dump(mode="json", exclude={"content_base64"}) for file in files]
    with session_scope(session_factory) as session:
        _persist_real_flow_run_in_session(
            payload=payload,
            now=now,
            session=session,
            status=status,
            snapshot=snapshot,
            generated_files=generated_files,
        )


def _persist_real_flow_run_in_session(
    *,
    payload: BusinessFileGenerateRequest,
    now: datetime,
    session: Session,
    status: str,
    snapshot: dict[str, Any],
    generated_files: list[dict[str, Any]],
) -> None:
    current = session.get(BusinessWorkflowRun, payload.workflow_run_id)
    values: dict[str, Any] = {
        "workflow_kind": "pi",
        "business_key": payload.pi.order_no,
        "status": status,
        "snapshot": snapshot,
        "generated_files": generated_files,
        "created_by_account_id": payload.requested_by_account_id,
        "updated_at": now,
    }
    if current is None:
        session.add(
            BusinessWorkflowRun(
                id=payload.workflow_run_id,
                created_at=now,
                **values,
            )
        )
    else:
        for key, value in values.items():
            setattr(current, key, value)


def _parse_datetime(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"now must be an ISO datetime: {value}") from exc


def _feed_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=BEIJING_TZ)
    return value


def _source_order_no(record: BusinessPiRecord | None) -> str | None:
    if record is None:
        return None
    if isinstance(record.pi_payload, dict) and "order_no" in record.pi_payload:
        return str(record.pi_payload.get("order_no") or "")
    return record.order_no
