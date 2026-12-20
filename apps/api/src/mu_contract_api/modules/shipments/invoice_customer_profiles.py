"""Prepare customer text once per invoice; rendering never reads Ledger."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.customers.document_identity import ProfileEvidence, formal_code
from mu_contract_api.modules.customers.models import Customer, CustomerProfileReadRecord
from mu_contract_api.modules.customers.profiles import (
    CustomerProfileReadRequest,
    capture_customer_profile,
    conflict,
    profile_read_lock,
)
from mu_contract_api.modules.platform.models import AuditLogRecord
from mu_contract_api.modules.shipments.models import InvoiceBatchRecord, InvoiceDraftLineRecord
from mu_contract_api.modules.sync.muledger_client import MULEDGERClient

PROFILE_KEY = "customer_profiles"
TEXT_FIELDS = ("name", "address", "phone", "mark", "consignee")


class InvoiceCustomerPrepareRequest(BaseModel):
    invoice_batch_id: str
    expected_version: int
    request_id: str = Field(min_length=1, max_length=128)
    refresh: bool = False
    apply: bool = True
    fields: list[Literal["name", "address", "phone", "mark", "consignee"]] = Field(
        default_factory=lambda: ["name", "address", "phone"],
    )
    actor_account_id: str | None = None


class InvoiceCustomerText(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=10000)
    name: str
    address: str
    phone: str
    mark: str
    consignee: str


class InvoiceCustomerTextItem(BaseModel):
    customer_id: str
    read_id: str
    text: InvoiceCustomerText


class InvoiceCustomerTextUpdate(BaseModel):
    invoice_batch_id: str
    expected_version: int
    customers: list[InvoiceCustomerTextItem] = Field(min_length=1)
    actor_account_id: str | None = None


def save_invoice_customer_text(
    request: InvoiceCustomerTextUpdate, *, session_factory: sessionmaker[Session]
):
    from mu_contract_api.modules.shipments.invoice_batches import (
        _batch_detail,
        _get_batch_for_update,
        _invoice_lines,
        _mark_batch_dirty,
        _mark_invoice_field_edited,
        _mark_shipment_waiting_after_invoice_change,
    )
    from mu_contract_api.modules.shipments.workflow_audit import (
        audit_workflow_change,
        workflow_snapshot,
    )

    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, request.invoice_batch_id, request.expected_version)
        profiles = dict((batch.header_snapshot or {}).get(PROFILE_KEY) or {})
        lines = _invoice_lines(session, batch.id)
        if len({item.customer_id for item in request.customers}) != len(request.customers):
            raise conflict("本次客户文字包含重复客户，请重新打开后调整")
        before = workflow_snapshot(batch)
        changed = {}
        for item in request.customers:
            profile = profiles.get(item.customer_id)
            customer_lines = [line for line in lines if line.customer_id == item.customer_id]
            if not profile or profile.get("read_id") != item.read_id or not customer_lines:
                raise conflict("本次客户资料或绑定已改变，请重新打开后调整文字")
            new_text = item.text.model_dump()
            # Mark is now a live master projection, not an editable document override.
            new_text["mark"] = (profile.get("text") or {}).get("mark", "")
            fields = {
                key
                for key in TEXT_FIELDS
                if new_text[key] != (profile.get("text") or {}).get(key, "")
            }
            if not fields:
                continue
            changed[item.customer_id] = sorted(fields)
            profiles[item.customer_id] = {
                **profile,
                "text": new_text,
                "overridden_fields": sorted(set(profile.get("overridden_fields") or []) | fields),
            }
            if "name" in fields:
                for line in customer_lines:
                    line.customer_name = new_text["name"]
                    snapshot = dict(line.snapshot or {})
                    _mark_invoice_field_edited(snapshot, "customer_name")
                    line.snapshot = snapshot
                    line.row_version += 1
        if not changed:
            return _batch_detail(session, batch)
        batch.header_snapshot = {**batch.header_snapshot, PROFILE_KEY: profiles}
        _mark_batch_dirty(batch)
        _mark_shipment_waiting_after_invoice_change(session, batch)
        audit_workflow_change(
            session,
            action="invoice.customer_text.updated",
            record=batch,
            object_type="invoice_batch",
            before=before,
            actor_account_id=request.actor_account_id,
            source="invoice_customer_text",
            metadata={"fields_by_customer": changed},
        )
        return _batch_detail(session, batch)


def customer_profiles_required(session: Session, batch: InvoiceBatchRecord, resolved_lines) -> bool:
    header = batch.header_snapshot or {}
    if not header.get("customer_identity_v2"):
        return False  # Existing published and unresolved legacy inputs stay compatible.
    profiles = header.get(PROFILE_KEY) or {}
    for row in resolved_lines:
        customer = session.get(Customer, row.customer_id)
        if (
            customer is None
            or not row.customer_name
            or customer.muledger_customer_id.startswith("local:")
            or (profiles.get(customer.id) or {}).get("muledger_customer_id")
            != customer.muledger_customer_id
        ):
            return True
    return False


def invoice_line_profile_evidence(
    session: Session, lines: list[InvoiceDraftLineRecord],
) -> dict[str, ProfileEvidence]:
    read_ids = {
        line.id: read_id for line in lines
        if (read_id := (line.snapshot or {}).get("invoice_customer_profile_read_id"))
    }
    if not read_ids:
        return {}

    targets = defaultdict(set)
    owners_by_line = {}
    for line in lines:
        group = line.invoice_batch_id, line.customer_id
        targets[group].add(("invoice_line", line.id))
        owners_by_line[line.id] = group

    captured = {read.id: read for read in session.scalars(
        select(CustomerProfileReadRecord).options(load_only(
            CustomerProfileReadRecord.id, CustomerProfileReadRecord.target_kind,
            CustomerProfileReadRecord.target_id, CustomerProfileReadRecord.purpose,
            CustomerProfileReadRecord.customer_id, CustomerProfileReadRecord.muledger_customer_id,
            CustomerProfileReadRecord.created_at,
        )).where(CustomerProfileReadRecord.id.in_(set(read_ids.values())))
    )}
    missing_targets = {
        read.target_id for read in captured.values()
        if read.target_kind == "invoice_line" and read.target_id not in owners_by_line
    }
    removed = {
        event.object_id: event.before for event in session.scalars(
            select(AuditLogRecord).where(
                AuditLogRecord.object_type == "invoice_line",
                AuditLogRecord.action == "invoice_line.removed_from_invoice",
                AuditLogRecord.object_id.in_(missing_targets),
            )
        ) if event.before
    } if missing_targets else {}
    # Deleted lines still have a verifiable invoice and customer in the removal audit.
    for line_id, before in removed.items():
        group = before.get("invoice_batch_id"), before.get("customer_id")
        targets[group].add(("invoice_line", line_id))
        owners_by_line[line_id] = group

    possible_stale = {}
    for line in lines:
        read = captured.get(read_ids.get(line.id))
        if (line.snapshot or {}).get("invoice_customer_manual") is not True or not read:
            continue
        if read.purpose != "INVOICE" or read.customer_id == line.customer_id:
            continue
        same_invoice = (
            (read.target_kind, read.target_id) == ("invoice", line.invoice_batch_id)
            or (read.target_kind == "invoice_line"
                and owners_by_line.get(read.target_id, (None, None))[0] == line.invoice_batch_id)
        )
        if same_invoice:
            possible_stale[line.id] = read

    superseded = set()
    if possible_stale:
        old_customers = dict(session.execute(select(Customer.id, Customer.muledger_customer_id).where(
            Customer.id.in_({read.customer_id for read in possible_stale.values()}),
        )).all())
        for event in session.scalars(select(AuditLogRecord).where(
            AuditLogRecord.object_type == "invoice_line",
            AuditLogRecord.action == "invoice.line.customer_updated",
            AuditLogRecord.object_id.in_(possible_stale),
        )):
            read = possible_stale[event.object_id]
            captured_at = datetime.fromisoformat(read.created_at)
            before, after = event.before or {}, event.after or {}
            current_invoice, current_customer = owners_by_line[event.object_id]
            old_code = formal_code(old_customers.get(read.customer_id))
            if (
                event.event_metadata.get("source") == "invoice_customer"
                and before.get("invoice_batch_id") == after.get("invoice_batch_id") == current_invoice
                and before.get("customer_id") == read.customer_id
                and after.get("customer_id") == current_customer
                and old_code and old_code == read.muledger_customer_id
                and captured_at.tzinfo is not None
                and captured_at <= datetime.fromisoformat(event.created_at)
            ):
                superseded.add(event.object_id)

    scopes = {group: frozenset({("invoice", group[0]), *group_targets}) for group, group_targets in targets.items()}
    return {
        line_id: ProfileEvidence(read_id, scopes[owners_by_line[line_id]], "INVOICE")
        for line_id, read_id in read_ids.items() if line_id not in superseded
    }


def resolved_customer_assignments(session: Session, lines) -> dict[str, str]:
    """Use the same verified customer decisions as the invoice editor."""
    from mu_contract_api.modules.shipments.invoice_batches import _matched_invoice_outputs

    assignments = {}
    problems = {}
    for row in _matched_invoice_outputs(session, lines):
        if row.muledger_customer_id and row.customer_name:
            assignments[row.line_id] = row.customer_id
        else:
            order = row.order_no.strip() or "（空 ORDER NO）"
            problems[order] = row.customer_match_reason or "没有唯一可用客户"
    if problems:
        details = "；".join(f"{order}（{reason}）" for order, reason in sorted(problems.items()))
        raise conflict(f"以下 ORDER NO 的客户需要核实：{details}。请仅为这些订单选择客户")
    return assignments


def _targets(session: Session, batch, lines, *, assignments=None) -> dict[str, str]:
    assignments = (
        assignments if assignments is not None else resolved_customer_assignments(session, lines)
    )
    targets = {}
    for customer_id in sorted(set(assignments.values())):
        customer = session.get(Customer, customer_id)
        targets[customer.id] = customer.muledger_customer_id
    return targets


async def prepare_invoice_customer_profiles(
    request: InvoiceCustomerPrepareRequest,
    *,
    client: MULEDGERClient,
    session_factory: sessionmaker[Session],
) -> dict[str, Any]:
    from mu_contract_api.modules.shipments.invoice_batches import (
        _batch_detail,
        _get_batch_for_update,
        _invoice_lines,
        _mark_batch_dirty,
        _mark_shipment_waiting_after_invoice_change,
    )
    from mu_contract_api.modules.shipments.invoice_document_builder import _snapshot_lookup
    from mu_contract_api.modules.shipments.workflow_audit import (
        audit_workflow_change,
        workflow_snapshot,
    )

    async with profile_read_lock(session_factory, "invoice-profiles:" + request.invoice_batch_id):
        with session_scope(session_factory) as session:
            batch = session.get(InvoiceBatchRecord, request.invoice_batch_id)
            if batch is None or batch.row_version != request.expected_version:
                raise conflict("发票已更新，请重新打开后准备客户资料")
            lines = _invoice_lines(session, batch.id)
            assignments = resolved_customer_assignments(session, lines)
            targets = _targets(session, batch, lines, assignments=assignments)
            existing = dict((batch.header_snapshot or {}).get(PROFILE_KEY) or {})
            current_read_ids = {profile["read_id"] for profile in existing.values() if profile.get("read_id")}
            captured = {
                read.id: read for read in session.scalars(select(CustomerProfileReadRecord).where(
                    CustomerProfileReadRecord.id.in_(current_read_ids),
                ))
            } if current_read_ids else {}
            reusable_profiles = {}
            for local_id, saved in existing.items():
                read = captured.get(saved.get("read_id"))
                if (
                    read and read.purpose == "INVOICE" and read.customer_id == local_id
                    and read.muledger_customer_id == targets.get(local_id)
                    and saved.get("muledger_customer_id") == read.muledger_customer_id
                    and (
                        (read.target_kind == "invoice" and read.target_id == batch.id)
                        or (read.target_kind == "invoice_line" and assignments.get(read.target_id) == local_id)
                    )
                ):
                    reusable_profiles[local_id] = saved
            inherited_text = {
                local_id: {
                    "name": next(
                        (
                            line.customer_name
                            for line in lines
                            if assignments[line.id] == local_id
                            and "customer_name" in (line.snapshot or {}).get("__edited__", [])
                        ),
                        "",
                    ),
                    "mark": next(
                        (
                            str(
                                _snapshot_lookup(
                                    line.snapshot, "mark", "shipping_mark", "mark_text"
                                )
                            )
                            for line in lines
                            if assignments[line.id] == local_id
                            and _snapshot_lookup(
                                line.snapshot, "mark", "shipping_mark", "mark_text"
                            )
                        ),
                        "",
                    ),
                    "consignee": batch.consignee
                    or next(
                        (
                            str(_snapshot_lookup(line.snapshot, "consignee"))
                            for line in lines
                            if assignments[line.id] == local_id
                            and _snapshot_lookup(line.snapshot, "consignee")
                        ),
                        "",
                    ),
                }
                for local_id in targets
            }
        # Each successful customer read commits separately, so a later failure
        # cannot force another read of a customer already captured successfully.
        reads = {}
        for local_id, ledger_id in targets.items():
            saved = reusable_profiles.get(local_id)
            if not request.refresh and saved:
                reads[local_id] = saved
                continue
            logical_id = ("refresh:" + request.request_id) if request.refresh else "initial"
            read_id = (
                "invoice:"
                + sha256(
                    f"{request.invoice_batch_id}:{logical_id}:{ledger_id}".encode()
                ).hexdigest()
            )
            info = session_factory.kw.get("info", {})
            if info.get("staff"):
                from asyncio import to_thread

                # A previous operator's read is not this user's authorization.
                read_id = "invoice:" + sha256(f"{read_id}:{info['actor_id']}".encode()).hexdigest()
                reads[local_id] = await to_thread(info["capture_customer"], CustomerProfileReadRequest(
                    request_id=read_id, customer_id=ledger_id, purpose="INVOICE", target_kind="invoice",
                    target_id=request.invoice_batch_id, expected_version=request.expected_version))
                continue
            reads[local_id] = await capture_customer_profile(
                CustomerProfileReadRequest(
                    request_id=read_id,
                    customer_id=ledger_id,
                    purpose="INVOICE",
                    target_kind="invoice",
                    target_id=request.invoice_batch_id,
                    expected_version=request.expected_version,
                ),
                client=client,
                session_factory=session_factory,
            )
        changes = []
        profiles = {}
        for local_id, read in reads.items():
            previous = existing.get(local_id) or {}
            text = dict(previous.get("text") or read["customer_text"])
            if not previous:
                for field, value in inherited_text[local_id].items():
                    if value:
                        text[field] = value
            elif request.refresh:
                for field in request.fields:
                    text[field] = read["customer_text"][field]
            profiles[local_id] = {
                **read,
                "text": text,
                "refreshed_fields": sorted(
                    set(previous.get("refreshed_fields") or [])
                    | (set(request.fields) if request.refresh else set())
                ),
                "overridden_fields": sorted(
                    set(previous.get("overridden_fields") or [])
                    - (set(request.fields) if request.refresh else set())
                ),
            }
            changes.append(
                {
                    "customer_id": local_id,
                    "current": previous.get("text") or {},
                    # A reused read is historical evidence, not a new permission check.
                    "latest": (text if session_factory.kw.get("info", {}).get("staff")
                               and not request.refresh and local_id in reusable_profiles
                               else read["customer_text"]),
                    "selected": text,
                }
            )
        if not request.apply:
            return {"preview": changes, "request_id": request.request_id}
        with session_scope(session_factory) as session:
            batch = _get_batch_for_update(
                session, request.invoice_batch_id, request.expected_version
            )
            lines = _invoice_lines(session, batch.id)
            current_assignments = resolved_customer_assignments(session, lines)
            if (
                current_assignments != assignments
                or _targets(session, batch, lines, assignments=current_assignments) != targets
            ):
                raise conflict("读取期间发票客户已改变，请重新准备客户资料")
            binding_changed = any(line.customer_id != assignments[line.id] for line in lines)
            if (batch.header_snapshot or {}).get(PROFILE_KEY) == profiles and not binding_changed:
                return {
                    "detail": _batch_detail(session, batch).model_dump(mode="json"),
                    "preview": changes,
                }
            before = workflow_snapshot(batch)
            header = dict(batch.header_snapshot or {})
            header.update(
                {
                    PROFILE_KEY: profiles,
                    "customer_identity_v2": True,
                    "customer_profile_revision": int(header.get("customer_profile_revision", 0))
                    + 1,
                }
            )
            batch.header_snapshot = header
            for line in lines:
                line_before = workflow_snapshot(line)
                previous_customer_id = line.customer_id
                line.customer_id = assignments[line.id]
                profile = profiles[line.customer_id]
                keep_name = (request.refresh and "name" not in request.fields) or (
                    not request.refresh
                    and "customer_name" in (line.snapshot or {}).get("__edited__", [])
                )
                if keep_name:
                    name = line.customer_name
                else:
                    name = profile["text"]["name"]
                if name:
                    line.customer_name = name
                line.snapshot = {
                    **(line.snapshot or {}),
                    "invoice_customer_profile_read_id": profile["read_id"],
                    "muledger_customer_id": profile["muledger_customer_id"],
                }
                line.row_version += 1
                if previous_customer_id != line.customer_id:
                    audit_workflow_change(
                        session,
                        action="invoice.line.customer_updated",
                        record=line,
                        object_type="invoice_line",
                        before=line_before,
                        actor_account_id=request.actor_account_id,
                        source="invoice_customer_auto_match",
                        metadata={"invoice_batch_id": batch.id},
                    )
            if binding_changed:
                from mu_contract_api.modules.shipments.invoice_order_labels import (
                    sync_batch_order_labels,
                )

                # Keep operator-entered freight intact. The existing grouping,
                # volume and total checks require explicit reallocation only
                # when those saved allocations no longer match these customers.
                try:
                    sync_batch_order_labels(session, batch)
                except ValueError as exc:
                    raise conflict(str(exc)) from exc
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
            audit_workflow_change(
                session,
                action="invoice.customer_profiles.prepared",
                record=batch,
                object_type="invoice_batch",
                before=before,
                actor_account_id=request.actor_account_id,
                source="customer_profile_read",
                metadata={"refresh": request.refresh, "fields": request.fields},
            )
            return {
                "detail": _batch_detail(session, batch).model_dump(mode="json"),
                "preview": changes,
            }
