"""Explicit legacy local-ID bridge. Never resolve identity from display text."""
from sqlalchemy import select

from mu_contract_api.modules.customers.models import Customer


class LegacyIdentityError(ValueError):
    pass


def binding_records(session, bindings, *, lock=False):
    query = select(Customer).where(Customer.id.in_(bindings)).order_by(Customer.id)
    if lock:
        query = query.with_for_update()
    return {row.id: row for row in session.scalars(query.execution_options(populate_existing=True))}


def bridge_model(session, model, bindings):
    """Derive a copy; the caller must fingerprint the original model first."""
    if not isinstance(bindings, dict) or set(bindings) != {c.customer_id for c in model.customers}:
        raise LegacyIdentityError('legacy_binding_scope_mismatch')
    records = binding_records(session, bindings)
    contexts, filled = [], []
    for customer in model.customers:
        ledger_id = bindings[customer.customer_id]
        record = records.get(customer.customer_id)
        if (not isinstance(ledger_id, str) or not ledger_id.strip() or ledger_id != ledger_id.strip()
                or ledger_id.startswith('local:') or record is None
                or record.muledger_customer_id != ledger_id
                or (customer.muledger_customer_id and customer.muledger_customer_id != ledger_id)):
            raise LegacyIdentityError('legacy_binding_not_proven')
        if not customer.muledger_customer_id:
            filled.append(customer.customer_id)
        contexts.append(customer.model_copy(deep=True, update={'muledger_customer_id': ledger_id}))
    return model.model_copy(update={'customers': tuple(contexts)}), {
        'source': 'frozen_customer_id_to_customers_primary_key',
        'bindings': dict(sorted(bindings.items())), 'filledCustomerIds': sorted(filled),
    }
