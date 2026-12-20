"""Bind the effective purchase factory in the caller's business transaction."""
from datetime import UTC, datetime

from sqlalchemy import select

from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.factories.identity import resolve_purchase_factories
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.products.models import ProductOverride


def bind_purchase_factories(session, lines, *, actor_id=None):
    # Import at the call boundary to keep the existing effective-name rule the
    # sole authority, including explicit clears and current product defaults.
    from mu_contract_api.modules.orders.service import _purchase_order_line_factory

    candidates = [line for line in lines if not line.factory_profile_id]
    if not candidates:
        return set()
    product_ids = {line.product_id for line in candidates if line.product_id}
    overrides = {row.product_id: row for row in session.scalars(
        select(ProductOverride).where(ProductOverride.product_id.in_(product_ids)))} if product_ids else {}
    # A new PI handoff can use a shared product whose default the buyer cannot edit.
    # Bind the explicit line first; only inherit a default if the field was never supplied.
    names = {line.id: (_purchase_order_line_factory(line) or
                       _purchase_order_line_factory(line, product_override=overrides.get(line.product_id))).strip()
             for line in candidates}
    profiles = resolve_purchase_factories(session, list(names.values()), actor_id=actor_id)
    changed = set()
    for line in candidates:
        name = names[line.id]
        profile = profiles.get(name)
        if profile is None:
            continue
        line.factory_profile_id = profile.id
        line.snapshot = {**(line.snapshot or {}), '__factory_binding_name__': name}
        changed.add(line.id)
        persist_audit_event(session, record_audit_event(AuditEventInput(
            actor_account_id=actor_id, action='purchase.factory.auto_bound', object_type='purchase_order_line',
            object_id=line.id, before={'factoryProfileId': None}, after={'factoryProfileId': profile.id},
            metadata={'source': 'purchase_save', 'factoryName': name}),
            now=datetime.now(UTC).isoformat()), record_id=new_compact_id('audit'))
    return changed
