"""Versioned template assets for a confirmed invoice batch."""
import base64
import hashlib
from collections.abc import Callable
from io import BytesIO

from sqlalchemy.orm import Session

from mu_contract_api.modules.file_storage.models import StorageFileVersionRecord
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord


def queued_template(session: Session, batch: InvoiceBatchRecord, *, read_current: Callable[[], bytes]) -> dict:
    """Freeze bytes or an existing immutable ledger pointer without replica I/O."""
    saved = (batch.header_snapshot or {}).get("generation_template")
    if saved is not None:
        if not isinstance(saved, dict) or type(saved.get("confirmed_version")) is not int:
            raise ValueError("发票模板快照无效")
        if saved["confirmed_version"] > batch.confirmed_version:
            raise ValueError("发票模板快照版本无效")
        if saved["confirmed_version"] == batch.confirmed_version:
            version = session.get(StorageFileVersionRecord, saved.get("version_id"))
            if (version is None or version.status != "confirmed"
                or version.sha256 != saved.get("sha256")
                or version.storage_object_id != saved.get("storage_object_id")
                or version.operation_scope != f"invoice-template:{batch.id}:v{batch.confirmed_version}"):
                raise ValueError("发票模板快照与文件账本不一致")
            return {"sha256": version.sha256, "version_id": version.id}
    content = read_current()
    return {"sha256": hashlib.sha256(content).hexdigest(),
            "content_base64": base64.b64encode(content).decode("ascii")}


def decode_queued_template(saved: dict) -> bytes:
    content = base64.b64decode(saved["content_base64"], validate=True)
    if hashlib.sha256(content).hexdigest() != saved["sha256"]:
        raise ValueError("任务模板快照内容校验失败")
    return content


def resolved_template(
    session: Session,
    batch: InvoiceBatchRecord,
    *,
    file_service: DurableFileService,
    read_current: Callable[[], bytes],
    actor_account_id: str | None,
    verified_content: bytes | None = None,
) -> bytes:
    """Caller holds the batch lock and commits the reference with generation input."""
    saved = (batch.header_snapshot or {}).get("generation_template")
    if saved is not None:
        if not isinstance(saved, dict) or not isinstance(saved.get("confirmed_version"), int):
            raise ValueError("发票模板快照无效")
        if saved["confirmed_version"] > batch.confirmed_version:
            raise ValueError("发票模板快照版本无效")
        if saved["confirmed_version"] == batch.confirmed_version:
            version = session.get(StorageFileVersionRecord, saved.get("version_id"))
            if (
                version is None
                or version.status != "confirmed"
                or version.sha256 != saved.get("sha256")
                or version.storage_object_id != saved.get("storage_object_id")
                or version.operation_scope != f"invoice-template:{batch.id}:v{batch.confirmed_version}"
            ):
                raise ValueError("发票模板快照与文件账本不一致")
            if verified_content is None:
                with file_service.open_verified(session, version.id) as handle:
                    content = handle.read()
            else:
                content = verified_content
            if len(content) != version.byte_size or hashlib.sha256(content).hexdigest() != version.sha256:
                raise ValueError("发票模板快照内容校验失败")
            return content

    content = read_current()
    digest = hashlib.sha256(content).hexdigest()
    request = PublishRequest(
        logical_path=f"generated/invoice-batches/{batch.id}/templates/v{batch.confirmed_version}/{digest}.xlsx",
        file_name="commercial_invoice_template.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        operation_scope=f"invoice-template:{batch.id}:v{batch.confirmed_version}",
        idempotency_key=digest,
        actor_account_id=actor_account_id,
        owner=FileOwner(
            object_type="invoice_batch", object_id=batch.id, role="generation_template",
            link_key=f"v{batch.confirmed_version}", link_kind="snapshot",
        ),
    )
    with file_service.prepare_stream(request, BytesIO(content)) as prepared:
        pending = file_service.prepare_pending_version(session, request=request, prepared=prepared)
        receipt = file_service.publish_pending(pending, prepared=prepared)

    def persist_reference(confirmed):
        batch.header_snapshot = {
            **(batch.header_snapshot or {}),
            "generation_template": {
                "confirmed_version": batch.confirmed_version,
                "version_id": confirmed.version.id,
                "storage_object_id": confirmed.object.id,
                "sha256": digest,
            },
        }

    file_service.finalize_generated_version(
        session, pending=pending, receipt=receipt, business_writer=persist_reference,
    )
    return content
