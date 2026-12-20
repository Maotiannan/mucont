"""Recoverable explicit PD selection, immutable receipts and existing file slots."""

from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
import json

from fastapi import HTTPException
from sqlalchemy import select

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration import packing
from mu_contract_api.modules.collaboration.models import (
    CollaborationPackingRequestRecord as Request,
    CollaborationPackingClaimRecord as Claim,
)
from mu_contract_api.modules.collaboration.packing_source import XLSX_MIME
from mu_contract_api.modules.collaboration.packing_workbook import combine_workbooks
from mu_contract_api.modules.documents.models import GeneratedFileRecord
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord as Version,
    StorageObjectLinkRecord as Link,
)
from mu_contract_api.modules.file_storage.schemas import (
    FileOwner,
    PublishRequest,
    ReplicaUnavailableError,
)
from mu_contract_api.modules.shipments.invoice_batches import (
    _mark_batch_dirty,
    _mark_shipment_waiting_after_invoice_change,
    preserve_invoice_order,
)
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord, InvoiceFileSlotRecord
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput


def _insert(session):
    if session.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif session.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise RuntimeError("PD selection requires PostgreSQL or isolated SQLite")
    return insert


def _payload_hash(batch_id, payload):
    return sha256(
        json.dumps(
            {"batch": batch_id, "payload": payload.model_dump(mode="json", exclude_none=True)},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def _claim(session, batch_id, payload, operator):
    digest = _payload_hash(batch_id, payload)
    session.execute(
        _insert(session)(Request)
        .values(
            id=new_compact_id("preq"),
            actor_id=operator,
            request_id=payload.request_id,
            invoice_batch_id=batch_id,
            payload_sha256=digest,
            created_at=datetime.now(UTC).isoformat(),
        )
        .on_conflict_do_nothing(index_elements=["actor_id", "request_id"])
    )
    record = session.scalar(
        select(Request)
        .where(Request.actor_id == operator, Request.request_id == payload.request_id)
        .with_for_update()
    )
    if record.payload_sha256 != digest:
        fail(409, "request_id_reused", "此请求编号已用于其他码单选择")
    return record


def request_result(session, batch_id, request_id, operator):
    record = session.scalar(
        select(Request).where(
            Request.actor_id == operator,
            Request.invoice_batch_id == batch_id,
            Request.request_id == request_id,
        )
    )
    if record is None:
        fail(404, "not_found", "请求尚未登记，请查询或用原请求重试")
    return {"requestId": request_id, "httpStatus": record.http_status, "result": record.result}


def _existing_file(session, batch, customer_id):
    return session.scalar(
        select(GeneratedFileRecord)
        .join(
            InvoiceFileSlotRecord, InvoiceFileSlotRecord.generated_file_id == GeneratedFileRecord.id
        )
        .where(
            InvoiceFileSlotRecord.invoice_batch_id == batch.id,
            InvoiceFileSlotRecord.version_number == batch.confirmed_version,
            InvoiceFileSlotRecord.customer_id == customer_id,
            InvoiceFileSlotRecord.output_kind == "pd_xlsx",
            InvoiceFileSlotRecord.status == "已生成",
            GeneratedFileRecord.snapshot["source"]
            .as_string()
            .in_(["durable_upload", "collaboration_packing"]),
        )
    )


def validate_ownership(session, versions, customer_id, batch_id, *, check_images=True):
    scopes = {}
    for data in versions:
        factory_id = data["factoryId"]
        if factory_id not in scopes:
            _, scopes[factory_id] = packing.context(session, batch_id, customer_id, factory_id)
        if data.get("sourceKind") == "category-workbook":
            packing.validate_packing(data, scopes[factory_id], customer_id, factory_id)
            continue
        claim = session.get(Claim, data["packingListId"])
        if claim is not None and (
            claim.invoice_batch_id != batch_id or claim.factory_id != factory_id
        ):
            fail(409, "packing_already_claimed", "此物理码单已选入其他发票，不能跨票重复计箱")
        review = packing.validate_packing(data, scopes[factory_id], customer_id, factory_id)
        if review["blockers"]:
            fail(422, "packing_blocked", "；".join(review["blockers"]))
        for box in data["packing"]["boxes"]:
            for row in box["rows"]:
                style = row["styleImage"]
                if style is None or not check_images:
                    continue
                # Historical ownership, not today's active image pointer. A
                # later source replacement must not alter frozen packing data.
                owned = session.scalar(
                    select(Version.id)
                    .join(Link, Link.version_id == Version.id)
                    .where(
                        Version.id == style.get("version"),
                        Version.storage_object_id == style["id"],
                        Version.sha256 == style["hash"],
                        Version.status == "confirmed",
                        Link.owner_type == "product",
                        Link.owner_id == row["productId"],
                        Link.role == "product_image",
                    )
                )
                if not owned:
                    fail(422, "image_owner_mismatch", "款式图历史版本无法对应源采购产品，未选入")


def enrich_preview(factory, batch_id, payload, source):
    result = packing.preview(factory, batch_id, payload, source)
    with factory() as session:
        batch = session.get(InvoiceBatchRecord, batch_id)
        try:
            validate_ownership(
                session,
                result["versions"],
                payload.customer_id,
                batch_id,
            )
        except HTTPException as exc:
            if exc.status_code not in {409, 422}:
                raise
            result["blockers"].append(exc.detail["message"])
        existing = _existing_file(session, batch, payload.customer_id)
        result["existingFile"] = (
            {
                "fileName": existing.file_name,
                "fileHash": existing.file_hash,
                "source": existing.snapshot.get("source"),
            }
            if existing
            else None
        )
        if (existing or result["previous"]) and not payload.replace_existing:
            result["blockers"].append("当前已有PD，须明确确认替换；原文件和历史版本保留")
        for version in result["versions"]:
            if version.get("sourceKind") == "category-workbook":
                continue
            claim = session.get(Claim, version["packingListId"])
            if claim is not None and claim.invoice_batch_id != batch_id:
                result["blockers"].append("码单已选入其他发票，不可重复计箱")
    result["canSelect"] = not result["blockers"]
    return result


def select_versions(factory, service, batch_id, payload, source, operator):
    try:
        return _select_versions(factory, service, batch_id, payload, source, operator)
    except (HTTPException, ReplicaUnavailableError):
        # Upstream I/O intentionally happens without a business lock. An
        # identical sibling can commit during that window, so its immutable
        # receipt takes precedence over a late stale-preview/source error.
        with factory() as session:
            record = session.scalar(
                select(Request).where(
                    Request.actor_id == operator,
                    Request.request_id == payload.request_id,
                    Request.invoice_batch_id == batch_id,
                    Request.payload_sha256 == _payload_hash(batch_id, payload),
                )
            )
            if record is not None and record.http_status is not None:
                return record.http_status, record.result
        raise


def _select_versions(factory, service, batch_id, payload, source, operator):
    # Register identity first; completed retries do not depend on upstream.
    with session_scope(factory) as session:
        if session.get(InvoiceBatchRecord, batch_id) is None:
            fail(404, "not_found", "发票不存在")
        record = _claim(session, batch_id, payload, operator)
        if record.http_status is not None:
            return record.http_status, record.result
        batch = lock_invoice_batch(session, batch_id)
        if batch is None or batch.row_version != payload.expected_version:
            fail(409, "version_conflict", "发票已变化，请重新预览")
        current = (
            (batch.header_snapshot or {}).get("packing_selections", {}).get(payload.customer_id)
        )
        requested = [
            {
                **ref.model_dump(by_alias=True, exclude_none=True),
                "factoryId": ref.factory_id or payload.factory_id,
            }
            for ref in payload.references
        ]
        current_refs = [
            {
                **{key: ref[key] for key in ("packingListId", "version", "contentHash")},
                "factoryId": ref.get("factoryId") or current.get("factoryId"),
                **({"sourceKind": ref["sourceKind"]} if ref.get("sourceKind") else {}),
            }
            for ref in (current or {}).get("references", [])
        ]
        if current and current_refs == requested:
            record.http_status = 200
            record.result = {
                "requestId": payload.request_id,
                "changed": False,
                "version": batch.row_version,
                "workingVersion": batch.working_version,
                "selection": current,
                "requiresConfirmation": batch.confirmed_version != batch.working_version,
            }
            return record.http_status, record.result
    review = enrich_preview(factory, batch_id, payload, source)
    if not review["canSelect"]:
        fail(422, "packing_blocked", "；".join(review["blockers"]))
    with factory() as session:
        validate_ownership(
            session,
            review["versions"],
            payload.customer_id,
            batch_id,
        )
    contents = []
    for reference, data in zip(payload.references, review["versions"], strict=True):
        factory_id = reference.factory_id or payload.factory_id
        content = source.content(
            reference, factory_id, review["purchaseOrderLineIdsByFactory"][factory_id]
        )
        if data.get("sourceKind") == "category-workbook" and len(content) != data["byteSize"]:
            fail(409, "source_version_conflict", "品类码单字节数与指定版本元数据不一致")
        # styleImage.hash identifies the frozen ORIGINAL. The producer crops /
        # resizes that image for XLSX, whose immutable bytes have a separate SHA.
        # Its authenticated exact-version route binds the workbook to the same
        # structural hash; original identity/ownership is checked above.
        contents.append(content)
        if sum(map(len, contents)) > 80 * 1024 * 1024:
            fail(422, "validation_failed", "本次选入文件合计超过80MiB，请缩小范围")
    output = combine_workbooks(contents)
    key = sha256(f"{operator}:{payload.request_id}".encode()).hexdigest()
    with ExitStack() as stack:
        publications = []
        for index, content in enumerate([*contents, output]):
            is_output = index == len(contents)
            name = (
                "Packing Details.xlsx"
                if is_output
                else f"{payload.references[index].packing_list_id}-v{payload.references[index].version}.xlsx"
            )
            request = PublishRequest(
                logical_path=f"collaboration/packing/{batch_id}/{key}/{index}.xlsx",
                file_name=name,
                content_type=XLSX_MIME,
                operation_scope=f"collaboration-packing:{operator}",
                idempotency_key=f"{payload.request_id}:{index}",
                actor_account_id=operator,
                owner=FileOwner(
                    object_type="invoice_batch",
                    object_id=batch_id,
                    role="packing_detail" if is_output else "packing_source",
                    link_key=f"{key}:{index}",
                    link_kind="snapshot",
                ),
            )
            prepared = stack.enter_context(service.prepare_stream(request, BytesIO(content)))
            publications.append((request, prepared))
        with session_scope(factory) as session:
            record = _claim(session, batch_id, payload, operator)
            if record.http_status is not None:
                return record.http_status, record.result
            batch = lock_invoice_batch(session, batch_id)
            if batch is None or batch.row_version != payload.expected_version:
                fail(409, "version_conflict", "发票已变化，请重新预览")
            validate_ownership(
                session,
                review["versions"],
                payload.customer_id,
                batch_id,
            )
            pending = [
                service.prepare_pending_version(session, request=req, prepared=prepared)
                for req, prepared in publications
            ]
        receipts = [
            service.publish_pending(item, prepared=prepared)
            for item, (_, prepared) in zip(pending, publications, strict=True)
        ]
        with session_scope(factory) as session:
            record = _claim(session, batch_id, payload, operator)
            if record.http_status is not None:
                return record.http_status, record.result
            batch = lock_invoice_batch(session, batch_id)
            if batch is None or batch.row_version != payload.expected_version:
                record.http_status = 409
                record.result = {
                    "detail": {
                        "code": "version_conflict",
                        "message": "文件已归档但发票已变化，未替换PD；请重新预览",
                    }
                }
                return record.http_status, record.result
            validate_ownership(
                session,
                review["versions"],
                payload.customer_id,
                batch_id,
            )
            for data in sorted(review["versions"], key=lambda data: data["packingListId"]):
                if data.get("sourceKind") == "category-workbook":
                    # This is a shared free document, not a claim of physical
                    # boxes. It must not acquire the old cross-invoice box lock.
                    continue
                session.execute(
                    _insert(session)(Claim)
                    .values(
                        packing_list_id=data["packingListId"],
                        invoice_batch_id=batch_id,
                        factory_id=data["factoryId"],
                        created_at=datetime.now(UTC).isoformat(),
                    )
                    .on_conflict_do_nothing(index_elements=["packing_list_id"])
                )
                claim = session.scalar(
                    select(Claim)
                    .where(Claim.packing_list_id == data["packingListId"])
                    .with_for_update()
                )
                if claim.invoice_batch_id != batch_id or claim.factory_id != data["factoryId"]:
                    fail(409, "packing_already_claimed", "此物理码单已被其他发票选入")
            published = [
                service.finalize_generated_version(
                    session, pending=item, receipt=receipt, business_writer=lambda confirmed: None
                ).publication
                for item, receipt in zip(pending, receipts, strict=True)
            ]
            previous = (
                (batch.header_snapshot or {}).get("packing_selections", {}).get(payload.customer_id)
            )
            preserve_invoice_order(session, batch)
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
            final = published[-1]
            generated = GeneratedFileRecord(
                id=new_compact_id("generated-file"),
                output_kind="pd_xlsx",
                object_type="invoice_batch",
                object_id=batch_id,
                version_number=batch.working_version,
                file_name=final.version.file_name,
                storage_path=final.object.storage_path,
                storage_object_id=final.object.id,
                version_id=final.version.id,
                mime_type=XLSX_MIME,
                file_size=final.version.byte_size,
                file_hash=final.version.sha256,
                created_at=datetime.now(UTC).isoformat(),
                created_by_account_id=operator,
                snapshot={
                    "source": "collaboration_packing",
                    "customer_id": payload.customer_id,
                    "request_id": payload.request_id,
                },
            )
            session.add(generated)
            selection = {
                "factoryId": payload.factory_id,
                "factoryIds": sorted({data["factoryId"] for data in review["versions"]}),
                "customerId": payload.customer_id,
                "generatedFileId": generated.id,
                "versionId": final.version.id,
                "fileHash": final.version.sha256,
                "fileName": final.version.file_name,
                "references": [
                    {
                        **data,
                        "storedVersionId": stored.version.id,
                        "fileHash": stored.version.sha256,
                    }
                    for data, stored in zip(review["versions"], published[:-1], strict=True)
                ],
                "reviews": review["reviews"],
                "summary": review["summary"],
                "selectedAt": datetime.now(UTC).isoformat(),
                "selectedBy": operator,
                "requestId": payload.request_id,
            }
            batch.header_snapshot = {
                **(batch.header_snapshot or {}),
                "packing_selections": {
                    **(batch.header_snapshot or {}).get("packing_selections", {}),
                    payload.customer_id: selection,
                },
            }
            audit_id = new_compact_id("audit")
            event = record_audit_event(
                AuditEventInput(
                    actor_account_id=operator,
                    action="invoice.packing.selected",
                    object_type="invoice_batch",
                    object_id=batch_id,
                    before={"packingSelection": previous},
                    after={"packingSelection": selection},
                    correlation_id=payload.request_id,
                    metadata={"source": "operator", "requestId": payload.request_id},
                ),
                now=datetime.now(UTC).isoformat(),
            )
            persist_audit_event(session, event, record_id=audit_id)
            record.http_status = 200
            record.result = {
                "requestId": payload.request_id,
                "auditId": audit_id,
                "version": batch.row_version,
                "workingVersion": batch.working_version,
                "selection": selection,
                "requiresConfirmation": True,
            }
            return record.http_status, record.result


def attach_confirmed_slots(session, batch):
    """Invoked within the existing confirmation transaction, not at selection."""
    for customer_id, selection in (
        (batch.header_snapshot or {}).get("packing_selections", {}).items()
    ):
        validate_ownership(
            session,
            selection["references"],
            customer_id,
            batch.id,
            check_images=False,
        )
        slot = session.scalar(
            select(InvoiceFileSlotRecord).where(
                InvoiceFileSlotRecord.invoice_batch_id == batch.id,
                InvoiceFileSlotRecord.version_number == batch.confirmed_version,
                InvoiceFileSlotRecord.customer_id == customer_id,
                InvoiceFileSlotRecord.output_kind == "pd_xlsx",
            )
        )
        if slot is None:
            fail(422, "packing_blocked", "所选码单客户已不属于当前发票，请重新核对")
        generated = session.get(GeneratedFileRecord, selection["generatedFileId"])
        if generated is None:
            fail(409, "packing_blocked", "已选码单文件记录缺失，未确认发票")
        slot.generated_file_id = generated.id
        slot.status = "已生成"
        slot.error_message = None
        slot.attempt_count += 1
