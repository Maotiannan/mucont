from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from collections.abc import Sequence
import hashlib
import json
from threading import BoundedSemaphore, Lock
from time import sleep
from typing import BinaryIO, Callable, Iterator
from urllib.parse import quote

from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.inbound_orders.artifacts import (
    InboundOrderArchiveError,
    InboundOrderArtifact,
    render_artifact,
)
from mu_contract_api.modules.inbound_orders.limits import (
    InboundOrderResourceLimitError,
    InboundOrderRuntimeLimits,
    enforce_import_row_limit,
    enforce_supplied_row_limit,
)
from mu_contract_api.modules.inbound_orders.planning import plan_inbound_orders
from mu_contract_api.modules.inbound_orders.rendering import InboundOrderPdfRenderer
from mu_contract_api.modules.inbound_orders.template import load_inbound_order_template
from mu_contract_api.modules.inbound_orders.repository import InboundOrderRepository
from mu_contract_api.modules.inbound_orders.schemas import (
    InboundOrderPlan,
    InboundOrderPlanIssue,
    InboundOrderSettingsSnapshot,
    InboundOrderSourceRow,
    NormalizedInboundOrderRowInput,
    WorklistInboundOrderSourceRequest,
)
from mu_contract_api.modules.inbound_orders.sources import (
    InboundOrderSourceNotFoundError,
    InboundOrderSourceLockUnavailableError,
    lock_inbound_order_settings,
    lock_worklist_source,
    resolve_worklist_source,
    resolve_worklist_sources,
)
from mu_contract_api.modules.file_storage.repository import (
    FileLedgerNotFound,
    FileUploadOwnershipError,
    FileUploadStateConflict,
    claim_confirmed_upload_reference,
    link_version,
)
from mu_contract_api.modules.file_storage.schemas import (
    DurableFileReference,
    FileOwner,
    PublishRequest,
)
from mu_contract_api.modules.file_storage.service import (
    DurableFileService,
    PendingPublication,
    PublishedReplicaReceipt,
)
from mu_contract_api.modules.platform.business_settings import (
    business_settings_from_session,
    inbound_order_setting_values_from_session,
)


class InboundOrderStalePlanError(RuntimeError):
    def __init__(self, message: str, *, batch_id: str | None = None) -> None:
        self.batch_id = batch_id
        super().__init__(message)


class InboundOrderValidationError(ValueError):
    def __init__(self, plan: InboundOrderPlan, *, batch_id: str | None = None) -> None:
        self.plan = plan
        self.batch_id = batch_id
        super().__init__("；".join(issue.message for issue in plan.issues))


class InboundOrderGenerationBusyError(RuntimeError):
    def __init__(self, *, batch_id: str | None = None) -> None:
        self.batch_id = batch_id
        super().__init__("当前生成任务较多，请稍后重试")


class InboundOrderGenerationError(RuntimeError):
    def __init__(self, *, batch_id: str) -> None:
        self.batch_id = batch_id
        super().__init__("进仓单生成失败，请稍后重试")


class InboundOrderSourceBusyError(RuntimeError):
    def __init__(self, *, batch_id: str) -> None:
        self.batch_id = batch_id
        super().__init__("进仓单来源正在更新，请稍后重新生成")


class InboundOrderAttemptResourceLimitError(InboundOrderResourceLimitError):
    def __init__(self, message: str, *, batch_id: str) -> None:
        self.batch_id = batch_id
        super().__init__(message)


@dataclass
class InboundOrderDownload:
    artifact: InboundOrderArtifact
    batch_id: str

    @property
    def media_type(self) -> str:
        return self.artifact.media_type

    @property
    def file_name(self) -> str:
        return self.artifact.file_name

    @property
    def document_count(self) -> int:
        return self.artifact.document_count

    @property
    def content_length(self) -> int:
        return self.artifact.content_length

    @property
    def content_disposition(self) -> str:
        return f"attachment; filename*=UTF-8''{quote(self.file_name)}"


@dataclass(frozen=True)
class _InboundFilePublication:
    pending: PendingPublication
    receipt: PublishedReplicaReceipt


_generation_semaphores: dict[int, BoundedSemaphore] = {}
_generation_semaphores_lock = Lock()


@contextmanager
def generation_slot(concurrency: int) -> Iterator[None]:
    with _generation_semaphores_lock:
        semaphore = _generation_semaphores.setdefault(concurrency, BoundedSemaphore(concurrency))
    if not semaphore.acquire(blocking=False):
        raise InboundOrderGenerationBusyError()
    try:
        yield
    finally:
        semaphore.release()


def preview_worklist_inbound_orders(
    *,
    session: Session,
    trigger_kind: str,
    trigger_id: str,
    configured_default_customer_address: str,
    renderer: InboundOrderPdfRenderer | None = None,
    master_mark_state: dict | None = None,
) -> InboundOrderPlan:
    plans = preview_worklist_inbound_order_batch(
        session=session,
        targets=[(trigger_kind, trigger_id)],
        configured_default_customer_address=configured_default_customer_address,
        renderer=renderer,
        master_mark_state=master_mark_state,
    )
    plan = plans.get((trigger_kind, trigger_id.strip()))
    if plan is None:
        actual_trigger_kind = _trigger_kind(trigger_kind)
        resolve_worklist_source(
            WorklistInboundOrderSourceRequest(
                trigger_kind=actual_trigger_kind,
                trigger_id=trigger_id,
            ),
            session=session,
        )
        raise InboundOrderSourceNotFoundError(f"配货来源不存在：{trigger_id}")
    return plan


def preview_worklist_inbound_order_batch(
    *,
    session: Session,
    targets: Sequence[tuple[str, str]],
    configured_default_customer_address: str,
    renderer: InboundOrderPdfRenderer | None = None,
    master_mark_state: dict | None = None,
) -> dict[tuple[str, str], InboundOrderPlan]:
    del configured_default_customer_address
    requests = [
        WorklistInboundOrderSourceRequest(
            trigger_kind=_trigger_kind(trigger_kind),
            trigger_id=trigger_id,
        )
        for trigger_kind, trigger_id in targets
    ]
    sources = resolve_worklist_sources(requests, session=session, master_mark_state=master_mark_state)
    salesperson, contact_phone, template_id = inbound_order_setting_values_from_session(session)
    pdf_renderer = renderer or InboundOrderPdfRenderer(load_inbound_order_template(template_id))
    settings = InboundOrderSettingsSnapshot(
        salesperson=salesperson,
        contact_phone=contact_phone,
    )
    plans: dict[tuple[str, str], InboundOrderPlan] = {}
    for raw_kind, raw_id in targets:
        trigger_id = raw_id.strip()
        actual_kind = _trigger_kind(raw_kind)
        source = sources.get((actual_kind, trigger_id))
        if source is None:
            continue
        plans[(raw_kind, trigger_id)] = _with_renderability_issues(
            plan_inbound_orders(
                source.rows,
                settings=settings,
                template_version=pdf_renderer.template_version,
                trigger_kind=actual_kind,
                trigger_id=trigger_id,
            ),
            pdf_renderer,
        )
    return plans


def execute_worklist_inbound_orders(
    *,
    session_factory: sessionmaker[Session],
    trigger_kind: str,
    trigger_id: str,
    expected_fingerprint: str,
    actor_account_id: str | None,
    request_id: str | None,
    file_service: DurableFileService,
    configured_default_customer_address: str,
    limits: InboundOrderRuntimeLimits,
    validate_plan: Callable[[Session, InboundOrderPlan], None] | None = None,
) -> InboundOrderDownload:
    actual_trigger_kind = _trigger_kind(trigger_kind)
    normalized_trigger_id = trigger_id.strip()
    master_mark_state = {"strict": True}

    def load_plan(session: Session) -> InboundOrderPlan:
        plan = preview_worklist_inbound_orders(
            session=session,
            trigger_kind=trigger_kind,
            trigger_id=normalized_trigger_id,
            configured_default_customer_address=configured_default_customer_address,
            master_mark_state=master_mark_state,
        )
        if validate_plan is not None:
            validate_plan(session, plan)
        return plan

    from mu_contract_api.modules.inbound_orders.shared import generation_lock, existing_single_download

    def run_attempt():
        return _execute_attempt(
            session_factory=session_factory,
            trigger_kind=actual_trigger_kind,
            trigger_id=normalized_trigger_id,
            source_kind=actual_trigger_kind,
            expected_fingerprint=expected_fingerprint,
            actor_account_id=actor_account_id,
            request_id=request_id,
            file_service=file_service,
            limits=limits,
            load_plan=load_plan,
        )

    try:
        with session_factory() as session:
            initial = load_plan(session)
    except InboundOrderSourceNotFoundError:
        return run_attempt()  # retain the existing failed-attempt audit
    with generation_lock(session_factory, [doc.order_no for doc in initial.documents]):
        with session_factory() as session:
            current = load_plan(session)
            if {doc.order_no for doc in current.documents} != {doc.order_no for doc in initial.documents}:
                raise InboundOrderStalePlanError("进仓单ORDER NO已变化，请重新预览")
            existing = (existing_single_download(session, current, file_service, limits)
                        if current.fingerprint == expected_fingerprint else None)
            if existing is not None:
                return existing
        return run_attempt()


def preview_supplied_inbound_orders(
    *,
    session: Session,
    source_kind: str,
    rows: list[NormalizedInboundOrderRowInput],
    trigger_id: str | None,
    configured_default_customer_address: str,
    renderer: InboundOrderPdfRenderer | None = None,
) -> InboundOrderPlan:
    actual_trigger_id = trigger_id or _supplied_trigger_id(source_kind, rows)
    settings = business_settings_from_session(
        session,
        configured_default_customer_address=configured_default_customer_address,
    )
    pdf_renderer = renderer or InboundOrderPdfRenderer(load_inbound_order_template(settings.inbound_order_template_id))
    return _with_renderability_issues(
        plan_inbound_orders(
            [_source_row(row) for row in rows],
            settings=InboundOrderSettingsSnapshot(
                salesperson=settings.inbound_order_salesperson,
                contact_phone=settings.inbound_order_contact_phone,
            ),
            template_version=pdf_renderer.template_version,
            trigger_kind=source_kind,
            trigger_id=actual_trigger_id,
        ),
        pdf_renderer,
    )


def execute_supplied_inbound_orders(
    *,
    session_factory: sessionmaker[Session],
    source_kind: str,
    rows: list[NormalizedInboundOrderRowInput],
    trigger_id: str | None,
    expected_fingerprint: str,
    actor_account_id: str | None,
    request_id: str | None,
    file_service: DurableFileService,
    configured_default_customer_address: str,
    limits: InboundOrderRuntimeLimits,
    source_file_ref: DurableFileReference | None = None,
) -> InboundOrderDownload:
    actual_trigger_id = trigger_id or _supplied_trigger_id(source_kind, rows)

    def load_plan(session: Session) -> InboundOrderPlan:
        if source_kind == "import":
            enforce_import_row_limit(len(rows), max_rows=limits.max_import_rows)
        else:
            enforce_supplied_row_limit(len(rows), max_rows=limits.max_supplied_rows)
        return preview_supplied_inbound_orders(
            session=session,
            source_kind=source_kind,
            rows=rows,
            trigger_id=actual_trigger_id,
            configured_default_customer_address=configured_default_customer_address,
        )

    return _execute_attempt(
        session_factory=session_factory,
        trigger_kind=source_kind,
        trigger_id=actual_trigger_id,
        source_kind=source_kind,
        expected_fingerprint=expected_fingerprint,
        actor_account_id=actor_account_id,
        request_id=request_id,
        file_service=file_service,
        limits=limits,
        load_plan=load_plan,
        source_file_ref=source_file_ref,
    )


def _execute_attempt(
    *,
    session_factory: sessionmaker[Session],
    trigger_kind: str,
    trigger_id: str,
    source_kind: str,
    expected_fingerprint: str,
    actor_account_id: str | None,
    request_id: str | None,
    file_service: DurableFileService,
    limits: InboundOrderRuntimeLimits,
    load_plan: Callable[[Session], InboundOrderPlan],
    source_file_ref: DurableFileReference | None = None,
) -> InboundOrderDownload:
    with session_scope(session_factory) as session:
        if session.info.get("staff"):
            actor_account_id = session.info["actor_id"]
            if source_file_ref:
                from ..accounts.files import check_file
                check_file(session,session.info["staff"],source_file_ref.storage_object_id,source_file_ref.version_id)
            if request_id:
                request_id = hashlib.sha256(f"{actor_account_id}\0{request_id}".encode()).hexdigest()
        pending = InboundOrderRepository(session).create_pending_batch(
            trigger_kind=trigger_kind,
            trigger_id=trigger_id,
            source_kind=source_kind,
            expected_fingerprint=expected_fingerprint,
            actor_account_id=actor_account_id,
            request_id=request_id,
        )
        batch_id = pending.id
        effective_request_id = pending.request_id or batch_id

    plan: InboundOrderPlan | None = None
    artifact: InboundOrderArtifact | None = None
    try:
        with session_factory() as session:
            try:
                _, _, template_id = inbound_order_setting_values_from_session(session)
                renderer = InboundOrderPdfRenderer(load_inbound_order_template(template_id))
                plan = load_plan(session)
            except InboundOrderResourceLimitError as error:
                raise InboundOrderAttemptResourceLimitError(
                    str(error),
                    batch_id=batch_id,
                ) from error
        if plan.fingerprint != expected_fingerprint or plan.template_version != renderer.template_version:
            raise InboundOrderStalePlanError(
                "进仓单数据已变化，请按最新数据重新生成",
                batch_id=batch_id,
            )
        if plan.issues:
            raise InboundOrderValidationError(plan, batch_id=batch_id)
        try:
            with generation_slot(limits.generation_concurrency):
                artifact = render_artifact(plan, renderer, limits)
        except InboundOrderGenerationBusyError as error:
            error.batch_id = batch_id
            raise
        except InboundOrderResourceLimitError as error:
            raise InboundOrderAttemptResourceLimitError(str(error), batch_id=batch_id) from error

        document_publications, archive_publication = _publish_inbound_artifact(
            artifact,
            batch_id=batch_id,
            trigger_kind=trigger_kind,
            trigger_id=trigger_id,
            request_id=effective_request_id,
            actor_account_id=actor_account_id,
            file_service=file_service,
            session_factory=session_factory,
        )

        try:
            _finalize_success_with_source_retries(
                session_factory=session_factory,
                source_kind=source_kind,
                trigger_id=trigger_id,
                batch_id=batch_id,
                plan=plan,
                artifact=artifact,
                document_publications=document_publications,
                archive_publication=archive_publication,
                file_service=file_service,
                limits=limits,
                load_plan=load_plan,
                source_file_ref=source_file_ref,
            )
        except (
            InboundOrderSourceBusyError,
            InboundOrderStalePlanError,
            InboundOrderSourceNotFoundError,
            FileLedgerNotFound,
            FileUploadOwnershipError,
            FileUploadStateConflict,
        ):
            artifact.close()
            artifact = None
            raise
        except Exception:
            artifact.close()
            artifact = None
            _finalize_failure_best_effort(
                session_factory,
                batch_id=batch_id,
                stage="persistence",
                summary="进仓单记录保存失败",
                plan=plan,
            )
            raise InboundOrderGenerationError(batch_id=batch_id) from None
        return InboundOrderDownload(artifact=artifact, batch_id=batch_id)
    except InboundOrderStalePlanError:
        if artifact is not None:
            artifact.close()
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="stale_fingerprint",
            summary="进仓单数据已变化，请按最新数据重新生成",
            plan=plan,
        )
        raise
    except InboundOrderValidationError as error:
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="validation",
            summary=str(error),
            plan=plan,
        )
        raise
    except InboundOrderGenerationBusyError:
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="capacity",
            summary="当前生成任务较多，请稍后重试",
            plan=plan,
        )
        raise
    except InboundOrderSourceBusyError as error:
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="source_busy",
            summary=str(error),
            plan=plan,
        )
        raise
    except InboundOrderAttemptResourceLimitError as error:
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="resource_limit",
            summary=str(error),
            plan=plan,
        )
        raise
    except InboundOrderSourceNotFoundError as error:
        error.batch_id = batch_id
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="source",
            summary=str(error),
            plan=plan,
        )
        raise
    except (FileLedgerNotFound, FileUploadOwnershipError, FileUploadStateConflict):
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="source_file",
            summary="进仓单来源文件关联失败",
            plan=plan,
        )
        raise
    except InboundOrderArchiveError:
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="archive",
            summary="进仓单压缩包组装失败",
            plan=plan,
        )
        raise InboundOrderGenerationError(batch_id=batch_id) from None
    except InboundOrderGenerationError:
        raise
    except Exception:
        if artifact is not None:
            artifact.close()
        _finalize_failure_best_effort(
            session_factory,
            batch_id=batch_id,
            stage="render" if plan is not None else "planning",
            summary="进仓单生成失败，请稍后重试",
            plan=plan,
        )
        raise InboundOrderGenerationError(batch_id=batch_id) from None


def _finalize_success_with_source_retries(
    *,
    session_factory: sessionmaker[Session],
    source_kind: str,
    trigger_id: str,
    batch_id: str,
    plan: InboundOrderPlan,
    artifact: InboundOrderArtifact,
    document_publications: Sequence[_InboundFilePublication],
    archive_publication: _InboundFilePublication,
    file_service: DurableFileService,
    limits: InboundOrderRuntimeLimits,
    load_plan: Callable[[Session], InboundOrderPlan],
    source_file_ref: DurableFileReference | None = None,
) -> None:
    for attempt in range(limits.source_lock_retry_attempts):
        try:
            with session_scope(session_factory) as session:
                if source_kind in {"worklist_parent", "worklist_child"}:
                    lock_worklist_source(
                        WorklistInboundOrderSourceRequest(
                            trigger_kind=source_kind,
                            trigger_id=trigger_id,
                        ),
                        session=session,
                    )
                else:
                    lock_inbound_order_settings(session=session)
                current_plan = load_plan(session)
                if current_plan.fingerprint != plan.fingerprint:
                    raise InboundOrderStalePlanError(
                        "进仓单数据在生成期间发生变化，请重新生成",
                        batch_id=batch_id,
                    )
                if source_file_ref is not None:
                    claimed = claim_confirmed_upload_reference(
                        session,
                        reference=source_file_ref,
                        expected_owner_type="inbound_import",
                        expected_owner_ids={trigger_id},
                        allowed_upload_kinds={"inbound_source"},
                        allowed_owner_roles={"source_workbook"},
                    )
                    link_version(
                        session,
                        version_id=claimed.version.id,
                        owner=FileOwner(
                            object_type="inbound_order_batch",
                            object_id=batch_id,
                            role="source_workbook",
                            link_key="current",
                        ),
                    )
                finalized_by_version = {}
                for publication in [*document_publications, archive_publication]:
                    version_id = publication.pending.version_id
                    if version_id in finalized_by_version:
                        continue

                    def mark_business_owner(confirmed):
                        confirmed.object.linked_object_type = "inbound_order_batch"
                        confirmed.object.linked_object_id = batch_id
                        return confirmed

                    finalized = file_service.finalize_generated_version(
                        session,
                        pending=publication.pending,
                        receipt=publication.receipt,
                        business_writer=mark_business_owner,
                    )
                    finalized_by_version[version_id] = finalized.publication

                if archive_publication.pending.version_id in {
                    publication.pending.version_id for publication in document_publications
                }:
                    link_version(
                        session,
                        version_id=archive_publication.pending.version_id,
                        owner=FileOwner(
                            object_type="inbound_order_batch",
                            object_id=batch_id,
                            role="archive",
                            link_key="current",
                        ),
                    )

                rendered_results = [
                    {
                        **rendered.metadata(),
                        "storage_object_id": publication.pending.storage_object_id,
                        "version_id": publication.pending.version_id,
                    }
                    for rendered, publication in zip(
                        artifact.rendered_files,
                        document_publications,
                        strict=True,
                    )
                ]
                batch = InboundOrderRepository(session).finalize_success_batch(
                    batch_id,
                    plan=plan,
                    rendered_results=rendered_results,
                )
                batch.archive_storage_object_id = archive_publication.pending.storage_object_id
                batch.archive_version_id = archive_publication.pending.version_id
            return
        except InboundOrderSourceLockUnavailableError:
            if attempt + 1 >= limits.source_lock_retry_attempts:
                raise InboundOrderSourceBusyError(batch_id=batch_id) from None
            sleep(limits.source_lock_retry_seconds)


def _publish_inbound_artifact(
    artifact: InboundOrderArtifact,
    *,
    batch_id: str,
    trigger_kind: str,
    trigger_id: str,
    request_id: str,
    actor_account_id: str | None,
    file_service: DurableFileService,
    session_factory: sessionmaker[Session],
) -> tuple[list[_InboundFilePublication], _InboundFilePublication]:
    request_key = hashlib.sha256(
        f"{trigger_kind}\0{trigger_id}\0{request_id}".encode("utf-8")
    ).hexdigest()
    document_publications: list[_InboundFilePublication] = []
    for index, rendered in enumerate(artifact.rendered_files, start=1):
        publication = _publish_inbound_stream(
            rendered.file,
            request=PublishRequest(
                logical_path=(
                    f"generated/inbound-orders/{request_key}/documents/"
                    f"{index:03d}-{rendered.pdf_sha256[:12]}.pdf"
                ),
                file_name=rendered.file_name,
                content_type="application/pdf",
                operation_scope=f"inbound-order:{request_key}:document:{index}",
                idempotency_key=f"{request_key}:{rendered.pdf_sha256}",
                actor_account_id=actor_account_id,
                owner=FileOwner(
                    object_type="inbound_order_batch",
                    object_id=batch_id,
                    role="document_pdf",
                    link_key=f"document:{index}",
                ),
            ),
            file_service=file_service,
            session_factory=session_factory,
        )
        document_publications.append(publication)

    if artifact.media_type == "application/pdf" and len(document_publications) == 1:
        archive_publication = document_publications[0]
    else:
        archive_publication = _publish_inbound_stream(
            artifact.file,
            request=PublishRequest(
                logical_path=f"generated/inbound-orders/{request_key}/download.zip",
                file_name=artifact.file_name,
                content_type=artifact.media_type,
                operation_scope=f"inbound-order:{request_key}:archive",
                idempotency_key=f"{request_key}:archive:{_stream_sha256(artifact.file)}",
                actor_account_id=actor_account_id,
                owner=FileOwner(
                    object_type="inbound_order_batch",
                    object_id=batch_id,
                    role="archive",
                    link_key="current",
                ),
            ),
            file_service=file_service,
            session_factory=session_factory,
        )
    artifact.file.seek(0)
    return document_publications, archive_publication


def _publish_inbound_stream(
    source: BinaryIO,
    *,
    request: PublishRequest,
    file_service: DurableFileService,
    session_factory: sessionmaker[Session],
) -> _InboundFilePublication:
    source.seek(0)
    try:
        with file_service.prepare_stream(request, source) as prepared:
            with session_scope(session_factory) as session:
                pending = file_service.prepare_pending_version(
                    session,
                    request=request,
                    prepared=prepared,
                )
            receipt = file_service.publish_pending(pending, prepared=prepared)
    finally:
        source.seek(0)
    return _InboundFilePublication(pending=pending, receipt=receipt)


def _stream_sha256(source: BinaryIO) -> str:
    source.seek(0)
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
    source.seek(0)
    return digest.hexdigest()


def _finalize_failure_best_effort(
    session_factory: sessionmaker[Session],
    *,
    batch_id: str,
    stage: str,
    summary: str,
    plan: InboundOrderPlan | None,
) -> None:
    try:
        with session_scope(session_factory) as session:
            InboundOrderRepository(session).finalize_failed_batch(
                batch_id,
                stage=stage,
                summary=summary,
                plan=plan,
            )
    except Exception:
        return


def plan_output(plan: InboundOrderPlan) -> dict[str, object]:
    return {
        "fingerprint": plan.fingerprint,
        "trigger_kind": plan.trigger_kind.removeprefix("worklist_"),
        "trigger_id": plan.trigger_id,
        "template_version": plan.template_version,
        "source_row_count": plan.source_row_count,
        "document_count": len(plan.documents),
        "documents": [
            {
                "fingerprint": document.fingerprint,
                "source_row_ids": list(document.source_row_ids),
                "factory": document.factory,
                "category": document.category,
                "order_no": document.order_no,
                "inbound_number": document.inbound_number,
                "cartons": str(document.cartons),
                "file_name": document.file_name,
            }
            for document in plan.documents
        ],
        "issues": [asdict(issue) for issue in plan.issues],
    }


def _with_renderability_issues(
    plan: InboundOrderPlan,
    renderer: InboundOrderPdfRenderer,
) -> InboundOrderPlan:
    issues = list(plan.issues)
    for document in plan.documents:
        if document.mark and not renderer.mark_fits(document.mark):
            issues.append(
                InboundOrderPlanIssue(
                    code="mark_too_long",
                    message=f"ORDER NO {document.order_no or '未填写'} 的唛头内容过长，无法放入进仓单唛头框",
                    order_no=document.order_no,
                    source_row_ids=document.source_row_ids,
                )
            )
    return replace(plan, issues=tuple(issues))


def _trigger_kind(value: str) -> str:
    return "worklist_parent" if value == "parent" else "worklist_child"


def _source_row(row: NormalizedInboundOrderRowInput) -> InboundOrderSourceRow:
    return InboundOrderSourceRow(
        source_row_id=row.row_id,
        factory=row.factory,
        category=row.category,
        order_no=row.order_no,
        cartons=row.cartons,
        purchase_contract_no=row.inbound_number,
        mark=row.mark,
        plate_number=row.plate_number,
        driver_phone=row.driver_phone,
        sender_factory=row.sender_factory,
    )


def _supplied_trigger_id(source_kind: str, rows: list[NormalizedInboundOrderRowInput]) -> str:
    payload = [row.model_dump(mode="json") for row in rows]
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"{source_kind}:{digest}"
