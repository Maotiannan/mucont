"""Purchase editing boundary: lock order, signed baselines and three-way merge.

No revision table or read-side writes. The signing key is shared with the
installation's auth secret, with a distinct purpose. Without a configured key,
callers can still use strict expected_version, but cannot merge stale input.
"""
import base64
import hashlib
import hmac
import json
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from mu_contract_api.core.config import get_settings
from mu_contract_api.modules.marks.service import normalize_mark_text
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.orders.schemas import (
    PurchaseOrderLinePoolRow,
    PurchaseOrderLineUpdateRequest,
)
from mu_contract_api.modules.orders.snapshot_edits import (
    PURCHASE_LINE_EDITABLE_FIELD_KEYS,
    _display_quantity,
    _mark_field_edited,
    _optional_update_text,
    _set_snapshot_text,
)
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.real_flow.pi_pricing import mark_snapshot_price_manual
from mu_contract_api.modules.shipments.models import ShipmentWorklistRowRecord
from mu_contract_api.modules.shipments.workflow_locks import lock_worklist_rows

EDITABLE_FIELDS = (
    "product_name", "chinese_product_name", "factory", "specification", "quantity",
    "purchase_unit_price", "color_detail", "product_requirement", "mark",
)
PURPOSE = b"mucont.purchase-edit.v1:"


class PurchaseEditConflict(ValueError):
    pass


def lock_purchase_orders(session: Session, order_ids: list[str]) -> None:
    """PI → worklist → purchase parent → purchase line.

PI price propagation takes shipment/batch roots before worklist. Purchase
editing never locks those roots; allocation holds worklist until commit, so
the stage check below cannot race with shipment creation.
"""
    ids = sorted(set(order_ids))
    pi_ids = session.scalars(select(PurchaseOrderRecord.source_pi_id).where(
        PurchaseOrderRecord.id.in_(ids))).all()
    session.scalars(select(BusinessPiRecord).where(BusinessPiRecord.id.in_(pi_ids))
                    .order_by(BusinessPiRecord.id).with_for_update()
                    .execution_options(populate_existing=True)).all()
    row_ids = session.scalars(select(ShipmentWorklistRowRecord.id).where(or_(
        ShipmentWorklistRowRecord.purchase_order_id.in_(ids),
        ShipmentWorklistRowRecord.source_purchase_order_line_id.in_(
            select(PurchaseOrderLineRecord.id).where(PurchaseOrderLineRecord.purchase_order_id.in_(ids))),
    ))).all()
    lock_worklist_rows(session, row_ids)
    session.scalars(select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(ids))
                    .order_by(PurchaseOrderRecord.id).with_for_update()
                    .execution_options(populate_existing=True)).all()


def lock_purchase_line(session: Session, line_id: str) -> PurchaseOrderLineRecord | None:
    order_id = session.scalar(select(PurchaseOrderLineRecord.purchase_order_id).where(
        PurchaseOrderLineRecord.id == line_id))
    if order_id is None:
        return None
    lock_purchase_orders(session, [order_id])
    return session.scalar(select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id == line_id)
                          .with_for_update().execution_options(populate_existing=True))


def _values(row: PurchaseOrderLinePoolRow) -> dict[str, str]:
    return {key: _normalize(key, (
        row.english_product_name or row.product_name if key == "product_name" else
        row.chinese_product_name or row.product_name if key == "chinese_product_name" else
        getattr(row, key)
    )) for key in EDITABLE_FIELDS}


def _normalize(key: str, value: object) -> str:
    if key in {"quantity", "purchase_unit_price"} and value is not None:
        return str(Decimal(str(value)).normalize())
    return str(value or "").strip()


def _context(line: PurchaseOrderLineRecord, order: PurchaseOrderRecord | None) -> list:
    return [line.id, line.purchase_order_id, line.source_pi_line_id, line.product_id,
            line.item_no, line.unit, line.currency, order.source_pi_id if order else None,
            order.customer_id if order else None, order.currency if order else None]


def sign_baseline(row: PurchaseOrderLinePoolRow, line: PurchaseOrderLineRecord,
                  order: PurchaseOrderRecord | None) -> str | None:
    row.edit_context = hashlib.sha256(json.dumps(_context(line, order), ensure_ascii=False,
                                               separators=(",", ":")).encode()).hexdigest()
    secret = get_settings().auth_token_secret
    if not secret:
        return None
    data = json.dumps({"version": row.row_version, "values": _values(row),
                       "context": _context(line, order)}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(data).rstrip(b"=")
    signature = hmac.new(secret.encode(), PURPOSE + encoded, hashlib.sha256).hexdigest()
    return encoded.decode() + "." + signature


def changed_fields(payload: PurchaseOrderLineUpdateRequest, *, row: PurchaseOrderLinePoolRow,
                   line: PurchaseOrderLineRecord, order: PurchaseOrderRecord) -> set[str]:
    requested = payload.model_fields_set.intersection(EDITABLE_FIELDS)
    if not payload.edit_baseline:
        if payload.expected_version is not None and payload.expected_version != line.row_version:
            raise PurchaseEditConflict("采购明细已被其他页面修改，请刷新后重试；输入已保留")
        return requested
    try:
        encoded, signature = payload.edit_baseline.rsplit(".", 1)
        secret = get_settings().auth_token_secret
        expected = hmac.new(secret.encode(), PURPOSE + encoded.encode(), hashlib.sha256).hexdigest()
        if not secret or not hmac.compare_digest(signature, expected):
            raise ValueError("signature")
        base = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        if base["context"] != _context(line, order) or base["version"] != payload.expected_version:
            raise ValueError("context")
        current = _values(row)
        changed = {key for key in requested if _normalize(key, getattr(payload, key)) != base["values"][key]}
        conflicts = sorted(key for key in changed if current[key] != base["values"][key]
                           and current[key] != _normalize(key, getattr(payload, key)))
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise PurchaseEditConflict("编辑基线失效或身份/单位/币种已变化，请刷新核对；输入已保留") from exc
    if conflicts:
        raise PurchaseEditConflict("采购明细字段已被其他页面修改：" + "、".join(conflicts) + "；输入已保留")
    return {key for key in changed if current[key] != _normalize(key, getattr(payload, key))}


def apply_purchase_edit(line: PurchaseOrderLineRecord, payload: PurchaseOrderLineUpdateRequest,
                        fields: set[str], *, resolve_mark_image) -> dict:
    """Apply only server-validated changed fields; the caller owns locks and totals."""
    snapshot = dict(line.snapshot or {})
    for field in sorted(fields & PURCHASE_LINE_EDITABLE_FIELD_KEYS):
        _mark_field_edited(snapshot, field)
    if "product_name" in fields:
        product_name = _optional_update_text(payload.product_name)
        line.product_name = product_name or None
        _set_snapshot_text(snapshot, product_name, "product_name", "english_name", "englishName")
    if "chinese_product_name" in fields:
        _set_snapshot_text(
            snapshot,
            _optional_update_text(payload.chinese_product_name),
            "chinese_name",
            "chineseName",
            "chn_name",
            "product_chinese_name",
        )
    if "factory" in fields:
        # Drop the previous identity before the owning save transaction resolves
        # the newly edited name. Historical file ownership is never transferred.
        line.factory_profile_id = None
        snapshot.pop("__factory_binding_name__", None)
        _set_snapshot_text(
            snapshot,
            _optional_update_text(payload.factory),
            "factory",
            "production_factory",
            "default_factory",
        )
    if "specification" in fields:
        specification = _optional_update_text(payload.specification)
        _set_snapshot_text(
            snapshot,
            specification,
            "chinese_specification",
            "chineseSpecification",
            "display_specification",
            "displaySpecification",
            "specification",
        )
    if "quantity" in fields and payload.quantity is not None:
        line.quantity = payload.quantity
        snapshot["quantity"] = _display_quantity(payload.quantity)
    if "purchase_unit_price" in fields and payload.purchase_unit_price is not None:
        purchase_price = payload.purchase_unit_price
        if purchase_price != line.unit_price:
            snapshot = mark_snapshot_price_manual(
                snapshot,
                kind="purchase",
                current_value=line.unit_price,
            )
        line.unit_price = purchase_price
        _set_snapshot_text(
            snapshot,
            _display_quantity(purchase_price),
            "purchaseUnitPrice",
            "purchase_unit_price",
            "default_purchase_unit_price",
            "purchasePrice",
            "purchase_price",
        )
    if "color_detail" in fields:
        _set_snapshot_text(snapshot, _optional_update_text(payload.color_detail), "colorDetail", "color_detail", "colors")
    if "product_requirement" in fields and payload.product_requirement is not None:
        snapshot["product_requirement_text"] = _optional_update_text(payload.product_requirement)
    if "mark" in fields:
        mark_text = normalize_mark_text(_optional_update_text(payload.mark))
        _set_snapshot_text(snapshot, mark_text, "mark", "mark_text", "shipping_mark")
        mark_image_path = resolve_mark_image(mark_text)
        _set_snapshot_text(
            snapshot,
            mark_image_path,
            "mark_image_path",
            "markImagePath",
            "mark_image_url",
            "markImageUrl",
        )
        ledger_defaults = snapshot.get("ledger_defaults")
        if isinstance(ledger_defaults, dict):
            snapshot["ledger_defaults"] = {
                **ledger_defaults,
                "mark": mark_text,
                "mark_image_path": mark_image_path,
                "markImagePath": mark_image_path,
                "mark_image_url": "",
                "markImageUrl": "",
            }

    return snapshot
