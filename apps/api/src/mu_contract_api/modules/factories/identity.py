"""Transactional identity resolution shared by purchase and directory writers."""
from datetime import UTC, datetime
from hashlib import sha256
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput

PLACEHOLDER_FACTORY_SHORT_NAMES = {"", "供应商", "Default Supplier", "未填写工厂", "未填工厂"}
DIRECTORY_LOCK = int.from_bytes(sha256(b'mucont:factory-directory:identity').digest()[:8], 'big', signed=True)


class FactoryIdentityConflict(ValueError):
    pass


def name_key(value: str | None) -> str:
    return re.sub(r'\s+', '', (value or '').strip().lower())


def lock_factory_directory(session: Session) -> None:
    # One short transaction lock also covers aliases/renames and avoids cycles
    # when two purchases contain the same several factories in opposite order.
    if session.get_bind().dialect.name == 'postgresql':
        session.execute(select(func.pg_advisory_xact_lock(DIRECTORY_LOCK)))


def directory_aliases(session):
    # Only the binding ID, status and normalized aliases are needed for a global collision check.
    f = FactoryProfileRecord.__table__.c
    aliases = {}
    for record in session.execute(select(f.id,f.status,f.short_name,f.full_name).where(f.status!="deleted")):
        for key in {name_key(record.short_name), name_key(record.full_name)} - {""}:
            aliases.setdefault(key, []).append(record)
    return aliases


def resolve_purchase_factories(session: Session, names: list[str], *, actor_id: str | None = None):
    names = sorted({name.strip() for name in names if name_key(name) not in {
        name_key(value) for value in PLACEHOLDER_FACTORY_SHORT_NAMES}})
    if not names:
        return {}
    if any(len(name) > 255 for name in names):
        raise FactoryIdentityConflict('工厂名称不能超过255个字符，请核对后保存')
    lock_factory_directory(session)
    aliases = directory_aliases(session)
    result = {}
    for name in names:
        key = name_key(name)
        matches = aliases.get(key, [])
        if len(matches) > 1:
            raise FactoryIdentityConflict(f'工厂“{name}”对应多个档案，请先核对工厂简称或全称')
        if matches:
            record = matches[0]
            if record.status != 'active':
                raise FactoryIdentityConflict(f'工厂“{name}”已停用，请先核对并启用原档案')
        else:
            staff = session.info.get("staff")
            if staff and not staff.allows("factory"):
                continue
            now = datetime.now(UTC).isoformat()
            record = FactoryProfileRecord(id=new_compact_id('factory'), short_name=name,
                status='active', created_at=now, updated_at=now)
            session.add(record)
            session.flush([record])
            aliases[key] = [record]
            persist_audit_event(session, record_audit_event(AuditEventInput(
                actor_account_id=session.info.get("actor_id") or actor_id, action='factory.auto_created', object_type='factory',
                object_id=record.id, after={'shortName': name, 'status': 'active'},
                metadata={'source': 'purchase_factory_identity'}), now=now), record_id=new_compact_id('audit'))
        result[name] = record
    return result
