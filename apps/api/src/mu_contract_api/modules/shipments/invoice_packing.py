"""Resolve sales packing by explicit PI identity; procurement packing is Chinese."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord, PurchaseOrderRecord
from mu_contract_api.modules.products.catalog import get_current_product_catalog_entry
from mu_contract_api.modules.real_flow.models import BusinessPiRecord
from mu_contract_api.modules.shipments.models import (
    InvoiceDraftLineRecord,
    ShipmentWorklistRowRecord,
)


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    return None


def _pi_lines(payload: Any) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    for key in ("lines", "items"):
        if isinstance(payload.get(key), list):
            return [line for line in payload[key] if isinstance(line, dict)]
    for key in ("pi", "source_pi"):
        if isinstance(payload.get(key), dict):
            return _pi_lines(payload[key])
    return []


def _english_fields(snapshot: Any) -> str | None:
    if not isinstance(snapshot, dict):
        return None
    return next(
        (
            _text(snapshot.get(key))
            for key in ("specification_packing", "english_packing", "englishPacking")
            if _text(snapshot.get(key))
        ),
        None,
    )


def resolve_invoice_packings(
    session: Session,
    lines: Sequence[InvoiceDraftLineRecord],
) -> dict[str, str | None]:
    """Read-only projection, shared by creation, UI, refresh, confirmation and render.

    Explicit invoice edits (including clearing) survive. PI-backed rows never
    substitute a different product-library packing. Bulk-load source relations;
    cache catalog reads for manual rows by stable product ID, never item number.
    """
    row_ids = {line.source_worklist_row_id for line in lines if line.source_worklist_row_id and not (line.snapshot or {}).get("shared_source")}
    rows = (
        {
            row.id: row
            for row in session.scalars(
                select(ShipmentWorklistRowRecord).where(ShipmentWorklistRowRecord.id.in_(row_ids))
            ).all()
        }
        if row_ids
        else {}
    )
    source_ids = {
        row.source_purchase_order_line_id
        for row in rows.values()
        if row.source_purchase_order_line_id
    }
    sources = (
        {
            row.id: row
            for row in session.scalars(
                select(PurchaseOrderLineRecord).where(PurchaseOrderLineRecord.id.in_(source_ids))
            ).all()
        }
        if source_ids
        else {}
    )
    order_ids = {source.purchase_order_id for source in sources.values()}
    orders = (
        {
            row.id: row
            for row in session.scalars(
                select(PurchaseOrderRecord).where(PurchaseOrderRecord.id.in_(order_ids))
            ).all()
        }
        if order_ids
        else {}
    )
    pi_ids = {order.source_pi_id for order in orders.values() if order.source_pi_id}
    pis = (
        {
            row.id: row
            for row in session.scalars(
                select(BusinessPiRecord).where(BusinessPiRecord.id.in_(pi_ids))
            ).all()
        }
        if pi_ids
        else {}
    )
    pi_lines: dict[tuple[str, str], list[dict]] = {}
    for pi in pis.values():
        for entry in _pi_lines(pi.pi_payload):
            identity = _text(entry.get("line_id") or entry.get("lineId") or entry.get("id"))
            if identity:
                pi_lines.setdefault((pi.id, identity), []).append(entry)
    catalog: dict[str, str | None] = {}
    result = {}
    for line in lines:
        snapshot = line.snapshot if isinstance(line.snapshot, dict) else {}
        if "packing" in (snapshot.get("__edited__") or []):
            result[line.id] = line.packing
            continue
        if snapshot.get("shared_source"):
            result[line.id] = _english_fields(snapshot) or _text(snapshot.get("packing"))
            continue
        row = rows.get(line.source_worklist_row_id)
        source = sources.get(row.source_purchase_order_line_id) if row else None
        identities = {
            _text(value)
            for value in (
                line.source_pi_line_id,
                row.source_pi_line_id if row else None,
                source.source_pi_line_id if source else None,
            )
        } - {None}
        packing = None
        if identities:
            # Conflicting identities cannot select another PI's sales facts.
            if len(identities) == 1 and source and source.source_pi_line_id in identities:
                order = orders.get(source.purchase_order_id)
                pi = pis.get(order.source_pi_id) if order else None
                matches = pi_lines.get((pi.id, source.source_pi_line_id), []) if pi else []
                if len(matches) == 1:
                    packing = _english_fields(matches[0])
                packing = packing or _english_fields(source.snapshot)
            # Preserve legacy English data when explicit sales fields are absent.
            legacy = _text(line.packing)
            result[line.id] = packing or (
                legacy if legacy and not re.search(r"[\u3400-\u9fff]", legacy) else None
            )
        else:
            if line.product_id and line.product_id not in catalog:
                try:
                    catalog[line.product_id] = _text(
                        get_current_product_catalog_entry(
                            session=session, product_id=line.product_id
                        ).english_packing
                    )
                except (LookupError, ValueError):
                    catalog[line.product_id] = None
            # Deleted/unlinked products retain their last English sales snapshot.
            legacy = _text(line.packing)
            result[line.id] = (
                catalog.get(line.product_id)
                or _english_fields(snapshot)
                or (legacy if legacy and not re.search(r"[\u3400-\u9fff]", legacy) else None)
            )
    return result
