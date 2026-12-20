from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentDraftRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord

CustomerIdentityResolver = Callable[[str], dict[str, str] | None]


@dataclass
class OrderCustomerIdentityBackfillReport:
    matched_count: int = 0
    unmatched_order_numbers: list[str] = field(default_factory=list)
    updated_pi_ids: list[str] = field(default_factory=list)
    updated_purchase_order_ids: list[str] = field(default_factory=list)
    updated_purchase_line_ids: list[str] = field(default_factory=list)
    updated_attachment_ids: list[str] = field(default_factory=list)
    updated_worklist_row_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def backfill_order_customer_identity(
    *,
    session_factory: sessionmaker[Session],
    resolver: CustomerIdentityResolver,
    apply: bool,
) -> OrderCustomerIdentityBackfillReport:
    report = OrderCustomerIdentityBackfillReport()
    identity_cache: dict[str, dict[str, str] | None] = {}
    with session_scope(session_factory) as session:
        pi_records = session.scalars(
            select(BusinessPiRecord).order_by(BusinessPiRecord.created_at, BusinessPiRecord.id)
        ).all()
        for pi in pi_records:
            order_no = _clean_text(pi.order_no)
            if not order_no:
                continue
            identity = _resolve_identity(order_no, resolver, identity_cache)
            if identity is None:
                _append_once(report.unmatched_order_numbers, order_no)
                continue
            report.matched_count += 1
            if not apply:
                continue
            _stamp_pi(pi, identity)
            report.updated_pi_ids.append(pi.id)
            _stamp_downstream_records(session, pi, identity, report)
    return report


def _stamp_downstream_records(
    session: Session,
    pi: BusinessPiRecord,
    identity: dict[str, str],
    report: OrderCustomerIdentityBackfillReport,
) -> None:
    orders = session.scalars(
        select(PurchaseOrderRecord).where(PurchaseOrderRecord.source_pi_id == pi.id).order_by(PurchaseOrderRecord.id)
    ).all()
    for order in orders:
        order.customer_id = identity["customer_id"]
        order.customer_name = identity.get("customer_name") or order.customer_name
        order.snapshot = _stamped_payload(order.snapshot, identity)
        report.updated_purchase_order_ids.append(order.id)

        purchase_lines = session.scalars(
            select(PurchaseOrderLineRecord)
            .where(PurchaseOrderLineRecord.purchase_order_id == order.id)
            .order_by(PurchaseOrderLineRecord.id)
        ).all()
        for line in purchase_lines:
            line.snapshot = _stamped_payload(line.snapshot, identity)
            report.updated_purchase_line_ids.append(line.id)

        batches = session.scalars(
            select(ContractAttachmentBatchRecord)
            .where(ContractAttachmentBatchRecord.purchase_order_id == order.id)
            .order_by(ContractAttachmentBatchRecord.id)
        ).all()
        for batch in batches:
            batch.snapshot = _stamped_payload(batch.snapshot, identity)
            report.updated_attachment_ids.append(batch.id)

        files = session.scalars(
            select(ContractAttachmentFileRecord)
            .where(ContractAttachmentFileRecord.purchase_order_id == order.id)
            .order_by(ContractAttachmentFileRecord.id)
        ).all()
        for file in files:
            file.snapshot = _stamped_payload(file.snapshot, identity)
            report.updated_attachment_ids.append(file.id)

        drafts = session.scalars(
            select(ContractAttachmentDraftRecord)
            .where(ContractAttachmentDraftRecord.purchase_order_id == order.id)
            .order_by(ContractAttachmentDraftRecord.id)
        ).all()
        for draft in drafts:
            draft.draft_payload = _stamped_payload(draft.draft_payload, identity)
            report.updated_attachment_ids.append(draft.id)

        worklist_rows = session.scalars(
            select(ShipmentWorklistRowRecord)
            .where(ShipmentWorklistRowRecord.purchase_order_id == order.id)
            .order_by(ShipmentWorklistRowRecord.id)
        ).all()
        for row in worklist_rows:
            row.customer_id = identity["customer_id"]
            row.snapshot = _stamped_payload(row.snapshot, identity)
            report.updated_worklist_row_ids.append(row.id)


def _stamp_pi(pi: BusinessPiRecord, identity: dict[str, str]) -> None:
    pi.pi_payload = _stamped_payload(pi.pi_payload, identity)
    pi.snapshot = _stamped_payload(pi.snapshot, identity)
    pi.customer_name = identity.get("customer_name") or pi.customer_name


def _stamped_payload(value: Any, identity: dict[str, str]) -> dict[str, Any]:
    payload = dict(value) if isinstance(value, dict) else {}
    payload["customer_id"] = identity["customer_id"]
    payload["muledger_customer_id"] = identity["muledger_customer_id"]
    if identity.get("customer_name"):
        payload["customer_name"] = identity["customer_name"]

    ledger_defaults = payload.get("ledgerDefaults")
    if not isinstance(ledger_defaults, dict):
        ledger_defaults = payload.get("ledger_defaults")
    next_ledger_defaults = dict(ledger_defaults) if isinstance(ledger_defaults, dict) else {}
    next_ledger_defaults["customerId"] = identity["customer_id"]
    next_ledger_defaults["customer_id"] = identity["customer_id"]
    next_ledger_defaults["muledgerCustomerId"] = identity["muledger_customer_id"]
    next_ledger_defaults["muledger_customer_id"] = identity["muledger_customer_id"]
    if identity.get("customer_name"):
        next_ledger_defaults["customerName"] = identity["customer_name"]
        next_ledger_defaults["customer_name"] = identity["customer_name"]
    payload["ledgerDefaults"] = next_ledger_defaults
    payload["ledger_defaults"] = next_ledger_defaults
    return payload


def _resolve_identity(
    order_no: str,
    resolver: CustomerIdentityResolver,
    cache: dict[str, dict[str, str] | None],
) -> dict[str, str] | None:
    if order_no not in cache:
        cache[order_no] = _normalize_identity(resolver(order_no))
    return cache[order_no]


def _normalize_identity(identity: dict[str, str] | None) -> dict[str, str] | None:
    if not identity:
        return None
    customer_id = _clean_text(identity.get("customer_id"))
    muledger_customer_id = _clean_text(identity.get("muledger_customer_id"))
    if not customer_id or not muledger_customer_id:
        return None
    output = {
        "customer_id": customer_id,
        "muledger_customer_id": muledger_customer_id,
    }
    customer_name = _clean_text(identity.get("customer_name"))
    if customer_name:
        output["customer_name"] = customer_name
    return output


def _append_once(values: list[str], value: str) -> None:
    if value not in values:
        values.append(value)


def _clean_text(value: Any) -> str:
    return str(value or "").strip()
