from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_CEILING
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, load_only, sessionmaker

from mu_contract_api.core.database import session_scope
from mu_contract_api.core.ids import new_compact_id
from mu_contract_api.modules.common.pagination import cursor_page, decode_cursor
from mu_contract_api.modules.customers.models import Customer
from mu_contract_api.modules.customers.snapshots import document_profile, document_snapshot_for, inherited_customer_fields
from mu_contract_api.modules.orders.models import (
    ContractAttachmentBatchRecord,
    ContractAttachmentFileLineRecord,
    ContractAttachmentFileRecord,
    PurchaseOrderLineRecord,
    PurchaseOrderRecord,
)
from mu_contract_api.modules.orders.purchase_contract_facts import contract_no_from_values, frozen_purchase_contract_no
from mu_contract_api.modules.platform.audit import record_audit_event
from mu_contract_api.modules.platform.repository import persist_audit_event
from mu_contract_api.modules.platform.schemas import AuditEventInput
from mu_contract_api.modules.shipments.workflow_audit import workflow_snapshot
from mu_contract_api.modules.products.catalog import get_current_product_catalog_entry
from mu_contract_api.modules.products.models import Product, ProductOverride
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord,
    ShipmentRecord,
    ShipmentWorklistGroupOrderRecord,
    ShipmentWorklistRowRecord,
)
from mu_contract_api.modules.shipments.worklist_selection_read import selection_rows, selection_snapshot
from mu_contract_api.modules.shipments.worklist_matching import (
    normalize_worklist_search_query,
    worklist_child_matches,
    worklist_parent_matches,
)
from mu_contract_api.modules.shipments.worklist_identity import source_pi_sequence_for_purchase_line
from mu_contract_api.modules.shipments.worklist_product_facts import (
    WorklistProductFacts,
    resolve_worklist_product_facts,
)
from mu_contract_api.modules.shipments.workflow_schemas import (
    CursorPage,
    MutationResult,
    WorklistDeleteRequest,
    WorklistDuplicateRequest,
    WorklistForceCompleteRequest,
    WorklistForceToggleBatchRequest,
    WorklistForceToggleBatchResult,
    WorklistGroupChildrenRequest,
    WorklistGroupDeleteRequest,
    WorklistGroupPageRequest,
    WorklistGroupPinRequest,
    WorklistCustomerOption,
    WorklistCustomerSearchRequest,
    WorklistGroupSummary,
    WorklistImportCandidateOutput,
    WorklistImportCandidatePage,
    WorklistImportCandidateRequest,
    WorklistImportRequest,
    WorklistImportResult,
    WorklistManualCreateRequest,
    WorklistPage,
    WorklistPageRequest,
    WorklistRowOutput,
    WorklistRowPatch,
    WorklistSelectionResolvedRow,
    WorklistSelectionResolveRequest,
    WorklistSelectionResolveResult,
)
from mu_contract_api.modules.shipments.workflow_state import (
    ShipmentOrderStatus,
    WorklistStatus,
    calculate_carton_metrics,
    derive_worklist_status,
)


SALES_UNIT_PRICE_KEYS = (
    "sales_unit_price",
    "salesUnitPrice",
    "sales_price",
    "quoteUnitPrice",
    "quote_unit_price",
)
WORKLIST_SOURCE_ATTACHMENT = "attachment"
WORKLIST_SOURCE_MANUAL = "manual"
MANUAL_SEQUENCE_BASE = 900000


class WorklistFlowNotFoundError(LookupError):
    pass


class WorklistFlowValidationError(ValueError):
    pass


class WorklistFlowConflictError(ValueError):
    pass


@dataclass(frozen=True)
class WorklistUsageTotals:
    quantity: Decimal = Decimal("0")
    packages: Decimal = Decimal("0")
    gross_weight: Decimal = Decimal("0")
    net_weight: Decimal = Decimal("0")
    cbm: Decimal = Decimal("0")
    invoiced_quantity: Decimal = Decimal("0")


@dataclass(frozen=True)
class WorklistRemainingValues:
    quantity: Decimal
    packages: Decimal
    gross_weight: Decimal
    net_weight: Decimal
    cbm: Decimal
    uses_overrides: bool
    packages_overridden: bool = False
    gross_weight_overridden: bool = False
    net_weight_overridden: bool = False
    cbm_overridden: bool = False
    warnings: tuple[str, ...] = ()
    alerts: tuple[str, ...] = ()


def list_worklist_page(
    payload: WorklistPageRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistPage:
    from mu_contract_api.modules.customers.mark_projections import workflow_rows
    from .worklist_document_customers import worklist_customer_refs

    with session_scope(session_factory) as session:
        summary_rows = _matching_worklist_rows(session, query=payload.query, statuses=[], strict_remaining=False)
        summary_outputs = _row_outputs(session, summary_rows, include_snapshot=False, strict_remaining=False)
        if payload.statuses:
            allowed = set(payload.statuses)
            summary_outputs = [row for row in summary_outputs if row.status in allowed]
        cursor = decode_cursor(payload.cursor)
        outputs = summary_outputs
        if cursor.get("created_at") and cursor.get("id"):
            outputs = [row for row in outputs if (row.created_at, row.row_id) < (cursor["created_at"], cursor["id"])]
        page_items, next_cursor, has_more = cursor_page(
            outputs,
            page_size=payload.page_size,
            cursor_factory=lambda row: {"created_at": row.created_at, "id": row.row_id},
        )
        summary = _worklist_summary(summary_outputs)
        summary.update(worklist_warning_summary(summary_outputs))
        page = WorklistPage(
            items=page_items,
            nextCursor=next_cursor,
            hasMore=has_more,
            summary=summary,
        )
        if session.info.get("staff"):
            return page
        visible_ids = {row.row_id for row in page_items}
        refs = worklist_customer_refs([row for row in summary_rows if row.id in visible_ids], session=session)
    return workflow_rows(page, session_factory=session_factory, worklist_refs=refs)


def list_import_candidates(
    payload: WorklistImportCandidateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistImportCandidatePage:
    with session_scope(session_factory) as session:
        contexts = _generated_purchase_line_contexts(session, query=payload.query)
        existing_line_ids = _existing_original_purchase_line_ids(session, [context.line.id for context in contexts])
        candidates = [
            _candidate_output(context)
            for context in contexts
            if context.line.id not in existing_line_ids
        ]
        cursor = decode_cursor(payload.cursor)
        if cursor.get("purchase_order_line_id"):
            candidates = [
                item
                for item in candidates
                if (item.purchase_order_no, item.purchase_order_line_id)
                > (cursor["purchase_order_no"], cursor["purchase_order_line_id"])
            ]
        page_items, next_cursor, has_more = cursor_page(
            candidates,
            page_size=payload.page_size,
            cursor_factory=lambda item: {
                "purchase_order_no": item.purchase_order_no,
                "purchase_order_line_id": item.purchase_order_line_id,
            },
        )
        return WorklistImportCandidatePage(items=page_items, nextCursor=next_cursor, hasMore=has_more)


def list_worklist_customer_options(
    payload: WorklistCustomerSearchRequest,
    *,
    session_factory: sessionmaker[Session],
) -> list[WorklistCustomerOption]:
    with session_scope(session_factory) as session:
        statement = select(Customer).where(Customer.is_active.is_(True)).order_by(
            Customer.short_name,
            Customer.legal_name,
            Customer.id,
        )
        normalized_query = (payload.query or "").strip()
        if normalized_query:
            like = f"%{normalized_query}%"
            statement = statement.where(
                or_(
                    Customer.customer_code.like(like),
                    Customer.short_name.like(like),
                    Customer.legal_name.like(like),
                )
            )
        customers = session.scalars(statement.limit(payload.page_size)).all()
        return [
            WorklistCustomerOption(
                customer_id=customer.id,
                label=_customer_display_name(customer),
                customer_code=customer.customer_code,
                short_name=customer.short_name,
                legal_name=customer.legal_name,
            )
            for customer in customers
        ]


def import_worklist_rows(
    payload: WorklistImportRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistImportResult:
    requested_ids = [line_id for line_id in dict.fromkeys(payload.purchase_order_line_ids) if line_id.strip()]
    if not requested_ids:
        return WorklistImportResult(created_count=0, skipped_count=0, rows=[])

    with session_scope(session_factory) as session:
        contexts_by_line_id = {
            context.line.id: context
            for context in _generated_purchase_line_contexts(session, purchase_order_line_ids=requested_ids)
        }
        missing = [line_id for line_id in requested_ids if line_id not in contexts_by_line_id]
        if missing:
            raise WorklistFlowValidationError(f"采购明细行未生成合同附页，不能进入配货池：{', '.join(missing)}")

        existing_line_ids = _existing_original_purchase_line_ids(session, requested_ids, lock=True)
        now = _now()
        created: list[ShipmentWorklistRowRecord] = []
        skipped_count = 0
        for line_id in requested_ids:
            if line_id not in existing_line_ids:
                existing_line_ids.update(
                    _existing_original_purchase_line_ids(session, [line_id], lock=True)
                )
            if line_id in existing_line_ids:
                skipped_count += 1
                continue
            row = _record_from_context(contexts_by_line_id[line_id], now=now)
            session.add(row)
            session.flush()
            created.append(row)
            existing_line_ids.add(line_id)
        return WorklistImportResult(
            created_count=len(created),
            skipped_count=skipped_count,
            rows=_row_outputs(session, created),
        )


def create_manual_worklist_row(
    payload: WorklistManualCreateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistRowOutput:
    order_no = payload.order_no.strip()
    if not order_no:
        raise WorklistFlowValidationError("ORDER NO 必须填写")
    quantity = _non_negative_quantity4(payload.quantity, "配货数量")
    if quantity <= 0:
        raise WorklistFlowValidationError("配货数量必须大于 0")

    with session_scope(session_factory) as session:
        try:
            product = get_current_product_catalog_entry(session=session, product_id=payload.product_id)
        except (LookupError, ValueError) as exc:
            raise WorklistFlowValidationError(str(exc)) from exc

        customer = _manual_row_customer(
            session,
            order_no=order_no,
            customer_id=payload.customer_id,
            muledger_customer_id=payload.muledger_customer_id,
        )
        if session.info.get("staff"):
            session.info["verify_customer"](customer.muledger_customer_id)
            payload = payload.model_copy(update={"actor_account_id":session.info["actor_id"]})
        factory = (payload.factory or product.default_factory or "").strip()
        if not factory:
            raise WorklistFlowValidationError("工厂名称必须填写")
        item_no = (payload.item_no or product.item_no or "").strip()
        if not item_no:
            raise WorklistFlowValidationError("产品货号必须填写")
        product_name = (payload.product_name or product.display_name or item_no).strip()
        product_category = (payload.product_category or product.category or product.product_type or "未分类").strip()
        unit = (payload.unit or product.unit or product.purchase_unit or product.english_unit or "PC").strip()
        factors = {
            "outer_capacity": _manual_non_negative_decimal(
                "装箱数",
                payload.outer_capacity,
                product.outer_capacity,
                Decimal("1"),
            ),
            "outer_gross_weight": _manual_non_negative_decimal(
                "单件毛重",
                payload.outer_gross_weight,
                product.outer_gross_weight,
            ),
            "outer_net_weight": _manual_non_negative_decimal(
                "单件净重",
                payload.outer_net_weight,
                product.outer_net_weight,
            ),
            "outer_volume": _manual_non_negative_decimal(
                "单件体积",
                payload.outer_volume,
                product.outer_volume,
            ),
        }
        if factors["outer_capacity"] <= 0:
            raise WorklistFlowValidationError("装箱数必须大于 0")
        metrics = calculate_carton_metrics(
            quantity=quantity,
            conversion_value=factors["outer_capacity"],
            package_override=None,
            gross_per_package=factors["outer_gross_weight"],
            net_per_package=factors["outer_net_weight"],
            cbm_per_package=factors["outer_volume"],
        )
        purchase_unit_price = _manual_non_negative_decimal(
            "采购单价",
            payload.purchase_unit_price,
            product.default_purchase_unit_price,
        )
        sales_unit_price = _manual_non_negative_decimal(
            "销售单价",
            payload.sales_unit_price,
            product.customer_quote_unit_price,
            product.default_quote_unit_price,
        )
        manual_sequence = _next_manual_sequence(session, order_no)
        manual_pi_sequence = MANUAL_SEQUENCE_BASE + manual_sequence
        now = _now()
        captured_profile = None
        if payload.customer_profile_read_id:
            from mu_contract_api.modules.customers.profiles import validate_profile_binding

            captured_profile = validate_profile_binding(session,
                read_id=payload.customer_profile_read_id, customer_id=customer.id,
                ledger_id=customer.muledger_customer_id, target_kind="manual_worklist",
                target_id=payload.customer_profile_target_id or "", current_revision={"version": "new"})
        customer_text = captured_profile["customer_text"] if captured_profile else {}
        source_snapshot = {
            "customer_profile": document_profile(captured_profile) if session.info.get("staff") else captured_profile,
            "customer_profile_read_id": payload.customer_profile_read_id,
            "customer_profile_target_id": payload.customer_profile_target_id,
            "customer_address": payload.customer_address if payload.customer_address is not None else customer_text.get("address", ""),
            "customer_phone": payload.customer_phone if payload.customer_phone is not None else customer_text.get("phone", ""),
            "consignee": payload.consignee if payload.consignee is not None else customer_text.get("consignee", ""),
            "mark": payload.mark if payload.mark is not None else customer_text.get("mark", ""),
            "source": "manual_shipment_worklist",
            "source_kind": WORKLIST_SOURCE_MANUAL,
            "manual_sequence": manual_sequence,
            "customer_id": customer.id,
            "muledger_customer_id": customer.muledger_customer_id,
            "customer_name": payload.customer_name or customer_text.get("name") or _customer_display_name(customer),
            "product_id": product.product_id,
            "item_no": item_no,
            "order_no": order_no,
            "factory": factory,
            "product_category": product_category,
            "product_name": product_name,
            "english_product_name": product_name,
            "chinese_product_name": (product.chinese_name or "").strip(),
            "display_specification": product.display_specification,
            "english_specification": product.english_specification,
            "chinese_specification": product.chinese_specification,
            "packing": product.english_packing or product.packing,
            "chinese_packing": product.chinese_packing,
            "quantity": str(quantity),
            "unit": unit,
            "purchase_unit_price": str(_quantity4(purchase_unit_price)),
            "sales_unit_price": str(_quantity4(sales_unit_price)),
            "pi_sequence": manual_pi_sequence,
            "manual_pi_sequence": manual_pi_sequence,
            "calculation_factors": {key: str(value) for key, value in factors.items()},
            "initial_metrics": {
                "packages": str(metrics.packages),
                "gross_weight": str(metrics.gross_weight),
                "net_weight": str(metrics.net_weight),
                "cbm": str(metrics.cbm),
            },
            "product_snapshot": product.model_dump(mode="json"),
        }
        row = ShipmentWorklistRowRecord(
            id=new_compact_id("shipment-worklist"),
            source_kind=WORKLIST_SOURCE_MANUAL,
            manual_sequence=manual_sequence,
            source_attachment_batch_id=None,
            source_attachment_file_id=None,
            purchase_order_id=None,
            source_purchase_order_line_id=None,
            source_pi_line_id=None,
            source_pi_sequence=manual_pi_sequence,
            customer_id=customer.id,
            product_id=product.product_id,
            order_no=order_no,
            factory=factory,
            product_category=product_category,
            product_name=product_name,
            estimated_packages=metrics.packages,
            estimated_volume=metrics.cbm,
            estimated_gross_weight=metrics.gross_weight,
            estimated_net_weight=metrics.net_weight,
            shipment_quantity=quantity,
            pi_quantity=quantity,
            actual_quantity=quantity,
            actual_quantity_overridden=False,
            unit=unit,
            actual_packages=metrics.packages,
            actual_packages_overridden=False,
            actual_gross_weight=metrics.gross_weight,
            actual_gross_weight_overridden=False,
            actual_net_weight=metrics.net_weight,
            actual_net_weight_overridden=False,
            actual_volume=metrics.cbm,
            actual_volume_overridden=False,
            status=WorklistStatus.PENDING.value,
            force_completed=False,
            force_completed_by_account_id=None,
            force_completed_at=None,
            copied_from_row_id=None,
            row_version=1,
            packing_list=None,
            remarks=None,
            created_at=now,
            updated_at=now,
            snapshot=source_snapshot,
        )
        session.add(row)
        session.flush()
        _persist_worklist_audit(
            session,
            action="shipment.worklist.manual_created",
            row=row,
            actor_account_id=payload.actor_account_id,
            before={},
            now=now,
        )
        return _row_outputs(session, [row])[0]


def list_worklist_groups_page(
    payload: WorklistGroupPageRequest,
    *,
    session_factory: sessionmaker[Session],
) -> CursorPage[WorklistGroupSummary]:
    from .worklist_directory import group_page

    with session_scope(session_factory) as session:
        return group_page(session, payload)


def list_worklist_group_children(
    payload: WorklistGroupChildrenRequest,
    *,
    session_factory: sessionmaker[Session],
) -> CursorPage[WorklistRowOutput]:
    from mu_contract_api.modules.customers.mark_projections import workflow_rows
    from .worklist_document_customers import worklist_customer_refs

    with session_scope(session_factory) as session:
        group_id = _payload_group_id(payload.group_id, payload.purchase_order_id)
        if session.info.get("staff"):
            from .shared_rows import directory_rows
            rows=directory_rows(session,payload.share_scope,group_id)
        else:
            rows = _worklist_group_rows(session, group_id)
        rows = _sort_worklist_child_rows(session, rows)
        outputs = _row_outputs(session, rows, include_snapshot=False, strict_remaining=False)
        summary: dict[str, Any] = {"row_count": len(rows)}
        summary.update(worklist_warning_summary(outputs))
        page = CursorPage[WorklistRowOutput](
            items=outputs,
            nextCursor=None,
            hasMore=False,
            summary=summary,
        )
        if session.info.get("staff"):
            return page
        refs = worklist_customer_refs(rows, session=session)
    return workflow_rows(page, session_factory=session_factory, worklist_refs=refs)


def resolve_worklist_selection(
    payload: WorklistSelectionResolveRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistSelectionResolveResult:
    group_ids = _selection_group_ids(payload.group_ids)
    group_counts = {group_id: 0 for group_id in group_ids}
    if not group_ids:
        return WorklistSelectionResolveResult(
            row_ids=[],
            rows=[],
            group_counts=group_counts,
            total_count=0,
            skipped_count=0,
        )
    with session_scope(session_factory) as session:
        requested_rows: list[tuple[ShipmentWorklistRowRecord, str]] = []
        search = bool(normalize_worklist_search_query(payload.query))
        if session.info.get("staff"):
            from .shared_rows import directory_rows
            candidates=directory_rows(session,payload.share_scope)
        else:
            candidates=selection_rows(session,group_ids,search=search)
        for row in candidates:
            matched_group_id = _selection_row_group_id(row, group_ids)
            if matched_group_id is not None:
                requested_rows.append((row, matched_group_id))
        rows = [row for row, _group_id in requested_rows]
        line = PurchaseOrderLineRecord
        line_options = (
            load_only(line.id, line.item_no, line.product_name, line.unit_price, line.purchase_order_id, raiseload=True),
            selection_snapshot(session.get_bind().dialect.name, line.snapshot, row=False, search=search),
        )
        outputs_by_id = {
            entry.row.id: entry.output()
            for entry in worklist_row_inputs(session, rows, line_options=line_options)
        }
        matched_rows = _selection_display_rows(
            requested_rows,
            outputs_by_id=outputs_by_id,
            query=payload.query,
            statuses=payload.statuses,
        )
        selected_rows: list[WorklistSelectionResolvedRow] = []
        skipped_count = 0
        for row, group_id in matched_rows:
            output = outputs_by_id.get(row.id)
            if output is not None and (
                payload.mode == "manage" or _worklist_output_selectable(output)
            ):
                selected_rows.append(WorklistSelectionResolvedRow(row_id=row.id, group_id=group_id))
                group_counts[group_id] += 1
            else:
                skipped_count += 1
        return WorklistSelectionResolveResult(
            row_ids=[row.row_id for row in selected_rows],
            rows=selected_rows,
            group_counts=group_counts,
            total_count=len(selected_rows),
            skipped_count=skipped_count,
        )


def _selection_display_rows(
    requested_rows: list[tuple[ShipmentWorklistRowRecord, str]],
    *,
    outputs_by_id: dict[str, WorklistRowOutput],
    query: str | None,
    statuses: list[str],
) -> list[tuple[ShipmentWorklistRowRecord, str]]:
    normalized_query = normalize_worklist_search_query(query)
    rows_by_group: dict[str, list[ShipmentWorklistRowRecord]] = {}
    for row, group_id in requested_rows:
        output = outputs_by_id.get(row.id)
        if output is None:
            continue
        rows_by_group.setdefault(group_id, []).append(row)

    visible_row_ids: set[str] = set()
    for group_rows in rows_by_group.values():
        scoped_outputs = worklist_status_scoped_outputs(
            [outputs_by_id[row.id] for row in group_rows],
            statuses,
        )
        scoped_output_ids = {output.row_id for output in scoped_outputs}
        group_rows = [row for row in group_rows if row.id in scoped_output_ids]
        if not group_rows:
            continue
        if not normalized_query:
            visible_row_ids.update(row.id for row in group_rows)
            continue
        outputs = [outputs_by_id[row.id] for row in group_rows]
        purchase_contract_no = " / ".join(
            dict.fromkeys(output.purchase_contract_no for output in outputs if output.purchase_contract_no)
        )
        parent_match = worklist_parent_matches(
            normalized_query,
            order_no=group_rows[0].order_no,
            purchase_contract_no=purchase_contract_no,
        )
        matching_ids = {
            row.id
            for row in group_rows
            if worklist_child_matches(normalized_query, outputs_by_id[row.id])
        }
        if matching_ids:
            visible_row_ids.update(matching_ids)
        elif parent_match:
            visible_row_ids.update(row.id for row in group_rows)

    return [
        (row, group_id)
        for row, group_id in requested_rows
        if row.id in visible_row_ids
    ]


def delete_worklist_group(
    payload: WorklistGroupDeleteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> MutationResult:
    with session_scope(session_factory) as session:
        group_id = _payload_group_id(payload.group_id, payload.purchase_order_id)
        rows = _worklist_group_rows(session, group_id, for_update=True)
        if not rows:
            raise WorklistFlowNotFoundError(f"配货池 ORDER NO 分组不存在：{group_id}")
        canonical_group_id = _worklist_group_id(rows[0])
        row_ids = [row.id for row in rows]
        allocation_count = session.connection().scalar(
            select(func.count()).select_from(ShipmentAllocationRecord).where(
                ShipmentAllocationRecord.worklist_row_id.in_(row_ids)
            )
        ) or 0
        order_no = rows[0].order_no
        if allocation_count:
            raise WorklistFlowConflictError(
                f"ORDER NO {order_no} 已有 {allocation_count} 条出货或发票关联，整组未删除"
            )
        before = [_row_audit_snapshot(row) for row in rows]
        for row in rows:
            session.delete(row)
        _delete_worklist_group_order_if_empty(session, canonical_group_id)
        event = record_audit_event(
            AuditEventInput(
                actor_account_id=payload.actor_account_id,
                action="shipment.worklist.group_deleted",
                object_type="shipment_worklist_group",
                object_id=canonical_group_id,
                before={"rows": before},
                after={"deleted": True, "deleted_row_ids": row_ids, "deleted_count": len(row_ids)},
                metadata={"order_no": order_no, "group_id": canonical_group_id},
            ),
            now=_now(),
        )
        persist_audit_event(session, event, record_id=new_compact_id("audit"))
        return MutationResult(deleted=True)


def set_worklist_group_pin(
    payload: WorklistGroupPinRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistGroupSummary:
    with session_scope(session_factory) as session:
        requested_group_id = _payload_group_id(payload.group_id, payload.purchase_order_id)
        rows = _worklist_group_rows(session, requested_group_id, for_update=True)
        if not rows:
            raise WorklistFlowNotFoundError(f"配货池 ORDER NO 分组不存在：{requested_group_id}")
        group_id = _worklist_group_id(rows[0])
        now = _now()
        order_record = _ensure_worklist_group_order_records(session, {group_id: rows})[group_id]
        before = {
            "group_id": group_id,
            "entered_at": order_record.entered_at,
            "pinned_at": order_record.pinned_at,
            "is_pinned": bool(order_record.pinned_at),
        }
        if payload.pinned:
            order_record.pinned_at = now
            order_record.pinned_by_account_id = session.info.get("actor_id",payload.actor_account_id)
        else:
            order_record.pinned_at = None
            order_record.pinned_by_account_id = None
        order_record.updated_at = now
        outputs_by_id = {
            output.row_id: output
            for output in _row_outputs(session, rows, include_snapshot=False)
        }
        summary = _group_summary(
            group_id=group_id,
            rows=rows,
            outputs_by_id=outputs_by_id,
            batch_created_at=_batch_created_at_map(session, rows),
            order_record=order_record,
        )
        event = record_audit_event(
            AuditEventInput(
                actor_account_id=payload.actor_account_id,
                action="shipment.worklist.group_pinned" if payload.pinned else "shipment.worklist.group_unpinned",
                object_type="shipment_worklist_group",
                object_id=group_id,
                before=before,
                after={
                    "group_id": group_id,
                    "entered_at": summary.entered_at,
                    "pinned_at": summary.pinned_at,
                    "is_pinned": summary.is_pinned,
                },
                metadata={"order_no": summary.order_no, "group_id": group_id},
            ),
            now=now,
        )
        persist_audit_event(session, event, record_id=new_compact_id("audit"))
        return summary


def save_worklist_row(
    payload: WorklistRowPatch,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistRowOutput:
    from .shared_rows import editable_row_owner,project_shared_row
    staff=session_factory.kw.get("info",{}).get("staff")
    changes={k:str(v) for k,v in payload.model_dump(include={"specification","packing","purchase_unit_price","sales_unit_price"},exclude_none=True).items()}
    if changes and not staff:
        raise WorklistFlowValidationError("请通过统一账号维护共享货品")
    if staff:
        from mu_contract_api.core.database import GuardedSession
        actor=session_factory.kw["info"]["actor_id"]
        payload=payload.model_copy(update={"actor_account_id":actor})
        # The underlying row is shared. Lock the authorization and source in one transaction.
        session_factory=sessionmaker(bind=session_factory.kw["bind"],class_=GuardedSession,autoflush=False,
            info={"customer_workflow":session_factory.kw["info"].get("customer_workflow")})
    with session_scope(session_factory) as session:
        supplier=editable_row_owner(session,staff,payload.row_id) if staff else None
        if supplier and payload.restore_fields:
            raise WorklistFlowValidationError("共享配货不能读取来源单据")
        row = _get_row_for_update(session, payload.row_id, payload.expected_version)
        if staff and row.force_completed:
            raise WorklistFlowConflictError("已强制完成的配货不能编辑")
        before = _row_audit_snapshot(row)
        if changes:
            row.snapshot={**(row.snapshot or {}),**changes}
        usage = _allocation_aggregates(session, [row.id]).get(row.id, WorklistUsageTotals())
        if payload.restore_fields and row.copied_from_row_id:
            raise WorklistFlowValidationError("复制配货行已经固化为独立快照，不能恢复跟随来源")
        if "actual_quantity" in payload.restore_fields:
            source = _source_purchase_line(session, row)
            row.actual_quantity = _quantity4(source.quantity)
            row.actual_quantity_overridden = False
            row.shipment_quantity = _quantity4(source.quantity)
            row.pi_quantity = _quantity4(source.quantity)
        elif payload.actual_quantity is not None:
            row.actual_quantity = _quantity4(
                usage.quantity + _non_negative_quantity4(payload.actual_quantity, "剩余出货数量")
            )
            if payload.mark_actual_quantity_overridden:
                row.actual_quantity_overridden = True

        if "packages" in payload.restore_fields:
            row.actual_packages_overridden = False
        elif payload.actual_packages is not None:
            row.actual_packages = _quantity4(usage.packages + _non_negative_quantity4(payload.actual_packages, "外箱数"))
            row.actual_packages_overridden = True

        if "gross_weight" in payload.restore_fields:
            row.actual_gross_weight_overridden = False
        elif payload.actual_gross_weight is not None:
            row.actual_gross_weight = _quantity4(
                usage.gross_weight + _non_negative_quantity4(payload.actual_gross_weight, "毛重")
            )
            row.actual_gross_weight_overridden = True

        if "net_weight" in payload.restore_fields:
            row.actual_net_weight_overridden = False
        elif payload.actual_net_weight is not None:
            row.actual_net_weight = _quantity4(
                usage.net_weight + _non_negative_quantity4(payload.actual_net_weight, "净重")
            )
            row.actual_net_weight_overridden = True

        if "cbm" in payload.restore_fields:
            row.actual_volume_overridden = False
        elif payload.actual_cbm is not None:
            row.actual_volume = _quantity6(usage.cbm + _non_negative_quantity6(payload.actual_cbm, "体积"))
            row.actual_volume_overridden = True

        if "production_completed" in payload.model_fields_set:
            row.production_completed = payload.production_completed
        if "inbound_operation_no" in payload.model_fields_set:
            inbound_operation_no = (payload.inbound_operation_no or "").strip()
            row.inbound_operation_no = inbound_operation_no or None

        _recalculate_unlocked_metrics(row, source_line=_optional_source_purchase_line(session, row))
        now = _now()
        row.row_version += 1
        row.updated_at = now
        _refresh_status_fields(session, [row])
        _persist_worklist_audit(
            session,
            action="shipment.worklist.updated",
            row=row,
            actor_account_id=payload.actor_account_id,
            before=before,
            now=now,
        )
        if supplier:
            return _row_output(project_shared_row(row,supplier.name),usage,include_snapshot=False,strict_remaining=False)
        return _row_outputs(session, [row])[0]


def worklist_carton_row_output(session: Session, row: ShipmentWorklistRowRecord) -> WorklistRowOutput:
    """Return the authoritative row after an atomic carton edit in this transaction."""
    return _row_outputs(session, [row])[0]


def worklist_carton_context(session: Session, row_id: str, expected_version: int | None = None):
    """Read or lock a row using the authoritative remaining-stock calculation."""
    row = (_get_row_for_update(session, row_id, expected_version) if expected_version is not None
           else session.get(ShipmentWorklistRowRecord, row_id))
    if row is None:
        raise WorklistFlowNotFoundError("配货行不存在")
    usage = _allocation_aggregates(session, [row.id]).get(row.id, WorklistUsageTotals())
    source = _optional_source_purchase_line(session, row)
    remaining = remaining_values_for_row(row, usage, source_line=source)
    factors = _row_calculation_factors(row.snapshot or {}, source_line=source)
    return row, remaining, factors, usage


def apply_worklist_carton_metrics(session: Session, row: ShipmentWorklistRowRecord, metrics) -> None:
    """Keep allocated measurements intact while replacing remaining-stock estimates."""
    usage = _allocation_aggregates(session, [row.id]).get(row.id, WorklistUsageTotals())
    for field, total, override in (
        ("packages", "actual_packages", "actual_packages_overridden"),
        ("gross_weight", "actual_gross_weight", "actual_gross_weight_overridden"),
        ("net_weight", "actual_net_weight", "actual_net_weight_overridden"),
        ("cbm", "actual_volume", "actual_volume_overridden"),
    ):
        setattr(row, total, getattr(usage, field) + getattr(metrics, field))
        setattr(row, override, False)
    row.row_version += 1
    row.updated_at = _now()
    _refresh_status_fields(session, [row])


def duplicate_worklist_row(
    payload: WorklistDuplicateRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistRowOutput:
    with session_scope(session_factory) as session:
        source = session.get(ShipmentWorklistRowRecord, payload.row_id)
        if source is None:
            raise WorklistFlowNotFoundError(f"配货池行不存在：{payload.row_id}")
        now = _now()
        copied_snapshot = {
            **(source.snapshot or {}),
            "source": "worklist_copy",
            "copied_from_row_id": source.id,
        }
        copy = ShipmentWorklistRowRecord(
            id=new_compact_id("shipment-worklist"),
            source_kind=source.source_kind,
            manual_sequence=source.manual_sequence,
            source_attachment_batch_id=source.source_attachment_batch_id,
            source_attachment_file_id=source.source_attachment_file_id,
            purchase_order_id=source.purchase_order_id,
            source_purchase_order_line_id=source.source_purchase_order_line_id,
            source_pi_line_id=source.source_pi_line_id,
            source_pi_sequence=source.source_pi_sequence,
            customer_id=source.customer_id,
            product_id=source.product_id,
            order_no=source.order_no,
            factory=source.factory,
            product_category=source.product_category,
            product_name=source.product_name,
            estimated_packages=source.estimated_packages,
            estimated_volume=source.estimated_volume,
            estimated_gross_weight=source.estimated_gross_weight,
            estimated_net_weight=source.estimated_net_weight,
            shipment_quantity=source.shipment_quantity,
            pi_quantity=source.pi_quantity,
            actual_quantity=source.actual_quantity,
            actual_quantity_overridden=True,
            unit=source.unit,
            actual_packages=source.actual_packages,
            actual_packages_overridden=True,
            actual_gross_weight=source.actual_gross_weight,
            actual_gross_weight_overridden=True,
            actual_net_weight=source.actual_net_weight,
            actual_net_weight_overridden=True,
            actual_volume=source.actual_volume,
            actual_volume_overridden=True,
            status=WorklistStatus.PENDING.value,
            force_completed=False,
            force_completed_by_account_id=None,
            force_completed_at=None,
            production_completed=False,
            inbound_operation_no=None,
            copied_from_row_id=source.id,
            row_version=1,
            packing_list=source.packing_list,
            remarks=source.remarks,
            created_at=now,
            updated_at=now,
            snapshot=copied_snapshot,
        )
        session.add(copy)
        session.flush()
        return _row_outputs(session, [copy])[0]


def delete_worklist_row(
    payload: WorklistDeleteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> MutationResult:
    with session_scope(session_factory) as session:
        row = _get_row_for_update(session, payload.row_id, payload.expected_version)
        if row.force_completed:
            raise WorklistFlowConflictError("这行已经强制完成，请先撤销强制完成后再删除")
        allocation_count = session.scalar(
            select(func.count())
            .select_from(ShipmentAllocationRecord)
            .where(ShipmentAllocationRecord.worklist_row_id == row.id)
        )
        if allocation_count:
            raise WorklistFlowConflictError("这行已经进入出货单，不能直接删除，请先从出货单移除")
        group_id = _worklist_group_id(row)
        session.delete(row)
        _delete_worklist_group_order_if_empty(session, group_id)
        return MutationResult(deleted=True)


def set_worklist_force_completed(
    payload: WorklistForceCompleteRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistRowOutput:
    with session_scope(session_factory) as session:
        row = _get_row_for_update(session, payload.row_id, payload.expected_version)
        if session.info.get("staff"):
            payload = payload.model_copy(update={"actor_account_id":session.info["actor_id"]})
        if payload.force_completed and row.id in _fully_reserved_waiting_rows(session, {row.id}):
            raise WorklistFlowConflictError(NO_REMAINDER_WAITING_MESSAGE)
        before = _row_audit_snapshot(row)
        now = _now()
        row.force_completed = payload.force_completed
        if payload.force_completed:
            row.force_completed_by_account_id = payload.actor_account_id
            row.force_completed_at = now
            row.status = WorklistStatus.SHIPPED.value
            action = "shipment.worklist.force_completed"
        else:
            row.force_completed_by_account_id = None
            row.force_completed_at = None
            action = "shipment.worklist.force_completion_undone"
        row.row_version += 1
        row.updated_at = now
        _refresh_status_fields(session, [row])
        _persist_worklist_audit(
            session,
            action=action,
            row=row,
            actor_account_id=payload.actor_account_id,
            before=before,
            now=now,
        )
        return _row_outputs(session, [row])[0]


def toggle_worklist_force_completed_batch(
    payload: WorklistForceToggleBatchRequest,
    *,
    session_factory: sessionmaker[Session],
) -> WorklistForceToggleBatchResult:
    if actor := session_factory.kw.get("info", {}).get("actor_id"):
        payload = payload.model_copy(update={"actor_account_id":actor})
    requested_ids = [item.row_id for item in payload.items]
    if len(set(requested_ids)) != len(requested_ids):
        raise WorklistFlowValidationError("批量强制完成/撤销不能包含重复配货行")

    with session_scope(session_factory) as session:
        locked_rows = session.scalars(
            select(ShipmentWorklistRowRecord)
            .where(ShipmentWorklistRowRecord.id.in_(requested_ids))
            .order_by(ShipmentWorklistRowRecord.id)
            .with_for_update()
        ).all()
        rows_by_id = {row.id: row for row in locked_rows}
        outputs_by_id = {
            output.row_id: output
            for output in _row_outputs(session, locked_rows, include_snapshot=False)
        }
        target_force_ids = {
            item.row_id
            for item in payload.items
            if not item.expected_force_completed
        }
        fully_reserved = _fully_reserved_waiting_rows(session, target_force_ids)
        failures: list[str] = []
        for item in payload.items:
            row = rows_by_id.get(item.row_id)
            if row is None:
                failures.append(f"{item.row_id}：配货行不存在")
                continue
            label = _worklist_batch_row_label(row, outputs_by_id.get(row.id))
            if row.row_version != item.expected_version:
                failures.append(f"{label}：版本已经变化，请刷新后重试")
                continue
            if row.force_completed != item.expected_force_completed:
                failures.append(f"{label}：强制完成状态已经变化，请刷新后重试")
                continue
            if row.id in fully_reserved:
                failures.append(f"{label}：{NO_REMAINDER_WAITING_MESSAGE}")

        if failures:
            raise WorklistFlowConflictError("以下配货行未处理：\n" + "\n".join(failures))

        now = _now()
        before_by_id = {row.id: _row_audit_snapshot(row) for row in locked_rows}
        request_by_id = {item.row_id: item for item in payload.items}
        for row in locked_rows:
            target_force_completed = not request_by_id[row.id].expected_force_completed
            row.force_completed = target_force_completed
            if target_force_completed:
                row.force_completed_by_account_id = payload.actor_account_id
                row.force_completed_at = now
            else:
                row.force_completed_by_account_id = None
                row.force_completed_at = None
            row.row_version += 1
            row.updated_at = now

        _refresh_status_fields(session, locked_rows)
        for row in locked_rows:
            _persist_worklist_audit(
                session,
                action=(
                    "shipment.worklist.force_completed"
                    if row.force_completed
                    else "shipment.worklist.force_completion_undone"
                ),
                row=row,
                actor_account_id=payload.actor_account_id,
                before=before_by_id[row.id],
                now=now,
            )
        refreshed_by_id = {
            output.row_id: output
            for output in _row_outputs(session, locked_rows, include_snapshot=False)
        }
        return WorklistForceToggleBatchResult(
            rows=[refreshed_by_id[row_id] for row_id in requested_ids]
        )


class _GeneratedLineContext:
    def __init__(
        self,
        *,
        line: PurchaseOrderLineRecord,
        order: PurchaseOrderRecord,
        file_line: ContractAttachmentFileLineRecord,
        file_record: ContractAttachmentFileRecord,
        batch: ContractAttachmentBatchRecord,
    ) -> None:
        self.line = line
        self.order = order
        self.file_line = file_line
        self.file_record = file_record
        self.batch = batch


def _generated_purchase_line_contexts(
    session: Session,
    *,
    query: str | None = None,
    purchase_order_line_ids: Iterable[str] | None = None,
) -> list[_GeneratedLineContext]:
    statement = (
        select(
            PurchaseOrderLineRecord,
            PurchaseOrderRecord,
            ContractAttachmentFileLineRecord,
            ContractAttachmentFileRecord,
            ContractAttachmentBatchRecord,
        )
        .join(PurchaseOrderRecord, PurchaseOrderRecord.id == PurchaseOrderLineRecord.purchase_order_id)
        .join(
            ContractAttachmentFileLineRecord,
            ContractAttachmentFileLineRecord.purchase_order_line_id == PurchaseOrderLineRecord.id,
        )
        .join(
            ContractAttachmentFileRecord,
            ContractAttachmentFileRecord.id == ContractAttachmentFileLineRecord.file_id,
        )
        .join(
            ContractAttachmentBatchRecord,
            ContractAttachmentBatchRecord.id == ContractAttachmentFileRecord.batch_id,
        )
        .order_by(PurchaseOrderRecord.purchase_order_no, PurchaseOrderLineRecord.id)
    )
    requested = {line_id for line_id in (purchase_order_line_ids or []) if line_id}
    if requested:
        statement = statement.where(PurchaseOrderLineRecord.id.in_(requested))
    normalized_query = (query or "").strip()
    if normalized_query:
        like = f"%{normalized_query}%"
        statement = statement.where(
            or_(
                PurchaseOrderRecord.purchase_order_no.like(like),
                PurchaseOrderLineRecord.item_no.like(like),
                PurchaseOrderLineRecord.product_name.like(like),
                ContractAttachmentBatchRecord.supplier_name.like(like),
            )
        )
    contexts_by_line_id: dict[str, _GeneratedLineContext] = {}
    for line, order, file_line, file_record, batch in session.execute(statement).all():
        contexts_by_line_id.setdefault(
            line.id,
            _GeneratedLineContext(
                line=line,
                order=order,
                file_line=file_line,
                file_record=file_record,
                batch=batch,
            ),
        )
    return list(contexts_by_line_id.values())


def _existing_original_purchase_line_ids(
    session: Session,
    line_ids: Iterable[str],
    *,
    lock: bool = False,
) -> set[str]:
    normalized = {line_id for line_id in line_ids if line_id}
    if not normalized:
        return set()
    statement = select(ShipmentWorklistRowRecord).where(
        ShipmentWorklistRowRecord.copied_from_row_id.is_(None)
    )
    if lock:
        statement = statement.with_for_update()
    existing: set[str] = set()
    for row in session.scalars(statement).all():
        direct = str(row.source_purchase_order_line_id or "").strip()
        if direct:
            existing.add(direct)
            continue
        snapshot_ids = _snapshot_line_ids(row.snapshot)
        if len(snapshot_ids) == 1:
            existing.add(snapshot_ids[0])
    return existing.intersection(normalized)


def _snapshot_line_ids(snapshot: Any) -> list[str]:
    if not isinstance(snapshot, dict):
        return []
    values: list[Any] = []
    explicit = snapshot.get("line_ids")
    if isinstance(explicit, list):
        values.extend(explicit)
    source_line_id = snapshot.get("source_purchase_order_line_id") or snapshot.get("purchase_order_line_id")
    if source_line_id:
        values.append(source_line_id)
    lines = snapshot.get("lines")
    if isinstance(lines, list):
        for line in lines:
            if isinstance(line, dict):
                values.append(
                    line.get("source_purchase_order_line_id")
                    or line.get("purchase_order_line_id")
                    or line.get("line_id")
                    or line.get("lineId")
                    or line.get("id")
                )
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _worklist_group_rows(
    session: Session,
    group_id: str,
    *,
    for_update: bool = False,
) -> list[ShipmentWorklistRowRecord]:
    statement = select(ShipmentWorklistRowRecord).where(_worklist_group_filter(group_id))
    if for_update:
        statement = statement.with_for_update()
    return session.scalars(statement).all()


def _worklist_group_id(row: ShipmentWorklistRowRecord) -> str:
    order_no = str(row.order_no or "").strip()
    if order_no:
        return f"order:{order_no}"
    purchase_order_id = str(row.purchase_order_id or "").strip()
    if purchase_order_id:
        return f"po:{purchase_order_id}"
    return f"row:{row.id}"


def _payload_group_id(group_id: str | None, purchase_order_id: str | None) -> str:
    value = (group_id or "").strip()
    if value:
        return value
    legacy = (purchase_order_id or "").strip()
    if legacy:
        return legacy if ":" in legacy else f"po:{legacy}"
    raise WorklistFlowValidationError("请选择要操作的配货 ORDER NO 分组")


def _worklist_row_matches_group(row: ShipmentWorklistRowRecord, group_id: str) -> bool:
    normalized = group_id.strip()
    if normalized.startswith("order:"):
        return str(row.order_no or "").strip() == normalized.removeprefix("order:")
    if normalized.startswith("po:"):
        return str(row.purchase_order_id or "").strip() == normalized.removeprefix("po:")
    return _worklist_group_id(row) == normalized or str(row.purchase_order_id or "").strip() == normalized


def _worklist_group_filter(group_id: str):
    normalized = group_id.strip()
    if normalized.startswith("order:"):
        return ShipmentWorklistRowRecord.order_no == normalized.removeprefix("order:")
    if normalized.startswith("po:"):
        return ShipmentWorklistRowRecord.purchase_order_id == normalized.removeprefix("po:")
    if normalized.startswith("row:"):
        return ShipmentWorklistRowRecord.id == normalized.removeprefix("row:")
    return or_(
        ShipmentWorklistRowRecord.purchase_order_id == normalized,
        ShipmentWorklistRowRecord.id == normalized,
    )


def _selection_group_ids(group_ids: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for group_id in group_ids:
        value = str(group_id or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


def _selection_row_group_id(row: ShipmentWorklistRowRecord, group_ids: list[str]) -> str | None:
    for group_id in group_ids:
        if _worklist_row_matches_group(row, group_id):
            return group_id
    return None


def _group_entered_at(rows: list[ShipmentWorklistRowRecord]) -> str:
    return min((row.created_at for row in rows if row.created_at), default=_now())


def _ensure_worklist_group_order_records(
    session: Session,
    grouped: dict[str, list[ShipmentWorklistRowRecord]],
) -> dict[str, ShipmentWorklistGroupOrderRecord]:
    if not grouped:
        return {}
    existing = {
        record.group_id: record
        for record in session.scalars(
            select(ShipmentWorklistGroupOrderRecord).where(
                ShipmentWorklistGroupOrderRecord.group_id.in_(grouped.keys())
            )
        ).all()
    }
    now = _now()
    for group_id, rows in grouped.items():
        if group_id in existing:
            continue
        record = ShipmentWorklistGroupOrderRecord(
            group_id=group_id,
            entered_at=_group_entered_at(rows),
            pinned_at=None,
            pinned_by_account_id=None,
            updated_at=now,
        )
        session.add(record)
        existing[group_id] = record
    session.flush()
    return existing


def _worklist_group_order_records(
    session: Session,
    grouped: dict[str, list[ShipmentWorklistRowRecord]],
) -> dict[str, ShipmentWorklistGroupOrderRecord]:
    if not grouped:
        return {}
    existing = {
        record.group_id: record
        for record in session.scalars(
            select(ShipmentWorklistGroupOrderRecord).where(
                ShipmentWorklistGroupOrderRecord.group_id.in_(grouped.keys())
            )
        ).all()
    }
    now = _now()
    for group_id, rows in grouped.items():
        if group_id not in existing:
            existing[group_id] = ShipmentWorklistGroupOrderRecord(
                group_id=group_id,
                entered_at=_group_entered_at(rows),
                pinned_at=None,
                pinned_by_account_id=None,
                updated_at=now,
            )
    return existing


def _delete_worklist_group_order_if_empty(session: Session, group_id: str) -> None:
    session.flush()
    remaining = session.scalar(
        select(func.count()).select_from(ShipmentWorklistRowRecord).where(_worklist_group_filter(group_id))
    ) or 0
    if remaining:
        return
    record = session.get(ShipmentWorklistGroupOrderRecord, group_id)
    if record is not None:
        session.delete(record)


def _manual_row_customer(
    session: Session,
    *,
    order_no: str,
    customer_id: str | None,
    muledger_customer_id: str | None,
) -> Customer:
    normalized_customer_id = (customer_id or "").strip()
    normalized_muledger_customer_id = (muledger_customer_id or "").strip()
    if not normalized_customer_id or not normalized_muledger_customer_id:
        raise WorklistFlowValidationError("请先按 ORDER NO 匹配客户，匹配成功后再新增手工配货行")
    customer = session.get(Customer, normalized_customer_id)
    if customer is None or not customer.is_active:
        raise WorklistFlowValidationError("匹配到的客户不存在或已停用，请重新按 ORDER NO 匹配客户")
    if customer.muledger_customer_id != normalized_muledger_customer_id:
        raise WorklistFlowValidationError("客户唯一编码与本地客户不一致，请重新按 ORDER NO 匹配客户")
    return customer


def _infer_customer_id_for_order_no(session: Session, order_no: str) -> str | None:
    normalized = order_no.strip()
    if not normalized:
        return None
    for row in session.scalars(
        select(ShipmentWorklistRowRecord)
        .where(ShipmentWorklistRowRecord.order_no == normalized)
        .order_by(ShipmentWorklistRowRecord.created_at.desc(), ShipmentWorklistRowRecord.id.desc())
    ).all():
        if row.customer_id:
            return row.customer_id
    for order in session.scalars(
        select(PurchaseOrderRecord)
        .where(PurchaseOrderRecord.purchase_order_no == normalized)
        .order_by(PurchaseOrderRecord.id.desc())
    ).all():
        if order.customer_id:
            return order.customer_id
    for order in session.scalars(select(PurchaseOrderRecord)).all():
        snapshot = order.snapshot if isinstance(order.snapshot, dict) else {}
        if str(snapshot.get("order_no") or "").strip() == normalized and order.customer_id:
            return order.customer_id
    return None


def _customer_display_name(customer: Customer) -> str:
    return str(customer.short_name or customer.legal_name or customer.customer_code or customer.id)


def _next_manual_sequence(session: Session, order_no: str) -> int:
    current = session.scalar(
        select(func.max(ShipmentWorklistRowRecord.manual_sequence)).where(
            ShipmentWorklistRowRecord.order_no == order_no,
            ShipmentWorklistRowRecord.source_kind == WORKLIST_SOURCE_MANUAL,
        )
    )
    return int(current or 0) + 1


def _manual_decimal(*values: Decimal | None) -> Decimal:
    for value in values:
        if value is not None:
            return _decimal(value)
    return Decimal("0")


def _manual_non_negative_decimal(label: str, *values: Decimal | None) -> Decimal:
    value = _manual_decimal(*values)
    if value < 0:
        raise WorklistFlowValidationError(f"{label}不能小于 0")
    return value


def _candidate_output(context: _GeneratedLineContext) -> WorklistImportCandidateOutput:
    snapshot = _snapshot(context.line)
    return WorklistImportCandidateOutput(
        purchase_order_line_id=context.line.id,
        purchase_order_id=context.order.id,
        purchase_order_no=context.order.purchase_order_no,
        order_no=_order_no(context.line, context.order),
        factory=_factory_name(context.line, context.batch),
        product_category=_product_category(snapshot),
        product_name=_product_name(context.line),
        item_no=context.line.item_no,
        quantity=str(_quantity4(context.line.quantity)),
        unit=context.line.unit,
    )


def _record_from_context(context: _GeneratedLineContext, *, now: str) -> ShipmentWorklistRowRecord:
    snapshot = _snapshot(context.line)
    metrics = _metrics_for_quantity(context.line.quantity, snapshot)
    source_snapshot = _source_snapshot(context, metrics=metrics)
    source_pi_sequence = source_pi_sequence_for_purchase_line(context.line)
    return ShipmentWorklistRowRecord(
        id=new_compact_id("shipment-worklist"),
        source_kind=WORKLIST_SOURCE_ATTACHMENT,
        manual_sequence=None,
        source_attachment_batch_id=context.batch.id,
        source_attachment_file_id=context.file_record.id,
        purchase_order_id=context.order.id,
        source_purchase_order_line_id=context.line.id,
        source_pi_line_id=context.line.source_pi_line_id or context.file_line.source_pi_line_id,
        source_pi_sequence=source_pi_sequence,
        customer_id=context.order.customer_id,
        product_id=context.line.product_id,
        order_no=_order_no(context.line, context.order),
        factory=_factory_name(context.line, context.batch),
        product_category=_product_category(snapshot),
        product_name=_product_name(context.line),
        estimated_packages=metrics.packages,
        estimated_volume=metrics.cbm,
        estimated_gross_weight=metrics.gross_weight,
        estimated_net_weight=metrics.net_weight,
        shipment_quantity=_quantity4(context.line.quantity),
        pi_quantity=_quantity4(context.line.quantity),
        actual_quantity=_quantity4(context.line.quantity),
        actual_quantity_overridden=False,
        unit=context.line.unit,
        actual_packages=metrics.packages,
        actual_packages_overridden=False,
        actual_gross_weight=metrics.gross_weight,
        actual_gross_weight_overridden=False,
        actual_net_weight=metrics.net_weight,
        actual_net_weight_overridden=False,
        actual_volume=metrics.cbm,
        actual_volume_overridden=False,
        status=WorklistStatus.PENDING.value,
        force_completed=False,
        force_completed_by_account_id=None,
        force_completed_at=None,
        copied_from_row_id=None,
        row_version=1,
        packing_list=None,
        remarks=None,
        created_at=now,
        updated_at=now,
        snapshot=source_snapshot,
    )


def _matching_worklist_rows(
    session: Session,
    *,
    query: str | None,
    statuses: list[str],
    strict_remaining: bool = True,
) -> list[ShipmentWorklistRowRecord]:
    statement = select(ShipmentWorklistRowRecord).order_by(
        ShipmentWorklistRowRecord.created_at.desc(),
        ShipmentWorklistRowRecord.id.desc(),
    )
    normalized_query = (query or "").strip()
    if normalized_query:
        like = f"%{normalized_query}%"
        statement = statement.where(
            or_(
                ShipmentWorklistRowRecord.order_no.like(like),
                ShipmentWorklistRowRecord.factory.like(like),
                ShipmentWorklistRowRecord.product_category.like(like),
                ShipmentWorklistRowRecord.product_name.like(like),
            )
        )
    rows = session.scalars(statement).all()
    if not statuses:
        return rows
    outputs = _row_outputs(session, rows, include_snapshot=False, strict_remaining=strict_remaining)
    allowed = set(statuses)
    allowed_ids = {row.row_id for row in outputs if row.status in allowed}
    return [row for row in rows if row.id in allowed_ids]


def _row_outputs(
    session: Session,
    rows: list[ShipmentWorklistRowRecord],
    *,
    include_snapshot: bool = True,
    strict_remaining: bool = True,
) -> list[WorklistRowOutput]:
    return [
        entry.output(include_snapshot=include_snapshot, strict=strict_remaining)
        for entry in worklist_row_inputs(session, rows)
    ]


@dataclass
class WorklistRowInput:
    row: ShipmentWorklistRowRecord
    usage: WorklistUsageTotals
    source_line: PurchaseOrderLineRecord | None
    product_facts: WorklistProductFacts
    purchase_contract_no: str

    def output(self, *, include_snapshot=False, strict=False, remaining=None) -> WorklistRowOutput:
        return _row_output(
            self.row,
            self.usage,
            source_line=self.source_line,
            product_facts=self.product_facts,
            purchase_contract_no=self.purchase_contract_no,
            include_snapshot=include_snapshot,
            strict_remaining=strict,
            remaining=remaining,
        )


def worklist_row_inputs(
    session: Session, rows: list[ShipmentWorklistRowRecord], *, line_options=()
) -> list[WorklistRowInput]:
    aggregates = _allocation_aggregates(session, [row.id for row in rows])
    source_line_ids = {row.source_purchase_order_line_id for row in rows if row.source_purchase_order_line_id}
    source_lines = {
        line.id: line
        for line in (
            session.scalars(
                select(PurchaseOrderLineRecord).options(*line_options).where(PurchaseOrderLineRecord.id.in_(source_line_ids))
            ).all()
            if source_line_ids
            else []
        )
    }
    product_ids = {row.product_id for row in rows if row.product_id}
    products = {
        product.id: product
        for product in (
            session.scalars(
                select(Product)
                .options(load_only(Product.id, Product.english_name, Product.chinese_name))
                .where(Product.id.in_(product_ids))
            ).all()
            if product_ids
            else []
        )
    }
    product_overrides = {
        override.product_id: override
        for override in (
            session.scalars(
                select(ProductOverride)
                .options(
                    load_only(
                        ProductOverride.product_id, ProductOverride.display_name, ProductOverride.chinese_name
                    )
                )
                .where(ProductOverride.product_id.in_(product_ids))
            ).all()
            if product_ids
            else []
        )
    }
    order_ids = {
        source_line.purchase_order_id
        for source_line in source_lines.values()
        if source_line.purchase_order_id
    }
    orders = {
        order.id: order
        for order in (
            session.scalars(
                select(PurchaseOrderRecord)
                .options(load_only(PurchaseOrderRecord.id, PurchaseOrderRecord.source_pi_id))
                .where(PurchaseOrderRecord.id.in_(order_ids))
            ).all()
            if order_ids
            else []
        )
    }
    source_pi_ids = {order.source_pi_id for order in orders.values() if order.source_pi_id}
    pi = BusinessPiRecord
    contract_numbers = (
        {
            pi_id: contract_no_from_values(*values)
            for pi_id, *values in session.execute(
                select(
                    pi.id,
                    pi.purchase_contract_no,
                    pi.pi_payload["purchase_contract_no"],
                    pi.pi_payload["purchaseContractNo"],
                    pi.snapshot["purchase_contract_no"],
                    pi.snapshot["purchaseContractNo"],
                ).where(pi.id.in_(source_pi_ids))
            )
        }
        if source_pi_ids
        else {}
    )
    inputs = []
    for row in rows:
        line = source_lines.get(row.source_purchase_order_line_id or "")
        order = orders.get(line.purchase_order_id) if line else None
        frozen = (
            frozen_purchase_contract_no(line)
            if line
            else _snapshot_text(row.snapshot or {}, "purchase_contract_no", "purchaseContractNo")
        )
        facts = resolve_worklist_product_facts(
            row_snapshot=row.snapshot,
            source_line=line,
            product=products.get(row.product_id),
            product_override=product_overrides.get(row.product_id),
        )
        inputs.append(
            WorklistRowInput(
                row,
                aggregates.get(row.id, WorklistUsageTotals()),
                line,
                facts,
                frozen or (contract_numbers.get(order.source_pi_id, "") if order else ""),
            )
        )
    return inputs


def worklist_row_outputs_for_records(
    session: Session,
    rows: list[ShipmentWorklistRowRecord],
    *,
    include_snapshot: bool = True,
    strict_remaining: bool = False,
) -> list[WorklistRowOutput]:
    """Expose the worklist's authoritative remaining-value calculation to sibling modules."""
    return _row_outputs(
        session,
        rows,
        include_snapshot=include_snapshot,
        strict_remaining=strict_remaining,
    )


def worklist_rows_for_group(
    session: Session,
    group_id: str,
) -> list[ShipmentWorklistRowRecord]:
    """Expose the worklist's canonical parent-group identity to sibling modules."""
    return _worklist_group_rows(session, group_id)


def worklist_group_filter(group_id: str):
    """Return the canonical SQL filter for a persisted worklist parent identity."""
    return _worklist_group_filter(group_id)


def worklist_row_matches_group(row: ShipmentWorklistRowRecord, group_id: str) -> bool:
    """Match an in-memory row with the same identity rules as worklist pages."""
    return _worklist_row_matches_group(row, group_id)


def _row_output(
    row: ShipmentWorklistRowRecord,
    usage: WorklistUsageTotals,
    *,
    source_line: PurchaseOrderLineRecord | None = None,
    product_facts: WorklistProductFacts | None = None,
    purchase_contract_no: str = "",
    include_snapshot: bool = True,
    strict_remaining: bool = True,
    remaining: WorklistRemainingValues | None = None,
) -> WorklistRowOutput:
    remaining = remaining or remaining_values_for_row(
        row,
        usage,
        source_line=source_line,
        strict=strict_remaining,
    )
    snapshot = row.snapshot or {}
    commercial = worklist_commercial_snapshot(row, source_line)
    purchase_unit_price = _snapshot_decimal_or_none(commercial, "purchase_unit_price")
    sales_unit_price = _snapshot_decimal_or_none(commercial, "sales_unit_price")
    factors = _row_calculation_factors(snapshot, source_line=source_line)
    return WorklistRowOutput(
        row_id=row.id,
        share_origin=getattr(row,"share_origin",None),
        specification=snapshot.get("specification") if isinstance(snapshot.get("specification"),str) else None,
        packing=snapshot.get("packing") if isinstance(snapshot.get("packing"),str) else None,
        source_kind=row.source_kind or WORKLIST_SOURCE_ATTACHMENT,
        manual_sequence=row.manual_sequence,
        source_attachment_batch_id=row.source_attachment_batch_id,
        source_attachment_file_id=row.source_attachment_file_id,
        purchase_order_id=row.purchase_order_id,
        source_purchase_order_line_id=row.source_purchase_order_line_id,
        source_pi_line_id=row.source_pi_line_id,
        customer_id=row.customer_id,
        product_id=row.product_id,
        order_no=row.order_no,
        factory=row.factory,
        product_category=row.product_category,
        product_name=(product_facts.english_name if product_facts else "") or row.product_name,
        chinese_product_name=(product_facts.chinese_name if product_facts else "") or None,
        purchase_contract_no=purchase_contract_no,
        item_no=str(snapshot.get("item_no") or (source_line.item_no if source_line else "") or ""),
        pi_quantity=str(_quantity4(row.pi_quantity)),
        actual_quantity=str(_quantity4(row.actual_quantity)),
        remaining_quantity=str(_quantity4(remaining.quantity)),
        remaining_packages=str(_quantity4(remaining.packages)),
        remaining_gross_weight=str(_quantity4(remaining.gross_weight)),
        remaining_net_weight=str(_quantity4(remaining.net_weight)),
        remaining_cbm=str(_quantity6(remaining.cbm)),
        calculation_warnings=list(remaining.warnings),
        calculation_alerts=list(remaining.alerts),
        unit=row.unit,
        purchase_unit_price=_quantity4_text(purchase_unit_price),
        sales_unit_price=_quantity4_text(sales_unit_price),
        unit_gross_weight=_quantity4_text(factors.get("outer_gross_weight")) if factors else None,
        unit_net_weight=_quantity4_text(factors.get("outer_net_weight")) if factors else None,
        unit_cbm=str(_quantity6(factors.get("outer_volume", Decimal("0")))) if factors else None,
        purchase_total=str(_money(remaining.quantity * (purchase_unit_price or Decimal("0")))),
        sales_total=str(_money(remaining.quantity * (sales_unit_price or Decimal("0")))),
        actual_packages=str(_quantity4(row.actual_packages)) if row.actual_packages is not None else None,
        actual_gross_weight=str(_quantity4(row.actual_gross_weight)),
        actual_net_weight=str(_quantity4(row.actual_net_weight)),
        actual_cbm=str(_quantity6(row.actual_volume)) if row.actual_volume is not None else None,
        actual_quantity_overridden=row.actual_quantity_overridden,
        actual_packages_overridden=row.actual_packages_overridden,
        actual_gross_weight_overridden=row.actual_gross_weight_overridden,
        actual_net_weight_overridden=row.actual_net_weight_overridden,
        actual_cbm_overridden=row.actual_volume_overridden,
        status=_derived_worklist_status(row, usage),
        force_completed=row.force_completed,
        force_completed_by_account_id=row.force_completed_by_account_id,
        force_completed_at=row.force_completed_at,
        production_completed=row.production_completed,
        inbound_operation_no=row.inbound_operation_no,
        copied_from_row_id=row.copied_from_row_id,
        row_version=row.row_version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        snapshot=document_snapshot_for(row, snapshot) if include_snapshot else {},
    )


def _derived_worklist_status(
    row: ShipmentWorklistRowRecord,
    usage: WorklistUsageTotals,
) -> str:
    if row.force_completed:
        if usage.invoiced_quantity <= 0:
            return WorklistStatus.SHIPPED.value
        return derive_worklist_status(usage.quantity, usage.quantity, usage.invoiced_quantity)
    return derive_worklist_status(
        _decimal(row.actual_quantity),
        usage.quantity,
        usage.invoiced_quantity,
    )


def _refresh_status_fields(session: Session, rows: list[ShipmentWorklistRowRecord]) -> None:
    aggregates = _allocation_aggregates(session, [row.id for row in rows])
    for row in rows:
        row.status = _derived_worklist_status(
            row,
            aggregates.get(row.id, WorklistUsageTotals()),
        )


def _allocation_aggregates(
    session: Session,
    row_ids: Iterable[str],
) -> dict[str, WorklistUsageTotals]:
    ids = {row_id for row_id in row_ids if row_id}
    if not ids:
        return {}
    statement = (
        select(ShipmentAllocationRecord, ShipmentRecord.status).options(load_only(
            ShipmentAllocationRecord.worklist_row_id, ShipmentAllocationRecord.reserved_quantity,
            ShipmentAllocationRecord.actual_cartons, ShipmentAllocationRecord.gross_weight,
            ShipmentAllocationRecord.net_weight, ShipmentAllocationRecord.cbm))
        .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
        .where(ShipmentAllocationRecord.worklist_row_id.in_(ids))
    )
    aggregates: dict[str, WorklistUsageTotals] = {}
    if session.info.get("staff"):
        # Stock totals include all operators. Only expose the numeric aggregate.
        from sqlalchemy.orm import Session as UsageSession
        with UsageSession(bind=session.connection(),join_transaction_mode="rollback_only") as usage_reader:
            records=usage_reader.execute(statement).all()
    else:
        records=session.execute(statement).all()
    for allocation, shipment_status in records:
        if not allocation.worklist_row_id:
            continue
        current = aggregates.get(allocation.worklist_row_id, WorklistUsageTotals())
        invoiced_quantity = current.invoiced_quantity
        if shipment_status == ShipmentOrderStatus.COMPLETED.value:
            invoiced_quantity += _decimal(allocation.reserved_quantity)
        aggregates[allocation.worklist_row_id] = WorklistUsageTotals(
            quantity=current.quantity + _decimal(allocation.reserved_quantity),
            packages=current.packages + _decimal(allocation.actual_cartons),
            gross_weight=current.gross_weight + _decimal(allocation.gross_weight),
            net_weight=current.net_weight + _decimal(allocation.net_weight),
            cbm=current.cbm + _decimal(allocation.cbm),
            invoiced_quantity=invoiced_quantity,
        )
    return aggregates


def _worklist_summary(rows: list[WorklistRowOutput]) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    for row in rows:
        status_counts[row.status] = status_counts.get(row.status, 0) + 1
    return {
        "row_count": len(rows),
        "packages": str(_quantity4(sum((_decimal(row.remaining_packages) for row in rows), Decimal("0")))),
        "gross_weight": str(_quantity4(sum((_decimal(row.remaining_gross_weight) for row in rows), Decimal("0")))),
        "net_weight": str(_quantity4(sum((_decimal(row.remaining_net_weight) for row in rows), Decimal("0")))),
        "cbm": str(_quantity6(sum((_decimal(row.remaining_cbm) for row in rows), Decimal("0")))),
        "status_counts": status_counts,
    }


def _calculation_warnings(outputs: Iterable[WorklistRowOutput]) -> list[str]:
    return list(dict.fromkeys(
        warning
        for output in outputs
        for warning in output.calculation_warnings
    ))


def worklist_warning_summary(outputs: Iterable[WorklistRowOutput]) -> dict[str, list[str]]:
    warnings = {}
    alerts = {}
    for row in outputs:
        warnings.update(dict.fromkeys(row.calculation_warnings))
        alerts.update(dict.fromkeys(row.calculation_alerts))
    return {"calculation_warnings": list(warnings), "calculation_alerts": list(alerts)} if warnings else {}


def _batch_created_at_map(
    session: Session,
    rows: list[ShipmentWorklistRowRecord],
) -> dict[str, str]:
    batch_ids = {row.source_attachment_batch_id for row in rows if row.source_attachment_batch_id}
    if not batch_ids:
        return {}
    return {
        batch.id: batch.created_at
        for batch in session.scalars(
            select(ContractAttachmentBatchRecord).where(ContractAttachmentBatchRecord.id.in_(batch_ids))
        ).all()
    }


def _worklist_group_sort_key(
    item: WorklistGroupSummary,
) -> tuple[int, float, int, str, float, str, str]:
    return _worklist_group_sort_key_values(
        is_pinned=item.is_pinned,
        pinned_at=item.pinned_at,
        purchase_contract_no=item.purchase_contract_no,
        entered_at=item.entered_at,
        order_no=item.order_no,
        group_id=item.group_id,
    )


def _worklist_group_sort_key_values(
    *,
    is_pinned: bool,
    pinned_at: str | None,
    purchase_contract_no: str,
    entered_at: str,
    order_no: str,
    group_id: str,
) -> tuple[int, float, int, str, float, str, str]:
    pinned = is_pinned and bool(pinned_at)
    contract_no = purchase_contract_no.strip()
    return (
        0 if pinned else 1,
        -_iso_sort_timestamp(pinned_at) if pinned else 0.0,
        0 if pinned or contract_no else 1,
        "" if pinned else _descending_text_sort_key(contract_no),
        0.0 if pinned else _iso_sort_timestamp(entered_at),
        order_no,
        group_id,
    )


def _worklist_group_sort_key_from_cursor(
    cursor: dict[str, Any],
) -> tuple[int, float, int, str, float, str, str] | None:
    if (
        not cursor.get("group_id")
        or cursor.get("sort_bucket") is None
        or cursor.get("contract_empty") is None
    ):
        return None
    return (
        int(cursor.get("sort_bucket") or 0),
        float(cursor.get("pinned_sort") or 0),
        int(cursor.get("contract_empty") or 0),
        str(cursor.get("contract_desc") or ""),
        float(cursor.get("entered_sort") or 0),
        str(cursor.get("order_no") or ""),
        str(cursor.get("group_id") or ""),
    )


def _worklist_group_cursor(item: WorklistGroupSummary) -> dict[str, Any]:
    sort_key = _worklist_group_sort_key(item)
    return {
        "sort_bucket": sort_key[0],
        "pinned_sort": sort_key[1],
        "contract_empty": sort_key[2],
        "contract_desc": sort_key[3],
        "entered_sort": sort_key[4],
        "order_no": item.order_no,
        "group_id": item.group_id,
        "purchase_order_id": item.purchase_order_id,
    }


def _iso_sort_timestamp(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _descending_text_sort_key(value: str) -> str:
    normalized = value.strip().casefold().encode("utf-8")
    return bytes([*(255 - byte for byte in normalized), 255]).hex()


def _group_summary(
    *,
    group_id: str,
    rows: list[ShipmentWorklistRowRecord],
    outputs_by_id: dict[str, WorklistRowOutput],
    batch_created_at: dict[str, str],
    order_record: ShipmentWorklistGroupOrderRecord,
) -> WorklistGroupSummary:
    outputs = [outputs_by_id[row.id] for row in rows if row.id in outputs_by_id]
    first_attachment_generated_at = min(
        (
            batch_created_at.get(row.source_attachment_batch_id)
            or row.created_at
            for row in rows
        ),
        default="",
    )
    status_counts: dict[str, int] = {}
    for output in outputs:
        status_counts[output.status] = status_counts.get(output.status, 0) + 1
    order_no = next((row.order_no for row in rows if row.order_no), group_id)
    purchase_order_id = next((row.purchase_order_id for row in rows if row.purchase_order_id), None)
    purchase_contract_nos = list(
        dict.fromkeys(
            output.purchase_contract_no.strip()
            for output in outputs
            if output.purchase_contract_no.strip()
        )
    )
    selectable_count = sum(1 for output in outputs if _worklist_output_selectable(output))
    return WorklistGroupSummary(
        group_id=group_id,
        purchase_order_id=purchase_order_id,
        order_no=order_no,
        purchase_contract_no=" / ".join(purchase_contract_nos),
        first_attachment_generated_at=first_attachment_generated_at,
        entered_at=order_record.entered_at,
        pinned_at=order_record.pinned_at,
        is_pinned=bool(order_record.pinned_at),
        child_count=len(outputs),
        selectable_count=selectable_count,
        completed=selectable_count == 0,
        production_completed=all(output.production_completed for output in outputs),
        remaining_packages=str(_quantity4(sum((_decimal(output.remaining_packages) for output in outputs), Decimal("0")))),
        remaining_gross_weight=str(
            _quantity4(sum((_decimal(output.remaining_gross_weight) for output in outputs), Decimal("0")))
        ),
        remaining_net_weight=str(
            _quantity4(sum((_decimal(output.remaining_net_weight) for output in outputs), Decimal("0")))
        ),
        remaining_cbm=str(_quantity6(sum((_decimal(output.remaining_cbm) for output in outputs), Decimal("0")))),
        purchase_total=str(_money(sum((_decimal(output.purchase_total) for output in outputs), Decimal("0")))),
        sales_total=str(_money(sum((_decimal(output.sales_total) for output in outputs), Decimal("0")))),
        status_counts=status_counts,
        calculation_warnings=_calculation_warnings(outputs),
    )


def _worklist_output_selectable(output: WorklistRowOutput) -> bool:
    return (
        not output.force_completed
        and _decimal(output.remaining_quantity) > 0
        and _decimal(output.remaining_packages) > 0
        and output.status not in {WorklistStatus.SHIPPED.value, WorklistStatus.INVOICED.value}
    )


def worklist_status_scoped_outputs(
    outputs: list[WorklistRowOutput],
    statuses: Iterable[str],
) -> list[WorklistRowOutput]:
    allowed = {status for status in statuses if status}
    if not allowed:
        return outputs
    completed_group_filter = (
        WorklistStatus.SHIPPED.value in allowed
        and bool(outputs)
        and not any(_worklist_output_selectable(output) for output in outputs)
    )
    if completed_group_filter:
        return outputs
    return [output for output in outputs if output.status in allowed]


def _sort_worklist_child_rows(
    session: Session,
    rows: list[ShipmentWorklistRowRecord],
) -> list[ShipmentWorklistRowRecord]:
    rows_by_id = {row.id: row for row in rows}

    def sort_key(row: ShipmentWorklistRowRecord) -> tuple[int, str, int, str, str]:
        sequence = row.source_pi_sequence
        source_row_id = row.copied_from_row_id or row.id
        if not sequence and row.source_kind in (WORKLIST_SOURCE_MANUAL, "shared"):
            sequence = MANUAL_SEQUENCE_BASE + (row.manual_sequence or 0)
        if not sequence and row.copied_from_row_id:
            source = rows_by_id.get(row.copied_from_row_id) or session.get(
                ShipmentWorklistRowRecord,
                row.copied_from_row_id,
            )
            sequence = source.source_pi_sequence if source else None
        if not sequence:
            raise WorklistFlowConflictError(
                f"ORDER NO {row.order_no} 的配货行缺少 PI 行序号，请先执行配货来源身份回填"
            )
        copy_rank = 1 if row.copied_from_row_id else 0
        return (sequence, source_row_id, copy_rank, row.created_at, row.id)

    return sorted(rows, key=sort_key)


def remaining_values_for_row(
    row: ShipmentWorklistRowRecord,
    usage: WorklistUsageTotals,
    *,
    source_line: PurchaseOrderLineRecord | None = None,
    strict: bool = True,
) -> WorklistRemainingValues:
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    quantity = _decimal(row.actual_quantity) - usage.quantity
    warnings: list[str] = []
    if quantity < 0:
        warning = f"{row.order_no} {row.product_name or row.id} 的剩余数量小于 0，请检查配货和出货数据"
        if strict:
            raise WorklistFlowConflictError(warning)
        warnings.append(warning)
    if row.force_completed and quantity > 0:
        quantity = Decimal(0)
    available_quantity = max(Decimal(0), quantity)
    factors = _row_calculation_factors(snapshot, source_line=source_line)
    # Residual metrics are estimates of remaining stock; shipment measurements
    # can use a different packing basis from these original estimates.
    ratio = available_quantity / _decimal(row.actual_quantity) if row.actual_quantity > 0 else Decimal(0)
    metrics = {
        "packages": max(Decimal(0), _decimal(row.actual_packages) * ratio).to_integral_value(rounding=ROUND_CEILING),
        "gross_weight": max(Decimal(0), _decimal(row.actual_gross_weight) * ratio),
        "net_weight": max(Decimal(0), _decimal(row.actual_net_weight) * ratio),
        "cbm": max(Decimal(0), _decimal(row.actual_volume) * ratio),
    }
    has_factors = _has_usable_carton_factors(factors)
    remaining_packages = _decimal(row.actual_packages) - usage.packages
    if has_factors:
        linked = calculate_carton_metrics(
            quantity=available_quantity, conversion_value=factors["outer_capacity"],
            package_override=remaining_packages if row.actual_packages_overridden and remaining_packages >= 0 and available_quantity > 0 else None,
            gross_per_package=factors["outer_gross_weight"], net_per_package=factors["outer_net_weight"],
            cbm_per_package=factors["outer_volume"],
        )
        metrics = {key: getattr(linked, key) for key in metrics}
    overrides = (
        ("packages", "actual_packages", "actual_packages_overridden", "外箱数"),
        ("gross_weight", "actual_gross_weight", "actual_gross_weight_overridden", "毛重"),
        ("net_weight", "actual_net_weight", "actual_net_weight_overridden", "净重"),
        ("cbm", "actual_volume", "actual_volume_overridden", "体积"),
    )
    estimated_fields = []
    valid_overrides = {field: False for field in metrics}
    for field, total_field, override_field, label in overrides:
        if available_quantity == 0:
            metrics[field] = Decimal(0)
            continue
        overridden = getattr(row, override_field)
        residual = _decimal(getattr(row, total_field)) - getattr(usage, field)
        if overridden and residual >= 0:
            metrics[field] = residual
            valid_overrides[field] = True
        elif not has_factors or overridden:
            estimated_fields.append(label)
    alerts = tuple(warnings)
    if estimated_fields:
        warnings.append(f"{row.order_no} {row.product_name or row.id} 的剩余{'、'.join(estimated_fields)}为估算值，请核对实际出货指标")
    return WorklistRemainingValues(
        quantity=_quantity4(quantity),
        packages=_quantity4(metrics["packages"]),
        gross_weight=_quantity4(metrics["gross_weight"]),
        net_weight=_quantity4(metrics["net_weight"]),
        cbm=_quantity6(metrics["cbm"]),
        uses_overrides=any(valid_overrides.values()),
        packages_overridden=valid_overrides["packages"],
        gross_weight_overridden=valid_overrides["gross_weight"],
        net_weight_overridden=valid_overrides["net_weight"],
        cbm_overridden=valid_overrides["cbm"],
        warnings=tuple(warnings),
        alerts=alerts,
    )


def _get_row_for_update(session: Session, row_id: str, expected_version: int) -> ShipmentWorklistRowRecord:
    row = session.scalar(select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id == row_id)
        .with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise WorklistFlowNotFoundError(f"配货池行不存在：{row_id}")
    if row.row_version != expected_version:
        raise WorklistFlowConflictError("这行已被其他页面修改，请刷新后再操作")
    return row


def _source_purchase_line(session: Session, row: ShipmentWorklistRowRecord) -> PurchaseOrderLineRecord:
    if not row.source_purchase_order_line_id:
        raise WorklistFlowValidationError("这行没有关联采购明细，不能恢复来源默认")
    source = session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id)
    if source is None:
        raise WorklistFlowValidationError("来源采购明细已不存在，不能恢复来源默认")
    return source


def _optional_source_purchase_line(session: Session, row: ShipmentWorklistRowRecord) -> PurchaseOrderLineRecord | None:
    if not row.source_purchase_order_line_id:
        return None
    return session.get(PurchaseOrderLineRecord, row.source_purchase_order_line_id)


def _recalculate_unlocked_metrics(
    row: ShipmentWorklistRowRecord,
    *,
    source_line: PurchaseOrderLineRecord | None = None,
) -> None:
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    factors = _row_calculation_factors(snapshot, source_line=source_line)
    if not _has_usable_carton_factors(factors):
        return
    metrics = calculate_carton_metrics(
        quantity=_decimal(row.actual_quantity),
        conversion_value=factors["outer_capacity"],
        package_override=_decimal(row.actual_packages) if row.actual_packages_overridden else None,
        gross_per_package=factors["outer_gross_weight"],
        net_per_package=factors["outer_net_weight"],
        cbm_per_package=factors["outer_volume"],
        gross_weight_override=_decimal(row.actual_gross_weight) if row.actual_gross_weight_overridden else None,
        net_weight_override=_decimal(row.actual_net_weight) if row.actual_net_weight_overridden else None,
        cbm_override=_decimal(row.actual_volume) if row.actual_volume_overridden else None,
    )
    if not row.actual_packages_overridden:
        row.actual_packages = metrics.packages
    if not row.actual_gross_weight_overridden:
        row.actual_gross_weight = metrics.gross_weight
    if not row.actual_net_weight_overridden:
        row.actual_net_weight = metrics.net_weight
    if not row.actual_volume_overridden:
        row.actual_volume = metrics.cbm


NO_REMAINDER_WAITING_MESSAGE = "本行数量已全部分配，出货单正在等待发票，没有可结清的剩余配货"


def _fully_reserved_waiting_rows(
    session: Session,
    row_ids: set[str],
) -> set[str]:
    if not row_ids:
        return set()
    return {
        row_id
        for row_id in session.connection().scalars(
            select(ShipmentAllocationRecord.worklist_row_id)
            .join(ShipmentRecord, ShipmentRecord.id == ShipmentAllocationRecord.shipment_id)
            .join(ShipmentWorklistRowRecord, ShipmentWorklistRowRecord.id == ShipmentAllocationRecord.worklist_row_id)
            .where(ShipmentAllocationRecord.worklist_row_id.in_(row_ids))
            .group_by(ShipmentAllocationRecord.worklist_row_id)
            .having(
                func.max(case((ShipmentRecord.status == ShipmentOrderStatus.WAITING_INVOICE.value, 1), else_=0)) == 1,
                func.sum(ShipmentAllocationRecord.reserved_quantity) >= func.max(ShipmentWorklistRowRecord.actual_quantity),
            )
        ).all()
        if row_id
    }


def _worklist_batch_row_label(
    row: ShipmentWorklistRowRecord,
    output: WorklistRowOutput | None,
) -> str:
    item_label = (
        (output.chinese_product_name if output else None)
        or (output.item_no if output else None)
        or (output.product_name if output else None)
        or row.id
    )
    return f"ORDER NO {row.order_no} / {item_label}"


def _persist_worklist_audit(
    session: Session,
    *,
    action: str,
    row: ShipmentWorklistRowRecord,
    actor_account_id: str | None,
    before: dict[str, Any],
    now: str,
) -> None:
    event = record_audit_event(
        AuditEventInput(
            actor_account_id=actor_account_id,
            action=action,
            object_type="shipment_worklist_row",
            object_id=row.id,
            before=before,
            after=_row_audit_snapshot(row),
            metadata={
                "order_no": row.order_no,
                "source_purchase_order_line_id": row.source_purchase_order_line_id,
            },
        ),
        now=now,
    )
    persist_audit_event(session, event, record_id=new_compact_id("audit"))


def _row_audit_snapshot(row: ShipmentWorklistRowRecord) -> dict[str, Any]:
    return {
        **workflow_snapshot(row),
        "row_id": row.id,
        "force_completed": row.force_completed,
        "force_completed_by_account_id": row.force_completed_by_account_id,
        "force_completed_at": row.force_completed_at,
        "production_completed": row.production_completed,
        "inbound_operation_no": row.inbound_operation_no,
        "row_version": row.row_version,
        "status": row.status,
    }


def _source_snapshot(context: _GeneratedLineContext, *, metrics) -> dict[str, Any]:
    line_snapshot = _snapshot(context.line)
    factors = _calculation_factors(line_snapshot)
    source_pi_sequence = source_pi_sequence_for_purchase_line(context.line) or 0
    return {
        "source": "contract_attachment_file_line",
        "attachment_file_line_id": context.file_line.id,
        "source_attachment_file_id": context.file_record.id,
        "source_attachment_batch_id": context.batch.id,
        "purchase_order_id": context.order.id,
        "purchase_order_no": context.order.purchase_order_no,
        "source_purchase_order_line_id": context.line.id,
        "source_pi_id": context.order.source_pi_id,
        "source_pi_line_id": context.line.source_pi_line_id or context.file_line.source_pi_line_id,
        "source_pi_sequence": source_pi_sequence,
        "customer_id": context.order.customer_id,
        **inherited_customer_fields(line_snapshot, fallback_name=context.order.customer_name),
        "item_no": context.line.item_no,
        "order_no": _order_no(context.line, context.order),
        "factory": _factory_name(context.line, context.batch),
        "product_category": _product_category(line_snapshot),
        "product_name": _product_name(context.line),
        "packing": context.line.packing,
        "quantity": str(_quantity4(context.line.quantity)),
        "unit": context.line.unit,
        "purchase_unit_price": str(_quantity4(context.line.unit_price)),
        "sales_unit_price": str(_quantity4(_snapshot_price_decimal(line_snapshot, *SALES_UNIT_PRICE_KEYS) or Decimal("0"))),
        "pi_price_origin": deepcopy(line_snapshot.get("pi_price_origin") or {}),
        "pi_sequence": source_pi_sequence or int(_snapshot_decimal(line_snapshot, "pi_sequence")),
        "calculation_factors": {key: str(value) for key, value in factors.items()},
        "initial_metrics": {
            "packages": str(metrics.packages),
            "gross_weight": str(metrics.gross_weight),
            "net_weight": str(metrics.net_weight),
            "cbm": str(metrics.cbm),
        },
        "purchase_order_line_snapshot": line_snapshot,
        "purchase_order_snapshot": context.order.snapshot or {},
    }


def _metrics_for_quantity(quantity: Decimal, snapshot: dict[str, Any]):
    factors = _calculation_factors(snapshot)
    return calculate_carton_metrics(
        quantity=_decimal(quantity),
        conversion_value=factors["outer_capacity"],
        package_override=None,
        gross_per_package=factors["outer_gross_weight"],
        net_per_package=factors["outer_net_weight"],
        cbm_per_package=factors["outer_volume"],
    )


def _calculation_factors(snapshot: dict[str, Any]) -> dict[str, Decimal]:
    return {
        "outer_capacity": _snapshot_decimal(snapshot, "outer_capacity", fallback=Decimal("1")),
        "outer_gross_weight": _snapshot_decimal(snapshot, "outer_gross_weight"),
        "outer_net_weight": _snapshot_decimal(snapshot, "outer_net_weight"),
        "outer_volume": _snapshot_decimal(snapshot, "outer_volume"),
    }


def _row_calculation_factors(
    snapshot: dict[str, Any],
    *,
    source_line: PurchaseOrderLineRecord | None = None,
) -> dict[str, Decimal]:
    factors = snapshot.get("calculation_factors")
    if isinstance(factors, dict):
        row_factors = {
            "outer_capacity": _decimal(factors.get("outer_capacity")),
            "outer_gross_weight": _decimal(factors.get("outer_gross_weight")),
            "outer_net_weight": _decimal(factors.get("outer_net_weight")),
            "outer_volume": _decimal(factors.get("outer_volume")),
        }
        if _has_usable_carton_factors(row_factors):
            return row_factors
    if source_line is not None:
        source_factors = _calculation_factors(_snapshot(source_line))
        if _has_usable_carton_factors(source_factors):
            return source_factors
    return {}


def _has_usable_carton_factors(factors: dict[str, Decimal]) -> bool:
    return _decimal(factors.get("outer_capacity")) > 0


def _snapshot(record: PurchaseOrderLineRecord) -> dict[str, Any]:
    return record.snapshot if isinstance(record.snapshot, dict) else {}


def _order_no(line: PurchaseOrderLineRecord, order: PurchaseOrderRecord) -> str:
    return _snapshot_text(_snapshot(line), "order_no") or _snapshot_text(order.snapshot or {}, "order_no") or order.purchase_order_no


def _factory_name(line: PurchaseOrderLineRecord, batch: ContractAttachmentBatchRecord) -> str:
    return _snapshot_text(_snapshot(line), "factory", "factory_name", "supplier_name") or batch.supplier_name


def _product_category(snapshot: dict[str, Any]) -> str:
    return _snapshot_text(snapshot, "product_category", "category") or "未分类"


def _product_name(line: PurchaseOrderLineRecord) -> str | None:
    snapshot = _snapshot(line)
    return _snapshot_text(snapshot, "english_product_name", "product_name") or line.product_name


def _snapshot_text(snapshot: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = snapshot.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _snapshot_decimal(snapshot: dict[str, Any], key: str, *, fallback: Decimal = Decimal("0")) -> Decimal:
    if key not in snapshot or snapshot[key] is None or str(snapshot[key]).strip() == "":
        return fallback
    return _decimal(snapshot[key])


def _non_negative_quantity4(value: Decimal, label: str) -> Decimal:
    normalized = _decimal(value)
    if normalized < 0:
        raise WorklistFlowValidationError(f"{label}不能小于 0")
    return _quantity4(normalized)


def _non_negative_quantity6(value: Decimal, label: str) -> Decimal:
    normalized = _decimal(value)
    if normalized < 0:
        raise WorklistFlowValidationError(f"{label}不能小于 0")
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


def _snapshot_quantity4_text(snapshot: dict[str, Any], key: str) -> str | None:
    value = snapshot.get(key)
    if value is None or value == "":
        return None
    return str(_quantity4(_decimal(value)))


def worklist_commercial_snapshot(
    row: ShipmentWorklistRowRecord, source_line: PurchaseOrderLineRecord | None,
) -> dict[str, Any]:
    """Resolve the same prices as the worklist, without inventing missing carton factors."""
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    purchase = _purchase_unit_price(row, source_line)
    sales = _snapshot_decimal_or_none(snapshot, "sales_unit_price")
    if sales is None:
        sales = _sales_unit_price(snapshot, source_line)
    result: dict[str, Any] = {}
    for key, value in (("purchase_unit_price", purchase), ("sales_unit_price", sales)):
        if value is not None:
            result[key] = _quantity4_text(value)
    factors: dict[str, str] = {}
    sources = [snapshot.get("calculation_factors"), snapshot.get("purchase_order_line_snapshot"),
               _snapshot(source_line) if source_line is not None else None]
    for key in ("outer_capacity", "outer_gross_weight", "outer_net_weight", "outer_volume"):
        for source in sources:
            if not isinstance(source, dict) or source.get(key) in (None, ""):
                continue
            try:
                value = Decimal(str(source[key]))
            except (ValueError, ArithmeticError):
                continue
            if value.is_finite() and value >= 0 and (key != "outer_capacity" or value > 0):
                factors[key] = str(value)
                break
    result["calculation_factors"] = factors
    return result


def _purchase_unit_price(row: ShipmentWorklistRowRecord, source_line: PurchaseOrderLineRecord | None) -> Decimal | None:
    snapshot = row.snapshot if isinstance(row.snapshot, dict) else {}
    value = _snapshot_decimal_or_none(snapshot, "purchase_unit_price")
    if value is not None:
        return value
    if source_line is not None:
        return _decimal(source_line.unit_price)
    return None


def _sales_unit_price(snapshot: dict[str, Any], source_line: PurchaseOrderLineRecord | None) -> Decimal | None:
    zero_value: Decimal | None = None
    value = _snapshot_price_decimal(snapshot, *SALES_UNIT_PRICE_KEYS)
    if value is not None and value != 0:
        return value
    if value is not None:
        zero_value = value
    nested = snapshot.get("purchase_order_line_snapshot")
    if isinstance(nested, dict):
        value = _snapshot_price_decimal(nested, *SALES_UNIT_PRICE_KEYS)
        if value is not None and value != 0:
            return value
        if value is not None and zero_value is None:
            zero_value = value
    if source_line is not None:
        value = _snapshot_price_decimal(_snapshot(source_line), *SALES_UNIT_PRICE_KEYS)
        if value is not None and value != 0:
            return value
        if value is not None and zero_value is None:
            zero_value = value
    return zero_value


def _snapshot_decimal_or_none(snapshot: dict[str, Any], *keys: str) -> Decimal | None:
    for key in keys:
        value = snapshot.get(key)
        if value is None or value == "":
            continue
        return _decimal(value)
    return None


def _snapshot_price_decimal(snapshot: dict[str, Any], *keys: str) -> Decimal | None:
    zero_value: Decimal | None = None
    for key in keys:
        value = snapshot.get(key)
        if value is None or value == "":
            continue
        parsed = _decimal(value)
        if parsed != 0:
            return parsed
        zero_value = parsed
    return zero_value


def _quantity4_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(_quantity4(value))


def _money(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _quantity4(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _quantity6(value: Decimal) -> Decimal:
    return _decimal(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def _now() -> str:
    return datetime.now(UTC).isoformat()
