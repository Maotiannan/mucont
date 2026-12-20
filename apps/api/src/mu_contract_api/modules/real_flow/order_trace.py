"""Read-only, order-local trace. Numbers locate roots; only persisted IDs join records."""

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import load_only

from mu_contract_api.modules.invoice_sync.models import InvoiceGenerationPublication as Publication
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileLineRecord as Link,
)
from mu_contract_api.modules.orders.models import (
    ContractAttachmentFileRecord as File,
)
from mu_contract_api.modules.orders.models import (
    PurchaseOrderLineRecord as Line,
)
from mu_contract_api.modules.orders.models import (
    PurchaseOrderRecord as Order,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord as Batch,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceDraftLineRecord as Draft,
)
from mu_contract_api.modules.shipments.models import (
    InvoiceOrderLabelRecord as Label,
)
from mu_contract_api.modules.shipments.models import (
    ShipmentAllocationRecord as Allocation,
)
from mu_contract_api.modules.shipments.models import (
    ShipmentRecord as Shipment,
)
from mu_contract_api.modules.shipments.models import (
    ShipmentWorklistRowRecord as Row,
)

from .models import BusinessPiRecord as Pi
from .trace_evidence import finance_identity, finance_summary, packing_references


def locate(session, query):
    term = query.strip().upper()
    if not term:
        return []

    def equal(field):
        return func.upper(func.trim(field)) == term

    pi_no = Pi.pi_payload["pi_number"].as_string()
    pis = select(Pi.id, Pi.order_no, pi_no).where(
        or_(equal(Pi.id), equal(Pi.order_no), equal(pi_no))
    )
    batches = select(Batch.id, Batch.invoice_number).where(
        or_(
            equal(Batch.invoice_number),
            Batch.id.in_(select(Draft.invoice_batch_id).where(equal(Draft.order_no))),
            Batch.id.in_(select(Label.invoice_batch_id).where(equal(Label.display_order_no))),
        )
    )
    return [
        {"kind": "pi", "id": key, "name": " · ".join(filter(None, [order, number])) or key}
        for key, order, number in session.execute(pis.order_by(Pi.id))
    ] + [
        {"kind": "invoice", "id": key, "name": number or key}
        for key, number in session.execute(batches.order_by(Batch.id))
    ]


def trace(session, *, pi_id=None, batch_id=None, authorized_reader=None):
    # Use both sides of each lineage edge. A merged attachment may have a
    # different header owner, so join its explicit purchase-line relation.
    if pi_id:
        root = session.get(Pi, pi_id, options=[load_only(Pi.order_no, Pi.pi_payload)])
        if not root:
            return None
        name = root.order_no
        stmt = (
            select(Pi, Order, Line, Row, Allocation, Shipment, Batch, Draft)
            .select_from(Pi)
            .outerjoin(Order, Order.source_pi_id == Pi.id)
            .outerjoin(Line, Line.purchase_order_id == Order.id)
            .outerjoin(
                Row,
                and_(
                    Row.source_purchase_order_line_id == Line.id,
                    or_(Row.purchase_order_id.is_(None), Row.purchase_order_id == Order.id),
                ),
            )
            .outerjoin(Allocation, Allocation.worklist_row_id == Row.id)
            .outerjoin(Shipment, Shipment.id == Allocation.shipment_id)
            .outerjoin(Batch, Batch.shipment_id == Shipment.id)
            .outerjoin(
                Draft,
                and_(
                    Draft.shipment_allocation_id == Allocation.id,
                    Draft.source_worklist_row_id == Row.id,
                    Draft.invoice_batch_id == Batch.id,
                ),
            )
            .where(Pi.id == pi_id)
        )
    else:
        root = session.get(
            Batch,
            batch_id,
            options=[
                load_only(
                    Batch.invoice_number,
                    Batch.header_snapshot,
                    Batch.working_version,
                    Batch.published_version,
                    Batch.status,
                )
            ],
        )
        if not root:
            return None
        name = root.invoice_number
        stmt = (
            select(Pi, Order, Line, Row, Allocation, Shipment, Batch, Draft)
            .select_from(Batch)
            .join(Shipment, Shipment.id == Batch.shipment_id)
            .outerjoin(Draft, Draft.invoice_batch_id == Batch.id)
            .outerjoin(
                Allocation,
                and_(
                    Allocation.id == Draft.shipment_allocation_id,
                    Allocation.shipment_id == Shipment.id,
                    Allocation.worklist_row_id == Draft.source_worklist_row_id,
                ),
            )
            .outerjoin(Row, Row.id == Allocation.worklist_row_id)
            .outerjoin(
                Line,
                and_(
                    Line.id == Row.source_purchase_order_line_id,
                    or_(
                        Row.purchase_order_id.is_(None),
                        Line.purchase_order_id == Row.purchase_order_id,
                    ),
                ),
            )
            .outerjoin(Order, Order.id == Line.purchase_order_id)
            .outerjoin(Pi, Pi.id == Order.source_pi_id)
            .where(Batch.id == batch_id)
        )
    stmt = stmt.options(
        load_only(Pi.order_no, Pi.pi_payload),
        load_only(Order.purchase_order_no),
        load_only(Line.source_pi_line_id, Line.item_no),
        load_only(
            Row.status,
            Row.snapshot,
            Row.copied_from_row_id,
            Row.source_attachment_file_id,
            Row.source_pi_line_id,
        ),
        load_only(Allocation.id),
        load_only(Shipment.shipment_no, Shipment.status),
        load_only(
            Batch.invoice_number,
            Batch.header_snapshot,
            Batch.working_version,
            Batch.published_version,
            Batch.status,
        ),
        load_only(
            Draft.customer_id,
            Draft.customer_name,
            Draft.order_no,
            Draft.snapshot,
            Draft.source_pi_line_id,
        ),
    )
    rows = session.execute(
        stmt.order_by(Pi.id, Order.id, Line.id, Row.id, Shipment.id, Draft.id)
    ).all()
    line_ids = {line.id for _, _, line, *_ in rows if line}
    files = {}
    if line_ids:
        for link, file in session.execute(
            select(Link, File)
            .options(load_only(File.document_number))
            .join(File, File.id == Link.file_id)
            .where(Link.purchase_order_line_id.in_(line_ids))
            .order_by(File.id)
        ):
            files.setdefault((link.source_pi_id, link.purchase_order_line_id), []).append(
                {
                    "id": file.id,
                    "number": file.document_number,
                    "sourceLineId": link.source_pi_line_id,
                }
            )
    batch_ids = {batch.id for *_, batch, draft in rows if batch and draft}
    publications = {}
    if batch_ids and authorized_reader is not None:
        for pub in session.scalars(
            select(Publication)
            .where(
                Publication.invoice_batch_id.in_(batch_ids),
                Publication.publication_sequence.is_not(None),
            )
            .order_by(Publication.publication_sequence.desc())
        ):
            publications.setdefault(pub.invoice_batch_id, pub)
    staff = session.info.get("staff")
    paths, groups = [], {}
    for pi, order, line, row, allocation, shipment, batch, draft in rows:
        attachments = files.get((pi.id, line.id), []) if pi and line else []
        if row and row.source_attachment_file_id:
            attachments = [f for f in attachments if f["id"] == row.source_attachment_file_id]
        if line and line.source_pi_line_id:
            attachments = [f for f in attachments if f["sourceLineId"] == line.source_pi_line_id]
        header = (batch.header_snapshot or {}) if batch else {}
        bl = header.get("bill_of_lading_copy")
        bl = bl if isinstance(bl, dict) else {}
        source_lines = {
            r.source_pi_line_id for r in (line, row, draft) if r and r.source_pi_line_id
        }
        conflicting = len(source_lines) > 1
        if conflicting:
            attachments = []
        if draft:
            group = (batch.id, draft.customer_id)
            if group not in groups:
                identity = finance_identity(batch, draft.customer_id, publications.get(batch.id))
                groups[group] = {
                    "invoiceBatchId": batch.id,
                    "billingGroupId": draft.customer_id,
                    "customer": draft.customer_name,
                    "finance": finance_summary(identity, authorized_reader=authorized_reader),
                }
            labels = header.get("order_display_numbers")
            display_order = (
                labels.get(draft.order_no.strip().upper(), draft.order_no)
                if isinstance(labels, dict)
                else draft.order_no
            )
        paths.append(
            {
                "piId": pi.id if pi else None,
                "orderNo": pi.order_no if pi else None,
                "piNumber": (pi.pi_payload or {}).get("pi_number") if pi else None,
                "purchaseId": order.id if order else None,
                "purchaseNumber": order.purchase_order_no if order else None,
                "purchaseLineId": line.id if line else None,
                "item": line.item_no if line else None,
                "attachments": attachments,
                "worklistId": row.id if row else None,
                "worklistStatus": row.status if row else None,
                "splitFrom": (row.snapshot or {}).get("split_from_row_id") if row else None,
                "copiedFrom": row.copied_from_row_id if row else None,
                "allocationId": allocation.id if allocation else None,
                "shipmentId": shipment.id if shipment else None,
                "shipmentNumber": shipment.shipment_no if shipment else None,
                "shipmentStatus": shipment.status if shipment else None,
                "invoiceBatchId": batch.id if batch and (draft or batch_id) else None,
                "invoiceNumber": batch.invoice_number if batch and (draft or batch_id) else None,
                "invoiceLineId": draft.id if draft else None,
                "billingGroupId": draft.customer_id if draft else None,
                "invoiceOrder": display_order if draft else None,
                "customer": draft.customer_name if draft else None,
                "manual": bool(
                    draft and (draft.snapshot or {}).get("invoice_customer_manual") is True
                ),
                "packing": packing_references(header, draft.customer_id, line.id)
                if draft and line and not conflicting and (not staff or staff.allows("packing"))
                else [],
                "billVersion": bl.get("versionId") if draft and bl.get("contentHash") and (not staff or staff.allows("billOfLading")) else None,
                "unresolved": bool(
                    conflicting
                    or (draft and not (pi and line and row))
                    or (row and row.source_attachment_file_id and not attachments)
                ),
            }
        )
    return {"name": name or root.id, "paths": paths, "groups": list(groups.values())}
