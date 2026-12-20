"""Resolve document customer references from persisted bindings and captured reads."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from .models import Customer, CustomerProfileReadRecord
from .order_matching import OrderCustomerResolution, resolve_order_customer


def formal_code(value: str | None) -> str:
    code = value.strip() if isinstance(value, str) else ""
    return "" if code.startswith("local:") else code


@dataclass(frozen=True)
class ProfileEvidence:
    read_id: str
    targets: frozenset[tuple[str, str]]
    purpose: str = "INITIAL"
    ledger_id: str | None = None
    customer_id: str | None = None


def pi_profile_evidence(pi_id, read_id, ledger_id, customer_id):
    if read_id:
        return ProfileEvidence(read_id, frozenset({("pi", pi_id)}), ledger_id=ledger_id, customer_id=customer_id)
    return None


@dataclass(frozen=True)
class DocumentCustomerRef:
    customer_id: str
    order_no: str = ""
    profile: ProfileEvidence | None = None
    source_customer_id: str | None = None
    source_profile: ProfileEvidence | None = None
    manual: bool = False
    # Only trusted loaders may opt an ordinary saved document into staff alias lookup.
    allow_order_match: bool = False
    declared_code: str | None = None


@dataclass(frozen=True)
class DocumentCustomerMatch:
    state: str
    customer: Customer | None = None
    order_match: OrderCustomerResolution | None = None


def _matching_read(evidence, reads):
    if evidence is None:
        return None
    read = reads.get(evidence.read_id)
    if (
        read is None
        or (read.target_kind, read.target_id) not in evidence.targets
        or read.purpose != evidence.purpose
        or (evidence.ledger_id and read.muledger_customer_id != evidence.ledger_id)
        or (evidence.customer_id and read.customer_id != evidence.customer_id)
    ):
        return None
    return read


def _profile_customer(evidence, reads, by_id):
    read = _matching_read(evidence, reads)
    if not read:
        return None
    customer = by_id.get(read.customer_id)
    return customer if customer and customer.muledger_customer_id == read.muledger_customer_id else None


def saved_pi_ref(record):
    snapshot = record.pi_payload or {}
    buyer = snapshot.get("customer") or {}
    local = buyer.get("customer_id") or snapshot.get("customer_id") or ""
    code = formal_code(buyer.get("muledger_customer_id"))
    return DocumentCustomerRef(
        local, (record.order_no or "").strip(),
        profile=pi_profile_evidence(record.id, buyer.get("profile_read_id"), code, local),
        allow_order_match=True, declared_code=code,
    )


def _binding(ref, reads, by_id):
    bound = by_id.get(ref.customer_id)
    captured = _profile_customer(ref.profile, reads, by_id)
    if (ref.profile and captured is None) or (bound and captured and bound.id != captured.id):
        return "conflict", None
    if ref.manual and bound is None:
        return "unbound", None
    if bound or captured:
        return "current", bound or captured
    source = by_id.get(ref.source_customer_id)
    inherited = _profile_customer(ref.source_profile, reads, by_id)
    if (ref.source_profile and inherited is None) or (source and inherited and source.id != inherited.id):
        return "conflict", None
    if source or inherited:
        return "current", source or inherited
    return "unbound", None


def _staff_binding(ref, reads, local):
    # A captured read can survive loss of its local projection. It must still
    # identify this exact target, purpose and pair before we consult Ledger.
    codes = set()
    for local_id, evidence in ((ref.customer_id, ref.profile), (ref.source_customer_id, ref.source_profile)):
        if local_id and local_id in local:
            customer = local[local_id]
            if not customer.is_active:
                return "inactive", ""
            if code := formal_code(customer.muledger_customer_id):
                codes.add(code)
        if evidence:
            read = _matching_read(evidence, reads)
            if not read:
                return "conflict", ""
            projection = local.get(read.customer_id)
            if projection and not projection.is_active:
                return "inactive", ""
            captured = formal_code(read.muledger_customer_id)
            if projection and formal_code(projection.muledger_customer_id) not in ("", captured):
                return "conflict", ""
            if captured:
                codes.add(captured)
        if ref.manual:
            break
    if ref.allow_order_match and not ref.manual and (declared := formal_code(ref.declared_code)):
        codes.add(declared)
    if len(codes) > 1:
        return "conflict", ""
    if codes:
        return "current", codes.pop()
    return "unbound", ""


def staff_document_codes(session, refs, lookup_order):
    """Resolve identifiers only for already authorized records, never load another owner's profile."""
    if not refs:
        return {}
    conn = session.connection()
    r = CustomerProfileReadRecord.__table__.c
    read_ids = {e.read_id for ref in refs for e in (ref.profile, ref.source_profile) if e}
    reads = {row.id: row for row in conn.execute(
        select(r.id, r.customer_id, r.muledger_customer_id, r.target_kind, r.target_id, r.purpose)
        .where(r.id.in_(read_ids))
    )} if read_ids else {}
    ids = {key for ref in refs for key in (ref.customer_id, ref.source_customer_id) if key}
    ids.update(row.customer_id for row in reads.values())
    c = Customer.__table__.c
    local = {row.id: row for row in conn.execute(
        select(c.id, c.muledger_customer_id, c.is_active).where(c.id.in_(ids))
    )} if ids else {}
    decisions = {}
    matches = {}
    for ref in refs:
        state, code = _staff_binding(ref, reads, local)
        if state == "unbound" and ref.allow_order_match and not ref.manual and ref.order_no:
            if ref.order_no not in matches:
                matches[ref.order_no] = lookup_order(ref.order_no) if lookup_order else ("unavailable", "")
            state, code = matches[ref.order_no]
        if code and ref.declared_code and code != ref.declared_code:
            state, code = "conflict", ""
        decisions[ref] = state, code
    recovered = {code for _, code in decisions.values() if code}
    if recovered:
        inactive = set(conn.scalars(select(c.muledger_customer_id).where(
            c.muledger_customer_id.in_(recovered), c.is_active.is_(False)
        )))
        for ref, (_, code) in decisions.items():
            if code in inactive:
                decisions[ref] = "inactive", ""
    return decisions


def resolve_document_customers(
    session: Session, refs: set[DocumentCustomerRef],
) -> dict[DocumentCustomerRef, DocumentCustomerMatch]:
    if not refs:
        return {}
    read_ids = {
        evidence.read_id for ref in refs for evidence in (ref.profile, ref.source_profile) if evidence
    }
    reads = {
        read.id: read for read in session.scalars(
            select(CustomerProfileReadRecord)
            .options(load_only(
                CustomerProfileReadRecord.id, CustomerProfileReadRecord.customer_id,
                CustomerProfileReadRecord.muledger_customer_id, CustomerProfileReadRecord.target_kind,
                CustomerProfileReadRecord.target_id, CustomerProfileReadRecord.purpose,
            ))
            .where(CustomerProfileReadRecord.id.in_(read_ids))
        )
    } if read_ids else {}
    local_ids = {
        identity for ref in refs for identity in (ref.customer_id, ref.source_customer_id) if identity
    } | {read.customer_id for read in reads.values()}
    customers = session.scalars(select(Customer).where(Customer.id.in_(local_ids))).all() if local_ids else []
    by_id = {customer.id: customer for customer in customers if formal_code(customer.muledger_customer_id)}
    result = {}
    order_refs = []
    for ref in refs:
        state, buyer = _binding(ref, reads, by_id)
        if state == "unbound" and not ref.manual:
            order_refs.append(ref)
        else:
            result[ref] = DocumentCustomerMatch(state, buyer)

    order_numbers = {ref.order_no for ref in order_refs}
    aliases = []
    if any(order_numbers):
        aliases = [
            customer for customer in session.scalars(
                select(Customer).where(Customer.is_active.is_(True), ~Customer.muledger_customer_id.startswith("local:"))
            ) if formal_code(customer.muledger_customer_id)
        ]
    decisions = {order: resolve_order_customer(order, aliases) for order in order_numbers}
    for ref in order_refs:
        decision = decisions[ref.order_no]
        if decision.match_type == "ambiguous":
            result[ref] = DocumentCustomerMatch("ambiguous", order_match=decision)
        elif decision.customer:
            result[ref] = DocumentCustomerMatch("current", decision.customer, decision)
        else:
            result[ref] = DocumentCustomerMatch("unbound", order_match=decision)
    return result
