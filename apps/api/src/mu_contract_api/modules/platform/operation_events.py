from __future__ import annotations

from datetime import UTC, datetime, timedelta
import re
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.platform.models import AuditLogRecord
from mu_contract_api.modules.platform.repository import (
    count_operation_event_records,
    list_operation_event_records,
    persist_audit_event,
)
from mu_contract_api.modules.platform.schemas import (
    AuditEvent,
    OperationEvent,
    OperationEventGroup,
    OperationEventInput,
    OperationEventPage,
    OperationEventResult,
)


_SENSITIVE_KEY_MARKERS = {
    "apikey",
    "authorization",
    "password",
    "secret",
    "token",
    "accesstoken",
    "refreshtoken",
    "contentbase64",
    "imagebase64",
    "imagebody",
    "imagecontent",
    "filecontent",
    "requestbody",
}


def create_operation_event(
    *,
    session_factory: sessionmaker[Session],
    payload: OperationEventInput,
    now: datetime | None = None,
) -> OperationEvent:
    if actor := session_factory.kw.get("info",{}).get("actor_id"):
        payload = payload.model_copy(update={"actor_account_id":actor})
    created_at = _iso_utc(now or datetime.now(UTC))
    record_id = str(uuid4())
    correlation_id = f"operation-{uuid4()}"
    safe_metadata = sanitize_operation_metadata(payload.metadata)
    event_metadata = {
        "event_kind": "business_operation",
        "result": payload.result,
        "title": payload.title.strip(),
        "summary": payload.summary.strip() if payload.summary else None,
        "groups": [group.model_dump(mode="json") for group in payload.groups],
        "metadata": safe_metadata,
    }
    event = AuditEvent(
        actor_account_id=payload.actor_account_id,
        action=payload.action,
        object_type=payload.object_type,
        object_id=payload.object_id or "",
        before=None,
        after=None,
        metadata=event_metadata,
        correlation_id=correlation_id,
        created_at=created_at,
    )
    with session_factory() as session, session.begin():
        persist_audit_event(session, event, record_id=record_id)
    return OperationEvent(
        id=record_id,
        actor_account_id=payload.actor_account_id,
        action=payload.action,
        object_type=payload.object_type,
        object_id=payload.object_id,
        result=payload.result,
        title=payload.title.strip(),
        summary=payload.summary.strip() if payload.summary else None,
        groups=payload.groups,
        metadata=safe_metadata,
        correlation_id=correlation_id,
        created_at=created_at,
    )


def list_operation_events(
    *,
    session_factory: sessionmaker[Session],
    days: int = 30,
    action: str | None = None,
    result: OperationEventResult | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> OperationEventPage:
    current = now or datetime.now(UTC)
    since = _iso_utc(current - timedelta(days=days))
    action_filter = action.strip() if action else None
    with session_factory() as session:
        total = count_operation_event_records(
            session,
            since=since,
            action=action_filter,
            result=result,
        )
        records = list_operation_event_records(
            session,
            since=since,
            action=action_filter,
            result=result,
            offset=(page - 1) * page_size,
            limit=page_size,
        )
    return OperationEventPage(
        items=[_event_from_record(record) for record in records],
        total=total,
        page=page,
        page_size=page_size,
        days=days,
    )


def sanitize_operation_metadata(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): sanitize_operation_metadata(item)
            for key, item in value.items()
            if not _is_sensitive_key(str(key)) and not _is_inline_image(item)
        }
    if isinstance(value, list):
        return [sanitize_operation_metadata(item) for item in value if not _is_inline_image(item)]
    if _is_inline_image(value):
        return None
    return value


def _event_from_record(record: AuditLogRecord) -> OperationEvent:
    metadata = record.event_metadata or {}
    result = metadata.get("result")
    if result not in {"success", "failure", "warning", "partial"}:
        result = "failure"
    groups = [
        OperationEventGroup.model_validate(group)
        for group in metadata.get("groups", [])
        if isinstance(group, dict)
    ]
    object_id = record.object_id.strip() if record.object_id else ""
    return OperationEvent(
        id=record.id,
        actor_account_id=record.actor_account_id,
        action=record.action,
        object_type=record.object_type,
        object_id=object_id or None,
        result=result,
        title=str(metadata.get("title") or record.action),
        summary=str(metadata["summary"]) if metadata.get("summary") else None,
        groups=groups,
        metadata=metadata.get("metadata") if isinstance(metadata.get("metadata"), dict) else {},
        correlation_id=record.correlation_id,
        created_at=record.created_at,
    )


def _is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return normalized in _SENSITIVE_KEY_MARKERS or normalized.endswith("apikey") or normalized.endswith("token")


def _is_inline_image(value: Any) -> bool:
    return isinstance(value, str) and value.lstrip().lower().startswith("data:image/")


def _iso_utc(value: datetime) -> str:
    normalized = value if value.tzinfo else value.replace(tzinfo=UTC)
    return normalized.astimezone(UTC).isoformat().replace("+00:00", "Z")
