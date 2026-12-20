from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only, sessionmaker

from mu_contract_api.modules.customers.snapshots import document_snapshot_for
from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.shipments.invoice_numbers import ensure_invoice_number_available
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.file_storage.repository import soft_delete_matching_links
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
from mu_contract_api.modules.platform.storage import LocalStorageService
from mu_contract_api.modules.products.catalog import get_current_product_catalog_entry
from mu_contract_api.modules.real_flow.pi_pricing import mark_snapshot_price_manual
from mu_contract_api.modules.shipments.invoice_file_cleanup import delete_invoice_file_slots
from mu_contract_api.modules.shipments.invoice_units import resolve_invoice_line_unit
from mu_contract_api.modules.shipments.invoice_packing import resolve_invoice_packings
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceCustomerFreightRecord,
    InvoiceDraftLineRecord,
    InvoiceFileSlotRecord,
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.workflow_schemas import (
    InvoiceBatchSummary,
    MutationResult,
    ShipmentAddLinesRequest,
    ShipmentConfirmRequest,
    ShipmentDeletePreview,
    ShipmentDeleteRequest,
    ShipmentHeaderPatch,
    ShipmentGroupOrderPatch,
    ShipmentGroupOrderPreview,
    ShipmentLineMutation,
    ShipmentLineOutput,
    ShipmentLineSaveOutput,
    ShipmentLinePatch,
    ShipmentOrderDetail,
    ShipmentOrderDetailRequest,
    ShipmentOrderPage,
    ShipmentOrderPageRequest,
    ShipmentOrderSummary,
)
from mu_contract_api.modules.shipments.workflow_state import (
    InvoiceEditState,
    ShipmentOrderStatus,
    calculate_carton_metrics,
)
from mu_contract_api.modules.shipments.worklist_flow import (
    MANUAL_SEQUENCE_BASE,
    WORKLIST_SOURCE_MANUAL,
    WorklistRemainingValues,
    WorklistUsageTotals,
    remaining_values_for_row,
    worklist_commercial_snapshot,
)
from mu_contract_api.modules.shipments.worklist_product_facts import ENGLISH_NAME_KEYS
from mu_contract_api.modules.shipments.workflow_locks import lock_shipment, lock_worklist_rows
from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot


class ShipmentOrderNotFoundError(LookupError):
    pass


class ShipmentOrderValidationError(ValueError):
    pass


class ShipmentOrderConflictError(ValueError):
    pass


def list_shipment_orders(
    payload: ShipmentOrderPageRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderPage:
    with session_scope(session_factory) as session:
        statement = select(ShipmentRecord).order_by(ShipmentRecord.shipment_no.desc(), ShipmentRecord.id.desc())
        normalized_query = (payload.query or "").strip()
        if normalized_query:
            like = f"%{normalized_query}%"
            statement = statement.where(
                or_(
                    ShipmentRecord.shipment_no.ilike(like),
                    ShipmentRecord.invoice_no.ilike(like),
                    ShipmentRecord.container_no.ilike(like),
                    ShipmentRecord.bill_of_lading_no.ilike(like),
                    ShipmentRecord.consignee.ilike(like),
                )
            )
        if payload.statuses:
            statement = statement.where(ShipmentRecord.status.in_(payload.statuses))
        cursor = decode_cursor(payload.cursor)
        if cursor.get("shipment_no") and cursor.get("id"):
            statement = statement.where(
                or_(
                    ShipmentRecord.shipment_no < cursor["shipment_no"],
                    and_(ShipmentRecord.shipment_no == cursor["shipment_no"], ShipmentRecord.id < cursor["id"]),
                )
            )
        shipments = session.scalars(statement.limit(payload.page_size + 1)).all()
        page_totals = _shipment_totals_many(session, [shipment.id for shipment in shipments])
        summaries = [_shipment_summary(session, shipment, totals=page_totals[shipment.id][0],
                                       line_count=page_totals[shipment.id][1]) for shipment in shipments]
        page_items, next_cursor, has_more = cursor_page(
            summaries,
            page_size=payload.page_size,
            cursor_factory=lambda item: {"shipment_no": item.shipment_no, "id": item.id},
        )
        return ShipmentOrderPage(items=page_items, nextCursor=next_cursor, hasMore=has_more)


def get_shipment_order(
    payload: ShipmentOrderDetailRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderDetail:
    with session_scope(session_factory) as session:
        shipment = _get_shipment(session, payload.shipment_id)
        detail = _shipment_detail(session, shipment)
        if payload.projection == "editor":
            detail.lines = [editor_shipment_line(line) for line in detail.lines]
    from mu_contract_api.modules.customers.mark_projections import workflow_rows
    return workflow_rows(detail,session_factory=session_factory)


def preview_shipment_order_delete(
    payload: ShipmentOrderDetailRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentDeletePreview:
    with session_scope(session_factory) as session:
        shipment = _get_shipment(session, payload.shipment_id)
        line_count = session.scalar(
            select(func.count()).select_from(ShipmentAllocationRecord).where(
                ShipmentAllocationRecord.shipment_id == shipment.id
            )
        )
        batch_ids = session.scalars(
            select(InvoiceBatchRecord.id).where(InvoiceBatchRecord.shipment_id == shipment.id)
        ).all()
        invoice_line_count = 0
        file_count = 0
        if batch_ids:
            invoice_line_count = session.scalar(
                select(func.count()).select_from(InvoiceDraftLineRecord).where(
                    InvoiceDraftLineRecord.invoice_batch_id.in_(batch_ids)
                )
            )
            file_count = session.scalar(
                select(func.count()).select_from(InvoiceFileSlotRecord).where(
                    InvoiceFileSlotRecord.invoice_batch_id.in_(batch_ids)
                )
            )
        return ShipmentDeletePreview(
            shipment_id=shipment.id,
            shipment_no=shipment.shipment_no,
            status=shipment.status,
            line_count=int(line_count or 0),
            invoice_batch_count=len(batch_ids),
            invoice_line_count=int(invoice_line_count or 0),
            file_count=int(file_count or 0),
        )


def add_worklist_rows_to_shipment(
    payload: ShipmentAddLinesRequest,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderDetail:
    row_ids = [row_id for row_id in dict.fromkeys(payload.worklist_row_ids) if row_id.strip()]
    if not row_ids:
        raise ShipmentOrderValidationError("请选择要加入出货单的配货池行")
    with session_scope(session_factory) as session:
        rows = _worklist_rows(session, row_ids)
        if session.info.get("staff") and not payload.shipment_id:
            session.info["new_shipment_source"] = row_ids[0]
        shipment = _get_or_create_shipment(session, payload=payload, rows=rows)
        locked_rows = lock_worklist_rows(session, row_ids)
        rows = [locked_rows[row_id] for row_id in row_ids if row_id in locked_rows]
        if len(rows) != len(row_ids):
            raise ShipmentOrderNotFoundError("选中的配货行已变化，请刷新后重试")
        if shipment.status != ShipmentOrderStatus.SHIPPING.value:
            raise ShipmentOrderConflictError("这张出货单已经进入发票流程，不能继续加入配货行")
        existing = _allocations_by_worklist_row(session, shipment.id)
        if session.info.get("staff"):
            from ..accounts.customer_workflow import may_handle
            from ..accounts.models import BusinessOwnership, StaffGrant

            actor = session.info["actor_id"]
            target = session.get(BusinessOwnership, ("shipments", shipment.id), with_for_update=True)
            if not target or (payload.shipment_id and not may_handle(session, target)):
                raise ShipmentOrderConflictError("当前出货单不可编辑")
            # Both the selection and row locks use the employee-scoped session.
            sources = session.scalars(select(BusinessOwnership).where(
                BusinessOwnership.kind == "shipment_worklist_rows",
                BusinessOwnership.object_id.in_(row_ids),
            ).order_by(BusinessOwnership.object_id).with_for_update()).all()
            if len(sources) != len(row_ids) or any(o.owner_id != target.owner_id for o in sources):
                raise ShipmentOrderConflictError("收款归属不同，请按原负责人分别加入出货单")
            if session.scalar(select(StaffGrant.object_id).where(
                StaffGrant.kind == "shipment_worklist_rows", StaffGrant.object_id.in_(row_ids),
                StaffGrant.recipient == session.info["staff"].userId,
            )):
                raise ShipmentOrderConflictError("共享行须选择目的国后取用")
            if any((item.source_snapshot or {}).get("destination_country") for item in existing.values()):
                raise ShipmentOrderConflictError("该柜请从配货行选择相同目的国加入")
            payload = payload.model_copy(update={"actor_account_id":actor})
        for row in rows:
            if row.id in existing:
                continue
            if row.force_completed:
                raise ShipmentOrderConflictError(f"{row.order_no} {row.product_name or row.id} 已强制完成，不能加入出货单")
            remaining = _worklist_remaining_values(session, row)
            if remaining.quantity <= 0:
                raise ShipmentOrderConflictError(f"{row.order_no} {row.product_name or row.id} 没有可出货剩余数量")
            source_line = session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id) if row.source_purchase_order_line_id else None
            allocation = _allocation_from_row(row, shipment_id=shipment.id, remaining=remaining, source_line=source_line)
            session.add(allocation)
            row.row_version += 1
            audit_workflow_change(session, action="shipment.line.created", record=allocation,
                object_type="shipment_line", before=None, actor_account_id=payload.actor_account_id,
                source="worklist_allocation")
            session.flush()
        shipment.row_version += 1
        return _shipment_detail(session, shipment)


def _validate_group_order(session: Session, shipment: ShipmentRecord, payload: ShipmentGroupOrderPatch) -> None:
    if shipment.row_version != payload.expected_version:
        raise ShipmentOrderConflictError("这张出货单已被其他页面修改，请刷新后再操作")
    current_groups = {line.order_no.strip() for line in _shipment_line_outputs(session, shipment.id)}
    if len(payload.order_no_sequence) != len(current_groups) or set(payload.order_no_sequence) != current_groups:
        raise ShipmentOrderConflictError("ORDER NO 分组已变化或排序包含重复项，请刷新出货单后重新排序")


def preview_shipment_group_order(
    payload: ShipmentGroupOrderPatch,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentGroupOrderPreview:
    with session_scope(session_factory) as session:
        shipment = _get_shipment(session, payload.shipment_id)
        _validate_group_order(session, shipment, payload)
        return ShipmentGroupOrderPreview(**payload.model_dump(exclude={"actor_account_id"}))


def save_shipment_group_order(
    payload: ShipmentGroupOrderPatch,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderDetail:
    """Persist presentation order only; never sort allocation/invoice facts here."""
    with session_scope(session_factory) as session:
        shipment = _get_shipment_for_update(session, payload.shipment_id, payload.expected_version)
        _validate_group_order(session, shipment, payload)
        order = payload.order_no_sequence
        if shipment.order_no_sequence != order:
            before = workflow_snapshot(shipment)
            shipment.order_no_sequence = list(order)
            shipment.row_version += 1
            audit_workflow_change(session, action="shipment.group_order.updated", record=shipment,
                object_type="shipment", before=before, actor_account_id=payload.actor_account_id,
                source="shipment_group_order")
        return _shipment_detail(session, shipment)


def save_shipment_header(
    payload: ShipmentHeaderPatch,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderDetail:
    with session_scope(session_factory) as session:
        shipment = _get_shipment_for_update(session, payload.shipment_id, payload.expected_version)
        if shipment.status != ShipmentOrderStatus.SHIPPING.value:
            raise ShipmentOrderConflictError("这张出货单已经进入等待发票状态，不能修改出货单抬头")
        before = workflow_snapshot(shipment)
        if payload.invoice_no is not None:
            if _optional_text(payload.invoice_no) != shipment.invoice_no:
                ensure_invoice_number_available(session, payload.invoice_no, shipment_id=shipment.id)
            shipment.invoice_no = _optional_text(payload.invoice_no)
        if payload.container_no is not None:
            shipment.container_no = _optional_text(payload.container_no)
        if payload.bill_of_lading_no is not None:
            shipment.bill_of_lading_no = _optional_text(payload.bill_of_lading_no)
        if payload.total_freight is not None:
            shipment.total_freight = _money(payload.total_freight)
        if payload.freight_currency is not None:
            shipment.freight_currency = _optional_text(payload.freight_currency) or "USD"
        if payload.consignee is not None:
            shipment.consignee = _optional_text(payload.consignee)
        if payload.remarks is not None:
            shipment.remarks = _optional_text(payload.remarks)
        shipment.row_version += 1
        audit_workflow_change(session, action="shipment.header.updated", record=shipment,
            object_type="shipment", before=before, actor_account_id=payload.actor_account_id,
            source="shipment")
        return _shipment_detail(session, shipment)


@contextmanager
def _line_edit_transaction(factory,payload):
    """Authorize the destination before locking stock, including a revoked source grant."""
    info=factory.kw.get("info",{})
    staff=info.get("staff")
    if not staff:
        with session_scope(factory) as db:
            yield db,payload,None
        return
    from fastapi import HTTPException
    from ..accounts.models import BusinessOwnership
    from ..accounts.customer_workflow import may_handle
    from mu_contract_api.core.database import GuardedSession
    if not staff.allows("shipment") or not staff.allows("shipment","write"):
        raise HTTPException(403,"无出货编辑权限")
    with session_scope(sessionmaker(bind=factory.kw["bind"],class_=GuardedSession,autoflush=False)) as db:
        def authorize(kind,key):
            link=db.get(BusinessOwnership,(kind,key),with_for_update=True)
            if not may_handle(db, link, staff=staff, flow=info.get("customer_workflow")):
                raise HTTPException(404,"出货明细不可用")
            return link
        allocation=authorize("shipment_allocations",payload.shipment_line_id)
        line=db.get(ShipmentAllocationRecord,payload.shipment_line_id)
        if not line or authorize("shipments",line.shipment_id).owner_id!=allocation.owner_id:
            raise HTTPException(409,"出货归属不一致")
        yield db,payload.model_copy(update={"actor_account_id":info["actor_id"]}),allocation


def save_shipment_line(
    payload: ShipmentLinePatch,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentLineSaveOutput:
    with _line_edit_transaction(session_factory,payload) as (session,payload,ownership):
        line = _get_line_for_update(session, payload.shipment_line_id, payload.expected_version)
        shipment = _get_editable_shipment(session, line.shipment_id)
        row = _get_worklist_row_for_line(session, line)
        before = workflow_snapshot(line)
        row_before = workflow_snapshot(row)
        source_line = session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id) if row.source_purchase_order_line_id else None
        snapshot = _resolved_allocation_snapshot(line, row, source_line)
        previous_quantity = line.actual_quantity
        previous_packages = line.actual_cartons
        if payload.product_name is not None:
            snapshot["product_name"] = _optional_text(payload.product_name)
            snapshot["product_name_overridden"] = True
        if payload.unit is not None:
            snapshot["unit"] = _optional_text(payload.unit) or ""
        if payload.factory is not None:
            snapshot["factory"] = _optional_text(payload.factory)
        if payload.purchase_unit_price is not None:
            purchase_price = _non_negative_quantity4(payload.purchase_unit_price, "采购单价")
            current_purchase_price = _decimal(snapshot.get("purchase_unit_price"))
            if purchase_price != current_purchase_price:
                snapshot = mark_snapshot_price_manual(
                    snapshot,
                    kind="purchase",
                    current_value=current_purchase_price,
                )
            snapshot["purchase_unit_price"] = _quantity4_text(purchase_price)
        if payload.sales_unit_price is not None:
            sales_price = _non_negative_quantity4(payload.sales_unit_price, "销售单价")
            current_sales_price = _decimal(snapshot.get("sales_unit_price"))
            if sales_price != current_sales_price:
                snapshot = mark_snapshot_price_manual(
                    snapshot,
                    kind="sales",
                    current_value=current_sales_price,
                )
            snapshot["sales_unit_price"] = _quantity4_text(sales_price)
        line.source_snapshot = snapshot
        if payload.actual_quantity is not None:
            new_quantity = _non_negative_quantity4(payload.actual_quantity, "实际出货数量")
            if ownership and new_quantity > line.reserved_quantity and snapshot.get("shared_source"):
                from ..accounts.models import Account,StaffGrant,BusinessOwnership
                recipient=session.get(Account,ownership.owner_id)
                origin=session.get(BusinessOwnership,("shipment_worklist_rows",row.id),with_for_update=True)
                if not origin or row.force_completed or not session.get(StaffGrant,("shipment_worklist_rows",row.id,recipient.muledger_user_id)):
                    raise ShipmentOrderConflictError("共享已撤销或配货已完成，不能追加数量")
            other_reserved = _reserved_quantity_for_row(session, row.id, exclude_allocation_id=line.id)
            if new_quantity + other_reserved > row.actual_quantity:
                if (line.source_snapshot or {}).get("shared_source") or ownership is not None:
                    raise ShipmentOrderConflictError("超出配货剩余数量")
                row.actual_quantity = _quantity4(new_quantity + other_reserved)
                _recalculate_worklist_metrics(row)
            line.actual_quantity = new_quantity
            # Absolute quantities keep repeated saves idempotent. The shared row
            # lock above serializes this balance with other shipment allocations.
            line.reserved_quantity = new_quantity
            line.pending_return_quantity = Decimal("0.0000")
        else:
            _release_legacy_pending_remainder(line)

        if payload.packages is not None:
            line.actual_cartons = _non_negative_quantity4(payload.packages, "外箱数")
            line.packages_overridden = True
        if payload.gross_weight is not None:
            line.gross_weight = _non_negative_quantity4(payload.gross_weight, "毛重")
            line.gross_weight_overridden = True
        if payload.net_weight is not None:
            line.net_weight = _non_negative_quantity4(payload.net_weight, "净重")
            line.net_weight_overridden = True
        if payload.cbm is not None:
            line.cbm = _non_negative_quantity6(payload.cbm, "体积")
            line.cbm_overridden = True
        if line.actual_quantity != previous_quantity or line.actual_cartons != previous_packages:
            _recalculate_line_metrics(line, quantity_changed=line.actual_quantity != previous_quantity)
        line.row_version += 1
        shipment.row_version += 1
        row.row_version += 1
        audit_workflow_change(session, action="shipment.line.updated", record=line,
            object_type="shipment_line", before=before, actor_account_id=payload.actor_account_id,
            source="shipment")
        if row.actual_quantity != Decimal(str(row_before["actual_quantity"])):
            audit_workflow_change(session, action="worklist.quantity.expanded", record=row,
                object_type="shipment_worklist_row", before=row_before, actor_account_id=payload.actor_account_id,
                source="shipment", metadata={"shipment_line_id": line.id})
        session.flush()
        return shipment_line_save_output(session, line, shipment, row=row, source_line=source_line,
                                         compact=payload.projection == "editor")


def editor_shipment_line(line: ShipmentLineOutput) -> ShipmentLineOutput:
    """Editor DTO only: frozen historical snapshots and document consumers stay intact."""
    return line.model_copy(update={"source_snapshot": {
        key: value for key, value in line.source_snapshot.items() if key != "purchase_order"
    }})


def shipment_line_save_output(session: Session, line: ShipmentAllocationRecord, shipment: ShipmentRecord,
                              *, row=None, source_line=None, compact: bool = True) -> ShipmentLineSaveOutput:
    if source_line is None and row is not None and row.source_purchase_order_line_id:
        source_line = session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id)
    output = _shipment_line_output(line, row=row, source_line=source_line, shipment_status=shipment.status)
    if compact:
        output = editor_shipment_line(output)
    summary = _shipment_summary(session, shipment)
    totals = {key: getattr(summary, key) for key in
              ("packages", "purchase_total", "sales_total", "gross_weight", "net_weight", "cbm")}
    return ShipmentLineSaveOutput(**output.model_dump(), shipment_update=summary, shipment_totals=totals)


def shipment_carton_context(session: Session, line_id: str, expected_version: int | None = None):
    """Use the existing shipment-root lock and edit-state gate for carton writes."""
    line = (_get_line_for_update(session, line_id, expected_version) if expected_version is not None
            else session.get(ShipmentAllocationRecord, line_id))
    if line is None:
        raise ShipmentOrderNotFoundError("出货明细不存在")
    if expected_version is not None:
        _get_worklist_row_for_line(session, line)
    return line


def apply_shipment_carton_metrics(session: Session, line: ShipmentAllocationRecord, metrics) -> None:
    for field, total, override in (
        ("packages", "actual_cartons", "packages_overridden"),
        ("gross_weight", "gross_weight", "gross_weight_overridden"),
        ("net_weight", "net_weight", "net_weight_overridden"),
        ("cbm", "cbm", "cbm_overridden"),
    ):
        setattr(line, total, getattr(metrics, field))
        setattr(line, override, False)
    line.used_overrides = False
    line.row_version += 1
    _get_editable_shipment(session, line.shipment_id).row_version += 1
    _get_worklist_row_for_line(session, line).row_version += 1


def _release_legacy_pending_remainder(line: ShipmentAllocationRecord) -> bool:
    """Settle pre-auto-balance remainders only during an explicit business write."""
    if line.pending_return_quantity > 0:
        line.reserved_quantity = _quantity4(line.actual_quantity)
        line.pending_return_quantity = Decimal("0.0000")
        return True
    return False


def delete_shipment_line(
    payload: ShipmentLineMutation,
    *,
    session_factory: sessionmaker[Session],
) -> ShipmentOrderDetail:
    with _line_edit_transaction(session_factory,payload) as (session,payload,ownership):
        line = _get_line_for_update(session, payload.shipment_line_id, payload.expected_version)
        shipment = _get_editable_shipment(session, line.shipment_id)
        row = _get_worklist_row_for_line(session, line)
        audit_workflow_change(session, action="shipment.line.deleted", record=line,
            object_type="shipment_line", before=workflow_snapshot(line), actor_account_id=payload.actor_account_id,
            source="shipment_delete", deleted=True)
        row.row_version += 1
        soft_delete_matching_links(session, owner_type="shipment_line", owner_id=line.id, roles={"image"})
        if ownership is not None:
            session.delete(ownership)
        session.delete(line)
        shipment.row_version += 1
        session.flush()
        return _shipment_detail(session, shipment)


def confirm_shipment_order(
    payload: ShipmentConfirmRequest,
    *,
    session_factory: sessionmaker[Session],
    shared_billing=None,
) -> InvoiceBatchSummary:
    with session_scope(session_factory) as session:
        if shared_billing:
            from .shared_rows import authorize_billing
            staff, selection, profiles = shared_billing
            authorize_billing(session,staff,payload.actor_account_id,selection,profiles)
        shipment = _get_shipment_for_update(session, payload.shipment_id, payload.expected_version)
        if shipment.status != ShipmentOrderStatus.SHIPPING.value:
            raise ShipmentOrderConflictError("这张出货单已经进入发票流程")
        ensure_invoice_number_available(session, shipment.invoice_no, shipment_id=shipment.id)
        before = workflow_snapshot(shipment)
        lines = _shipment_lines(session, shipment.id)
        rows = lock_worklist_rows(session, [line.worklist_row_id for line in lines if line.worklist_row_id])
        if not lines:
            raise ShipmentOrderValidationError("空出货单不能确认进入发票")
        from mu_contract_api.modules.customers.document_identity import resolve_document_customers
        from mu_contract_api.modules.shipments.worklist_document_customers import worklist_customer_refs

        shared_ids = {line.worklist_row_id for line in lines if (line.source_snapshot or {}).get("shared_source")}
        explicit_ids = shared_ids | {line.worklist_row_id for line in lines if (line.source_snapshot or {}).get("staff_owned_source")}
        if session.info.get("staff"):
            payload = payload.model_copy(update={"actor_account_id":session.info["actor_id"]})
            if len(rows) != len(lines):
                raise ShipmentOrderConflictError("请核实出货明细来源")
            from ..customers.models import Customer
            customers = set()
            for item in lines:
                source = rows.get(item.worklist_row_id)
                customer = session.get(Customer, item.customer_id) if item.customer_id else None
                if (not source or not customer or source.customer_id != item.customer_id or
                        not customer.is_active or customer.muledger_customer_id.startswith("local:")):
                    raise ShipmentOrderValidationError("请先确认出货客户")
                customers.add(customer.muledger_customer_id)
            for code in sorted(customers):
                session.info["verify_customer"](code)
        if explicit_ids and not shared_billing:
            raise ShipmentOrderValidationError("请先核实共享出货的目的国和收款客户")
        refs = worklist_customer_refs([row for row in rows.values() if row.id not in explicit_ids], session=session)
        matches = resolve_document_customers(session, set(refs.values()))
        verified_codes = {}
        for row_id, ref in refs.items():
            match = matches[ref]
            if match.state == "conflict":
                raise ShipmentOrderValidationError(f"ORDER NO {ref.order_no}：配货客户与已核实资料不一致")
            if match.customer and match.customer.id == ref.customer_id:
                verified_codes[row_id] = match.customer.muledger_customer_id
        now = _now()
        batch, created = _get_or_create_invoice_batch(session, shipment, now=now)
        new_invoice_lines: list[InvoiceDraftLineRecord] = []
        for line in lines:
            line_before = workflow_snapshot(line)
            released = _release_legacy_pending_remainder(line)
            line.status = ShipmentOrderStatus.WAITING_INVOICE.value
            line.row_version += 1
            if released:
                audit_workflow_change(session, action="shipment.line.returned", record=line,
                    object_type="shipment_line", before=line_before, actor_account_id=payload.actor_account_id,
                    source="shipment_confirmation", metadata={"automatic": True})
            new_line = _upsert_invoice_draft_line(
                session, batch=batch, shipment_line=line, now=now,
                row=None if line.worklist_row_id in explicit_ids else rows.get(line.worklist_row_id),
                verified_code=(line.source_snapshot["muledger_customer_id"] if line.worklist_row_id in explicit_ids
                               else verified_codes.get(line.worklist_row_id)),
            )
            if new_line is not None:
                new_invoice_lines.append(new_line)
        if shared_billing:
            if not created or len(new_invoice_lines)!=len(lines):
                raise ShipmentOrderConflictError("共享出货已创建发票，请刷新")
            from .shared_rows import freeze_bindings
            freeze_bindings(session,batch,new_invoice_lines,staff,payload.actor_account_id,profiles)
        packings = resolve_invoice_packings(session, new_invoice_lines)
        for new_line in new_invoice_lines:
            new_line.packing = packings[new_line.id]
        from mu_contract_api.modules.shipments.invoice_order_labels import sync_batch_order_labels

        try:
            sync_batch_order_labels(session, batch)
            if shared_billing:
                from ..accounts.models import BusinessOwnership
                from .models import InvoiceOrderLabelRecord
                session.flush()
                for label_id in session.scalars(select(InvoiceOrderLabelRecord.id).where(
                    InvoiceOrderLabelRecord.invoice_batch_id == batch.id
                )):
                    session.add(BusinessOwnership(kind="invoice_order_labels", object_id=label_id,
                        owner_id=session.info.get("billing_owner", (payload.actor_account_id,))[0]))
        except ValueError as exc:
            raise ShipmentOrderValidationError(str(exc)) from exc
        if created:
            session.flush()
            invoice_lines = session.scalars(select(InvoiceDraftLineRecord).where(InvoiceDraftLineRecord.invoice_batch_id == batch.id)).all()
            by_allocation = {line.shipment_allocation_id:line.id for line in invoice_lines}
            batch.header_snapshot = {**batch.header_snapshot, 'line_order':[
                by_allocation[line.shipment_line_id] for line in shipment_display_lines(session, shipment)
            ]}
        for row in rows.values():
            row.row_version += 1
        shipment.status = ShipmentOrderStatus.WAITING_INVOICE.value
        shipment.confirmed_by_account_id = payload.actor_account_id
        shipment.confirmed_at = now
        shipment.row_version += 1
        batch.status = ShipmentOrderStatus.WAITING_INVOICE.value
        batch.updated_at = now
        batch.row_version += 1
        audit_workflow_change(session, action="shipment.confirmed", record=shipment,
            object_type="shipment", before=before, actor_account_id=payload.actor_account_id,
            source="shipment_confirmation", metadata={"invoice_batch_id": batch.id})
        return _invoice_batch_summary(session, batch)


def delete_shipment_order(
    payload: ShipmentDeleteRequest,
    *,
    session_factory: sessionmaker[Session],
    storage: LocalStorageService,
    recovery_days: int = 30,
) -> MutationResult:
    with session_scope(session_factory) as session:
        shipment = _get_shipment_for_update(session, payload.shipment_id, payload.expected_version)
        from ..accounts.deletion import allow_link_removal, checked_children, require_management
        require_management(session, "shipments", shipment.id)
        if session.info.get("staff"):
            invoices = InvoiceBatchRecord.__table__
            if session.scalar(select(invoices.select().where(invoices.c.shipment_id == shipment.id).exists())):
                raise ShipmentOrderConflictError("请先从发票目录删除关联发票，确认预付款已处理")
        _delete_invoice_state(
            session,
            shipment.id,
            storage=storage,
            deleted_by_account_id=payload.actor_account_id,
            recovery_days=recovery_days,
        )
        lines = checked_children(session, ShipmentAllocationRecord, ShipmentAllocationRecord.shipment_id == shipment.id)
        shared = {line.worklist_row_id for line in lines if session.info.get("staff") and (line.source_snapshot or {}).get("shared_source")}
        rows = lock_worklist_rows(session, [line.worklist_row_id for line in lines if line.worklist_row_id and line.worklist_row_id not in shared])
        for row_id in sorted(shared):
            table = ShipmentWorklistRowRecord.__table__
            result = session.connection().execute(table.update().where(table.c.id == row_id).values(row_version=table.c.row_version + 1))
            if result.rowcount != 1:
                raise ShipmentOrderConflictError("共享配货行不存在，不能释放出货占用")
        for line in lines:
            allow_link_removal(session, "shipment_line", line.id, {"image"})
            audit_workflow_change(session, action="shipment.line.deleted", record=line,
                object_type="shipment_line", before=workflow_snapshot(line), actor_account_id=payload.actor_account_id,
                source="shipment_delete", deleted=True)
            soft_delete_matching_links(session, owner_type="shipment_line", owner_id=line.id, roles={"image"}, recovery_days=recovery_days)
            session.delete(line)
        for row in rows.values():
            row.row_version += 1
        audit_workflow_change(session, action="shipment.deleted", record=shipment,
            object_type="shipment", before=workflow_snapshot(shipment), actor_account_id=payload.actor_account_id,
            source="shipment_delete", deleted=True)
        session.delete(shipment)
        return MutationResult(deleted=True)


def _get_or_create_shipment(
    session: Session,
    *,
    payload: ShipmentAddLinesRequest,
    rows: list[ShipmentWorklistRowRecord],
) -> ShipmentRecord:
    if payload.shipment_id:
        shipment = lock_shipment(session, payload.shipment_id)
        if shipment is None:
            raise ShipmentOrderNotFoundError(f"出货单不存在：{payload.shipment_id}")
        return shipment
    consignee = _selected_consignee(rows, explicit=payload.consignee)
    ensure_invoice_number_available(session, payload.invoice_no)
    shipment = ShipmentRecord(
        id=new_compact_id("shipment"),
        shipment_no=_new_shipment_no(),
        invoice_no=_optional_text(payload.invoice_no),
        container_no=None,
        bill_of_lading_no=None,
        total_freight=None,
        freight_currency="USD",
        consignee=consignee,
        status=ShipmentOrderStatus.SHIPPING.value,
        shipped_at=None,
        remarks=None,
        shipment_editing_payload=None,
        shipment_editing_updated_at=None,
        invoice_editing_payload=None,
        invoice_editing_updated_at=None,
        confirmed_by_account_id=None,
        confirmed_at=None,
        row_version=1,
    )
    session.add(shipment)
    session.flush()
    return shipment


def _worklist_rows(session: Session, row_ids: Iterable[str]) -> list[ShipmentWorklistRowRecord]:
    requested = [row_id for row_id in row_ids if row_id]
    rows = session.scalars(select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(requested))).all()
    rows_by_id = {row.id: row for row in rows}
    missing = [row_id for row_id in requested if row_id not in rows_by_id]
    if missing:
        raise ShipmentOrderNotFoundError(f"配货池行不存在：{', '.join(missing)}")
    return [rows_by_id[row_id] for row_id in requested]


def _get_shipment(session: Session, shipment_id: str) -> ShipmentRecord:
    shipment = session.get(ShipmentRecord, shipment_id)
    if shipment is None:
        raise ShipmentOrderNotFoundError(f"出货单不存在：{shipment_id}")
    return shipment


def _get_shipment_for_update(session: Session, shipment_id: str, expected_version: int) -> ShipmentRecord:
    shipment = lock_shipment(session, shipment_id)
    if shipment is None:
        raise ShipmentOrderNotFoundError(f"出货单不存在：{shipment_id}")
    if shipment.row_version != expected_version:
        raise ShipmentOrderConflictError("这张出货单已被其他页面修改，请刷新后再操作")
    return shipment


def _get_editable_shipment(session: Session, shipment_id: str) -> ShipmentRecord:
    shipment = _get_shipment(session, shipment_id)
    if shipment.status != ShipmentOrderStatus.SHIPPING.value:
        raise ShipmentOrderConflictError("这张出货单已经进入等待发票状态，不能修改出货单明细")
    return shipment


def _get_line_for_update(session: Session, line_id: str, expected_version: int) -> ShipmentAllocationRecord:
    shipment_id = session.scalar(select(ShipmentAllocationRecord.shipment_id).where(ShipmentAllocationRecord.id == line_id))
    if shipment_id is not None:
        lock_shipment(session, shipment_id)
        _get_editable_shipment(session, shipment_id)
    line = session.scalar(select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.id == line_id)
        .with_for_update().execution_options(populate_existing=True))
    if line is None:
        raise ShipmentOrderNotFoundError(f"出货单明细不存在：{line_id}")
    if line.row_version != expected_version:
        raise ShipmentOrderConflictError("这行出货明细已被其他页面修改，请刷新后再操作")
    return line


def _get_worklist_row_for_line(session: Session, line: ShipmentAllocationRecord) -> ShipmentWorklistRowRecord:
    if not line.worklist_row_id:
        raise ShipmentOrderValidationError("这行出货明细没有关联配货池")
    row = lock_worklist_rows(session, [line.worklist_row_id]).get(line.worklist_row_id)
    if row is None:
        raise ShipmentOrderNotFoundError("关联配货池行不存在")
    return row


def _allocations_by_worklist_row(session: Session, shipment_id: str) -> dict[str, ShipmentAllocationRecord]:
    rows = session.scalars(
        select(ShipmentAllocationRecord).where(ShipmentAllocationRecord.shipment_id == shipment_id)
    ).all()
    return {row.worklist_row_id: row for row in rows if row.worklist_row_id}


def _allocation_from_row(
    row: ShipmentWorklistRowRecord,
    *,
    shipment_id: str,
    remaining: WorklistRemainingValues,
    source_line: PurchaseOrderLineRecord | None = None,
) -> ShipmentAllocationRecord:
    snapshot = {
        **_worklist_shipment_snapshot(row, source_line),
        "worklist_row_id": row.id,
        "reserved_from_worklist_quantity": str(_quantity4(remaining.quantity)),
        "remaining_metrics_warnings": list(remaining.warnings),
    }
    return ShipmentAllocationRecord(
        id=new_compact_id("shipment-line"),
        shipment_id=shipment_id,
        worklist_row_id=row.id,
        detail_id=None,
        contract_id=None,
        customer_id=row.customer_id or str(snapshot.get("customer_id") or ""),
        product_id=row.product_id,
        packing_scheme_id=None,
        item_no=str(snapshot.get("item_no") or ""),
        actual_quantity=remaining.quantity,
        reserved_quantity=remaining.quantity,
        pending_return_quantity=Decimal("0.0000"),
        actual_cartons=remaining.packages,
        gross_weight=remaining.gross_weight,
        net_weight=remaining.net_weight,
        cbm=remaining.cbm,
        used_overrides=remaining.uses_overrides,
        packages_overridden=remaining.packages_overridden,
        gross_weight_overridden=remaining.gross_weight_overridden,
        net_weight_overridden=remaining.net_weight_overridden,
        cbm_overridden=remaining.cbm_overridden,
        status=ShipmentOrderStatus.SHIPPING.value,
        source_snapshot=snapshot,
        row_version=1,
        remarks=None,
    )


def _worklist_shipment_snapshot(
    row: ShipmentWorklistRowRecord, source_line: PurchaseOrderLineRecord | None = None,
) -> dict[str, Any]:
    snapshot = _normalized_worklist_pi_price_snapshot(row.snapshot)
    commercial = worklist_commercial_snapshot(row, source_line)
    for key, value in commercial.items():
        if key == "calculation_factors" or snapshot.get(key) in (None, ""):
            snapshot[key] = value
    raw_lines = snapshot.get("lines")
    lines = [item for item in raw_lines if isinstance(item, dict)] if isinstance(raw_lines, list) else []
    matches = [item for item in lines if row.source_purchase_order_line_id and
               item.get("line_id") == row.source_purchase_order_line_id]
    if not matches and row.product_id:
        matches = [item for item in lines if item.get("product_id") == row.product_id]
    nested = matches[0] if len(matches) == 1 else (lines[0] if len(lines) == 1 else {})
    product = snapshot.get("product_snapshot")
    product = product if isinstance(product, dict) else {}
    defaults = {
        "order_no": row.order_no,
        "customer_id": row.customer_id,
        "factory": row.factory,
        "product_name": nested.get("product_name") or row.product_name,
        "item_no": nested.get("item_no") or product.get("item_no"),
        "unit": row.unit or nested.get("unit") or product.get("unit"),
        "specification": nested.get("specification") or snapshot.get("english_specification") or product.get("english_specification"),
        "packing": nested.get("packing") or product.get("english_packing"),
        "source_pi_line_id": row.source_pi_line_id,
        "pi_sequence": row.source_pi_sequence,
    }
    for key, value in defaults.items():
        if snapshot.get(key) in (None, "") and value is not None:
            snapshot[key] = value
    english_name = _purchase_line_english_name(row, source_line)
    if english_name and not snapshot.get("product_name_overridden"):
        snapshot["product_name"] = english_name
        snapshot["product_name_origin"] = "purchase_line"
    return snapshot


def _purchase_line_english_name(
    row: ShipmentWorklistRowRecord, source_line: PurchaseOrderLineRecord | None,
) -> str:
    if row.source_kind == "manual" or source_line is None or source_line.id != row.source_purchase_order_line_id:
        return ""
    source = source_line.snapshot if isinstance(source_line.snapshot, dict) else {}
    for value in [*(source.get(key) for key in ENGLISH_NAME_KEYS), source_line.product_name]:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _resolved_allocation_snapshot(
    line: ShipmentAllocationRecord, row: ShipmentWorklistRowRecord | None,
    source_line: PurchaseOrderLineRecord | None = None,
) -> dict[str, Any]:
    if (line.source_snapshot or {}).get("shared_source") or (line.source_snapshot or {}).get("staff_owned_source"):
        return deepcopy(line.source_snapshot)
    # Missing keys are legacy omissions; present empty values may be deliberate edits.
    snapshot = _worklist_shipment_snapshot(row, source_line) if row is not None else {}
    resolved_name = snapshot.get("product_name")
    factors = dict(snapshot.get("calculation_factors") or {})
    saved = deepcopy(line.source_snapshot or {})
    snapshot.update(saved)
    row_snapshot = row.snapshot if row is not None and isinstance(row.snapshot, dict) else {}
    # Repair only a copied legacy attachment label; keep frozen and explicitly edited names.
    if (
        row is not None and _purchase_line_english_name(row, source_line)
        and saved.get("source") == "contract_attachment"
        and not saved.get("product_name_origin") and not saved.get("product_name_overridden")
        and isinstance(saved.get("product_name"), str) and saved["product_name"].strip()
        and saved["product_name"] == row_snapshot.get("product_name")
    ):
        snapshot["product_name"] = resolved_name
        snapshot["product_name_origin"] = "purchase_line"
    saved_factors = snapshot.get("calculation_factors")
    if isinstance(saved_factors, dict):
        factors.update(saved_factors)
    snapshot["calculation_factors"] = factors
    if not snapshot.get("order_no") and row is not None:
        snapshot["order_no"] = row.order_no
    return snapshot


def _normalized_worklist_pi_price_snapshot(source: dict[str, Any] | None) -> dict[str, Any]:
    snapshot = deepcopy(source if isinstance(source, dict) else {})
    nested = snapshot.get("purchase_order_line_snapshot")
    if not isinstance(nested, dict):
        return snapshot

    for target, keys in (
        ("sales_unit_price", ("sales_unit_price", "salesUnitPrice", "quote_unit_price", "quoteUnitPrice")),
        (
            "purchase_unit_price",
            ("purchase_unit_price", "purchaseUnitPrice", "purchase_price", "purchasePrice"),
        ),
    ):
        if snapshot.get(target) not in (None, ""):
            continue
        value = next((nested.get(key) for key in keys if nested.get(key) not in (None, "")), None)
        if value is not None:
            snapshot[target] = str(_quantity4(_decimal(value)))

    if not isinstance(snapshot.get("pi_price_origin"), dict) and isinstance(
        nested.get("pi_price_origin"),
        dict,
    ):
        snapshot["pi_price_origin"] = deepcopy(nested["pi_price_origin"])
    return snapshot


def shipment_display_lines(session: Session, shipment: ShipmentRecord) -> list[ShipmentLineOutput]:
    """Public display-order boundary for one-time invoice inheritance.

    Keep _shipment_lines / detail.lines unchanged: allocation facts also serve
    worklist workflows. Match the page's saved group order and stable PI ties.
    """
    from math import isfinite

    lines = _shipment_line_outputs(session, shipment.id)
    groups: dict[str, list[ShipmentLineOutput]] = {}
    for line in lines:
        groups.setdefault(line.order_no.strip(), []).append(line)
    sequence = dict.fromkeys(key for key in (shipment.order_no_sequence or []) if key in groups)
    sequence.update(dict.fromkeys(groups))

    def pi_sequence(line: ShipmentLineOutput) -> float:
        for key in ('source_pi_sequence', 'sourcePiSequence', 'pi_sequence', 'piSequence'):
            try:
                value = float((line.source_snapshot or {}).get(key))
            except (ValueError, TypeError):
                continue
            if isfinite(value) and value > 0:
                return value
        return 9007199254740991

    return [line for key in sequence for line in sorted(groups[key], key=pi_sequence)]


def _shipment_detail(session: Session, shipment: ShipmentRecord) -> ShipmentOrderDetail:
    lines = _shipment_line_outputs(session, shipment.id)
    current_groups = dict.fromkeys(line.order_no.strip() for line in lines)
    # Read-only compatibility: ignore removed groups and append unseen groups.
    group_order = dict.fromkeys(key for key in (shipment.order_no_sequence or []) if key in current_groups)
    group_order.update(current_groups)
    return ShipmentOrderDetail(
        shipment=_shipment_summary(session, shipment, lines=lines),
        lines=lines,
        totals=_line_totals(lines),
        order_no_sequence=list(group_order),
    )


def _shipment_summary(
    session: Session,
    shipment: ShipmentRecord,
    *,
    lines: list[ShipmentLineOutput] | None = None,
    totals: dict[str, str] | None = None,
    line_count: int | None = None,
) -> ShipmentOrderSummary:
    if totals is None:
        if lines is None:
            totals, line_count = _shipment_totals_many(session, [shipment.id])[shipment.id]
        else:
            totals, line_count = _line_totals(lines), len(lines)
    return ShipmentOrderSummary(
        id=shipment.id,
        shipment_no=shipment.shipment_no,
        invoice_no=shipment.invoice_no,
        container_no=shipment.container_no,
        bill_of_lading_no=shipment.bill_of_lading_no,
        consignee=shipment.consignee,
        total_freight=str(_money(shipment.total_freight)) if shipment.total_freight is not None else None,
        freight_currency=shipment.freight_currency or "USD",
        status=shipment.status,
        line_count=line_count or 0,
        packages=totals["packages"],
        purchase_total=totals["purchase_total"],
        sales_total=totals["sales_total"],
        gross_weight=totals["gross_weight"],
        net_weight=totals["net_weight"],
        cbm=totals["cbm"],
        created_at=_shipment_created_at(shipment.shipment_no),
        row_version=shipment.row_version,
    )


def _shipment_totals_many(session: Session, shipment_ids: list[str]) -> dict[str, tuple[dict[str, str], int]]:
    """Page-level summary, without sorting or materializing editor/document line DTOs."""
    keys = ("packages", "purchase_total", "sales_total", "gross_weight", "net_weight", "cbm")
    sums = {key: dict.fromkeys(keys, Decimal(0)) for key in shipment_ids}
    counts = dict.fromkeys(shipment_ids, 0)
    if not shipment_ids:
        return {}
    lines = session.scalars(select(ShipmentAllocationRecord).where(
        ShipmentAllocationRecord.shipment_id.in_(shipment_ids)).options(load_only(
            ShipmentAllocationRecord.shipment_id, ShipmentAllocationRecord.worklist_row_id,
            ShipmentAllocationRecord.actual_quantity, ShipmentAllocationRecord.actual_cartons,
            ShipmentAllocationRecord.gross_weight, ShipmentAllocationRecord.net_weight,
            ShipmentAllocationRecord.cbm, ShipmentAllocationRecord.source_snapshot,
        ))).all()
    legacy = [line for line in lines if any(key not in (line.source_snapshot or {})
              for key in ("purchase_unit_price", "sales_unit_price"))]
    row_ids = {line.worklist_row_id for line in legacy if line.worklist_row_id}
    rows = {row.id: row for row in session.scalars(select(ShipmentWorklistRowRecord).where(
        ShipmentWorklistRowRecord.id.in_(row_ids))).all()} if row_ids else {}
    source_ids = {row.source_purchase_order_line_id for row in rows.values() if row.source_purchase_order_line_id}
    sources = {line.id: line for line in session.scalars(select(PurchaseOrderLineRecord).where(
        PurchaseOrderLineRecord.id.in_(source_ids))).all()} if source_ids else {}
    for line in lines:
        row = rows.get(line.worklist_row_id)
        snapshot = line.source_snapshot or {}
        if any(key not in snapshot for key in ("purchase_unit_price", "sales_unit_price")):
            snapshot = _resolved_allocation_snapshot(line, row, sources.get(row.source_purchase_order_line_id) if row else None)
        totals = sums[line.shipment_id]
        counts[line.shipment_id] += 1
        for key, value in (("packages", line.actual_cartons), ("gross_weight", line.gross_weight),
                           ("net_weight", line.net_weight), ("cbm", line.cbm)):
            totals[key] += (_quantity6(value) if key == "cbm" else _quantity4(value))
        for key, price in (("purchase_total", "purchase_unit_price"), ("sales_total", "sales_unit_price")):
            totals[key] += _quantity4(line.actual_quantity) * _decimal(snapshot.get(price))
    return {shipment_id: ({key: str(_money(value) if key.endswith("total") else
                                  _quantity6(value) if key == "cbm" else _quantity4(value))
                           for key, value in totals.items()}, counts[shipment_id])
            for shipment_id, totals in sums.items()}


def _shipment_lines(session: Session, shipment_id: str) -> list[ShipmentAllocationRecord]:
    lines = session.scalars(
        select(ShipmentAllocationRecord)
        .where(ShipmentAllocationRecord.shipment_id == shipment_id)
        .order_by(ShipmentAllocationRecord.id)
    ).all()
    row_ids = [line.worklist_row_id for line in lines if line.worklist_row_id]
    rows_by_id = (
        {
            row.id: row
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(row_ids))
            ).all()
        }
        if row_ids
        else {}
    )

    def sort_key(line: ShipmentAllocationRecord) -> tuple[int, str, int, str, str]:
        snapshot = line.source_snapshot or {}
        row = rows_by_id.get(line.worklist_row_id or "")
        entered_at = row.created_at if row is not None else str(snapshot.get("worklist_created_at") or "")
        sequence_value = row.source_pi_sequence if row is not None else snapshot.get("pi_sequence")
        source_row_id = (row.copied_from_row_id if row is not None else None) or (row.id if row is not None else line.worklist_row_id or "")
        copy_rank = 1 if row is not None and row.copied_from_row_id else 0
        if row is not None and not sequence_value and row.source_kind == WORKLIST_SOURCE_MANUAL:
            sequence_value = MANUAL_SEQUENCE_BASE + (row.manual_sequence or 0)
        try:
            sequence = int(sequence_value or 999999)
        except (TypeError, ValueError):
            sequence = 999999
        return (sequence, source_row_id, copy_rank, entered_at or "9999-12-31T23:59:59+00:00", line.id)

    return sorted(lines, key=sort_key)


def _shipment_line_outputs(session: Session, shipment_id: str) -> list[ShipmentLineOutput]:
    lines = _shipment_lines(session, shipment_id)
    row_ids = {line.worklist_row_id for line in lines if line.worklist_row_id}
    rows = {
        row.id: row for row in session.scalars(
            select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(row_ids))
        ).all()
    } if row_ids else {}
    source_ids = {row.source_purchase_order_line_id for row in rows.values() if row.source_purchase_order_line_id}
    sources = {source.id: source for source in session.scalars(
        select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(source_ids))
    ).all()} if source_ids else {}
    shipment = _get_shipment(session, shipment_id)
    return [_shipment_line_output(
        line, row=rows.get(line.worklist_row_id),
        shipment_status=shipment.status,
        source_line=sources.get(rows[line.worklist_row_id].source_purchase_order_line_id) if line.worklist_row_id in rows else None,
    ) for line in lines]


def _shipment_line_output(
    line: ShipmentAllocationRecord, *, row: ShipmentWorklistRowRecord | None = None,
    source_line: PurchaseOrderLineRecord | None = None,
    shipment_status: str | None = None,
) -> ShipmentLineOutput:
    snapshot = _resolved_allocation_snapshot(line, row, source_line)
    snapshot.pop("shared_source", None)
    return ShipmentLineOutput(
        shipment_line_id=line.id,
        shipment_id=line.shipment_id,
        worklist_row_id=line.worklist_row_id,
        source_pi_line_id=str(snapshot.get("source_pi_line_id") or ""),
        customer_id=line.customer_id or "",
        order_no=str(snapshot.get("order_no") or ""),
        item_no=line.item_no or str(snapshot.get("item_no") or ""),
        product_name=str(snapshot.get("product_name") or "") or None,
        actual_quantity=str(_quantity4(line.actual_quantity)),
        reserved_quantity=str(_quantity4(line.reserved_quantity)),
        pending_return_quantity=str(_quantity4(line.pending_return_quantity)),
        unit=str(snapshot.get("unit") or ""),
        packages=str(_quantity4(line.actual_cartons)),
        gross_weight=str(_quantity4(line.gross_weight)),
        net_weight=str(_quantity4(line.net_weight)),
        cbm=str(_quantity6(line.cbm)),
        packages_overridden=line.packages_overridden,
        gross_weight_overridden=line.gross_weight_overridden,
        net_weight_overridden=line.net_weight_overridden,
        cbm_overridden=line.cbm_overridden,
        status=shipment_status or line.status,
        row_version=line.row_version,
        source_snapshot=document_snapshot_for(line, snapshot),
    )


def _line_totals(lines: list[ShipmentLineOutput]) -> dict[str, str]:
    return {
        "packages": str(_quantity4(sum((_decimal(line.packages) for line in lines), Decimal("0")))),
        "purchase_total": str(_money(sum((_line_purchase_total(line) for line in lines), Decimal("0")))),
        "sales_total": str(_money(sum((_line_sales_total(line) for line in lines), Decimal("0")))),
        "gross_weight": str(_quantity4(sum((_decimal(line.gross_weight) for line in lines), Decimal("0")))),
        "net_weight": str(_quantity4(sum((_decimal(line.net_weight) for line in lines), Decimal("0")))),
        "cbm": str(_quantity6(sum((_decimal(line.cbm) for line in lines), Decimal("0")))),
    }


def _line_purchase_total(line: ShipmentLineOutput) -> Decimal:
    return _decimal(line.actual_quantity) * _decimal(line.source_snapshot.get("purchase_unit_price"))


def _line_sales_total(line: ShipmentLineOutput) -> Decimal:
    return _decimal(line.actual_quantity) * _decimal(line.source_snapshot.get("sales_unit_price"))


def _shipment_created_at(shipment_no: str) -> str | None:
    parts = shipment_no.split("-")
    if len(parts) < 2:
        return None
    try:
        return datetime.strptime(parts[1], "%Y%m%d%H%M%S").replace(tzinfo=UTC).isoformat()
    except ValueError:
        return None


def _worklist_remaining_quantity(session: Session, row_id: str) -> Decimal:
    row = session.get(ShipmentWorklistRowRecord, row_id)
    if row is None:
        raise ShipmentOrderNotFoundError(f"配货池行不存在：{row_id}")
    return _quantity4(max(Decimal("0"), row.actual_quantity - _reserved_quantity_for_row(session, row_id)))


def _worklist_remaining_values(
    session: Session,
    row: ShipmentWorklistRowRecord,
) -> WorklistRemainingValues:
    source_line = (
        session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id)
        if row.source_purchase_order_line_id
        else None
    )
    return remaining_values_for_row(row, _worklist_usage_totals(session, row.id), source_line=source_line)


def _worklist_usage_totals(
    session: Session,
    row_id: str,
    *,
    exclude_allocation_id: str | None = None,
) -> WorklistUsageTotals:
    statement = (
        select(ShipmentAllocationRecord, ShipmentRecord.status)
        .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
        .where(ShipmentAllocationRecord.worklist_row_id == row_id)
    )
    if exclude_allocation_id:
        statement = statement.where(ShipmentAllocationRecord.id != exclude_allocation_id)
    usage = WorklistUsageTotals()
    if session.info.get("staff"):
        # Other operators' reservations count against the same physical balance.
        with Session(bind=session.connection(),join_transaction_mode="rollback_only") as reader:
            records = reader.execute(statement).all()
    else:
        records = session.execute(statement).all()
    for allocation, shipment_status in records:
        invoiced_quantity = usage.invoiced_quantity
        if shipment_status == ShipmentOrderStatus.COMPLETED.value:
            invoiced_quantity += _decimal(allocation.reserved_quantity)
        usage = WorklistUsageTotals(
            quantity=usage.quantity + _decimal(allocation.reserved_quantity),
            packages=usage.packages + _decimal(allocation.actual_cartons),
            gross_weight=usage.gross_weight + _decimal(allocation.gross_weight),
            net_weight=usage.net_weight + _decimal(allocation.net_weight),
            cbm=usage.cbm + _decimal(allocation.cbm),
            invoiced_quantity=invoiced_quantity,
        )
    return usage


def _reserved_quantity_for_row(
    session: Session,
    row_id: str,
    *,
    exclude_allocation_id: str | None = None,
) -> Decimal:
    statement = select(func.coalesce(func.sum(ShipmentAllocationRecord.reserved_quantity), 0)).where(
        ShipmentAllocationRecord.worklist_row_id == row_id
    )
    if exclude_allocation_id:
        statement = statement.where(ShipmentAllocationRecord.id != exclude_allocation_id)
    return _quantity4(session.scalar(statement) or Decimal("0"))


def _recalculate_line_metrics(line: ShipmentAllocationRecord, *, quantity_changed: bool = True) -> None:
    row_snapshot = line.source_snapshot or {}
    raw_factors = row_snapshot.get("calculation_factors")
    factors = raw_factors if isinstance(raw_factors, dict) else {}
    def available(key: str) -> bool:
        try:
            value = Decimal(str(factors.get(key)))
            return value.is_finite() and value >= 0 and (key != "outer_capacity" or value > 0)
        except (ArithmeticError, ValueError):
            return False
    metrics = calculate_carton_metrics(
        quantity=_decimal(line.actual_quantity),
        conversion_value=_factor(row_snapshot, "outer_capacity", Decimal("1")),
        package_override=_decimal(line.actual_cartons) if line.packages_overridden or not quantity_changed or not available("outer_capacity") else None,
        gross_per_package=_factor(row_snapshot, "outer_gross_weight"),
        net_per_package=_factor(row_snapshot, "outer_net_weight"),
        cbm_per_package=_factor(row_snapshot, "outer_volume"),
        gross_weight_override=_decimal(line.gross_weight) if line.gross_weight_overridden or not available("outer_gross_weight") else None,
        net_weight_override=_decimal(line.net_weight) if line.net_weight_overridden or not available("outer_net_weight") else None,
        cbm_override=_decimal(line.cbm) if line.cbm_overridden or not available("outer_volume") else None,
    )
    if not line.packages_overridden:
        line.actual_cartons = metrics.packages
    if not line.gross_weight_overridden:
        line.gross_weight = metrics.gross_weight
    if not line.net_weight_overridden:
        line.net_weight = metrics.net_weight
    if not line.cbm_overridden:
        line.cbm = metrics.cbm


def _recalculate_worklist_metrics(row: ShipmentWorklistRowRecord) -> None:
    metrics = _metrics_for_row_quantity(row, row.actual_quantity)
    if not row.actual_packages_overridden:
        row.actual_packages = metrics.packages
    if not row.actual_gross_weight_overridden:
        row.actual_gross_weight = metrics.gross_weight
    if not row.actual_net_weight_overridden:
        row.actual_net_weight = metrics.net_weight
    if not row.actual_volume_overridden:
        row.actual_volume = metrics.cbm


def _metrics_for_row_quantity(row: ShipmentWorklistRowRecord, quantity: Decimal):
    snapshot = row.snapshot or {}
    return calculate_carton_metrics(
        quantity=_decimal(quantity),
        conversion_value=_factor(snapshot, "outer_capacity", Decimal("1")),
        package_override=None,
        gross_per_package=_factor(snapshot, "outer_gross_weight"),
        net_per_package=_factor(snapshot, "outer_net_weight"),
        cbm_per_package=_factor(snapshot, "outer_volume"),
    )


def _factor(snapshot: dict[str, Any], key: str, fallback: Decimal = Decimal("0")) -> Decimal:
    factors = snapshot.get("calculation_factors") if isinstance(snapshot.get("calculation_factors"), dict) else {}
    value = factors.get(key) if isinstance(factors, dict) else None
    return _decimal(value) if value not in (None, "") else fallback


def _get_or_create_invoice_batch(session: Session, shipment: ShipmentRecord, *, now: str) -> tuple[InvoiceBatchRecord, bool]:
    existing = session.scalar(select(InvoiceBatchRecord).where(InvoiceBatchRecord.shipment_id == shipment.id))
    if existing is not None:
        if (existing.header_snapshot or {}).get("whole_invoice_deletion"):
            raise ShipmentOrderConflictError("整票删除正在核对账务，请在发票目录继续处理")
        return existing, False
    batch = InvoiceBatchRecord(
        id=new_compact_id("invoice-batch"),
        shipment_id=shipment.id,
        invoice_number=shipment.invoice_no,
        invoice_date=None,
        container_no=shipment.container_no,
        bill_of_lading_no=shipment.bill_of_lading_no,
        consignee=shipment.consignee,
        total_freight=shipment.total_freight,
        freight_currency=shipment.freight_currency or "USD",
        status=ShipmentOrderStatus.WAITING_INVOICE.value,
        edit_state=InvoiceEditState.CONFIRMED.value,
        working_version=1,
        confirmed_version=None,
        published_version=None,
        row_version=1,
        header_snapshot={
            "shipment_id": shipment.id,
            "shipment_no": shipment.shipment_no,
            "invoice_no": shipment.invoice_no,
            "container_no": shipment.container_no,
            "consignee": shipment.consignee,
            "total_freight": str(shipment.total_freight or ""),
            "freight_currency": shipment.freight_currency or "USD",
        },
        created_at=now,
        updated_at=now,
    )
    session.add(batch)
    session.flush()
    return batch, True


def _upsert_invoice_draft_line(
    session: Session,
    *,
    batch: InvoiceBatchRecord,
    shipment_line: ShipmentAllocationRecord,
    now: str,
    row: ShipmentWorklistRowRecord | None,
    verified_code: str | None,
) -> InvoiceDraftLineRecord | None:
    existing = session.scalar(
        select(InvoiceDraftLineRecord).where(
            InvoiceDraftLineRecord.invoice_batch_id == batch.id,
            InvoiceDraftLineRecord.shipment_allocation_id == shipment_line.id,
        )
    )
    source_line = session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id) if row is not None and row.source_purchase_order_line_id else None
    snapshot = _resolved_allocation_snapshot(shipment_line, row, source_line)
    source_pi_line_id = str(
        snapshot.get("source_pi_line_id")
        or (row.source_pi_line_id if row is not None else "")
        or (source_line.source_pi_line_id if source_line is not None else "")
        or ""
    )
    product_english_unit = None
    if not source_pi_line_id and shipment_line.product_id:
        try:
            product = get_current_product_catalog_entry(session=session, product_id=shipment_line.product_id)
            product_english_unit = product.english_unit or product.unit
        except (LookupError, ValueError):
            pass
    invoice_unit = resolve_invoice_line_unit(
        source_pi_line_id=source_pi_line_id,
        purchase_order_line=source_line,
        product_english_unit=product_english_unit,
        fallback_unit=str(snapshot.get("unit") or (row.unit if row is not None else "")),
    )
    record = existing or InvoiceDraftLineRecord(
        id=new_compact_id("invoice-line"),
        invoice_batch_id=batch.id,
        shipment_allocation_id=shipment_line.id,
        source_worklist_row_id=shipment_line.worklist_row_id or "",
        source_pi_line_id=str(snapshot.get("source_pi_line_id") or ""),
        customer_id=(row.customer_id if row is not None else None) or shipment_line.customer_id,
        customer_name=str(snapshot.get("customer_name") or shipment_line.customer_id),
        order_no=str(snapshot.get("order_no") or ""),
        pi_sequence=int(_decimal(snapshot.get("pi_sequence"))),
        product_id=shipment_line.product_id,
        item_no=shipment_line.item_no or str(snapshot.get("item_no") or ""),
        product_name=str(snapshot.get("product_name") or "") or None,
        specification=str(snapshot.get("specification") or "") or None,
        packing=str(snapshot.get("packing") or "") or None,
        image_path=str(snapshot.get("image_path") or "") or None,
        quantity=Decimal("0"),
        unit=invoice_unit,
        purchase_unit_price=Decimal("0"),
        sales_unit_price=Decimal("0"),
        packages=Decimal("0"),
        gross_weight=Decimal("0"),
        net_weight=Decimal("0"),
        cbm=Decimal("0"),
        snapshot={},
        row_version=1,
        updated_at=now,
    )
    record.quantity = _quantity4(shipment_line.actual_quantity)
    record.purchase_unit_price = _quantity4(_decimal(snapshot.get("purchase_unit_price")))
    record.sales_unit_price = _quantity4(_decimal(snapshot.get("sales_unit_price")))
    record.packages = _quantity4(shipment_line.actual_cartons)
    record.gross_weight = _quantity4(shipment_line.gross_weight)
    record.net_weight = _quantity4(shipment_line.net_weight)
    record.cbm = _quantity6(shipment_line.cbm)
    # The allocation may contain a copied default code. Only the linked
    # worklist's own formal binding can establish an inherited invoice binding.
    for key in ("muledger_customer_id", "muledgerCustomerId"):
        snapshot.pop(key, None)
    if verified_code and existing is None:
        snapshot["muledger_customer_id"] = verified_code
        batch.header_snapshot = {**(batch.header_snapshot or {}), "customer_identity_v2": True}
    if existing is not None:
        for key in ("invoice_customer_manual", "invoice_customer_reassigned",
                    "invoice_customer_profile_read_id", "muledger_customer_id"):
            if key in (existing.snapshot or {}):
                snapshot[key] = existing.snapshot[key]
    record.snapshot = {**snapshot, "shipment_allocation_id": shipment_line.id, "invoice_batch_id": batch.id}
    record.updated_at = now
    if existing is None:
        session.add(record)
        return record
    return None


def _invoice_batch_summary(session: Session, batch: InvoiceBatchRecord) -> InvoiceBatchSummary:
    line_count = session.scalar(
        select(func.count()).select_from(InvoiceDraftLineRecord).where(InvoiceDraftLineRecord.invoice_batch_id == batch.id)
    )
    return InvoiceBatchSummary(
        id=batch.id,
        shipment_id=batch.shipment_id,
        invoice_number=batch.invoice_number,
        status=batch.status,
        edit_state=batch.edit_state,
        line_count=int(line_count or 0),
        row_version=batch.row_version,
    )


def _delete_invoice_state(
    session: Session,
    shipment_id: str,
    *,
    storage: LocalStorageService,
    deleted_by_account_id: str | None,
    recovery_days: int,
) -> None:
    batch = session.scalar(select(InvoiceBatchRecord).where(InvoiceBatchRecord.shipment_id == shipment_id))
    if batch is None:
        return
    from mu_contract_api.modules.invoice_sync.prepayment_workflow import unfinished_funding_jobs
    from ..invoice_sync.models import InvoiceGenerationPublication as Publication
    from ..platform.models import DocumentJobRecord
    from .invoice_deletion import has_publication_evidence
    if ((batch.header_snapshot or {}).get("whole_invoice_deletion") or has_publication_evidence(session, batch)
            or session.scalar(select(Publication.generation_id).where(Publication.invoice_batch_id == batch.id).limit(1))
            or session.scalar(select(DocumentJobRecord.id).where(DocumentJobRecord.object_id == batch.id,
                DocumentJobRecord.status.in_(("queued", "running"))).limit(1))):
        raise ShipmentOrderConflictError("请先在发票目录核实并删除关联发票")
    # A shipment deletion cannot bypass the invoice's cancellation/receipt gate.
    # Invoice deletion performs the remote cancellation before taking source locks.
    if unfinished_funding_jobs(session, batch.id):
        raise ShipmentOrderConflictError('该出货单的发票仍有预付款任务，请先在发票目录删除或完成该发票')
    from mu_contract_api.modules.shipments.invoice_order_labels import release_batch_order_labels

    release_batch_order_labels(session, batch.id)
    delete_invoice_file_slots(
        session,
        invoice_batch_id=batch.id,
        storage=storage,
        deleted_by_account_id=deleted_by_account_id,
        deleted_at=_now(),
        reason="delete shipment order",
        recovery_days=recovery_days,
    )
    for model in (InvoiceCustomerFreightRecord, InvoiceDraftLineRecord):
        for record in session.scalars(select(model).where(model.invoice_batch_id == batch.id)).all():
            if model is InvoiceDraftLineRecord:
                audit_workflow_change(session, action="invoice.line.deleted", record=record,
                    object_type="invoice_line", before=workflow_snapshot(record), actor_account_id=deleted_by_account_id,
                    source="shipment_delete", deleted=True)
            session.delete(record)
    audit_workflow_change(session, action="invoice.deleted", record=batch,
        object_type="invoice_batch", before=workflow_snapshot(batch), actor_account_id=deleted_by_account_id,
        source="shipment_delete", deleted=True)
    session.delete(batch)


def _selected_consignee(rows: list[ShipmentWorklistRowRecord], *, explicit: str | None) -> str | None:
    if explicit is not None and explicit.strip():
        return explicit.strip()
    candidates: dict[str, Decimal] = {}
    for row in rows:
        snapshot = row.snapshot or {}
        consignee = str(snapshot.get("consignee") or "").strip()
        if not consignee:
            continue
        candidates[consignee] = candidates.get(consignee, Decimal("0")) + _decimal(row.actual_volume)
    if len(candidates) > 1:
        raise ShipmentOrderConflictError("多个客户存在不同 consignee，请先明确选择收货人")
    if candidates:
        return max(candidates.items(), key=lambda item: item[1])[0]
    return None


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _non_negative_quantity4(value: Decimal, label: str) -> Decimal:
    normalized = _decimal(value)
    if normalized < 0:
        raise ShipmentOrderValidationError(f"{label}不能小于 0")
    return _quantity4(normalized)


def _non_negative_quantity6(value: Decimal, label: str) -> Decimal:
    normalized = _decimal(value)
    if normalized < 0:
        raise ShipmentOrderValidationError(f"{label}不能小于 0")
    return _quantity6(normalized)


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return Decimal("0")
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _quantity4(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantity4_text(value: Decimal) -> str:
    return format(_quantity4(value).normalize(), "f")


def _quantity6(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _money(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _new_shipment_no() -> str:
    return f"SHIP-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}-{new_compact_id('no', suffix_length=6).rsplit('-', 1)[-1]}"
