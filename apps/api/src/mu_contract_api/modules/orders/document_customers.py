"""Batch the purchase and source-PI identity facts used by attachment documents."""
from sqlalchemy import or_, select

from mu_contract_api.modules.customers.document_identity import DocumentCustomerRef, ProfileEvidence, formal_code, pi_profile_evidence
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord as Line
from mu_contract_api.modules.orders.models import PurchaseOrderRecord as Order
from mu_contract_api.modules.orders.purchase_catalog import _order_no
from mu_contract_api.modules.real_flow.models import BusinessPiRecord as Pi


def purchase_document_refs(session, *, order_ids=(), order_nos=(), line_ids=(), all_orders=False):
    from .service import _filter_temporary_purchase_order_no

    line_orders = {}
    if line_ids:
        line_orders = dict(session.execute(select(Line.id, Line.purchase_order_id).where(Line.id.in_(line_ids))).all())
    order_ids = set(order_ids) | set(line_orders.values())
    if not (order_ids or order_nos or all_orders):
        return {}, line_orders
    ledger_id = Order.snapshot["muledger_customer_id"].as_string()
    purchase_read = Order.snapshot["customer_profile_read_id"].as_string()
    pi_customer = Pi.pi_payload["customer"]["customer_id"].as_string()
    pi_code = Pi.pi_payload["customer"]["muledger_customer_id"].as_string()
    pi_read = Pi.pi_payload["customer"]["profile_read_id"].as_string()
    # Generation also runs in recovered and isolated schemas. Only catalog
    # filtering needs the catalog SQL helpers; read the four scalar ORDER NO
    # fields in the same priority order as the purchase workflow.
    number_fields = [snapshot[key].as_string() for snapshot in (Order.snapshot, Order.snapshot["ledger_defaults"])
                     for key in ("order_no", "orderNo")]
    statement = select(Order.id, Order.customer_id, ledger_id, purchase_read, Pi.id, pi_customer, pi_code, pi_read,
                       Pi.order_no, Pi.pi_payload["customer_id"].as_string(),
                       *number_fields, Order.purchase_order_no)
    statement = statement.outerjoin(Pi, Pi.id == Order.source_pi_id)
    if not all_orders:
        conditions = [Order.id.in_(order_ids)] if order_ids else []
        if order_nos:
            conditions.append(_order_no().in_(order_nos))
        statement = statement.where(or_(*conditions))
    refs = {}
    for order_id, local, saved, own_read, pi_id, source_customer, pi_saved, source_read, pi_number, old_id, *numbers in session.execute(statement):
        if session.info.get("staff"):
            # A PO number or a copied default is not an original buyer alias.
            numbers = [pi_number, *numbers[:2]]
            source_customer = source_customer or old_id
        number = _filter_temporary_purchase_order_no(next((v for v in numbers if v and str(v).strip()), ""))
        refs[order_id] = DocumentCustomerRef(
            local, number,
            profile=ProfileEvidence(own_read, frozenset({("pi", pi_id)}), ledger_id=saved) if own_read else None,
            source_customer_id=source_customer, allow_order_match=True, declared_code=formal_code(pi_saved),
            source_profile=pi_profile_evidence(pi_id, source_read, pi_saved, source_customer),
        )
    return refs, line_orders


def attachment_customer_keys(session, order_ids):
    """Merge orders only on a verified formal identity. Never merge on a local placeholder or alias."""
    from ..customers.document_identity import staff_document_codes

    refs, _ = purchase_document_refs(session, order_ids=order_ids)
    decisions = staff_document_codes(session, set(refs.values()), None)
    keys = {}
    for order_id, ref in refs.items():
        state, code = decisions[ref]
        keys[order_id] = ("customer", code) if state == "current" and code else ("order", order_id)
    return keys
