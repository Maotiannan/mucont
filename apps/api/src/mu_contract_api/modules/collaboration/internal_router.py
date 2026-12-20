"""Operator-only collaboration controls; service identities cannot use them."""

from typing import Annotated, Literal
from fastapi import APIRouter, Depends, Query, Request, Response
from .staff_credit import visible_result, require_invoice, authorize_choice, authorized_page
from fastapi.security import HTTPBearer
from fastapi.responses import JSONResponse
from sqlalchemy import select
from mu_contract_api.core.dependencies import get_durable_file_service
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.file_storage.schemas import build_content_disposition
from mu_contract_api.modules.collaboration import bill_of_lading
from mu_contract_api.modules.collaboration import packing, packing_selection
from mu_contract_api.modules.collaboration.packing_source import (
    PackingSelection,
    PackingSource,
    get_packing_source,
)
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.platform.models import AuditLogRecord
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord
from mu_contract_api.modules.collaboration.credential_router import (
    Operator,
    Database,
    require_operator,
)
from mu_contract_api.modules.collaboration.credit import (
    CreditSelection,
    CreditSource,
    get_credit_source,
    select_credit,
)
from mu_contract_api.modules.platform.storage_access import storage_access

router = APIRouter(
    prefix="/platform/collaboration",
    tags=["collaboration-operator"],
    dependencies=[
        Depends(HTTPBearer(auto_error=False, scheme_name="OperatorSession")),
        Depends(require_operator),
    ],
)
Source = Annotated[CreditSource, Depends(get_credit_source)]
Packing = Annotated[PackingSource, Depends(get_packing_source)]


@router.get("/invoices/{batch_id}/packing/context")
def packing_context(batch_id: str, factory: Database):
    with factory() as session:
        batch = session.get(InvoiceBatchRecord, batch_id)
        if batch is None:
            fail(404, "not_found", "发票不存在")
        return {
            "version": batch.row_version,
            "choices": packing.choices(session, batch_id),
            "selections": (batch.header_snapshot or {}).get("packing_selections", {}),
        }


@router.get("/invoices/{batch_id}/packing/candidates")
def packing_candidates(
    batch_id: str,
    customer_id: str,
    factory_id: str,
    factory: Database,
    source: Packing,
    after: Annotated[str | None, Query(max_length=4096)] = None,
    source_kind: Literal["physical-packing", "category-workbook"] = "physical-packing",
):
    with factory() as session:
        _, provenance = packing.context(session, batch_id, customer_id, factory_id)
    if source_kind == "category-workbook":
        # Do not expose another customer's workbook simply because it is in
        # the same invoice or was made by the same factory.
        provenance = {
            key: row for key, row in provenance.items() if row["customerIds"] == {customer_id}
        }
        return source.category_source().page(factory_id, provenance, after)
    return source.page(factory_id, provenance, after)


@router.post("/invoices/{batch_id}/packing/preview")
@storage_access("database_read")
def packing_preview(batch_id: str, payload: PackingSelection, factory: Database, source: Packing):
    return packing_selection.enrich_preview(factory, batch_id, payload, source)


@router.post("/invoices/{batch_id}/packing/select")
@storage_access("file_write")
def packing_select(
    batch_id: str,
    payload: PackingSelection,
    factory: Database,
    source: Packing,
    operator: Operator,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    status, result = packing_selection.select_versions(
        factory, service, batch_id, payload, source, operator
    )
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/invoices/{batch_id}/packing/requests/{request_id}")
def packing_request_result(batch_id: str, request_id: str, factory: Database, operator: Operator):
    with factory() as session:
        _require_batch(session, batch_id)
        return packing_selection.request_result(session, batch_id, request_id, operator)


@router.get("/credit-records")
def credit_records(request: Request, source: Source, factory: Database, cursor: Annotated[str | None, Query(max_length=4096)] = None,
                   batch_id: str | None = None):
    if factory.kw.get("info",{}).get("staff"):
        return authorized_page(request,factory,source,batch_id,cursor)
    return source.page(cursor)


@router.post("/invoices/{batch_id}/credit-insurance/preview")
@storage_access("database_read")
def credit_preview(
    batch_id: str, payload: CreditSelection, source: Source, factory: Database, operator: Operator
):
    authorize_choice(factory,batch_id,payload)
    return visible_result(factory, select_credit(factory, batch_id, payload, source, operator, execute=False))


@router.post("/invoices/{batch_id}/credit-insurance/save")
def credit_save(
    batch_id: str, payload: CreditSelection, source: Source, factory: Database, operator: Operator
):
    authorize_choice(factory,batch_id,payload)
    return visible_result(factory, select_credit(factory, batch_id, payload, source, operator, execute=True))


@router.get("/invoices/{batch_id}/credit-insurance/requests/{request_id}")
def credit_request_result(batch_id: str, request_id: str, factory: Database, operator: Operator):
    from mu_contract_api.modules.collaboration.credit_v2 import request_result
    require_invoice(factory,batch_id)

    with factory() as session:
        receipt = request_result(session, batch_id, request_id, operator)
    return {**receipt, "result": visible_result(factory, receipt["result"], recheck=True)}


def _require_batch(session, batch_id):
    if session.get(InvoiceBatchRecord, batch_id) is None:
        fail(404, "not_found", "发票不存在")


@router.get("/invoices/{batch_id}/bill-of-lading/versions")
def native_bl_versions(
    batch_id: str,
    factory: Database,
    after: Annotated[str | None, Query(max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
):
    with factory() as session:
        _require_batch(session, batch_id)
        return bill_of_lading.versions(session, batch_id, after, limit)


@router.get("/invoices/{batch_id}/bill-of-lading/versions/{version_id}/content")
@storage_access("file_read")
def native_bl_content(
    batch_id: str,
    version_id: str,
    factory: Database,
    service: Annotated[DurableFileService, Depends(get_durable_file_service)],
):
    with factory() as session:
        _require_batch(session, batch_id)
        content, file = bill_of_lading.content(session, service, batch_id, version_id)
    return Response(
        content,
        media_type=file["contentType"],
        headers={
            "X-Content-Hash": file["contentHash"],
            "Content-Disposition": build_content_disposition("attachment", file["fileName"]),
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/invoices/{batch_id}/changes")
def native_changes(
    batch_id: str,
    factory: Database,
    after: Annotated[str | None, Query(max_length=36)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    with factory() as session:
        _require_batch(session, batch_id)
        query = select(AuditLogRecord).where(
            AuditLogRecord.object_type == "invoice_batch",
            AuditLogRecord.object_id == batch_id,
            AuditLogRecord.action.in_(
                [
                    "invoice.header.updated",
                    "invoice.credit_insurance.selected",
                    "invoice.collaboration.updated",
                    "invoice.bill_of_lading.replaced",
                    "invoice.packing.selected",
                    "invoice.packing.manual_replaced",
                    "invoice.confirmed",
                ]
            ),
        )
        if after:
            query = query.where(AuditLogRecord.id > after)
        records = session.scalars(query.order_by(AuditLogRecord.id).limit(limit + 1)).all()
        return {
            "items": [
                {
                    "id": row.id,
                    "action": row.action,
                    "createdAt": row.created_at,
                    "before": row.before,
                    "after": row.after,
                    "actor": (row.event_metadata or {}).get("actor")
                    or {"subject": row.actor_account_id, "displayName": row.actor_account_id},
                    "source": (row.event_metadata or {}).get("source"),
                    "requestId": row.correlation_id,
                }
                for row in records[:limit]
            ],
            "hasMore": len(records) > limit,
            "nextCursor": records[limit - 1].id if len(records) > limit else None,
        }
