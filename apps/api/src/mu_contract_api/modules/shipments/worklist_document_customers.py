"""Read the source of a worklist row's contract number and document customer."""
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select

from mu_contract_api.modules.customers.document_identity import (
    DocumentCustomerRef, ProfileEvidence, formal_code, pi_profile_evidence,
)
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord as Line
from mu_contract_api.modules.orders.models import PurchaseOrderRecord as Order
from mu_contract_api.modules.real_flow.models import BusinessPiRecord as Pi


@dataclass(frozen=True)
class WorklistPiSource:
    purchase_contract_no: str | None
    customer_id: str | None = None
    profile: ProfileEvidence | None = None
    purchase_profile: ProfileEvidence | None = None
    declared_code: str | None = None


def worklist_pi_sources(rows, *, session, match_contract_by_number=True):
    line_ids = {row.source_purchase_order_line_id for row in rows
                if row.source_purchase_order_line_id}
    line_orders = {}
    if line_ids:
        line_orders = dict(session.execute(select(Line.id, Line.purchase_order_id).where(Line.id.in_(line_ids))).all())
    order_by_row = {row.id: line_orders.get(row.source_purchase_order_line_id) or row.purchase_order_id for row in rows}
    order_ids = {order_id for order_id in order_by_row.values() if order_id}
    linked = {}
    if order_ids:
        pi_customer = Pi.pi_payload["customer"]["customer_id"].as_string()
        if session.info.get("staff"):
            pi_customer = func.coalesce(func.nullif(pi_customer, ""), Pi.pi_payload["customer_id"].as_string())
        query = (
            select(Order.id, Pi.id, Pi.purchase_contract_no,
                   Order.snapshot["customer_profile_read_id"].as_string(),
                   Order.snapshot["muledger_customer_id"].as_string(),
                   pi_customer,
                   Pi.pi_payload["customer"]["muledger_customer_id"].as_string(),
                   Pi.pi_payload["customer"]["profile_read_id"].as_string())
            .outerjoin(Pi, Pi.id == Order.source_pi_id)
            .where(Order.id.in_(order_ids))
        )
        for order_id, pi_id, contract, purchase_read, purchase_code, customer_id, ledger_id, read_id in session.execute(query):
            linked[order_id] = WorklistPiSource(
                (contract or "").strip() if pi_id else None, customer_id,
                pi_profile_evidence(pi_id, read_id, ledger_id, customer_id),
                ProfileEvidence(purchase_read, frozenset({("pi", pi_id)}), ledger_id=purchase_code) if purchase_read else None,
                formal_code(ledger_id),
            )
    result = {row_id: linked[order_id] for row_id, order_id in order_by_row.items() if linked.get(order_id)}
    if match_contract_by_number:
        # A unique same-number PI can supply the historical contract number.
        # Only an actual purchase -> PI link can carry another buyer's selection.
        unlinked = {row.id: (row.order_no or "").strip() for row in rows if order_by_row[row.id] not in linked}
        numbers = set(unlinked.values()) - {""}
        if numbers:
            contracts = defaultdict(list)
            for number, contract in session.execute(select(Pi.order_no, Pi.purchase_contract_no).where(Pi.order_no.in_(numbers))):
                contracts[number].append((contract or "").strip())
            for row_id, number in unlinked.items():
                if len(contracts[number]) == 1:
                    result[row_id] = WorklistPiSource(contracts[number][0])
    return result


def worklist_customer_refs(rows, *, session, pi_sources=None):
    if pi_sources is None:
        pi_sources = worklist_pi_sources(rows, session=session, match_contract_by_number=False)
    refs = {}
    for row in rows:
        pi = pi_sources.get(row.id)
        profile = pi.purchase_profile if pi else None
        if row.source_kind == "manual":
            snapshot = row.snapshot or {}
            if read_id := snapshot.get("customer_profile_read_id"):
                captured = snapshot.get("customer_profile") or {}
                target = snapshot.get("customer_profile_target_id") or captured.get("target_id")
                profile = ProfileEvidence(read_id, frozenset({("manual_worklist", target)}))
        refs[row.id] = DocumentCustomerRef(
            row.customer_id or "", row.order_no,
            profile=profile,
            source_customer_id=pi.customer_id if pi else None,
            source_profile=pi.profile if pi else None,
            declared_code=pi.declared_code if pi else None,
            allow_order_match=(row.source_kind == "attachment" and not (row.snapshot or {}).get("shared_source")),
        )
    return refs
