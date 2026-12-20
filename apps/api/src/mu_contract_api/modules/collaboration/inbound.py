"""Reuse the original inbound workflow, scoped by factory and ORDER NO."""

from hashlib import sha256
import json
from datetime import UTC, datetime

from pydantic import Field
from sqlalchemy import select
from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.collaboration.invoices import _claim
from mu_contract_api.modules.collaboration.models import CollaborationRequestRecord

from mu_contract_api.modules.collaboration.auth import PREFIX, Principal, fail
from mu_contract_api.modules.collaboration.models import CollaborationCredentialRecord
from mu_contract_api.modules.collaboration.purchases import get_purchase_line, get_factory
from mu_contract_api.modules.collaboration.procurement_files import (
    SharedFile,
    factory_aliases,
    MAX_FILE_BYTES,
)
from mu_contract_api.modules.collaboration.schemas import ContractModel, ExternalActor
from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord as Version
from mu_contract_api.modules.inbound_orders.models import (
    InboundOrderDocumentResultRecord as Document,
    InboundOrderGenerationBatchRecord as Batch,
)
from mu_contract_api.modules.inbound_orders.service import (
    preview_worklist_inbound_order_batch,
    execute_worklist_inbound_orders,
)
from mu_contract_api.modules.inbound_orders.limits import InboundOrderRuntimeLimits
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord as Line
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord as Worklist


class InboundFile(ContractModel):
    document_id: str
    order_no: str
    category: str
    mark: str | None
    generated_at: str
    file: SharedFile


class InboundTarget(ContractModel):
    row_id: str
    fingerprint: str


class InboundPreview(ContractModel):
    order_no: str
    files: list[InboundFile]
    targets: list[InboundTarget]
    fingerprint: str
    issues: list[str]


class InboundEnsure(ContractModel):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    expected_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    actor: ExternalActor


def _owner(record, aliases):
    frozen = (record.source_snapshot or {}).get("collaboration_factory_id")
    if frozen:
        return frozen
    return None


def _file(record, version, factory_id):
    return InboundFile(
        document_id=record.id,
        order_no=record.order_no,
        category=record.category,
        mark=record.mark,
        generated_at=record.created_at,
        file=SharedFile(
            version_id=version.id,
            content_hash="sha256:" + version.sha256,
            file_name=record.file_name,
            content_type="application/pdf",
            byte_size=version.byte_size,
            download_path=f"{PREFIX}/factories/{factory_id}/inbound-orders/{record.id}/versions/{version.id}/content",
        ),
    )


def _documents(session, factory_id, order_no):
    aliases = factory_aliases(session)
    rows = session.execute(
        select(Document, Version)
        .join(Batch, Batch.id == Document.batch_id)
        .join(
            Version,
            Version.id == Document.version_id,
        )
        .where(
            Document.order_no == order_no,
            Batch.status == "success",
            Version.status == "confirmed",
            Version.storage_object_id == Document.storage_object_id,
            Version.content_type == "application/pdf",
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
    ).all()
    latest = {}
    for record, version in rows:
        if _owner(record, aliases) == factory_id:
            # Keep separate marks/contracts/categories; don't collapse every
            # document into one just because ORDER NO and factory match.
            key = record.category, record.inbound_number, record.mark
            latest.setdefault(key, _file(record, version, factory_id))
    return list(latest.values())


def _current_principal(session, principal, factory_id):
    credential = session.scalar(
        select(CollaborationCredentialRecord)
        .where(
            CollaborationCredentialRecord.id == principal.credential_id,
        )
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if (
        credential is None
        or not credential.enabled
        or credential.token_sha256 != principal.token_sha256
    ):
        fail(401, "unauthenticated", "独立服务凭证已撤销")
    current = Principal(
        credential.id,
        credential.service_id,
        frozenset(credential.scopes),
        tuple(credential.factory_ids),
        credential.token_sha256,
    )
    current.require("inbound:generate", factory_id)
    get_factory(session, current, factory_id, scope="purchases:read", active=True)
    return current


def _validate_plan(session, principal, factory_id, order_no, plan):
    _current_principal(session, principal, factory_id)
    ids = {row_id for document in plan.documents for row_id in document.source_row_ids}
    rows = session.execute(
        select(Worklist.id, Line.factory_profile_id)
        .join(Line, Line.id == Worklist.source_purchase_order_line_id)
        .where(Worklist.id.in_(ids))
    ).all()
    if (
        len(rows) != len(ids)
        or any(owner != factory_id for _, owner in rows)
        or any(doc.order_no != order_no for doc in plan.documents)
    ):
        fail(409, "source_scope_conflict", "进仓单来源包含未核实或其他工厂的配货行，请在MuCont核对")


def preview(session, principal, factory_id, line_id, settings):
    purchase = get_purchase_line(session, principal, factory_id, line_id)
    files = _documents(session, factory_id, purchase.order_no)
    row_ids = session.scalars(
        select(Worklist.id)
        .join(Line, Line.id == Worklist.source_purchase_order_line_id)
        .where(
            Line.factory_profile_id == factory_id,
            Worklist.order_no == purchase.order_no,
        )
        .order_by(Worklist.id)
    ).all()
    plans = preview_worklist_inbound_order_batch(
        session=session,
        targets=[("child", row_id) for row_id in row_ids],
        configured_default_customer_address=settings.business_default_customer_address,
    )
    existing_hashes = set(
        session.execute(
            select(Document.document_fingerprint, Batch.template_version)
            .join(Batch, Batch.id == Document.batch_id)
            .where(
                Document.id.in_([file.document_id for file in files]),
                Batch.status == "success",
            )
        ).all()
    )
    targets, issues, seen = [], [], set()
    for row_id in row_ids:
        plan = plans.get(("child", row_id))
        if not plan:
            continue
        if plan.issues:
            # Existing PDFs remain downloadable even after remaining cartons
            # reach zero. No new shipment quantities are invented to generate.
            if not files:
                issues.extend(issue.message for issue in plan.issues)
            continue
        hashes = {(doc.fingerprint, plan.template_version) for doc in plan.documents}
        if hashes <= existing_hashes or hashes <= seen:
            continue
        seen.update(hashes)
        targets.append(InboundTarget(row_id=row_id, fingerprint=plan.fingerprint))
    if not row_ids and not files:
        issues.append("没有本厂可核实的配货来源或已生成进仓单")
    fingerprint = sha256(
        json.dumps(
            {
                "factoryId": factory_id,
                "orderNo": purchase.order_no,
                "files": [f.file.version_id for f in files],
                "targets": [t.model_dump() for t in targets],
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return InboundPreview(
        order_no=purchase.order_no,
        files=files,
        targets=targets,
        fingerprint=fingerprint,
        issues=list(dict.fromkeys(issues)),
    )


def ensure(factory, service, principal, factory_id, line_id, payload, settings):
    principal.require("inbound:generate", factory_id)
    with session_scope(factory) as session:
        principal = _current_principal(session, principal, factory_id)
        get_purchase_line(session, principal, factory_id, line_id)
        record = _claim(
            session, principal, line_id, payload, operation=f"inbound.ensure:{factory_id}"
        )
        if record.result is not None:
            return InboundPreview.model_validate(record.result)
        if record.before:
            plan = InboundPreview.model_validate(record.before)
        else:
            plan = preview(session, principal, factory_id, line_id, settings)
            if plan.fingerprint != payload.expected_fingerprint:
                fail(409, "version_conflict", "进仓单来源已变化，请重新读取")
            record.before = plan.model_dump(mode="json", by_alias=True)
    if plan.issues and not plan.files and not plan.targets:
        fail(422, "validation_failed", "；".join(plan.issues))
    for target in plan.targets:
        download = execute_worklist_inbound_orders(
            session_factory=factory,
            trigger_kind="child",
            trigger_id=target.row_id,
            expected_fingerprint=target.fingerprint,
            actor_account_id=None,
            request_id="collab-"
            + sha256(
                f"{principal.credential_id}:{payload.request_id}:{payload.actor.subject}:{target.row_id}".encode()
            ).hexdigest(),
            file_service=service,
            configured_default_customer_address=settings.business_default_customer_address,
            limits=InboundOrderRuntimeLimits.from_settings(settings),
            validate_plan=lambda session, current: _validate_plan(
                session, principal, factory_id, plan.order_no, current
            ),
        )
        download.artifact.close()
    with session_scope(factory) as session:
        principal = _current_principal(session, principal, factory_id)
        record = _claim(
            session, principal, line_id, payload, operation=f"inbound.ensure:{factory_id}"
        )
        if record.result is None:
            result = preview(session, principal, factory_id, line_id, settings)
            record.result = result.model_dump(mode="json", by_alias=True)
            record.after = record.result
            record.http_status = 200
            record.completed_at = datetime.now(UTC).isoformat()
        return InboundPreview.model_validate(record.result)


def request_result(session, principal, factory_id, request_id):
    get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    record = session.scalar(
        select(CollaborationRequestRecord).where(
            CollaborationRequestRecord.credential_id == principal.credential_id,
            CollaborationRequestRecord.request_id == request_id,
            CollaborationRequestRecord.operation == f"inbound.ensure:{factory_id}",
        )
    )
    if record is None:
        fail(404, "not_found", "请求尚未登记，可使用原请求重试")
    return {"requestId": request_id, "httpStatus": record.http_status, "result": record.result}


def content(session, service, principal, factory_id, document_id, version_id):
    get_factory(session, principal, factory_id, scope="purchases:read", active=True)
    row = session.execute(
        select(Document, Version)
        .join(Batch, Batch.id == Document.batch_id)
        .join(Version, Version.id == Document.version_id)
        .where(
            Document.id == document_id,
            Document.version_id == version_id,
            Batch.status == "success",
            Version.status == "confirmed",
            Version.storage_object_id == Document.storage_object_id,
            Version.content_type == "application/pdf",
        )
    ).first()
    if row is None or _owner(row[0], factory_aliases(session)) != factory_id:
        fail(404, "not_found", "指定进仓单版本不属于获授权工厂")
    file = _file(*row, factory_id).file
    if file.byte_size > MAX_FILE_BYTES:
        fail(413, "file_too_large", "进仓单超过下载限制")
    with service.open_verified(session, version_id) as source:
        data = source.read(MAX_FILE_BYTES + 1)
    if len(data) != file.byte_size or "sha256:" + sha256(data).hexdigest() != file.content_hash:
        fail(503, "source_unavailable", "进仓单内容校验失败")
    return data, file
