"""Recoverable immutable B/L publication followed by one invoice transaction."""

from contextlib import ExitStack
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import errno
import os
import stat

from sqlalchemy import select
from PIL import Image

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration import invoices
from mu_contract_api.modules.collaboration.schemas import BillOfLadingFile, BillOfLadingUpload, InvoiceWriteRequest, Page
from mu_contract_api.modules.file_storage.models import (
    StorageFileVersionRecord as Version,
    StorageObjectLinkRecord as Link,
)
from mu_contract_api.modules.file_storage.repository import soft_delete_link
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest, ReplicaUnavailableError
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch

MAX_BYTES = 20 * 1024 * 1024


def preview(session, principal, batch_id, payload):
    principal.require("invoices:write")
    batch = invoices.get_invoice(session, principal, batch_id)
    if batch.row_version != payload.expected_version:
        fail(409, "version_conflict", "发票已变化，请重新预览后上传")
    return {
        "version": batch.row_version,
        "previous": (batch.header_snapshot or {}).get("bill_of_lading_copy"),
        "fileName": payload.file_name,
        "contentHash": payload.content_hash,
        "byteSize": payload.byte_size,
    }


def validate_bytes(payload, content):
    if (
        len(content) != payload.byte_size
        or "sha256:" + sha256(content).hexdigest() != payload.content_hash
    ):
        fail(422, "validation_failed", "文件大小或hash与预检不一致")
    if payload.content_type == "application/pdf":
        from pypdf import PdfReader

        try:
            if not content.startswith(b"%PDF-") or not len(PdfReader(BytesIO(content)).pages):
                raise ValueError("invalid PDF")
        except Exception:
            fail(422, "validation_failed", "B/L PDF不能读取或没有页面")
    else:
        try:
            with Image.open(BytesIO(content)) as image:
                if image.format != {"image/png": "PNG", "image/jpeg": "JPEG"}[payload.content_type]:
                    raise ValueError("wrong image format")
                image.verify()
        except Exception:
            fail(422, "validation_failed", "B/L图片格式不正确")


def _file_view(version):
    return BillOfLadingFile(
        version_id=version.id,
        content_hash="sha256:" + version.sha256,
        file_name=version.file_name,
        content_type=version.content_type,
        byte_size=version.byte_size,
        created_at=version.created_at.isoformat(),
    ).model_dump(by_alias=True)


def _read_staged_file(nas_root: Path, payload: BillOfLadingUpload) -> bytes:
    extension = {"application/pdf": "pdf", "image/jpeg": "jpeg", "image/png": "png"}[payload.content_type]
    digest = payload.content_hash.removeprefix("sha256:")
    name = f"bl-{digest}.{extension}"
    # Pin each directory while opening the child. The request supplies no path.
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as handles:
            parent = os.open(nas_root, directory_flags)
            handles.callback(os.close, parent)
            for component in ("collaboration", "files"):
                parent = os.open(component, directory_flags, dir_fd=parent)
                handles.callback(os.close, parent)
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            except FileNotFoundError:
                fail(404, "staged_file_not_found", "协作暂存区没有对应的提单文件")
            handles.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size != payload.byte_size:
                fail(422, "validation_failed", "暂存提单类型或大小与预检不一致")
            with os.fdopen(fd, "rb", closefd=False) as stream:
                return stream.read(payload.byte_size + 1)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            fail(422, "validation_failed", "暂存提单必须是普通文件")
        fail(503, "source_unavailable", "提单暂存目录暂时不可读")


def upload_from_nas(factory, service, principal, batch_id, payload, nas_root):
    # A completed request survives cleanup of its staged file. Roll back the
    # preliminary claim on exit; only the immutable-version reservation commits it.
    with factory() as session:
        invoices._lock_credential(session, principal)
        record = invoices._claim(session, principal, batch_id, payload, "invoice.bl.upload")
        if record.http_status is not None:
            return record.http_status, record.result
        preview(session, principal, batch_id, payload)
    content = _read_staged_file(nas_root, payload)
    try:
        return upload(factory, service, principal, batch_id, payload, content, nas_only=True)
    except ReplicaUnavailableError:
        fail(503, "source_unavailable", "NAS 提单归档暂时不可用，可用原请求重试")


def upload(factory, service, principal, batch_id, payload: BillOfLadingUpload, content: bytes, *, nas_only=False):
    validate_bytes(payload, content)
    key = sha256(f"{principal.credential_id}:{payload.request_id}".encode()).hexdigest()
    request = PublishRequest(
        logical_path=f"collaboration/bill-of-lading/{batch_id}/{key}",
        file_name=payload.file_name,
        content_type=payload.content_type,
        operation_scope=f"collaboration-bl:{principal.credential_id}",
        idempotency_key=payload.request_id,
        owner=FileOwner(
            object_type="invoice_batch",
            object_id=batch_id,
            role="bill_of_lading",
            link_key=key,
            link_kind="snapshot",
        ),
    )
    with service.prepare_stream(request, BytesIO(content)) as prepared:
        with session_scope(factory) as session:
            invoices._lock_credential(session, principal)
            record = invoices._claim(session, principal, batch_id, payload, "invoice.bl.upload")
            if record.http_status is not None:
                return record.http_status, record.result
            preview(session, principal, batch_id, payload)
            # Reserve the full request identity with the durable pending
            # version. Concurrent retries serialize here, not across file IO.
            pending = service.prepare_pending_version(session, request=request, prepared=prepared)
        receipt = service.publish_pending(pending, prepared=prepared, nas_only=nas_only)
        with session_scope(factory) as session:
            invoices._lock_credential(session, principal)
            record = invoices._claim(session, principal, batch_id, payload, "invoice.bl.upload")
            if record.http_status is not None:
                return record.http_status, record.result
            batch = lock_invoice_batch(session, batch_id)
            invoices.get_invoice(session, principal, batch_id)
            if batch.row_version != payload.expected_version:
                record.http_status = 409
                record.result = {
                    "detail": {
                        "code": "version_conflict",
                        "message": "文件已归档但发票已变化，未关联；请重新预览",
                    }
                }
            else:
                record.before = invoices.view(batch, session=session).model_dump(by_alias=True)

                def associate(confirmed):
                    invoices.apply_invoice_metadata(batch, {
                        "bill_of_lading_copy": _file_view(confirmed.version),
                    })

                service.finalize_generated_version(
                    session, pending=pending, receipt=receipt, business_writer=associate
                )
                record.after = invoices.view(batch, general_mark=record.before.get("generalMark")).model_dump(by_alias=True)
                audit_id = new_compact_id("audit")
                event = record_audit_event(
                    AuditEventInput(
                        action="invoice.bill_of_lading.replaced",
                        object_type="invoice_batch",
                        object_id=batch_id,
                        before=record.before,
                        after=record.after,
                        correlation_id=payload.request_id,
                        metadata={
                            "source": "collaboration-v1",
                            "serviceId": principal.service_id,
                            "credentialId": principal.credential_id,
                            "actor": record.actor,
                            "requestId": payload.request_id,
                        },
                    ),
                    now=record.created_at,
                )
                persist_audit_event(session, event, record_id=audit_id)
                record.http_status = 200
                record.result = {
                    "requestId": payload.request_id,
                    "auditId": audit_id,
                    "changed": True,
                    "invoice": record.after,
                }
            record.completed_at = datetime.now(UTC).isoformat()
            return record.http_status, record.result


def _bindings(batch_id):
    return (
        select(Version, Link).select_from(Version)
        .join(Link, Link.version_id == Version.id)
        .where(
            Link.owner_type == "invoice_batch",
            Link.owner_id == batch_id,
            Link.role == "bill_of_lading",
            Link.link_kind == "snapshot",
            Link.deleted_at.is_(None),
            Version.status == "confirmed",
        )
    )


def versions(session, batch_id, after, limit):
    query = _bindings(batch_id).with_only_columns(Version).distinct()
    if after:
        query = query.where(Version.id > after)
    records = session.scalars(query.order_by(Version.id).limit(limit + 1)).all()
    return Page[BillOfLadingFile](
        items=[_file_view(v) for v in records[:limit]],
        has_more=len(records) > limit,
        next_cursor=records[limit - 1].id if len(records) > limit else None,
    )


def content(session, service, batch_id, version_id):
    version = session.scalar(_bindings(batch_id).where(Version.id == version_id))
    if version is None:
        fail(404, "not_found", "B/L版本不存在或不属于当前发票")
    with service.open_verified(session, version.id) as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) != version.byte_size or sha256(data).hexdigest() != version.sha256:
        fail(503, "source_unavailable", "B/L文件校验失败")
    return data, _file_view(version)


def delete_version(
    factory, principal, batch_id, version_id, payload: InvoiceWriteRequest, *, recovery_days
):
    principal.require("invoices:write")
    with session_scope(factory) as session:
        invoices._lock_credential(session, principal)
        record = invoices._claim(
            session, principal, batch_id, payload, "invoice.bl.delete", target_version_id=version_id
        )
        if record.http_status is not None:
            return record.http_status, record.result

        batch = lock_invoice_batch(session, batch_id)
        invoices.get_invoice(session, principal, batch_id)
        bindings = session.execute(_bindings(batch_id).where(Version.id == version_id)).all()
        if not bindings:
            record.http_status = 404
            record.result = {"detail": {"code": "not_found", "message": "发票中没有此 B/L 版本"}}
        elif batch.row_version != payload.expected_version:
            record.http_status = 409
            record.result = {
                "detail": {"code": "version_conflict", "message": "发票已变化，请刷新后再删除"}
            }
        else:
            record.before = invoices.view(batch, session=session).model_dump(by_alias=True)
            deleted = _file_view(bindings[0][0])
            for _, link in bindings:
                soft_delete_link(session, link.id, recovery_days=recovery_days)
            current = record.before["billOfLadingCopy"]
            if current and current["versionId"] == version_id:
                # Binding time orders completed uploads. Versions may have been prepared earlier.
                previous = session.scalar(
                    _bindings(batch_id).order_by(Link.created_at.desc(), Link.id.desc()).limit(1)
                )
                invoices.apply_invoice_metadata(
                    batch,
                    {
                        "bill_of_lading_copy": _file_view(previous) if previous else None,
                    },
                    touch=False,
                )
            invoices.touch_invoice_metadata(batch)
            record.after = invoices.view(
                batch, general_mark=record.before.get("generalMark")
            ).model_dump(by_alias=True)
            audit_id = new_compact_id("audit")
            event = record_audit_event(
                AuditEventInput(
                    action="invoice.bill_of_lading.deleted",
                    object_type="invoice_batch",
                    object_id=batch_id,
                    before=record.before,
                    after=record.after,
                    correlation_id=payload.request_id,
                    metadata={
                        "source": "collaboration-v1",
                        "credentialId": principal.credential_id,
                        "serviceId": principal.service_id,
                        "actor": record.actor,
                        "requestId": payload.request_id,
                        "deletedVersionId": version_id,
                        "deletedFile": deleted,
                    },
                ),
                now=record.created_at,
            )
            persist_audit_event(session, event, record_id=audit_id)
            record.http_status = 200
            record.result = {
                "requestId": payload.request_id,
                "auditId": audit_id,
                "changed": True,
                "deletedVersionId": version_id,
                "invoice": record.after,
            }
        record.completed_at = datetime.now(UTC).isoformat()
        return record.http_status, record.result
