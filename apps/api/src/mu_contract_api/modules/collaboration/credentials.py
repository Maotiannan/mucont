"""Internal-only credential lifecycle; secret material never enters audit records."""

from datetime import UTC, datetime
from hashlib import sha256
import secrets

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.credential_schemas import (
    CredentialCreate,
    CredentialIssued,
    CredentialPolicy,
    CredentialPreview,
    CredentialUpdate,
    CredentialVersion,
    CredentialView,
)
from mu_contract_api.modules.collaboration.models import CollaborationCredentialRecord as Credential
from mu_contract_api.modules.collaboration.schemas import Page
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput


def view(record: Credential) -> CredentialView:
    return CredentialView(
        credential_id=record.id,
        service_id=record.service_id,
        enabled=record.enabled,
        scopes=list(record.scopes),
        factory_ids=list(record.factory_ids),
        row_version=record.row_version,
        created_at=record.created_at,
    )


def list_credentials(session: Session, after: str | None, limit: int) -> Page[CredentialView]:
    statement = select(Credential)
    if after is not None:
        statement = statement.where(Credential.id > after)
    records = session.scalars(statement.order_by(Credential.id).limit(limit + 1)).all()
    return Page(
        items=[view(record) for record in records[:limit]],
        has_more=len(records) > limit,
        next_cursor=records[limit - 1].id if len(records) > limit else None,
    )


def _validate_factories(session: Session, policy: CredentialPolicy) -> None:
    from ..factories.identity import lock_factory_directory
    lock_factory_directory(session)
    if not policy.factory_ids:
        return
    factories = session.scalars(
        select(FactoryProfileRecord).where(FactoryProfileRecord.id.in_(policy.factory_ids), FactoryProfileRecord.status != "deleted")
    ).all()
    if len(factories) != len(policy.factory_ids):
        fail(422, "validation_failed", "授权包含不存在的工厂档案")
    if policy.enabled and any(factory.status != "active" for factory in factories):
        fail(422, "validation_failed", "启用服务凭证时工厂档案必须有效")


def _load(session: Session, credential_id: str, expected_version: int, *, lock: bool) -> Credential:
    statement = select(Credential).where(Credential.id == credential_id)
    if lock:
        statement = statement.with_for_update()
    record = session.scalar(statement)
    if record is None:
        fail(404, "not_found", "服务凭证不存在")
    if record.row_version != expected_version:
        fail(409, "version_conflict", "服务凭证已变化，请重新读取后操作")
    return record


def _audit(
    session: Session,
    action: str,
    actor_id: str,
    before: CredentialView | None,
    after: CredentialView,
) -> None:
    # Only the public metadata projection goes into audit; never ORM __dict__.
    event = record_audit_event(
        AuditEventInput(
            actor_account_id=actor_id,
            action=action,
            object_type="collaboration_credential",
            object_id=after.credential_id,
            before=before.model_dump(by_alias=True) if before is not None else None,
            after=after.model_dump(by_alias=True),
            metadata={"source": "operator"},
        ),
        now=datetime.now(UTC).isoformat(),
    )
    persist_audit_event(session, event, record_id=new_compact_id("audit"))


def preview_create(session: Session, payload: CredentialCreate) -> CredentialPreview:
    if session.get(Credential, payload.credential_id) is not None:
        fail(409, "credential_exists", "此创建 ID 已使用；如未收到密钥，请读取后轮换，不要重复创建")
    _validate_factories(session, payload)
    after = CredentialView(
        **payload.model_dump(), row_version=1, created_at=datetime.now(UTC).isoformat()
    )
    return CredentialPreview(before=None, after=after)


def create_credential(
    session_factory: sessionmaker[Session], payload: CredentialCreate, actor_id: str
) -> CredentialIssued:
    try:
        with session_scope(session_factory) as session:
            after = preview_create(session, payload).after
            token = "mc_collab_" + secrets.token_urlsafe(32)
            record = Credential(
                id=payload.credential_id,
                service_id=payload.service_id,
                token_sha256=sha256(token.encode()).hexdigest(),
                enabled=payload.enabled,
                scopes=list(payload.scopes),
                factory_ids=list(payload.factory_ids),
                row_version=1,
                created_at=after.created_at,
            )
            session.add(record)
            session.flush()
            _audit(session, "collaboration.credential.created", actor_id, None, after)
            issued = CredentialIssued(credential=after, token=token)
        # Return only after the credential and audit transaction committed.
        return issued
    except IntegrityError:
        # Concurrent creates with the same client ID cannot mint two credentials.
        # Do not hide unrelated persistence errors (including an audit failure).
        with session_factory() as session:
            exists = session.get(Credential, payload.credential_id) is not None
        if exists:
            fail(409, "credential_exists", "此创建 ID 已使用；如未收到密钥，请读取后轮换")
        raise


def preview_update(
    session: Session, credential_id: str, payload: CredentialUpdate
) -> CredentialPreview:
    before = view(_load(session, credential_id, payload.expected_version, lock=False))
    _validate_factories(session, payload)
    after = before.model_copy(update=payload.model_dump(exclude={"expected_version"}))
    if after != before:
        after.row_version += 1
    return CredentialPreview(before=before, after=after)


def update_credential(
    session_factory: sessionmaker[Session],
    credential_id: str,
    payload: CredentialUpdate,
    actor_id: str,
) -> CredentialView:
    with session_scope(session_factory) as session:
        record = _load(session, credential_id, payload.expected_version, lock=True)
        _validate_factories(session, payload)
        before = view(record)
        record.scopes, record.factory_ids, record.enabled = (
            list(payload.scopes),
            list(payload.factory_ids),
            payload.enabled,
        )
        if view(record) != before:
            record.row_version += 1
            _audit(session, "collaboration.credential.updated", actor_id, before, view(record))
        after = view(record)
    return after


def rotate_credential(
    session_factory: sessionmaker[Session],
    credential_id: str,
    payload: CredentialVersion,
    actor_id: str,
) -> CredentialIssued:
    with session_scope(session_factory) as session:
        record = _load(session, credential_id, payload.expected_version, lock=True)
        before = view(record)
        token = "mc_collab_" + secrets.token_urlsafe(32)
        record.token_sha256 = sha256(token.encode()).hexdigest()
        record.row_version += 1
        _audit(session, "collaboration.credential.rotated", actor_id, before, view(record))
        issued = CredentialIssued(credential=view(record), token=token)
    return issued
