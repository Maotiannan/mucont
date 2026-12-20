from copy import deepcopy
from uuid import uuid4

from mu_contract_api.core.request_metrics import request_id_context
from mu_contract_api.modules.platform.schemas import AuditEvent, AuditEventInput


def record_audit_event(payload: AuditEventInput, *, now: str) -> AuditEvent:
    return AuditEvent(
        actor_account_id=payload.actor_account_id,
        action=payload.action,
        object_type=payload.object_type,
        object_id=payload.object_id,
        before=deepcopy(payload.before),
        after=deepcopy(payload.after),
        metadata=deepcopy(payload.metadata),
        correlation_id=payload.correlation_id or request_id_context.get() or f"audit-{uuid4()}",
        created_at=now,
    )
