"""White-listed logistics writes in the existing invoice version transaction."""

from datetime import UTC, datetime
from hashlib import sha256
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from pydantic.alias_generators import to_camel

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import Principal, fail
from mu_contract_api.modules.collaboration.models import (
    CollaborationCredentialRecord,
    CollaborationRequestRecord,
)
from mu_contract_api.modules.collaboration.purchases import utc_time
from mu_contract_api.modules.collaboration.invoice_document_fields import published_general_marks
from mu_contract_api.modules.collaboration.schemas import (
    CreditInsuranceView,
    InvoiceChange,
    InvoiceView,
    Page,
)
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.shipments.invoice_batches import (
    _mark_batch_dirty,
    _mark_shipment_waiting_after_invoice_change,
    preserve_invoice_order,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord as Batch,
    InvoiceFileSlotRecord as Slot,
)
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.shipments.workflow_state import InvoiceFileStatus
from mu_contract_api.modules.shipments.invoice_metadata import (
    DATE_FIELDS, apply_invoice_metadata, touch_invoice_metadata,
)



def _generated():
    return (
        select(Slot.id)
        .join(GeneratedFileRecord, GeneratedFileRecord.id == Slot.generated_file_id)
        .where(
            Slot.invoice_batch_id == Batch.id,
            Slot.version_number == Batch.published_version,
            Slot.status == InvoiceFileStatus.SUCCEEDED.value,
            Slot.output_kind.in_(["ci_xlsx", "inv_xlsx", "customer_combined_pdf", "inv_pdf"]),
            GeneratedFileRecord.object_type == "invoice_batch",
            GeneratedFileRecord.object_id == Batch.id,
            GeneratedFileRecord.version_number == Slot.version_number,
        )
        .exists()
    )


def view(batch: Batch, *, session: Session | None = None, general_mark: str | None = None) -> InvoiceView:
    if session is not None:
        general_mark = published_general_marks(session, [batch]).get(batch.id)
    header = batch.header_snapshot or {}
    selection = header.get("credit_insurance")
    insurance = None
    if isinstance(selection, dict) and isinstance(selection.get("companyName"), str):
        insurance = CreditInsuranceView(
            credit_record_id=selection.get("creditRecordId"),
            company_name=selection["companyName"],
            order_name=selection.get("orderName"),
            source_version=selection.get("sourceVersion"),
        )
    return InvoiceView(
        invoice_batch_id=batch.id,
        invoice_number=batch.invoice_number,
        carrier=header.get("carrier"),
        bill_of_lading_copy=header.get("bill_of_lading_copy"),
        credit_insurance=insurance,
        container_no=batch.container_no,
        bill_of_lading_no=batch.bill_of_lading_no,
        consignee=batch.consignee,
        general_mark=general_mark,
        **{key: header.get(key) for key in DATE_FIELDS},
        generated_version=batch.published_version,
        version=batch.row_version,
        working_version=batch.working_version,
        confirmed_version=batch.confirmed_version,
        edit_state=batch.edit_state,
        source_updated_at=utc_time(batch.updated_at),
    )


def transit_dates_by_number(session: Session, invoice_numbers: list[str]) -> list[dict]:
    """Use the same published invoices and confirmed header dates as the collaboration directory."""
    rows = session.execute(
        select(
            Batch.invoice_number,
            Batch.header_snapshot["estimated_arrival_date"].as_string(),
            Batch.header_snapshot["departure_date"].as_string(),
        ).where(Batch.invoice_number.in_(invoice_numbers), _generated())
    )
    return [
        {"invoiceNo": number, "estimatedArrivalDate": arrival, "departureDate": departure}
        for number, arrival, departure in rows
    ]


def get_invoice(session: Session, principal: Principal, batch_id: str) -> Batch:
    principal.require("invoices:read")
    batch = session.scalar(select(Batch).where(Batch.id == batch_id, _generated()))
    if batch is None:
        fail(404, "not_found", "不存在已成功生成的发票批次")
    return batch


def list_invoices(
    session: Session, principal: Principal, after: str | None, limit: int
) -> Page[InvoiceView]:
    principal.require("invoices:read")
    statement = select(Batch).where(_generated())
    if after:
        statement = statement.where(Batch.id > after)
    batches = session.scalars(statement.order_by(Batch.id).limit(limit + 1)).all()
    marks = published_general_marks(session, batches[:limit])
    return Page(
        items=[view(batch, general_mark=marks.get(batch.id)) for batch in batches[:limit]],
        has_more=len(batches) > limit,
        next_cursor=batches[limit - 1].id if len(batches) > limit else None,
    )


def _changes(batch: Batch, payload: InvoiceChange) -> dict:
    current = view(batch).model_dump()
    return {
        key: value
        for key, value in payload.fields.model_dump(exclude_unset=True).items()
        if current[key] != value
    }


def preview_change(
    session: Session, principal: Principal, batch_id: str, payload: InvoiceChange
) -> dict:
    principal.require("invoices:write")
    batch = get_invoice(session, principal, batch_id)
    if batch.row_version != payload.expected_version:
        fail(409, "version_conflict", "发票资料已变化，请保留草稿并重新核对")
    return {
        "invoice": view(batch, session=session).model_dump(by_alias=True),
        "changes": {to_camel(key): value for key, value in _changes(batch, payload).items()},
    }


def _lock_credential(session: Session, principal: Principal):
    credential = session.scalar(
        select(CollaborationCredentialRecord)
        .where(CollaborationCredentialRecord.id == principal.credential_id)
        .with_for_update(read=True)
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
    current.require("invoices:read")
    current.require("invoices:write")
    if current.factory_ids or 'factories:all' in current.scopes:
        fail(403, "forbidden", "工厂服务身份不可修改单证")


def _claim(
    session: Session, principal: Principal, batch_id: str, payload, operation: str = "invoice.patch",
    *, target_version_id: str | None = None,
):
    canonical = json.dumps(
        {
            "target": batch_id,
            **({"versionId": target_version_id} if target_version_id is not None else {}),
            "operation": operation,
            "payload": payload.model_dump(mode="json", exclude_unset=True),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = sha256(canonical.encode()).hexdigest()
    data = dict(
        id=new_compact_id("creq"),
        credential_id=principal.credential_id,
        request_id=payload.request_id,
        resource_id=batch_id,
        operation=operation,
        payload_sha256=digest,
        actor=payload.actor.model_dump(by_alias=True),
        created_at=datetime.now(UTC).isoformat(),
    )
    # One uncommitted journal row claims a key. A concurrent retry waits for the
    # first transaction, then sees its result. A rollback leaves no false success.
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif session.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError("collaboration requires PostgreSQL or isolated SQLite")
    session.execute(
        insert(CollaborationRequestRecord)
        .values(**data)
        .on_conflict_do_nothing(index_elements=["credential_id", "request_id"])
    )
    record = session.scalar(
        select(CollaborationRequestRecord)
        .where(
            CollaborationRequestRecord.credential_id == principal.credential_id,
            CollaborationRequestRecord.request_id == payload.request_id,
        )
        .with_for_update()
    )
    if record.payload_sha256 != digest:
        fail(409, "request_id_reused", "此 requestId 已用于不同的请求内容")
    return record


def apply_change(
    session_factory: sessionmaker[Session],
    principal: Principal,
    batch_id: str,
    payload: InvoiceChange,
) -> tuple[int, dict]:
    with session_scope(session_factory) as session:
        _lock_credential(session, principal)
        record = _claim(session, principal, batch_id, payload)
        if record.http_status is not None:
            return record.http_status, record.result
        batch = lock_invoice_batch(session, batch_id)
        if batch is None or not session.scalar(
            select(Batch.id).where(Batch.id == batch_id, _generated())
        ):
            record.http_status, record.result = (
                404,
                {"detail": {"code": "not_found", "message": "不存在已成功生成的发票批次"}},
            )
        elif batch.row_version != payload.expected_version:
            record.http_status, record.result = (
                409,
                {
                    "detail": {
                        "code": "version_conflict",
                        "message": "发票资料已变化，请保留草稿并重新核对",
                    }
                },
            )
        else:
            record.before = view(batch, session=session).model_dump(by_alias=True)
            changes = _changes(batch, payload)
            if changes:
                apply_invoice_metadata(batch, {key:value for key,value in changes.items() if key in DATE_FIELDS}, touch=False)
                content_changed = False
                for key, value in changes.items():
                    if key not in DATE_FIELDS:
                        setattr(batch, key, value)
                        content_changed = True
                if content_changed:
                    preserve_invoice_order(session, batch)
                    _mark_batch_dirty(batch)
                    _mark_shipment_waiting_after_invoice_change(session, batch)
                else:
                    touch_invoice_metadata(batch)
            record.after = view(batch, general_mark=record.before.get("generalMark")).model_dump(by_alias=True)
            audit_id = new_compact_id("audit")
            event = record_audit_event(
                AuditEventInput(
                    action="invoice.collaboration.updated",
                    object_type="invoice_batch",
                    object_id=batch.id,
                    before=record.before,
                    after=record.after,
                    correlation_id=payload.request_id,
                    metadata={
                        "source": "collaboration-v1",
                        "serviceId": principal.service_id,
                        "credentialId": principal.credential_id,
                        "actor": record.actor,
                        "requestId": payload.request_id,
                        "changed": bool(changes),
                    },
                ),
                now=record.created_at,
            )
            persist_audit_event(session, event, record_id=audit_id)
            record.http_status, record.result = (
                200,
                {
                    "requestId": payload.request_id,
                    "auditId": audit_id,
                    "changed": bool(changes),
                    "invoice": record.after,
                },
            )
        record.completed_at = datetime.now(UTC).isoformat()
        return record.http_status, record.result


def request_result(session: Session, principal: Principal, request_id: str) -> dict:
    principal.require("invoices:read")
    record = session.scalar(
        select(CollaborationRequestRecord).where(
            CollaborationRequestRecord.credential_id == principal.credential_id,
            CollaborationRequestRecord.request_id == request_id,
        )
    )
    if record is None:
        fail(404, "not_found", "请求尚未完成或不存在；可使用原请求安全重试")
    return {
        "requestId": record.request_id,
        "httpStatus": record.http_status,
        "result": record.result,
        "completedAt": record.completed_at,
    }


def list_changes(
    session: Session, principal: Principal, batch_id: str, after: str | None, limit: int
):
    get_invoice(session, principal, batch_id)
    statement = select(CollaborationRequestRecord).where(
        CollaborationRequestRecord.credential_id == principal.credential_id,
        CollaborationRequestRecord.resource_id == batch_id,
        CollaborationRequestRecord.http_status.is_not(None),
    )
    if after:
        statement = statement.where(CollaborationRequestRecord.id > after)
    rows = session.scalars(statement.order_by(CollaborationRequestRecord.id).limit(limit + 1)).all()
    return {
        "items": [
            {
                "id": row.id,
                "requestId": row.request_id,
                "actor": row.actor,
                "before": row.before,
                "after": row.after,
                "httpStatus": row.http_status,
                "createdAt": row.created_at,
            }
            for row in rows[:limit]
        ],
        "hasMore": len(rows) > limit,
        "nextCursor": rows[limit - 1].id if len(rows) > limit else None,
    }
