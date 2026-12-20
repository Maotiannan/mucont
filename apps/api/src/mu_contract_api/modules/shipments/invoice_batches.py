from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from mu_contract_api.modules.customers.snapshots import document_profile, document_snapshot
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.customers.document_identity import (
    DocumentCustomerRef, formal_code, resolve_document_customers,
)
from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.customers.order_matching import normalize_order
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.catalog import (
    ProductCatalogEntry,
    get_current_product_catalog_entry,
)
from mu_contract_api.modules.shipments.invoice_file_cleanup import delete_invoice_file_slots
from mu_contract_api.modules.shipments.invoice_dates import normalize_invoice_date
from mu_contract_api.modules.shipments.invoice_numbers import ensure_invoice_number_available
from mu_contract_api.modules.shipments.invoice_billing_orders import (
    apply_billing_order, editable_billing_orders, plan_billing_order,
)
from mu_contract_api.modules.shipments.invoice_order_labels import (
    OrderLabelConflictError, batch_display_orders, edit_batch_order_labels, order_key, preview_batch_order_labels,
)
from mu_contract_api.modules.shipments.invoice_units import resolve_invoice_line_unit
from mu_contract_api.modules.shipments.invoice_packing import resolve_invoice_packings
from mu_contract_api.modules.shipments.invoice_ordering import (
    LINE_ORDER_KEY, legacy_invoice_order, ordered_invoice_lines, validate_invoice_move,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceCustomerFreightRecord,
    InvoiceDraftLineRecord,
    InvoiceFileSlotRecord,
    InvoiceOrderLabelRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.workflow_schemas import (
    InvoiceBatchDeleteRequest,
    InvoiceBatchDetail,
    InvoiceBatchDetailRequest,
    InvoiceBatchHeaderPatch,
    InvoiceBatchOutput,
    InvoiceBatchPage,
    InvoiceBatchPageRequest,
    InvoiceConfirmRequest,
    InvoiceCustomerFreightInput,
    InvoiceCustomerSummary,
    InvoiceFileState,
    InvoiceLineOutput,
    InvoiceLinePatch,
    InvoiceOrderPatch,
    InvoiceOrderLabelsPatch,
    InvoiceProductRefreshRequest,
    InvoiceProductRefreshResult,
    MutationResult,
)
from mu_contract_api.modules.shipments.workflow_state import (
    InvoiceEditState,
    InvoiceFileStatus,
    ShipmentOrderStatus,
    calculate_carton_metrics,
    required_invoice_output_kinds,
)
from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
from mu_contract_api.modules.shipments.workflow_locks import lock_invoice_batch, lock_worklist_rows
from mu_contract_api.modules.invoice_sync.status import delivery_states


class InvoiceBatchNotFoundError(LookupError):
    pass


class InvoiceBatchValidationError(ValueError):
    pass


class InvoiceBatchConflictError(ValueError):
    pass


INVOICE_SNAPSHOT_EDITED_FIELDS_KEY = "__edited__"
INVOICE_PRODUCT_REFRESH_FIELDS = frozenset({"product_name", "specification", "packing", "unit"})


def _mark_invoice_field_edited(snapshot: dict[str, Any], field_key: str) -> None:
    fields = set(_invoice_edited_fields(snapshot))
    normalized = str(field_key or "").strip()
    if not normalized:
        return
    fields.add(normalized)
    snapshot[INVOICE_SNAPSHOT_EDITED_FIELDS_KEY] = sorted(fields)


def _invoice_edited_fields(snapshot: dict[str, Any] | None) -> list[str]:
    raw = (snapshot or {}).get(INVOICE_SNAPSHOT_EDITED_FIELDS_KEY)
    if not isinstance(raw, list):
        return []
    return sorted({str(value).strip() for value in raw if str(value).strip()})


def list_invoice_batches(
    payload: InvoiceBatchPageRequest,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchPage:
    with session_scope(session_factory) as session:
        statement = select(InvoiceBatchRecord).order_by(
            InvoiceBatchRecord.created_at.desc(), InvoiceBatchRecord.id.desc()
        )
        query = (payload.query or "").strip()
        if query:
            like = f"%{query}%"
            statement = statement.where(
                or_(
                    InvoiceBatchRecord.invoice_number.like(like),
                    InvoiceBatchRecord.container_no.like(like),
                    InvoiceBatchRecord.bill_of_lading_no.like(like),
                    InvoiceBatchRecord.consignee.like(like),
                    # Filter before the cursor/limit; EXISTS avoids duplicating
                    # a batch when several of its product lines match.
                    select(InvoiceDraftLineRecord.id).where(
                        InvoiceDraftLineRecord.invoice_batch_id == InvoiceBatchRecord.id,
                        InvoiceDraftLineRecord.order_no.ilike(like),
                    ).exists(),
                    select(InvoiceOrderLabelRecord.id).where(
                        InvoiceOrderLabelRecord.invoice_batch_id == InvoiceBatchRecord.id,
                        InvoiceOrderLabelRecord.display_order_no.ilike(like),
                    ).exists(),
                )
            )
        if payload.statuses:
            statement = statement.where(InvoiceBatchRecord.status.in_(payload.statuses))
        cursor = decode_cursor(payload.cursor)
        if cursor.get("updated_at"):
            raise InvoiceBatchValidationError("发票目录排序已更新，请刷新列表后重试")
        if cursor.get("created_at") and cursor.get("id"):
            statement = statement.where(
                or_(
                    InvoiceBatchRecord.created_at < cursor["created_at"],
                    and_(InvoiceBatchRecord.created_at == cursor["created_at"], InvoiceBatchRecord.id < cursor["id"]),
                )
            )
        rows = session.scalars(statement.limit(payload.page_size + 1)).all()
        page_items, next_cursor, has_more = cursor_page(
            rows,
            page_size=payload.page_size,
            cursor_factory=lambda item: {"created_at": item.created_at, "id": item.id},
        )
        delivery = delivery_states(session, [row.id for row in page_items])
        return InvoiceBatchPage(
            items=[_batch_output(row, delivery.get(row.id),staff=session.info.get("staff")) for row in page_items],
            nextCursor=next_cursor,
            hasMore=has_more,
        )


def get_invoice_batch(
    payload: InvoiceBatchDetailRequest,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchDetail:
    with session_scope(session_factory) as session:
        batch = _get_batch(session, payload.invoice_batch_id)
        result = _batch_detail(session, batch)
        if session.info.get("staff"):
            return result
    from mu_contract_api.modules.customers.mark_projections import invoice_detail
    return invoice_detail(result,session_factory=session_factory)


def preview_invoice_order_labels(
    payload: InvoiceOrderLabelsPatch, *, session_factory: sessionmaker[Session],
) -> InvoiceOrderLabelsPatch:
    with session_scope(session_factory) as session:
        batch = _get_batch(session, payload.invoice_batch_id)
        if batch.row_version != payload.expected_version:
            raise InvoiceBatchConflictError("这张发票已被其他页面修改，请刷新后再操作")
        try:
            if payload.billing_order and payload.order_display_numbers:
                raise ValueError("请分别保存开票 ORDER NO 和出运后缀")
            mapping = preview_batch_order_labels(session, batch, payload.order_display_numbers)
            if payload.billing_order:
                moving, target, display = plan_billing_order(session, batch, _invoice_lines(session, batch.id), payload.billing_order)
                mapping.pop(moving[0].order_no.strip().upper(), None)
                mapping[target.upper()] = display
        except OrderLabelConflictError as exc:
            raise InvoiceBatchConflictError(str(exc)) from exc
        except ValueError as exc:
            raise InvoiceBatchValidationError(str(exc)) from exc
        return payload.model_copy(update={"order_display_numbers": mapping})


def save_invoice_header(
    payload: InvoiceBatchHeaderPatch,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchDetail:
    from mu_contract_api.modules.shipments.invoice_metadata import (
        DATE_FIELDS, apply_invoice_metadata, touch_invoice_metadata,
    )
    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, payload.invoice_batch_id, payload.expected_version)
        if session.info.get("staff"):
            payload = payload.model_copy(update={"actor_account_id": session.info["actor_id"]})
            if (batch.header_snapshot or {}).get("requires_shared_v3"):
                if payload.billing_order:
                    raise InvoiceBatchValidationError("共享来源须保留原 ORDER NO")
                if payload.order_fees:
                    rows = _invoice_lines(session, batch.id)
                    if any(len({r.customer_id for r in rows if r.order_no.strip() == key}) > 1
                           for key in payload.order_fees):
                        raise InvoiceBatchValidationError("同号多客户不能按单号分配费用")
        if payload.billing_order and payload.order_display_numbers:
            raise InvoiceBatchValidationError("请分别保存开票 ORDER NO 和出运后缀")
        before = workflow_snapshot(batch)
        changed = False
        if payload.prepayment_display is not None:
            customers = {line.customer_id for line in _invoice_lines(session, batch.id)}
            if any(not key.strip() or key not in customers for key in payload.prepayment_display):
                raise InvoiceBatchValidationError("预付款显示设置的客户不在当前发票中，请刷新后重试")
            header = batch.header_snapshot or {}
            preferences = {**header.get("prepayment_display", {}), **payload.prepayment_display}
            if preferences != header.get("prepayment_display", {}):
                batch.header_snapshot = {**header, "prepayment_display": preferences}
                changed = True
        if payload.order_fees is not None:
            orders = {line.order_no.strip() for line in _invoice_lines(session, batch.id)}
            if set(payload.order_fees) - orders:
                raise InvoiceBatchValidationError("费用对应的ORDER NO不在当前发票中，请刷新后重试")
            fees = dict((batch.header_snapshot or {}).get("order_fees") or {})
            for order, amount in payload.order_fees.items():
                if amount:
                    fees[order] = str(_money(amount))
                else:
                    fees.pop(order, None)
            if fees != ((batch.header_snapshot or {}).get("order_fees") or {}):
                batch.header_snapshot = {**(batch.header_snapshot or {}), "order_fees": fees}
                changed = True
        for field in (
            "invoice_number",
            "invoice_date",
            "container_no",
            "bill_of_lading_no",
            "consignee",
            "total_freight",
        ):
            if field not in payload.model_fields_set:
                continue
            value = getattr(payload, field)
            if field == "invoice_number" and _optional_text(value) != batch.invoice_number:
                _ensure_invoice_number_available(session, value, current_batch_id=batch.id)
            if field == "total_freight":
                normalized = _money(value) if value is not None else None
            else:
                normalized = _optional_text(value) if isinstance(value, str) or value is None else value
            if getattr(batch, field) != normalized:
                setattr(batch, field, normalized)
                changed = True
        if "carrier" in payload.model_fields_set:
            header = dict(batch.header_snapshot or {})
            if header.get("carrier") != payload.carrier:
                batch.header_snapshot = {**header, "carrier": payload.carrier}
                changed = True
        metadata_changed = apply_invoice_metadata(batch, {
            field: getattr(payload, field) for field in DATE_FIELDS if field in payload.model_fields_set
        }, touch=False)
        # Match shipment confirmation: root -> invoice-number lock -> label lock.
        if payload.order_display_numbers is not None:
            try:
                changed = edit_batch_order_labels(session, batch, payload.order_display_numbers) or changed
            except OrderLabelConflictError as exc:
                raise InvoiceBatchConflictError(str(exc)) from exc
            except ValueError as exc:
                raise InvoiceBatchValidationError(str(exc)) from exc
        if payload.billing_order:
            try:
                changed = apply_billing_order(session, batch, _invoice_lines(session, batch.id),
                    payload.billing_order, actor=payload.actor_account_id, now=_now()) or changed
            except ValueError as exc:
                raise InvoiceBatchValidationError(str(exc)) from exc
        if payload.volume_adjustment_enabled is not None or payload.volume_adjustment_target is not None:
            changed = _apply_volume_adjustment(session, batch, payload) or changed
        if changed:
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
        elif metadata_changed:
            touch_invoice_metadata(batch)
        if changed or metadata_changed:
            audit_workflow_change(session, action="invoice.header.updated", record=batch,
                object_type="invoice_batch", before=before, actor_account_id=payload.actor_account_id,
                source="invoice")
        return _batch_detail(session, batch)


def save_invoice_line(
    payload: InvoiceLinePatch,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchDetail:
    from mu_contract_api.modules.real_flow.pi_pricing import mark_snapshot_price_manual

    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, payload.invoice_batch_id, expected_version=payload.expected_batch_version)
        line = _get_line_for_update(session, payload.line_id, payload.expected_version)
        if line.invoice_batch_id != batch.id:
            raise InvoiceBatchValidationError("发票明细不属于当前发票批次")
        if session.info.get("staff"):
            payload = payload.model_copy(update={"actor_account_id": session.info["actor_id"]})
            if payload.apply_customer_to_order and not payload.customer_profile_read_id:
                raise InvoiceBatchValidationError("请先读取授权客户资料")
            if not payload.apply_customer_to_order and "customer_name" in payload.model_fields_set and payload.customer_name != line.customer_name:
                raise InvoiceBatchValidationError("请从客户选择器更新客户名称")
            if (line.snapshot or {}).get("shared_source"):
                if "order_no" in payload.model_fields_set and payload.order_no != line.order_no:
                    raise InvoiceBatchValidationError("共享来源须保留原 ORDER NO")
                if payload.quantity is not None and payload.quantity != line.quantity:
                    raise InvoiceBatchValidationError("共享数量须在出货单调整")
        before = workflow_snapshot(line)
        if (payload.customer_id is not None and payload.customer_id != line.customer_id
                and not payload.apply_customer_to_order):
            raise InvoiceBatchValidationError("更换客户需使用明确的客户选择操作")
        if payload.apply_customer_to_order:
            if (batch.header_snapshot or {}).get("customer_identity_v2") and not payload.customer_profile_read_id:
                raise InvoiceBatchValidationError("请从客户选择器读取并确认本次客户资料")
            customer = session.get(Customer, payload.customer_id) if payload.customer_id else None
            if customer is None or not customer.is_active or not formal_code(customer.muledger_customer_id):
                raise InvoiceBatchValidationError("请选择有效正式客户")
            profile = None
            if payload.customer_profile_read_id:
                from mu_contract_api.modules.customers.profiles import CustomerProfileReadRequest, target_revision, validate_profile_binding

                revision = target_revision(session, CustomerProfileReadRequest(
                    customer_id=customer.muledger_customer_id, request_id=payload.customer_profile_read_id,
                    purpose="INVOICE", target_kind="invoice_line", target_id=line.id, expected_version=line.row_version, allow_rebind=True,
                ))
                profile = validate_profile_binding(session, read_id=payload.customer_profile_read_id,
                    customer_id=customer.id, ledger_id=customer.muledger_customer_id,
                    target_kind="invoice_line", target_id=line.id, current_revision=revision, purpose="INVOICE")
            if not line.order_no.strip():
                raise InvoiceBatchValidationError("ORDER NO 为空，不能整组匹配客户")
            refresh_same_customer = bool(profile) and customer.id == line.customer_id
            if profile:
                from mu_contract_api.modules.shipments.invoice_customer_profiles import PROFILE_KEY

                profiles = dict((batch.header_snapshot or {}).get(PROFILE_KEY) or {})
                existing = profiles.get(customer.id)
                if existing and existing.get("muledger_customer_id") == customer.muledger_customer_id:
                    if refresh_same_customer:
                        refreshed_fields = {"name", "address", "phone"}
                        profile = {
                            **profile,
                            "text": {**existing.get("text", {}), **{
                                key: profile["customer_text"][key] for key in refreshed_fields
                            }},
                            "refreshed_fields": sorted(set(existing.get("refreshed_fields") or []) | refreshed_fields),
                            "overridden_fields": sorted(set(existing.get("overridden_fields") or []) - refreshed_fields),
                        }
                    else:
                        profile = existing
                else:
                    profile = {**profile, "text": profile["customer_text"]}
                profiles[customer.id] = profile
            customer_name = ((profile or {}).get("text") or {}).get("name", customer.legal_name)
            previous_owners = set()
            batch_lines = _invoice_lines(session, batch.id)
            previous_customer = line.customer_id
            for target in batch_lines:
                if session.info.get("staff") and target.customer_id != previous_customer:
                    continue
                if (normalize_order(target.order_no) == normalize_order(line.order_no)
                        or (refresh_same_customer and target.customer_id == customer.id)):
                    target_before = workflow_snapshot(target)
                    snapshot = {**(target.snapshot or {}), "invoice_customer_manual": True,
                                "muledger_customer_id": customer.muledger_customer_id}
                    snapshot.pop("invoice_customer_profile_read_id", None)
                    if payload.customer_profile_read_id:
                        snapshot["invoice_customer_profile_read_id"] = payload.customer_profile_read_id
                    if target.customer_id != customer.id:
                        previous_owners.add(target.customer_id)
                        snapshot["invoice_customer_reassigned"] = True
                    target.customer_id = customer.id
                    target.customer_name = customer_name
                    target.snapshot = snapshot
                    target.row_version += 1
                    target.updated_at = _now()
                    audit_workflow_change(session, action="invoice.line.customer_updated", record=target,
                        object_type="invoice_line", before=target_before, actor_account_id=payload.actor_account_id,
                        source="invoice_customer", metadata={"invoice_batch_id": batch.id})
            if profile:
                batch.header_snapshot = {**(batch.header_snapshot or {}), "customer_identity_v2": True,
                    PROFILE_KEY: profiles}
            if previous_owners:
                from mu_contract_api.modules.shipments.invoice_line_removal import record_reassigned_customer_groups

                current_owners = {row.customer_id for row in batch_lines}
                record_reassigned_customer_groups(session, batch, previous_owners - current_owners, current_owners)
                header = batch.header_snapshot or {}
                if header.get("freight_summary_overrides"):
                    # Absolute manual carton/volume totals described the old membership.
                    affected = previous_owners | {customer.id}
                    batch.header_snapshot = {**header, "freight_summary_overrides": {
                        key: value for key, value in header["freight_summary_overrides"].items()
                        if key not in affected
                    }}
            if not refresh_same_customer:
                _clear_invoice_freight(session, batch.id)
                from mu_contract_api.modules.shipments.invoice_order_labels import sync_batch_order_labels

                try:
                    sync_batch_order_labels(session, batch)
                except ValueError as exc:
                    raise InvoiceBatchValidationError(str(exc)) from exc
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
            return _batch_detail(session, batch)
        if "order_no" in payload.model_fields_set and (payload.order_no or "").strip() != line.order_no.strip():
            editable = editable_billing_orders(session, _invoice_lines(session, batch.id))
            if order_key(line.order_no) in editable:
                raise InvoiceBatchValidationError("请在发票顶部小计修改本组的开票 ORDER NO")
            labels = batch_display_orders(batch)
            target = order_key(payload.order_no or "")
            if target in editable or any(target == order_key(labels.get(key, key)) for key in editable):
                raise InvoiceBatchValidationError("目标开票 ORDER NO 属于本票独立改号的订单，请填写其他单号")
        adjustment = dict((batch.header_snapshot or {}).get("volume_adjustment") or {})
        if "cbm" in payload.model_fields_set and adjustment.get("enabled"):
            raise InvoiceBatchValidationError("请先恢复原始体积，再维护单行体积")
        changed = False
        snapshot = dict(line.snapshot or {})
        displayed_packing = resolve_invoice_packings(session, [line])[line.id]
        field_map = {
            "customer_id": "customer_id",
            "customer_name": "customer_name",
            "order_no": "order_no",
            "product_name": "product_name",
            "specification": "specification",
            "packing": "packing",
            "quantity": "quantity",
            "unit": "unit",
            "purchase_unit_price": "purchase_unit_price",
            "sales_unit_price": "sales_unit_price",
            "packages": "packages",
            "gross_weight": "gross_weight",
            "net_weight": "net_weight",
            "cbm": "cbm",
        }
        for payload_field, record_field in field_map.items():
            if payload_field not in payload.model_fields_set:
                continue
            value = getattr(payload, payload_field)
            normalized = _normalize_invoice_line_value(payload_field, value)
            if payload_field == "packing" and normalized == displayed_packing:
                # Full-row autosave must not turn a read-only source projection
                # into a manual override merely because legacy storage differs.
                continue
            if getattr(line, record_field) != normalized:
                if payload_field == "purchase_unit_price":
                    snapshot = mark_snapshot_price_manual(
                        snapshot,
                        kind="purchase",
                        current_value=line.purchase_unit_price,
                    )
                elif payload_field == "sales_unit_price":
                    snapshot = mark_snapshot_price_manual(
                        snapshot,
                        kind="sales",
                        current_value=line.sales_unit_price,
                    )
                if record_field in INVOICE_PRODUCT_REFRESH_FIELDS | {"customer_name", "quantity", "packages", "gross_weight", "net_weight", "cbm"}:
                    _mark_invoice_field_edited(snapshot, record_field)
                setattr(line, record_field, normalized)
                changed = True
        if changed:
            old_order = str(before.get("order_no") or "").strip()
            new_order = (line.order_no or "").strip()
            fees = dict((batch.header_snapshot or {}).get("order_fees") or {})
            if old_order != new_order and old_order in fees and not any(
                other.id != line.id and other.order_no.strip() == old_order
                for other in _invoice_lines(session, batch.id)
            ):
                if not new_order:
                    raise InvoiceBatchValidationError("有费用的ORDER NO不能为空，请先清零费用")
                fees[new_order] = str(_money(Decimal(fees.pop(old_order)) + Decimal(fees.get(new_order, "0"))))
                batch.header_snapshot = {**(batch.header_snapshot or {}), "order_fees": fees}
            if "cbm" in payload.model_fields_set and adjustment:
                adjustment["baseline"] = {**adjustment.get("baseline", {}), line.id: str(line.cbm)}
                batch.header_snapshot = {**(batch.header_snapshot or {}), "volume_adjustment": adjustment}
            line.snapshot = snapshot
            line.row_version += 1
            line.updated_at = _now()
            if old_order != new_order:
                from mu_contract_api.modules.shipments.invoice_order_labels import sync_batch_order_labels

                try:
                    sync_batch_order_labels(session, batch)
                except ValueError as exc:
                    raise InvoiceBatchValidationError(str(exc)) from exc
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
            audit_workflow_change(session, action="invoice.line.updated", record=line,
                object_type="invoice_line", before=before, actor_account_id=payload.actor_account_id,
                source="invoice", metadata={"invoice_batch_id": batch.id})
        return _batch_detail(session, batch)


def refresh_invoice_products(
    payload: InvoiceProductRefreshRequest,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceProductRefreshResult:
    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, payload.invoice_batch_id, payload.expected_version)
        lines = _invoice_lines(session, batch.id)
        worklist_ids = {line.source_worklist_row_id for line in lines if line.source_worklist_row_id}
        worklist_rows = {
            row.id: row
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(worklist_ids))
            ).all()
        } if worklist_ids else {}
        purchase_line_ids = {
            row.source_purchase_order_line_id
            for row in worklist_rows.values()
            if row.source_purchase_order_line_id
        }
        purchase_lines = {
            row.id: row
            for row in session.scalars(
                select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(purchase_line_ids))
            ).all()
        } if purchase_line_ids else {}
        refreshed_count = 0
        resolved_packings = resolve_invoice_packings(session, lines)
        skipped_messages: list[str] = []
        now = _now()
        for line in lines:
            if not line.product_id:
                skipped_messages.append(_line_skip_message(line, "没有关联产品库"))
                continue
            try:
                product = get_current_product_catalog_entry(session=session, product_id=line.product_id)
            except (LookupError, ValueError) as exc:
                skipped_messages.append(_line_skip_message(line, str(exc)))
                continue
            worklist_row = worklist_rows.get(line.source_worklist_row_id)
            purchase_line = purchase_lines.get(worklist_row.source_purchase_order_line_id) if worklist_row else None
            source_pi_line_id = str(
                line.source_pi_line_id
                or (worklist_row.source_pi_line_id if worklist_row else "")
                or ""
            )
            resolved_unit = resolve_invoice_line_unit(
                source_pi_line_id=source_pi_line_id,
                purchase_order_line=purchase_line,
                product_english_unit=product.english_unit or product.unit,
                fallback_unit=line.unit,
            )
            line_before = workflow_snapshot(line)
            if _refresh_invoice_line_product_fields(
                line,
                product,
                refreshed_at=now,
                resolved_unit=resolved_unit,
                resolved_packing=resolved_packings[line.id],
            ):
                line.row_version += 1
                line.updated_at = now
                refreshed_count += 1
                audit_workflow_change(session, action="invoice.line.product_refreshed", record=line,
                    object_type="invoice_line", before=line_before, actor_account_id=payload.actor_account_id,
                    source="product_refresh", metadata={"invoice_batch_id": batch.id})
        if refreshed_count:
            _mark_batch_dirty(batch)
            _mark_shipment_waiting_after_invoice_change(session, batch)
        return InvoiceProductRefreshResult(
            detail=_batch_detail(session, batch),
            refreshed_count=refreshed_count,
            skipped_count=len(skipped_messages),
            skipped_messages=skipped_messages,
        )


def confirm_invoice_version(
    payload: InvoiceConfirmRequest,
    *,
    session_factory: sessionmaker[Session],
) -> InvoiceBatchDetail:
    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, payload.invoice_batch_id, payload.expected_version)
        lines = _invoice_lines(session, batch.id)
        if session.info.get("staff"):
            payload = payload.model_copy(update={"actor_account_id": session.info["actor_id"]})
            if payload.writeback_quantities and (batch.header_snapshot or {}).get("requires_shared_v3"):
                raise InvoiceBatchValidationError("共享配货不能通过发票回写来源数量")
        before = workflow_snapshot(batch)
        if not lines:
            if not (batch.header_snapshot or {}).get("line_removal_intent", {}).get("cancel_invoice"):
                raise InvoiceBatchValidationError("空发票不能确认")
            batch.confirmed_version = batch.working_version
            batch.edit_state = InvoiceEditState.CONFIRMED.value
            batch.status = ShipmentOrderStatus.WAITING_INVOICE.value
            batch.row_version += 1
            batch.updated_at = _now()
            audit_workflow_change(session, action="invoice.cancellation.confirmed", record=batch,
                object_type="invoice_batch", before=before, actor_account_id=payload.actor_account_id,
                source="invoice_confirmation")
            return _batch_detail(session, batch)
        if (batch.header_snapshot or {}).get("carrier") not in {"CMA", "MSK", "HPL", "COSCO"}:
            raise InvoiceBatchValidationError("请先在发票抬头选择船公司")
        try:
            invoice_date = normalize_invoice_date(batch.invoice_date)
        except ValueError as exc:
            raise InvoiceBatchValidationError(str(exc)) from exc
        if invoice_date != batch.invoice_date:
            batch.invoice_date = invoice_date
            _mark_batch_dirty(batch)
        from mu_contract_api.modules.shipments.invoice_customer_profiles import customer_profiles_required

        resolved = _matched_invoice_outputs(session, lines)
        if customer_profiles_required(session, batch, resolved):
            raise InvoiceBatchValidationError("请先准备本次发票的客户资料，再确认发票")
        if any(not output.customer_name for output in resolved):
            raise InvoiceBatchValidationError("存在未匹配客户的 ORDER NO，请点击放大镜选择客户")
        by_id = {output.line_id: output for output in resolved}
        packing_changed = False
        for line in lines:
            packing = by_id[line.id].packing
            if line.packing != packing:
                line_before = workflow_snapshot(line)
                line.packing = packing
                line.row_version += 1
                line.updated_at = _now()
                packing_changed = True
                audit_workflow_change(session, action="invoice.line.packing_resolved", record=line,
                    object_type="invoice_line", before=line_before, actor_account_id=payload.actor_account_id,
                    source="invoice_confirmation", metadata={"invoice_batch_id": batch.id})
        if packing_changed:
            _mark_batch_dirty(batch)
        if any(line.customer_id != by_id[line.id].customer_id or line.customer_name != by_id[line.id].customer_name for line in lines):
            for line in lines:
                line_before = workflow_snapshot(line)
                line.customer_id = by_id[line.id].customer_id
                line.customer_name = by_id[line.id].customer_name
                line.row_version += 1
                audit_workflow_change(session, action="invoice.line.customer_updated", record=line,
                    object_type="invoice_line", before=line_before, actor_account_id=payload.actor_account_id,
                    source="invoice_confirmation", metadata={"invoice_batch_id": batch.id})
            _mark_batch_dirty(batch)
            from mu_contract_api.modules.shipments.invoice_order_labels import sync_batch_order_labels

            try:
                sync_batch_order_labels(session, batch)
            except ValueError as exc:
                raise InvoiceBatchValidationError(str(exc)) from exc
        if payload.writeback_quantities:
            _writeback_invoice_quantities(
                session,
                lines,
                expand_worklist_actual=payload.expand_worklist_actual,
                preserve_cbm=bool(((batch.header_snapshot or {}).get("volume_adjustment") or {}).get("enabled")),
                actor_account_id=payload.actor_account_id,
                invoice_batch_id=batch.id,
            )
        if not payload.reallocate_freight:
            ensure_invoice_freight_current(session, batch, lines)
        if payload.reallocate_freight:
            if batch.confirmed_version == batch.working_version:
                _mark_batch_dirty(batch)
            _replace_freight_allocations(session, batch, lines, payload.freight_rows)
        now = _now()
        if (batch.header_snapshot or {}).get("customer_identity_v2"):
            batch.header_snapshot = {**(batch.header_snapshot or {}),
                "confirmed_customer_profile_reads": {key: value["read_id"] for key, value in
                    ((batch.header_snapshot or {}).get("customer_profiles") or {}).items()},
                "confirmed_customer_profile_version": batch.working_version}
        # Freeze logistics/insurance once with this explicit confirmation. Later
        # edits and external source refreshes cannot rewrite this selection.
        batch.header_snapshot = {**(batch.header_snapshot or {}), "confirmed_collaboration": {
            "version":batch.working_version, "credit_insurance":(batch.header_snapshot or {}).get("credit_insurance"),
            "packing_selections":(batch.header_snapshot or {}).get("packing_selections",{}),
            "logistics_dates": {field:(batch.header_snapshot or {}).get(field) for field in
                ("departure_date", "estimated_arrival_date", "release_date")}}}
        batch.confirmed_version = batch.working_version
        batch.edit_state = InvoiceEditState.CONFIRMED.value
        batch.status = ShipmentOrderStatus.WAITING_INVOICE.value
        batch.updated_at = now
        batch.row_version += 1
        _replace_current_file_slots(session, batch, lines, now=now)
        shipment = session.get(ShipmentRecord, batch.shipment_id)
        if shipment is not None:
            shipment.status = ShipmentOrderStatus.WAITING_INVOICE.value
            shipment.row_version += 1
        audit_workflow_change(session, action="invoice.confirmed", record=batch,
            object_type="invoice_batch", before=before, actor_account_id=payload.actor_account_id,
            source="invoice_confirmation", metadata={
                "writeback_quantities": payload.writeback_quantities,
                "reallocate_freight": payload.reallocate_freight,
                "freight_allocations": [{"customer_id": row.customer_id, "cbm": str(row.cbm),
                    "freight_allocation": str(row.freight_allocation), "manually_adjusted": row.manually_adjusted}
                    for row in session.scalars(select(InvoiceCustomerFreightRecord).where(
                        InvoiceCustomerFreightRecord.invoice_batch_id == batch.id)).all()],
            })
        return _batch_detail(session, batch)


def _check_delete_scope(session, batch):
    if not session.info.get("staff"):
        return
    from ..accounts.deletion import checked_children, require_management
    from .invoice_file_cleanup import check_deletion_files
    require_management(session, "invoice_batches", batch.id)
    require_management(session, "shipments", batch.shipment_id)
    for model in (InvoiceCustomerFreightRecord, InvoiceDraftLineRecord):
        checked_children(session, model, model.invoice_batch_id == batch.id)
    checked_children(session, ShipmentAllocationRecord, ShipmentAllocationRecord.shipment_id == batch.shipment_id)
    check_deletion_files(session, batch.id)


def delete_invoice_batch(
    payload: InvoiceBatchDeleteRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    recovery_days: int = 30,
    settings=None,
) -> MutationResult:
    from .invoice_deletion import execute_delete
    return execute_delete(payload, session_factory=session_factory, storage=storage,
                          recovery_days=recovery_days, settings=settings)


def _delete_locked_batch(session, batch, actor, storage, recovery_days, metadata):
    shipment = session.get(ShipmentRecord, batch.shipment_id)
    from mu_contract_api.modules.shipments.invoice_order_labels import release_batch_order_labels

    release_batch_order_labels(session, batch.id)
    audit_workflow_change(session, action="invoice.deleted", record=batch,
        object_type="invoice_batch", before=workflow_snapshot(batch), actor_account_id=actor,
        source="invoice_delete", metadata=metadata, deleted=True)
    delete_invoice_file_slots(
        session,
        invoice_batch_id=batch.id,
        storage=storage,
        deleted_by_account_id=actor,
        deleted_at=_now(),
        reason="delete invoice batch",
        recovery_days=recovery_days,
    )
    for model in (InvoiceCustomerFreightRecord, InvoiceDraftLineRecord):
        for record in session.scalars(select(model).where(model.invoice_batch_id == batch.id)).all():
            if model is InvoiceDraftLineRecord:
                audit_workflow_change(session, action="invoice.line.deleted", record=record,
                    object_type="invoice_line", before=workflow_snapshot(record), actor_account_id=actor,
                    source="invoice_delete", deleted=True)
            session.delete(record)
    session.flush()
    session.delete(batch)
    if shipment is not None:
        shipment.status = ShipmentOrderStatus.SHIPPING.value
        shipment.row_version += 1
        for allocation in session.scalars(
            select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.shipment_id == shipment.id)
        ).all():
            allocation.status = ShipmentOrderStatus.SHIPPING.value
            allocation.row_version += 1
    return MutationResult(deleted=True)


def preview_invoice_order(payload: InvoiceOrderPatch, *, session_factory: sessionmaker[Session]) -> InvoiceOrderPatch:
    with session_scope(session_factory) as session:
        batch = _get_batch(session, payload.invoice_batch_id)
        _validate_invoice_order(session, batch, payload)
        return payload


def save_invoice_order(payload: InvoiceOrderPatch, *, session_factory: sessionmaker[Session]) -> InvoiceBatchDetail:
    with session_scope(session_factory) as session:
        batch = _get_batch_for_update(session, payload.invoice_batch_id, payload.expected_version)
        current = _validate_invoice_order(session, batch, payload)
        if [line.line_id for line in current] == payload.line_ids:
            return _batch_detail(session, batch)
        before = workflow_snapshot(batch)
        batch.header_snapshot = {**(batch.header_snapshot or {}), LINE_ORDER_KEY:list(payload.line_ids)}
        _mark_batch_dirty(batch)
        _mark_shipment_waiting_after_invoice_change(session, batch)
        audit_workflow_change(session, action='invoice.order.updated', record=batch,
            object_type='invoice_batch', before=before, actor_account_id=payload.actor_account_id,
            source='invoice_order', metadata={'scope':payload.scope})
        return _batch_detail(session, batch)


def _validate_invoice_order(session: Session, batch: InvoiceBatchRecord, payload: InvoiceOrderPatch) -> list[InvoiceLineOutput]:
    if batch.row_version != payload.expected_version:
        raise InvoiceBatchConflictError('这张发票已被其他页面修改，请刷新后再操作')
    current = ordered_invoice_lines(batch.header_snapshot or {}, _matched_invoice_outputs(session, _invoice_lines(session, batch.id)))
    try:
        validate_invoice_move(current, payload.line_ids, scope=payload.scope)
    except ValueError as exc:
        raise InvoiceBatchConflictError(str(exc)) from exc
    return current


def preserve_invoice_order(session: Session, batch: InvoiceBatchRecord) -> None:
    """Caller holds the batch lock; freeze legacy order before editing its inputs."""
    if not isinstance((batch.header_snapshot or {}).get(LINE_ORDER_KEY), list):
        lines = _sorted_line_outputs(_matched_invoice_outputs(session, _invoice_lines(session, batch.id)))
        batch.header_snapshot = {**(batch.header_snapshot or {}), LINE_ORDER_KEY:[line.line_id for line in lines]}


def _batch_detail(session: Session, batch: InvoiceBatchRecord) -> InvoiceBatchDetail:
    records = _invoice_lines(session, batch.id)
    lines = ordered_invoice_lines(batch.header_snapshot or {}, _matched_invoice_outputs(session, records))
    profiles = dict((batch.header_snapshot or {}).get("customer_profiles") or {})
    if session.info.get("staff"):
        profiles = {key: document_profile(value) for key, value in profiles.items() if isinstance(value, dict)}
        for line in lines:
            line.snapshot = document_snapshot(line.snapshot)
            line.snapshot.pop("shared_source", None)
    output = _batch_output(batch, delivery_states(session, [batch.id]).get(batch.id),staff=session.info.get("staff"))
    by_id = {line.id: line for line in records}
    if any(line.customer_id != by_id[line.line_id].customer_id or line.customer_name != by_id[line.line_id].customer_name for line in lines):
        output.edit_state = InvoiceEditState.DIRTY.value
    shipment = session.get(ShipmentRecord, batch.shipment_id)
    from mu_contract_api.modules.shipments.invoice_customer_profiles import customer_profiles_required

    return InvoiceBatchDetail(
        editable_billing_orders=sorted(editable_billing_orders(session, records)),
        customer_profiles=profiles,
        customer_profiles_required=customer_profiles_required(session, batch, lines),
        batch=output,
        shipment_status=shipment.status if shipment is not None else "",
        lines=lines,
        customer_summaries=_customer_summaries(session, batch.id, lines),
        files=_file_state(session, batch),
        shipment_writeback_available=not (batch.header_snapshot or {}).get("requires_shared_v3") and _shipment_writeback_available(session, batch, records),
        freight_reallocation_required=invoice_freight_reallocation_required(session, batch, records),
    )


def _shipment_writeback_available(session: Session, batch: InvoiceBatchRecord, lines: list[InvoiceDraftLineRecord]) -> bool:
    allocations = {row.id: row for row in session.scalars(select(ShipmentAllocationRecord).where(
        ShipmentAllocationRecord.id.in_([line.shipment_allocation_id for line in lines])
    )).all()}
    fields = [("quantity", "actual_quantity"), ("packages", "actual_cartons"),
              ("gross_weight", "gross_weight"), ("net_weight", "net_weight")]
    if not ((batch.header_snapshot or {}).get("volume_adjustment") or {}).get("enabled"):
        fields.append(("cbm", "cbm"))
    return any(
        line.shipment_allocation_id not in allocations or any(
            getattr(line, invoice_field) != getattr(allocations[line.shipment_allocation_id], shipment_field)
            for invoice_field, shipment_field in fields
        ) for line in lines
    )


def invoice_freight_reallocation_required(
    session: Session, batch: InvoiceBatchRecord, lines: list[InvoiceDraftLineRecord],
) -> bool:
    if not lines and (batch.header_snapshot or {}).get("line_removal_intent", {}).get("cancel_invoice"):
        return False
    records = session.scalars(select(InvoiceCustomerFreightRecord).where(
        InvoiceCustomerFreightRecord.invoice_batch_id == batch.id
    )).all()
    total_freight = _money(batch.total_freight or Decimal(0))
    if not records:
        return total_freight != 0
    cbm_by_customer: dict[str, Decimal] = {}
    for line in lines:
        cbm_by_customer[line.customer_id] = cbm_by_customer.get(line.customer_id, Decimal(0)) + line.cbm
    return (
        {row.customer_id for row in records} != set(cbm_by_customer)
        or _money(sum((row.freight_allocation for row in records), Decimal(0))) != total_freight
        or any(row.cbm != _quantity6(cbm_by_customer.get(row.customer_id, Decimal(0))) for row in records)
    )


def ensure_invoice_freight_current(
    session: Session, batch: InvoiceBatchRecord, lines: list[InvoiceDraftLineRecord] | None = None,
) -> None:
    if invoice_freight_reallocation_required(session, batch, lines if lines is not None else _invoice_lines(session, batch.id)):
        raise InvoiceBatchValidationError("客户、体积或总运费已变化，请重新分配运费后再确认或生成")


def _matched_invoice_outputs(session: Session, records: list[InvoiceDraftLineRecord]) -> list[InvoiceLineOutput]:
    from mu_contract_api.modules.shipments.invoice_customer_profiles import invoice_line_profile_evidence
    from mu_contract_api.modules.shipments.worklist_document_customers import worklist_customer_refs

    if not records:
        return []
    if session.info.get("staff"):
        outputs = _line_outputs(records)
        # A local PK alone does not prove a formal Ledger identity.
        bindings = dict(session.execute(select(Customer.id, Customer.muledger_customer_id).where(
            Customer.id.in_({line.customer_id for line in outputs}), Customer.is_active.is_(True)
        )).all())
        for line in outputs:
            code = bindings.get(line.customer_id)
            if code and not code.startswith("local:"):
                line.muledger_customer_id = code
                line.customer_match_type = "bound_identity"
                line.customer_match_reason = "沿用本票保存的客户资料"
        return outputs
    bound_ids = set(session.scalars(select(Customer.id).where(
        Customer.id.in_({line.customer_id for line in records}),
        Customer.muledger_customer_id != "", ~Customer.muledger_customer_id.startswith("local:"),
    )))
    unresolved_sources = {
        line.source_worklist_row_id for line in records
        if line.customer_id not in bound_ids and not (line.snapshot or {}).get("invoice_customer_manual")
    }
    worklist_refs = worklist_customer_refs(list(session.scalars(
        select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(unresolved_sources))
    )), session=session) if unresolved_sources else {}
    evidence_by_line = invoice_line_profile_evidence(session, records)
    refs = {}
    for line in records:
        snapshot = line.snapshot or {}
        source = worklist_refs.get(line.source_worklist_row_id)
        refs[line.id] = DocumentCustomerRef(
            line.customer_id, line.order_no,
            profile=evidence_by_line.get(line.id),
            source_customer_id=source.source_customer_id if source else None,
            source_profile=(source.profile or source.source_profile) if source else None,
            manual=snapshot.get("invoice_customer_manual") is True,
        )

    matches = resolve_document_customers(session, set(refs.values()))
    outputs = _line_outputs(records)
    packings = resolve_invoice_packings(session, records)
    for line in outputs:
        ref = refs[line.line_id]
        match = matches[ref]
        customer = match.customer
        order_match = match.order_match
        line.packing = packings[line.line_id]
        line.muledger_customer_id = customer.muledger_customer_id if customer else None
        if match.state == "conflict":
            match_type, reason, candidates = "conflict", "已核实的客户绑定与关联资料不一致", ()
        elif order_match:
            match_type, reason, candidates = order_match.match_type, order_match.reason, order_match.candidates
        elif customer:
            match_type = "bound_identity" if customer.id == ref.customer_id else "source_identity"
            reason = "沿用本单已确认的客户" if match_type == "bound_identity" else "沿用来源 PI 已核实的客户"
            candidates = (customer,)
        else:
            match_type = "unmatched"
            reason = "人工确认的客户未对应有效正式客户" if ref.manual else "未匹配到有效正式客户"
            candidates = ()
        line.customer_match_type = match_type
        line.customer_match_reason = reason
        line.customer_match_candidates = [
            {"customer_id": candidate.id, "muledger_customer_id": candidate.muledger_customer_id,
             "customer_name": candidate.legal_name}
            for candidate in candidates
        ]
        if customer:
            if line.customer_id != customer.id or not line.customer_name:
                line.customer_name = customer.legal_name
            line.customer_id = customer.id
        else:
            line.customer_name = ""
    return outputs


def _clear_invoice_freight(session: Session, batch_id: str) -> None:
    for row in session.scalars(select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch_id)).all():
        session.delete(row)


def ensure_invoice_customers_confirmed(session: Session, batch_id: str) -> None:
    records = _invoice_lines(session, batch_id)
    resolved = {row.line_id: row for row in _matched_invoice_outputs(session, records)}
    if any(not resolved[row.id].customer_name or resolved[row.id].customer_id != row.customer_id for row in records):
        raise InvoiceBatchValidationError("客户匹配尚未确认，请打开并保存发票后再生成")


def _apply_volume_adjustment(session: Session, batch: InvoiceBatchRecord, payload: InvoiceBatchHeaderPatch) -> bool:
    previous = dict((batch.header_snapshot or {}).get("volume_adjustment") or {})
    lines = sorted(_invoice_lines(session, batch.id), key=lambda line: line.id)
    if not lines:
        raise InvoiceBatchValidationError("空发票不能调整体积")
    baseline = dict(previous.get("baseline") or {})
    if previous.get("enabled") and set(baseline) != {line.id for line in lines}:
        raise InvoiceBatchConflictError("发票明细已变化，请先核对体积基准")
    if not previous.get("enabled"):
        baseline = {line.id: str(line.cbm) for line in lines}
    enabled = payload.volume_adjustment_enabled if payload.volume_adjustment_enabled is not None else bool(previous.get("enabled"))
    total = sum((Decimal(value) for value in baseline.values()), Decimal(0))
    target = _quantity6(payload.volume_adjustment_target) if payload.volume_adjustment_target is not None else _quantity6(_decimal(previous.get("target", total)))
    if enabled and (total <= 0 or target <= 0):
        raise InvoiceBatchValidationError("原总体积和目标总体积必须大于 0")
    values = {line.id: Decimal(baseline[line.id]) for line in lines}
    if enabled:
        positive = [line for line in lines if values[line.id] > 0]
        allocated = Decimal(0)
        for index, line in enumerate(positive):
            value = target - allocated if index == len(positive) - 1 else (values[line.id] * target / total).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
            values[line.id] = value
            allocated += value
    if any(not value.is_finite() or value < 0 or value >= Decimal("100000000") for value in values.values()):
        raise InvoiceBatchValidationError("调整后的单行体积超出允许范围")
    state = {"enabled": enabled, "target": str(target), "baseline": baseline}
    changed = previous != state
    for line in lines:
        if line.cbm != values[line.id]:
            before = workflow_snapshot(line)
            line.cbm = values[line.id]
            line.row_version += 1
            line.updated_at = _now()
            changed = True
            audit_workflow_change(session, action="invoice.line.volume_adjusted", record=line,
                object_type="invoice_line", before=before, actor_account_id=payload.actor_account_id,
                source="invoice_volume_adjustment", metadata={"invoice_batch_id": batch.id, "enabled": enabled})
    batch.header_snapshot = {**(batch.header_snapshot or {}), "volume_adjustment": state}
    return changed


def _batch_output(batch: InvoiceBatchRecord, ledger_delivery=None, *, staff=None) -> InvoiceBatchOutput:
    credit=(batch.header_snapshot or {}).get("credit_insurance")
    if staff and credit:
        # Never send the underlying customer snapshot or credit amount via a document list.
        credit={"companyName":credit.get("companyName")} if staff.allows("customer") and staff.allows("finance") else None
    adjustment = dict((batch.header_snapshot or {}).get("volume_adjustment") or {})
    if adjustment:
        adjustment = {key: value for key, value in adjustment.items() if key != "baseline"} | {
            "original_total": str(sum((_decimal(value) for value in (batch.header_snapshot or {})["volume_adjustment"].get("baseline", {}).values()), Decimal(0)))
        }
    removal = (batch.header_snapshot or {}).get("line_removal_intent") or {}
    return InvoiceBatchOutput(
        deletion_pending=bool((batch.header_snapshot or {}).get("whole_invoice_deletion")),
        cancellation_state=("applied" if (batch.header_snapshot or {}).get("invoice_cancelled") else
            "pending" if removal.get("cancel_invoice") else None),
        cancellation_task_id=removal.get("task_id"),
        removal_pending=bool(removal),
        ledger_delivery=ledger_delivery,
        departure_date=(batch.header_snapshot or {}).get("departure_date"),
        credit_insurance=credit,
        bill_of_lading_copy=(batch.header_snapshot or {}).get("bill_of_lading_copy") if not staff or staff.allows("billOfLading") else None,
        estimated_arrival_date=(batch.header_snapshot or {}).get("estimated_arrival_date"),
        release_date=(batch.header_snapshot or {}).get("release_date"),
        order_fees=dict((batch.header_snapshot or {}).get("order_fees") or {}),
        prepayment_display=dict((batch.header_snapshot or {}).get("prepayment_display") or {}),
        freight_summary_overrides=dict((batch.header_snapshot or {}).get("freight_summary_overrides") or {}),
        order_display_numbers=dict((batch.header_snapshot or {}).get("order_display_numbers") or {}),
        volume_adjustment=adjustment,
        carrier=(batch.header_snapshot or {}).get("carrier"),
        id=batch.id,
        shipment_id=batch.shipment_id,
        invoice_number=batch.invoice_number,
        invoice_date=batch.invoice_date,
        container_no=batch.container_no,
        bill_of_lading_no=batch.bill_of_lading_no,
        consignee=batch.consignee,
        total_freight=str(_money(batch.total_freight)) if batch.total_freight is not None else None,
        freight_currency=batch.freight_currency,
        status=batch.status,
        edit_state=batch.edit_state,
        working_version=batch.working_version,
        confirmed_version=batch.confirmed_version,
        published_version=batch.published_version,
        row_version=batch.row_version,
        updated_at=batch.updated_at,
    )


def _line_outputs(lines: list[InvoiceDraftLineRecord]) -> list[InvoiceLineOutput]:
    return [
        InvoiceLineOutput(
            line_id=line.id,
            invoice_batch_id=line.invoice_batch_id,
            shipment_allocation_id=line.shipment_allocation_id,
            source_worklist_row_id=line.source_worklist_row_id,
            source_pi_line_id=line.source_pi_line_id,
            customer_id=line.customer_id,
            customer_name=line.customer_name,
            order_no=line.order_no,
            pi_sequence=line.pi_sequence,
            item_no=line.item_no,
            product_name=line.product_name,
            specification=line.specification,
            packing=line.packing,
            quantity=str(_quantity4(line.quantity)),
            unit=line.unit,
            purchase_unit_price=str(_quantity4(line.purchase_unit_price)),
            sales_unit_price=str(_quantity4(line.sales_unit_price)),
            packages=str(_quantity4(line.packages)),
            gross_weight=str(_quantity4(line.gross_weight)),
            net_weight=str(_quantity4(line.net_weight)),
            cbm=str(_quantity6(line.cbm)),
            row_version=line.row_version,
            updated_at=line.updated_at,
            snapshot=line.snapshot or {},
        )
        for line in lines
    ]


def _sorted_line_outputs(lines: list[InvoiceLineOutput]) -> list[InvoiceLineOutput]:
    return legacy_invoice_order(lines)


def _customer_summaries(
    session: Session,
    batch_id: str,
    lines: list[InvoiceLineOutput],
) -> list[InvoiceCustomerSummary]:
    freight = {
        record.customer_id: record
        for record in session.scalars(
            select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch_id)
        ).all()
    }
    grouped: dict[str, tuple[str, Decimal]] = {}
    for line in lines:
        name, cbm = grouped.get(line.customer_id, (line.customer_name, Decimal("0")))
        grouped[line.customer_id] = (name, cbm + _decimal(line.cbm))
    summaries: list[InvoiceCustomerSummary] = []
    for customer_id, (customer_name, cbm) in grouped.items():
        record = freight.get(customer_id)
        summaries.append(
            InvoiceCustomerSummary(
                customer_id=customer_id,
                customer_name=customer_name,
                cbm=str(_quantity6(cbm)),
                freight_allocation=str(_money(record.freight_allocation)) if record else None,
                manually_adjusted=record.manually_adjusted if record else False,
            )
        )
    return sorted(summaries, key=lambda item: -_decimal(item.cbm))


def _file_state(session: Session, batch: InvoiceBatchRecord) -> InvoiceFileState:
    from mu_contract_api.modules.documents.models import GeneratedFileRecord
    slots = session.scalars(select(InvoiceFileSlotRecord).where(InvoiceFileSlotRecord.invoice_batch_id == batch.id)).all()
    pending_ids = set(session.scalars(select(GeneratedFileRecord.id).where(
        GeneratedFileRecord.id.in_([s.generated_file_id for s in slots if s.generated_file_id]),
        GeneratedFileRecord.snapshot['payment_state'].as_string() == 'awaiting_ledger')))
    legacy_ready = any(
        slot.version_number <= (batch.published_version or 0) and slot.status == InvoiceFileStatus.SUCCEEDED.value
        for slot in slots
    )
    current_version = batch.confirmed_version or batch.working_version
    current_slots = [slot for slot in slots if slot.version_number == current_version]
    return InvoiceFileState(
        legacy_downloads_allowed=batch.edit_state == InvoiceEditState.DIRTY.value and legacy_ready,
        current_downloads_ready=bool(current_slots)
        and all(slot.status == InvoiceFileStatus.SUCCEEDED.value and slot.generated_file_id not in pending_ids
                for slot in current_slots),
    )


def _mark_batch_dirty(batch: InvoiceBatchRecord) -> None:
    if batch.edit_state != InvoiceEditState.DIRTY.value:
        if batch.confirmed_version == batch.working_version:
            batch.working_version += 1
        batch.edit_state = InvoiceEditState.DIRTY.value
    batch.updated_at = _now()
    batch.row_version += 1


def mark_invoice_batch_dirty(batch: InvoiceBatchRecord) -> None:
    _mark_batch_dirty(batch)


def _refresh_invoice_line_product_fields(
    line: InvoiceDraftLineRecord,
    product: ProductCatalogEntry,
    *,
    refreshed_at: str,
    resolved_unit: str,
    resolved_packing: str | None,
) -> bool:
    product_facts = _invoice_product_facts(product, refreshed_at=refreshed_at, resolved_unit=resolved_unit)
    field_updates = {
        "item_no": product_facts["item_no"],
        "product_name": product_facts["product_name"],
        "specification": product_facts["specification"],
        "packing": resolved_packing,
        "unit": product_facts["unit"],
        "image_path": product_facts["image_path"],
    }
    snapshot = dict(line.snapshot or {})
    edited_fields = set(_invoice_edited_fields(snapshot))
    changed = False
    for field, value in field_updates.items():
        if field in edited_fields:
            continue
        normalized = _optional_text(value)
        if normalized is None:
            continue
        if getattr(line, field) != normalized:
            setattr(line, field, normalized)
            changed = True
    if not changed:
        return False
    next_snapshot = snapshot
    for key, value in product_facts.items():
        if key in edited_fields:
            continue
        normalized = _optional_text(value) if isinstance(value, str) else value
        if normalized not in (None, ""):
            next_snapshot[key] = normalized
    next_snapshot["product_refresh"] = product_facts
    next_snapshot["packing"] = line.packing
    line.snapshot = next_snapshot
    return True


def _invoice_product_facts(
    product: ProductCatalogEntry,
    *,
    refreshed_at: str,
    resolved_unit: str,
) -> dict[str, str | None]:
    specification = _optional_text(product.english_specification)
    packing = _optional_text(product.english_packing)
    unit = _optional_text(resolved_unit) or _optional_text(product.english_unit) or _optional_text(product.unit)
    image_path = product.photos[0] if product.photos else None
    return {
        "product_id": product.product_id,
        "item_no": _optional_text(product.item_no),
        "product_name": _optional_text(product.display_name),
        "specification": specification,
        "english_specification": _optional_text(product.english_specification),
        "display_specification": _optional_text(product.display_specification),
        "packing": packing,
        "english_packing": _optional_text(product.english_packing),
        "unit": unit,
        "image_path": _optional_text(image_path),
        "product_category": _optional_text(product.category) or _optional_text(product.product_type),
        "chinese_name": _optional_text(product.chinese_name),
        "chinese_specification": _optional_text(product.chinese_specification),
        "chinese_packing": _optional_text(product.chinese_packing),
        "maintenance_status": product.maintenance_status,
        "refreshed_at": refreshed_at,
    }


def _line_skip_message(line: InvoiceDraftLineRecord, reason: str) -> str:
    label_parts = [line.order_no, line.item_no, line.product_name or ""]
    label = " / ".join(part for part in label_parts if part)
    return f"{label or line.id}：{reason}"


def _mark_shipment_waiting_after_invoice_change(session: Session, batch: InvoiceBatchRecord) -> None:
    shipment = session.get(ShipmentRecord, batch.shipment_id)
    if shipment is None:
        return
    if shipment.status == ShipmentOrderStatus.COMPLETED.value:
        shipment.status = ShipmentOrderStatus.WAITING_INVOICE.value
        shipment.row_version += 1


def _writeback_invoice_quantities(
    session: Session,
    lines: list[InvoiceDraftLineRecord],
    *,
    expand_worklist_actual: bool,
    preserve_cbm: bool = False,
    actor_account_id: str | None = None,
    invoice_batch_id: str | None = None,
) -> None:
    allocation_ids = [line.shipment_allocation_id for line in lines]
    row_ids = session.scalars(select(ShipmentAllocationRecord.worklist_row_id).where(
        ShipmentAllocationRecord.id.in_(allocation_ids)
    )).all()
    locked_rows = lock_worklist_rows(session, [row_id for row_id in row_ids if row_id])
    for line in lines:
        allocation = session.get(ShipmentAllocationRecord, line.shipment_allocation_id)
        if allocation is None:
            raise InvoiceBatchValidationError("发票明细对应的出货明细不存在")
        before = workflow_snapshot(allocation)
        row = locked_rows.get(allocation.worklist_row_id)
        if row is None:
            raise InvoiceBatchValidationError("发票明细对应的配货池行不存在")
        row_before = workflow_snapshot(row)
        other_reserved = _reserved_quantity_for_row(session, row.id, exclude_allocation_id=allocation.id)
        if line.quantity + other_reserved > row.actual_quantity:
            if not expand_worklist_actual:
                raise InvoiceBatchConflictError("发票数量超出配货池实际数量，请确认是否扩大实际配货数量")
            row.actual_quantity = _quantity4(line.quantity + other_reserved)
            _recalculate_worklist_metrics(row)
            row.row_version += 1
        allocation.actual_quantity = _quantity4(line.quantity)
        allocation.reserved_quantity = _quantity4(line.quantity)
        allocation.pending_return_quantity = Decimal("0.0000")
        fields = [("packages", "actual_cartons", "packages_overridden"),
                  ("gross_weight", "gross_weight", "gross_weight_overridden"),
                  ("net_weight", "net_weight", "net_weight_overridden")]
        if not preserve_cbm:
            fields.append(("cbm", "cbm", "cbm_overridden"))
        edited_fields = set(_invoice_edited_fields(line.snapshot))
        for invoice_field, shipment_field, override_field in fields:
            value = getattr(line, invoice_field)
            if value != getattr(allocation, shipment_field) or invoice_field in edited_fields:
                setattr(allocation, override_field, True)
            setattr(allocation, shipment_field, _quantity6(value) if invoice_field == "cbm" else _quantity4(value))
        allocation.row_version += 1
        row.row_version += 1
        audit_workflow_change(session, action="shipment.invoice.writeback", record=allocation,
            object_type="shipment_line", before=before, actor_account_id=actor_account_id,
            source="invoice_writeback", metadata={"invoice_batch_id": invoice_batch_id})
        if row.actual_quantity != Decimal(str(row_before["actual_quantity"])):
            audit_workflow_change(session, action="worklist.quantity.expanded", record=row,
                object_type="shipment_worklist_row", before=row_before, actor_account_id=actor_account_id,
                source="invoice_writeback", metadata={"invoice_batch_id": invoice_batch_id})


def _replace_freight_allocations(
    session: Session,
    batch: InvoiceBatchRecord,
    lines: list[InvoiceDraftLineRecord],
    freight_rows: list[InvoiceCustomerFreightInput],
) -> None:
    existing = {
        record.customer_id: record for record in session.scalars(
        select(InvoiceCustomerFreightRecord).where(InvoiceCustomerFreightRecord.invoice_batch_id == batch.id)
        ).all()
    }
    total_freight = _money(batch.total_freight or Decimal("0"))
    cbm_by_customer: dict[str, Decimal] = {}
    for line in lines:
        cbm_by_customer[line.customer_id] = cbm_by_customer.get(line.customer_id, Decimal("0")) + _decimal(line.cbm)
    if freight_rows:
        customer_ids = [row.customer_id for row in freight_rows]
        if len(set(customer_ids)) != len(customer_ids) or set(customer_ids) != set(cbm_by_customer):
            raise InvoiceBatchValidationError("运费分配必须完整包含当前客户，且不能重复")
        total_manual = _money(sum((_decimal(row.freight_allocation) for row in freight_rows), Decimal("0")))
        if total_manual != total_freight:
            raise InvoiceBatchValidationError("手工运费分配合计必须等于总运费")
        rows = [
            (row.customer_id, _quantity6(cbm_by_customer[row.customer_id]), _money(row.freight_allocation), row.manually_adjusted)
            for row in freight_rows
        ]
    else:
        rows = _auto_freight_rows(cbm_by_customer, total_freight)
    now = _now()
    for customer_id, cbm, freight, adjusted in rows:
        record = existing.pop(customer_id, None)
        if record is None:
            record = InvoiceCustomerFreightRecord(
                id=new_compact_id("invoice-freight"),
                invoice_batch_id=batch.id,
                customer_id=customer_id,
                cbm=cbm,
                freight_allocation=freight,
                manually_adjusted=adjusted,
                updated_at=now,
            )
            session.add(record)
        else:
            record.cbm = cbm
            record.freight_allocation = freight
            record.manually_adjusted = adjusted
            record.updated_at = now
    for record in existing.values():
        session.delete(record)
    session.flush()


def _auto_freight_rows(cbm_by_customer: dict[str, Decimal], total_freight: Decimal):
    total_cbm = sum(cbm_by_customer.values(), Decimal("0"))
    if total_freight > 0 and total_cbm <= 0:
        raise InvoiceBatchValidationError("总体积为零，无法自动分配运费，请手工分配")
    if total_cbm <= 0 or total_freight <= 0:
        return [(customer_id, _quantity6(cbm), Decimal("0.00"), False) for customer_id, cbm in cbm_by_customer.items()]
    rows = []
    allocated = Decimal("0.00")
    items = list(cbm_by_customer.items())
    for index, (customer_id, cbm) in enumerate(items):
        if index == len(items) - 1:
            freight = _money(total_freight - allocated)
        else:
            freight = (total_freight * cbm / total_cbm).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            allocated += freight
        rows.append((customer_id, _quantity6(cbm), freight, False))
    return rows


def _replace_current_file_slots(
    session: Session,
    batch: InvoiceBatchRecord,
    lines: list[InvoiceDraftLineRecord],
    *,
    now: str,
) -> None:
    version = batch.confirmed_version or batch.working_version
    for slot in session.scalars(
        select(InvoiceFileSlotRecord).where(
            InvoiceFileSlotRecord.invoice_batch_id == batch.id,
            InvoiceFileSlotRecord.version_number == version,
        )
    ).all():
        session.delete(slot)
    customer_ids = sorted({line.customer_id for line in lines})
    plan = required_invoice_output_kinds(customer_count=len(customer_ids))
    for customer_id in customer_ids:
        for output_kind in sorted(plan.customer_blocking | plan.customer_non_blocking):
            session.add(_file_slot(batch, version=version, scope_key=customer_id, customer_id=customer_id, output_kind=output_kind, now=now))
    for output_kind in sorted(plan.general_blocking):
        session.add(_file_slot(batch, version=version, scope_key="general", customer_id=None, output_kind=output_kind, now=now))
    if (batch.header_snapshot or {}).get("packing_selections"):
        session.flush()
        from mu_contract_api.modules.collaboration.packing_selection import attach_confirmed_slots
        attach_confirmed_slots(session,batch)


def _file_slot(
    batch: InvoiceBatchRecord,
    *,
    version: int,
    scope_key: str,
    customer_id: str | None,
    output_kind: str,
    now: str,
) -> InvoiceFileSlotRecord:
    return InvoiceFileSlotRecord(
        id=new_compact_id("invoice-slot"),
        invoice_batch_id=batch.id,
        version_number=version,
        scope_key=scope_key,
        customer_id=customer_id,
        output_kind=output_kind,
        status=InvoiceFileStatus.PENDING.value,
        generated_file_id=None,
        error_message=None,
        attempt_count=0,
        updated_at=now,
    )


def ensure_invoice_generation_slots(
    session: Session,
    batch: InvoiceBatchRecord,
    *,
    customer_ids: list[str],
    now: str,
    scope_key: str | None = None,
) -> None:
    """Under the batch lock, add current outputs without removing historical slots."""
    version = batch.confirmed_version
    slots = session.scalars(select(InvoiceFileSlotRecord).where(
        InvoiceFileSlotRecord.invoice_batch_id == batch.id,
        InvoiceFileSlotRecord.version_number == version,
    )).all()
    existing = {(slot.scope_key, slot.output_kind): slot.status for slot in slots}
    plan = required_invoice_output_kinds(customer_count=len(customer_ids))
    expected = [
        (customer_id, customer_id, kind)
        for customer_id in customer_ids
        for kind in sorted(plan.customer_blocking | plan.customer_non_blocking)
    ] + [("general", None, kind) for kind in sorted(plan.general_blocking)]
    if scope_key is not None:
        expected = [item for item in expected if item[0] == scope_key and item[2] != "pd_xlsx"]
    for scope_key, customer_id, kind in expected:
        if (scope_key, kind) not in existing:
            session.add(_file_slot(
                batch, version=version, scope_key=scope_key,
                customer_id=customer_id, output_kind=kind, now=now,
            ))
    # An explicit upgrade adds required files to an already published version.
    # Keep its old files available, while completion follows the expanded plan.
    # This changes only derived generation state, not editable input. Preserve
    # edit revisions so an autosave immediately after queuing remains valid.
    if batch.status == ShipmentOrderStatus.COMPLETED.value and any(
        kind != "pd_xlsx" and existing.get((scope_key, kind)) != InvoiceFileStatus.SUCCEEDED.value
        for scope_key, _, kind in expected
    ):
        mark_invoice_generation_pending(session, batch, now=now)
    session.flush()


def mark_invoice_generation_pending(session: Session, batch: InvoiceBatchRecord, *, now: str) -> None:
    """Derived file state changes never advance editable-input revisions."""
    if batch.status != ShipmentOrderStatus.COMPLETED.value:
        return
    batch.status = ShipmentOrderStatus.WAITING_INVOICE.value
    batch.edit_state = InvoiceEditState.CONFIRMED.value
    batch.updated_at = now
    shipment = session.get(ShipmentRecord, batch.shipment_id)
    if shipment is not None and shipment.status == ShipmentOrderStatus.COMPLETED.value:
        shipment.status = ShipmentOrderStatus.WAITING_INVOICE.value
        shipment.updated_at = now


def _invoice_lines(session: Session, batch_id: str) -> list[InvoiceDraftLineRecord]:
    return session.scalars(
        select(InvoiceDraftLineRecord).where(InvoiceDraftLineRecord.invoice_batch_id == batch_id)
    ).all()


def _get_batch(session: Session, batch_id: str) -> InvoiceBatchRecord:
    batch = session.get(InvoiceBatchRecord, batch_id)
    if batch is None:
        raise InvoiceBatchNotFoundError(f"发票批次不存在：{batch_id}")
    return batch


def _get_batch_for_update(
    session: Session,
    batch_id: str,
    expected_version: int | None,
) -> InvoiceBatchRecord:
    batch = lock_invoice_batch(session, batch_id)
    if batch is None:
        raise InvoiceBatchNotFoundError(f"发票不存在：{batch_id}")
    if expected_version is not None and batch.row_version != expected_version:
        raise InvoiceBatchConflictError("这张发票已被其他页面修改，请刷新后再操作")
    preserve_invoice_order(session, batch)
    return batch


def _get_line_for_update(session: Session, line_id: str, expected_version: int) -> InvoiceDraftLineRecord:
    line = session.get(InvoiceDraftLineRecord, line_id)
    if line is None:
        raise InvoiceBatchNotFoundError(f"发票明细不存在：{line_id}")
    if line.row_version != expected_version:
        raise InvoiceBatchConflictError("这行发票明细已被其他页面修改，请刷新后再操作")
    return line


def _ensure_invoice_number_available(session: Session, invoice_number: str | None, *, current_batch_id: str) -> None:
    batch = session.get(InvoiceBatchRecord, current_batch_id)
    ensure_invoice_number_available(session, invoice_number, shipment_id=batch.shipment_id)


def _normalize_invoice_line_value(field: str, value: Any) -> Any:
    if field in {"quantity", "purchase_unit_price", "sales_unit_price", "packages", "gross_weight", "net_weight"}:
        return _quantity4(value)
    if field == "cbm":
        return _quantity6(value)
    if isinstance(value, str) or value is None:
        return _optional_text(value)
    return value


def _reserved_quantity_for_row(session: Session, row_id: str, *, exclude_allocation_id: str | None = None) -> Decimal:
    statement = select(func.coalesce(func.sum(ShipmentAllocationRecord.reserved_quantity), 0)).where(
        ShipmentAllocationRecord.worklist_row_id == row_id
    )
    if exclude_allocation_id:
        statement = statement.where(ShipmentAllocationRecord.id != exclude_allocation_id)
    return _quantity4(session.scalar(statement) or Decimal("0"))


def _recalculate_worklist_metrics(row: ShipmentWorklistRowRecord) -> None:
    snapshot = row.snapshot or {}
    metrics = calculate_carton_metrics(
        quantity=_decimal(row.actual_quantity),
        conversion_value=_factor(snapshot, "outer_capacity", Decimal("1")),
        package_override=None,
        gross_per_package=_factor(snapshot, "outer_gross_weight"),
        net_per_package=_factor(snapshot, "outer_net_weight"),
        cbm_per_package=_factor(snapshot, "outer_volume"),
    )
    if not row.actual_packages_overridden:
        row.actual_packages = metrics.packages
    if not row.actual_gross_weight_overridden:
        row.actual_gross_weight = metrics.gross_weight
    if not row.actual_net_weight_overridden:
        row.actual_net_weight = metrics.net_weight
    if not row.actual_volume_overridden:
        row.actual_volume = metrics.cbm


def _factor(snapshot: dict[str, Any], key: str, fallback: Decimal = Decimal("0")) -> Decimal:
    factors = snapshot.get("calculation_factors") if isinstance(snapshot.get("calculation_factors"), dict) else {}
    value = factors.get(key) if isinstance(factors, dict) else None
    return _decimal(value) if value not in (None, "") else fallback


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _quantity4(value: Any) -> Decimal:
    return _decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantity6(value: Any) -> Decimal:
    return _decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _money(value: Any) -> Decimal:
    return _decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _now() -> str:
    return datetime.now(UTC).isoformat()
