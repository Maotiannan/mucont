from __future__ import annotations

import base64
from datetime import datetime
import re

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from .access import has_references, profile_labels, require_manager
from .identity import directory_aliases
from mu_contract_api.modules.factories.ai_recognition import recognize_factory_attachment
from mu_contract_api.modules.factories.identity import (
    PLACEHOLDER_FACTORY_SHORT_NAMES, lock_factory_directory, name_key,
)
from mu_contract_api.modules.factories.models import (
    FactoryProfileAttachmentRecord,
    FactoryProfileRecognitionRunRecord,
    FactoryProfileRecord,
)
from mu_contract_api.modules.factories.schemas import (
    ExternalFactoryProfileLookupOutput,
    FactoryProfileAttachmentInput,
    FactoryProfileAttachmentOutput,
    FactoryProfileInput,
    FactoryProfileListOutput,
    FactoryProfileOutput,
    FactoryRecognitionApplyInput,
    FactoryRecognitionConflictOutput,
    FactoryRecognitionRunOutput,
)
from mu_contract_api.modules.file_storage.repository import (
    claim_confirmed_upload_reference,
    link_version,
    soft_delete_matching_links,
)
from mu_contract_api.modules.file_storage.schemas import FileOwner, PublishRequest
from mu_contract_api.modules.file_storage.service import DurableFileService
from mu_contract_api.modules.platform.ai_vision_settings import get_ai_vision_settings
from mu_contract_api.modules.platform.models import StorageObjectRecord
from mu_contract_api.modules.platform.storage import LocalStorageService


class FactoryProfileConflictError(ValueError):
    pass


class FactoryLookupNotFoundError(LookupError):
    pass


class FactoryLookupMultipleError(ValueError):
    pass


AI_FACTORY_FIELDS = [
    "full_name",
    "production_address",
    "unified_social_credit_code",
    "payment_name",
    "bank_account",
    "bank_name",
]

AI_FACTORY_FIELD_LABELS = {
    "full_name": "厂商全称",
    "production_address": "生产地址",
    "unified_social_credit_code": "社会统一信用代码",
    "payment_name": "收款名称",
    "bank_account": "银行账号",
    "bank_name": "开户银行",
}

def collect_factory_short_names_from_purchase_snapshots(session: Session) -> list[str]:
    from mu_contract_api.modules.orders.models import (
        ContractAttachmentBatchRecord,
        ContractAttachmentDraftRecord,
        ContractAttachmentFileRecord,
        PurchaseOrderLineRecord,
    )

    names: set[str] = set()
    for line in session.scalars(select(PurchaseOrderLineRecord)).all():
        snapshot = line.snapshot or {}
        if isinstance(snapshot, dict):
            for key in ("factory", "production_factory"):
                _add_factory_short_name(names, snapshot.get(key))

    for batch in session.scalars(select(ContractAttachmentBatchRecord)).all():
        _add_factory_short_name(names, batch.supplier_name)
        snapshot = batch.snapshot or {}
        if isinstance(snapshot, dict):
            for group in snapshot.get("groups") or []:
                if isinstance(group, dict):
                    _add_factory_short_name(names, group.get("factory"))

    for draft in session.scalars(select(ContractAttachmentDraftRecord)).all():
        _add_factory_short_name(names, draft.supplier_name)

    for file in session.scalars(select(ContractAttachmentFileRecord)).all():
        snapshot = file.snapshot or {}
        if isinstance(snapshot, dict):
            _add_factory_short_name(names, snapshot.get("supplier_name"))

    return sorted(names)


def backfill_factory_profiles_from_purchase_history(
    *,
    session_factory: sessionmaker[Session],
    now: str | None = None,
) -> int:
    timestamp = now or datetime.now().isoformat()
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        from ..accounts.ownership import require_staff_after_cutover
        # The legacy CLI cannot establish ownership in an employee installation.
        require_staff_after_cutover(session)
        existing = set(directory_aliases(session))
        inserted = 0
        for short_name in collect_factory_short_names_from_purchase_snapshots(session):
            if name_key(short_name) in existing:
                continue
            session.add(
                FactoryProfileRecord(
                    id=new_compact_id("factory"),
                    short_name=short_name,
                    full_name=None,
                    production_address=None,
                    unified_social_credit_code=None,
                    payment_name=None,
                    bank_account=None,
                    bank_name=None,
                    invoice_product_name=None,
                    invoice_address=None,
                    invoice_unit=None,
                    status="active",
                    created_at=timestamp,
                    updated_at=timestamp,
                )
            )
            existing.add(name_key(short_name))
            inserted += 1
        return inserted


def list_factory_profiles(
    *,
    session_factory: sessionmaker[Session],
    query: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> FactoryProfileListOutput:
    with session_factory() as session:
        normalized_status = status or "active"
        statement = select(FactoryProfileRecord).where(FactoryProfileRecord.status != "deleted")
        count_statement = select(func.count()).select_from(FactoryProfileRecord).where(FactoryProfileRecord.status != "deleted")
        if normalized_status != "all":
            statement = statement.where(FactoryProfileRecord.status == normalized_status)
            count_statement = count_statement.where(FactoryProfileRecord.status == normalized_status)
        query_key = _match_key(query or "")
        if query_key:
            like = f"%{query_key}%"
            filters = [
                FactoryProfileRecord.short_name.ilike(like),
                FactoryProfileRecord.full_name.ilike(like),
                FactoryProfileRecord.production_address.ilike(like),
                FactoryProfileRecord.unified_social_credit_code.ilike(like),
                FactoryProfileRecord.payment_name.ilike(like),
                FactoryProfileRecord.bank_account.ilike(like),
                FactoryProfileRecord.bank_name.ilike(like),
                FactoryProfileRecord.invoice_product_name.ilike(like),
                FactoryProfileRecord.invoice_address.ilike(like),
                FactoryProfileRecord.invoice_unit.ilike(like),
            ]
            statement = statement.where(or_(*filters))
            count_statement = count_statement.where(or_(*filters))
        total = int(session.scalar(count_statement) or 0)
        page = session.scalars(
            statement.order_by(FactoryProfileRecord.short_name,FactoryProfileRecord.id).offset(max(0, offset)).limit(max(1, limit))
        ).all()
        labels = profile_labels(session, page)
        attachments = {record.id: [] for record in page}
        if attachments:
            for item in session.scalars(select(FactoryProfileAttachmentRecord).where(
                FactoryProfileAttachmentRecord.factory_profile_id.in_(attachments),
                FactoryProfileAttachmentRecord.deleted_at.is_(None),
            ).order_by(FactoryProfileAttachmentRecord.created_at)):
                attachments[item.factory_profile_id].append(item)
        return FactoryProfileListOutput(
            factories=[factory_profile_output(session, record, labels=labels, attachments=attachments[record.id]) for record in page],
            total=total,
        )


def create_factory_profile(
    *,
    session_factory: sessionmaker[Session],
    payload: FactoryProfileInput,
) -> FactoryProfileOutput:
    now = datetime.now().isoformat()
    short_name = _clean_required(payload.short_name, "厂商简称")
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        _validate_factory_name_conflicts(session, short_name=short_name, full_name=payload.full_name, exclude_id=None)
        record = FactoryProfileRecord(
            id=new_compact_id("factory"),
            short_name=short_name,
            full_name=_clean_optional(payload.full_name),
            production_address=_clean_optional(payload.production_address),
            unified_social_credit_code=_clean_optional(payload.unified_social_credit_code),
            payment_name=_clean_optional(payload.payment_name),
            bank_account=_clean_optional(payload.bank_account),
            bank_name=_clean_optional(payload.bank_name),
            invoice_product_name=_clean_optional(payload.invoice_product_name),
            invoice_address=_clean_optional(payload.invoice_address),
            invoice_unit=_clean_optional(payload.invoice_unit),
            status="active",
            created_at=now,
            updated_at=now,
        )
        session.add(record)
        session.flush()
        _audit(session, record, "created")
        return factory_profile_output(session, record)


def get_factory_profile(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
) -> FactoryProfileOutput:
    with session_factory() as session:
        record = session.get(FactoryProfileRecord, factory_id)
        if record is None or record.status == "deleted":
            raise LookupError("工厂信息不存在")
        return factory_profile_output(session, record)


def update_factory_profile(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
    payload: FactoryProfileInput,
) -> FactoryProfileOutput:
    short_name = _clean_required(payload.short_name, "厂商简称")
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        record = session.get(FactoryProfileRecord, factory_id)
        if record is None or record.status == "deleted":
            raise LookupError("工厂信息不存在")
        require_manager(session, factory_id)
        if record.status != "active":
            raise HTTPException(409, "请先由一级管理员恢复停用工厂")
        _validate_factory_name_conflicts(session, short_name=short_name, full_name=payload.full_name, exclude_id=factory_id)
        record.short_name = short_name
        record.full_name = _clean_optional(payload.full_name)
        record.production_address = _clean_optional(payload.production_address)
        record.unified_social_credit_code = _clean_optional(payload.unified_social_credit_code)
        record.payment_name = _clean_optional(payload.payment_name)
        record.bank_account = _clean_optional(payload.bank_account)
        record.bank_name = _clean_optional(payload.bank_name)
        record.invoice_product_name = _clean_optional(payload.invoice_product_name)
        record.invoice_address = _clean_optional(payload.invoice_address)
        record.invoice_unit = _clean_optional(payload.invoice_unit)
        record.status = "active"
        record.updated_at = datetime.now().isoformat()
        _audit(session,record,"updated")
        return factory_profile_output(session, record)


def _audit(session, record, action):
    from ..platform.models import AuditLogRecord
    actor = session.info.get("actor_id")
    if actor:
        session.add(AuditLogRecord(id=new_compact_id("audit"),actor_account_id=actor,
            action="factory."+action,object_type="factory",object_id=record.id,
            after={"status":record.status},event_metadata={},correlation_id=record.id,created_at=record.updated_at))


def change_factory_status(*, session_factory, factory_id, status="deleted") -> FactoryProfileOutput:
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        record = session.get(FactoryProfileRecord, factory_id)
        if record is None or record.status == "deleted":
            raise LookupError("工厂信息不存在")
        require_manager(session, factory_id)
        staff = session.info.get("staff")
        if status not in {"deleted", "disabled", "active"} or (
            status != "deleted" and staff and not staff.root_admin
        ):
            raise HTTPException(403, "只有一级管理员可停用或恢复工厂")
        if record.status != ("disabled" if status == "active" else "active"):
            raise HTTPException(409, "工厂状态已改变，请刷新后重试")
        if status == "deleted" and has_references(session,record):
            raise HTTPException(409,"工厂已有业务引用，不能删除。如需停止使用，请联系一级管理员停用。")
        record.status = status
        record.updated_at = datetime.now().isoformat()
        _audit(session, record, record.status)
        return factory_profile_output(session, record)


def upload_factory_attachment(
    *,
    session_factory: sessionmaker[Session],
    file_service: DurableFileService,
    factory_id: str,
    payload: FactoryProfileAttachmentInput,
    actor_account_id: str | None = None,
) -> FactoryProfileAttachmentOutput:
    now = datetime.now().isoformat()
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        _get_active_factory_record(session, factory_id)
        attachment_id = new_compact_id("factory-attachment")
        if payload.durable_file_ref is not None:
            claimed = claim_confirmed_upload_reference(
                session,
                reference=payload.durable_file_ref,
                expected_owner_type="factory",
                expected_owner_ids={factory_id},
                allowed_upload_kinds={"factory_attachment"},
                allowed_owner_roles={"attachment"},
            )
            storage_object_id = claimed.object.id
            file_name = claimed.version.file_name
            storage_path = claimed.object.storage_path
            content_type = claimed.version.content_type or "application/octet-stream"
            file_size = claimed.version.byte_size
            link_version(
                session,
                version_id=claimed.version.id,
                owner=FileOwner(
                    object_type="factory_attachment",
                    object_id=attachment_id,
                    role="source",
                    link_key="current",
                ),
            )
        else:
            file_name = _safe_file_name(_clean_required(payload.file_name, "附件名称"))
            content_type = _clean_optional(payload.content_type) or "application/octet-stream"
            try:
                content = base64.b64decode(payload.content_base64 or "", validate=True)
            except ValueError as exc:
                raise ValueError("附件内容不是有效的 Base64") from exc
            if len(content) > 20 * 1024 * 1024:
                raise ValueError("附件不能超过 20MB")
            storage_path = (
                f"generated/factory-attachments/{_safe_segment(factory_id)}/"
                f"{new_compact_id('file')}-{file_name}"
            )
            published = file_service.publish_bytes(
                session,
                request=PublishRequest(
                    logical_path=storage_path,
                    file_name=file_name,
                    content_type=content_type,
                    operation_scope=f"compat-factory-attachment:{factory_id}",
                    idempotency_key=attachment_id,
                    actor_account_id=actor_account_id,
                    owner=FileOwner(
                        object_type="factory_attachment",
                        object_id=attachment_id,
                        role="source",
                    ),
                ),
                content=content,
            )
            storage_object_id = published.object.id
            storage_path = published.object.storage_path
            file_size = published.version.byte_size
        storage_record = session.get(StorageObjectRecord, storage_object_id)
        if storage_record is None:
            raise RuntimeError("factory attachment storage object is missing")
        storage_record.linked_object_type = "factory_profile"
        storage_record.linked_object_id = factory_id
        session.flush()
        attachment = FactoryProfileAttachmentRecord(
            id=attachment_id,
            factory_profile_id=factory_id,
            storage_object_id=storage_object_id,
            file_name=file_name,
            storage_path=storage_path,
            content_type=content_type,
            file_size=file_size,
            recognition_status="not_recognized",
            last_recognized_at=None,
            last_recognition_run_id=None,
            created_at=now,
            deleted_at=None,
        )
        session.add(attachment)
        return factory_attachment_output(attachment)


def delete_factory_attachment(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
    attachment_id: str,
    recovery_days: int,
) -> dict[str, bool]:
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        _get_active_factory_record(session, factory_id)
        attachment = session.get(FactoryProfileAttachmentRecord, attachment_id)
        if attachment is None or attachment.factory_profile_id != factory_id or attachment.deleted_at is not None:
            raise LookupError("附件不存在")
        deleted_at = datetime.now()
        attachment.deleted_at = deleted_at.isoformat()
        soft_delete_matching_links(
            session,
            owner_type="factory_attachment",
            owner_id=attachment_id,
            now=deleted_at,
            recovery_days=recovery_days,
        )
        return {"deleted": True}


def get_factory_attachment_record(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
    attachment_id: str,
) -> FactoryProfileAttachmentRecord:
    with session_factory() as session:
        profile = session.get(FactoryProfileRecord, factory_id)
        if profile is None or profile.status == "deleted":
            raise LookupError("附件不存在")
        attachment = session.get(FactoryProfileAttachmentRecord, attachment_id)
        if attachment is None or attachment.factory_profile_id != factory_id or attachment.deleted_at is not None:
            raise LookupError("附件不存在")
        session.expunge(attachment)
        return attachment


def recognize_factory_attachment_fields(
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    file_service: DurableFileService | None = None,
    factory_id: str,
    attachment_id: str,
) -> FactoryRecognitionRunOutput:
    attachment = get_factory_attachment_record(
        session_factory=session_factory,
        factory_id=factory_id,
        attachment_id=attachment_id,
    )
    content: bytes
    with session_factory() as session:
        _get_active_factory_record(session, factory_id)
        storage_object = session.get(StorageObjectRecord, attachment.storage_object_id)
        active_version_id = storage_object.active_version_id if storage_object is not None else None
        if staff := session.info.get("staff"):
            from ..accounts.files import check_file
            if not active_version_id or file_service is None:
                raise LookupError("工厂附件尚未绑定有效文件版本")
            check_file(session, staff, attachment.storage_object_id, active_version_id)
        if active_version_id and file_service is not None:
            with file_service.open_verified(session, active_version_id) as source:
                content = source.read(20 * 1024 * 1024 + 1)
        else:
            try:
                content = storage.read_file(attachment.storage_path)
            except FileNotFoundError as exc:
                raise LookupError("附件文件不存在") from exc
    if len(content) > 20 * 1024 * 1024:
        raise ValueError("附件不能超过 20MB")
    settings = get_ai_vision_settings(session_factory=session_factory, reveal_api_key=True)
    now = datetime.now().isoformat()
    try:
        recognized = recognize_factory_attachment(
            settings=settings,
            file_name=attachment.file_name,
            content_type=attachment.content_type,
            content=content,
        )
    except ValueError as exc:
        _record_failed_recognition(
            session_factory=session_factory,
            factory_id=factory_id,
            attachment_id=attachment_id,
            provider=settings.provider,
            model=settings.model,
            prompt_snapshot=settings.system_prompt,
            error_message=str(exc),
            now=now,
        )
        raise

    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        profile = _get_active_factory_record(session, factory_id)
        current_attachment = _get_attachment_record(session, factory_id, attachment_id)
        auto_applied, conflicts = _apply_empty_fields_and_collect_conflicts(profile, recognized.extracted_fields)
        _check_recognized_names(session, profile)
        run = FactoryProfileRecognitionRunRecord(
            id=new_compact_id("factory-ai-run"),
            factory_profile_id=factory_id,
            attachment_id=attachment_id,
            provider=settings.provider,
            model=settings.model,
            prompt_snapshot=settings.system_prompt,
            status="succeeded",
            raw_result=recognized.raw_result,
            extracted_fields=recognized.extracted_fields,
            auto_applied_fields=auto_applied,
            conflict_fields=[conflict.model_dump(mode="json") for conflict in conflicts],
            warnings=recognized.warnings,
            error_message=None,
            created_at=now,
            completed_at=now,
        )
        session.add(run)
        session.flush()
        current_attachment.recognition_status = "succeeded"
        current_attachment.last_recognized_at = now
        current_attachment.last_recognition_run_id = run.id
        profile.updated_at = now
        return FactoryRecognitionRunOutput(
            run_id=run.id,
            status=run.status,
            factory=factory_profile_output(session, profile),
            attachment=factory_attachment_output(current_attachment),
            auto_applied_fields=auto_applied,
            conflict_fields=conflicts,
            warnings=recognized.warnings,
        )


def apply_factory_recognition_fields(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
    run_id: str,
    payload: FactoryRecognitionApplyInput,
) -> FactoryRecognitionRunOutput:
    selected_fields = {field for field in payload.fields if field in AI_FACTORY_FIELDS}
    with session_scope(session_factory) as session:
        lock_factory_directory(session)
        profile = _get_active_factory_record(session, factory_id)
        run = session.get(FactoryProfileRecognitionRunRecord, run_id)
        if run is None or run.factory_profile_id != factory_id:
            raise LookupError("识别记录不存在")
        attachment = _get_attachment_record(session, factory_id, run.attachment_id)
        conflicts = [
            FactoryRecognitionConflictOutput(**conflict)
            for conflict in (run.conflict_fields or [])
            if isinstance(conflict, dict)
        ]
        conflict_values = {conflict.field: conflict.recognized_value for conflict in conflicts}
        for field in selected_fields:
            if field in conflict_values:
                setattr(profile, field, conflict_values[field])
        _check_recognized_names(session, profile)
        profile.updated_at = datetime.now().isoformat()
        return FactoryRecognitionRunOutput(
            run_id=run.id,
            status=run.status,
            factory=factory_profile_output(session, profile),
            attachment=factory_attachment_output(attachment),
            auto_applied_fields=dict(run.auto_applied_fields or {}),
            conflict_fields=conflicts,
            warnings=list(run.warnings or []),
        )


def lookup_external_factory_profile(
    *,
    session_factory: sessionmaker[Session],
    name: str,
) -> FactoryProfileRecord:
    needle = _match_key(name)
    if not needle:
        raise FactoryLookupNotFoundError("请输入厂商简称或厂商全称")
    with session_factory() as session:
        records = session.scalars(select(FactoryProfileRecord).where(FactoryProfileRecord.status == "active")).all()
        matched = _match_records(records, needle)
        if not matched:
            raise FactoryLookupNotFoundError("未找到工厂信息")
        if len(matched) > 1:
            raise FactoryLookupMultipleError("匹配到多个工厂，请使用更准确简称")
        record = matched[0]
        session.expunge(record)
        return record


def external_factory_output(record: FactoryProfileRecord) -> ExternalFactoryProfileLookupOutput:
    return ExternalFactoryProfileLookupOutput(
        id=record.id,
        short_name=record.short_name,
        full_name=record.full_name,
        production_address=record.production_address,
        unified_social_credit_code=record.unified_social_credit_code,
        payment_name=record.payment_name,
        bank_account=record.bank_account,
        bank_name=record.bank_name,
        invoice_product_name=record.invoice_product_name,
        invoice_address=record.invoice_address,
        invoice_unit=record.invoice_unit,
    )


def external_factory_field_value(record: FactoryProfileRecord, field: str) -> str:
    values = {
        "1": record.invoice_product_name or "",
        "2": record.invoice_address or "",
        "3": record.invoice_unit or "",
        "4": record.short_name or "",
        "5": record.full_name or "",
        "6": record.production_address or "",
        "7": record.unified_social_credit_code or "",
        "8": record.payment_name or "",
        "9": record.bank_account or "",
        "10": record.bank_name or "",
    }
    if field not in values:
        raise ValueError("字段编号无效，请使用 1-10")
    return values[field]


def factory_profile_output(session: Session, record: FactoryProfileRecord, *, labels=None, attachments=None) -> FactoryProfileOutput:
    if attachments is None:
        attachments = session.scalars(
            select(FactoryProfileAttachmentRecord)
            .where(
                FactoryProfileAttachmentRecord.factory_profile_id == record.id,
                FactoryProfileAttachmentRecord.deleted_at.is_(None),
            )
            .order_by(FactoryProfileAttachmentRecord.created_at)
        ).all()
    if labels is None:
        labels = profile_labels(session,[record])
    return FactoryProfileOutput(
        **labels.get(record.id,{}),
        can_disable=bool(session.info.get("staff") and session.info["staff"].root_admin),
        share_scope=record.share_scope,
        creator_backfilled=record.creator_backfilled,
        id=record.id,
        short_name=record.short_name,
        full_name=record.full_name,
        production_address=record.production_address,
        unified_social_credit_code=record.unified_social_credit_code,
        payment_name=record.payment_name,
        bank_account=record.bank_account,
        bank_name=record.bank_name,
        invoice_product_name=record.invoice_product_name,
        invoice_address=record.invoice_address,
        invoice_unit=record.invoice_unit,
        status=record.status,
        created_at=record.created_at,
        updated_at=record.updated_at,
        attachments=[factory_attachment_output(attachment) for attachment in attachments],
    )


def factory_attachment_output(record: FactoryProfileAttachmentRecord) -> FactoryProfileAttachmentOutput:
    return FactoryProfileAttachmentOutput(
        id=record.id,
        file_name=record.file_name,
        storage_path=record.storage_path,
        content_type=record.content_type,
        file_size=record.file_size,
        created_at=record.created_at,
        recognition_status=record.recognition_status or "not_recognized",
        last_recognized_at=record.last_recognized_at,
        last_recognition_run_id=record.last_recognition_run_id,
        download_url=f"/factories/{record.factory_profile_id}/attachments/{record.id}/download",
    )


def _record_failed_recognition(
    *,
    session_factory: sessionmaker[Session],
    factory_id: str,
    attachment_id: str,
    provider: str,
    model: str,
    prompt_snapshot: str,
    error_message: str,
    now: str,
) -> None:
    with session_scope(session_factory) as session:
        _get_active_factory_record(session, factory_id)
        attachment = _get_attachment_record(session, factory_id, attachment_id)
        run = FactoryProfileRecognitionRunRecord(
            id=new_compact_id("factory-ai-run"),
            factory_profile_id=factory_id,
            attachment_id=attachment_id,
            provider=provider,
            model=model,
            prompt_snapshot=prompt_snapshot,
            status="failed",
            raw_result=None,
            extracted_fields={},
            auto_applied_fields={},
            conflict_fields=[],
            warnings=[],
            error_message=error_message,
            created_at=now,
            completed_at=now,
        )
        session.add(run)
        session.flush()
        attachment.recognition_status = "failed"
        attachment.last_recognized_at = now
        attachment.last_recognition_run_id = run.id


def _get_active_factory_record(session: Session, factory_id: str) -> FactoryProfileRecord:
    record = session.get(FactoryProfileRecord, factory_id)
    if record is None or record.status != "active":
        raise LookupError("工厂信息不存在")
    require_manager(session, factory_id)
    return record


def _get_attachment_record(
    session: Session,
    factory_id: str,
    attachment_id: str,
) -> FactoryProfileAttachmentRecord:
    attachment = session.get(FactoryProfileAttachmentRecord, attachment_id)
    if attachment is None or attachment.factory_profile_id != factory_id or attachment.deleted_at is not None:
        raise LookupError("附件不存在")
    return attachment


def _apply_empty_fields_and_collect_conflicts(
    profile: FactoryProfileRecord,
    extracted_fields: dict[str, str],
) -> tuple[dict[str, str], list[FactoryRecognitionConflictOutput]]:
    auto_applied: dict[str, str] = {}
    conflicts: list[FactoryRecognitionConflictOutput] = []
    for field in AI_FACTORY_FIELDS:
        recognized_value = _clean_optional(extracted_fields.get(field))
        if not recognized_value:
            continue
        current_value = _clean_optional(getattr(profile, field, None))
        if not current_value:
            setattr(profile, field, recognized_value)
            auto_applied[field] = recognized_value
            continue
        if _normalized_value(current_value) == _normalized_value(recognized_value):
            continue
        conflicts.append(
            FactoryRecognitionConflictOutput(
                field=field,
                label=AI_FACTORY_FIELD_LABELS[field],
                current_value=current_value,
                recognized_value=recognized_value,
            )
        )
    return auto_applied, conflicts


def _normalized_value(value: str) -> str:
    return re.sub(r"\s+", "", value).strip().lower()


def _check_recognized_names(session, profile):
    _validate_factory_name_conflicts(session,short_name=profile.short_name,full_name=profile.full_name,exclude_id=profile.id)


def _validate_factory_name_conflicts(session, *, short_name, full_name=None, exclude_id):
    aliases = directory_aliases(session)
    for key in {name_key(short_name),name_key(full_name)} - {""}:
        if any(row.id != exclude_id for row in aliases.get(key,())):
            raise FactoryProfileConflictError("厂商简称或全称已存在，请联系管理员或上级确认共享")


def _match_records(records: list[FactoryProfileRecord], needle: str) -> list[FactoryProfileRecord]:
    exact_short = [record for record in records if _match_key(record.short_name) == needle]
    if exact_short:
        return exact_short
    exact_full = [record for record in records if _match_key(record.full_name) == needle]
    if exact_full:
        return exact_full
    contains = []
    for record in records:
        keys = [_match_key(record.short_name), _match_key(record.full_name)]
        if any(needle in key or key in needle for key in keys if key):
            contains.append(record)
    return contains


def _matches_profile_filter(
    record: FactoryProfileRecord,
    *,
    query: str | None,
    status: str,
) -> bool:
    if status != "all" and record.status != status:
        return False
    query_key = _match_key(query or "")
    if query_key:
        haystack = " ".join(
            [
                record.short_name,
                record.full_name or "",
                record.production_address or "",
                record.unified_social_credit_code or "",
                record.payment_name or "",
                record.bank_account or "",
                record.bank_name or "",
                record.invoice_product_name or "",
                record.invoice_address or "",
                record.invoice_unit or "",
            ]
        )
        if query_key not in _match_key(haystack):
            return False
    return True


def _clean_required(value: str, field_name: str) -> str:
    cleaned = _clean_optional(value)
    if not cleaned:
        raise ValueError(f"{field_name}不能为空")
    return cleaned


def _clean_optional(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return cleaned or None


def _add_factory_short_name(names: set[str], value: object) -> None:
    cleaned = _clean_optional(str(value)) if value is not None else None
    if cleaned and cleaned not in PLACEHOLDER_FACTORY_SHORT_NAMES:
        names.add(cleaned)


def _match_key(value: str | None) -> str:
    return name_key(value)


def _safe_segment(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip("-") or "factory"


def _safe_file_name(value: str) -> str:
    return value.replace("/", "-").replace("\\", "-").strip() or "attachment.bin"
