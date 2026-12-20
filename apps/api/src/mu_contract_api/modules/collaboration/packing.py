"""Invoice provenance and physical-box validation for explicitly selected PDs."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from sqlalchemy import select

from mu_contract_api.modules.collaboration.auth import fail
from mu_contract_api.modules.collaboration.packing_source import PackingSelection
from mu_contract_api.modules.factories.models import FactoryProfileRecord
from mu_contract_api.modules.orders.models import PurchaseOrderLineRecord
from mu_contract_api.modules.shipments.models import (
    InvoiceBatchRecord,
    InvoiceDraftLineRecord,
    ShipmentWorklistRowRecord,
)


def context(session, batch_id, customer_id, factory_id):
    batch = session.get(InvoiceBatchRecord, batch_id)
    if batch is None:
        fail(404, "not_found", "发票不存在")
    factory = session.get(FactoryProfileRecord, factory_id)
    if factory is None or factory.status != "active":
        fail(422, "validation_failed", "请选择有效且已关联的采购工厂")
    records = session.execute(
        select(InvoiceDraftLineRecord, PurchaseOrderLineRecord)
        .join(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.id == InvoiceDraftLineRecord.source_worklist_row_id,
        )
        .join(
            PurchaseOrderLineRecord,
            PurchaseOrderLineRecord.id == ShipmentWorklistRowRecord.source_purchase_order_line_id,
        )
        .where(
            InvoiceDraftLineRecord.invoice_batch_id == batch_id,
            PurchaseOrderLineRecord.factory_profile_id == factory_id,
        )
    ).all()
    result = {}
    for line, purchase in records:
        if not line.product_id or line.product_id != purchase.product_id:
            continue
        row = result.setdefault(
            purchase.id,
            {
                "productId": purchase.product_id,
                "orderNo": line.order_no,
                "productName": line.product_name,
                "unit": purchase.unit,
                "purchaseQuantity": str(purchase.quantity),
                "customerIds": set(),
                "invoiceQuantity": Decimal(0),
            },
        )
        row["customerIds"].add(line.customer_id)
        row["invoiceQuantity"] += line.quantity
    # The source gets the whole invoice scope; local preview detects boxes
    # crossing customer groups instead of hiding them as a generic 404.
    if not any(customer_id in row["customerIds"] for row in result.values()):
        fail(422, "validation_failed", "当前客户没有可核实工厂及产品归属的源采购行")
    return batch, result


def choices(session, batch_id):
    if session.get(InvoiceBatchRecord, batch_id) is None:
        fail(404, "not_found", "发票不存在")
    rows = session.execute(
        select(
            InvoiceDraftLineRecord.customer_id,
            InvoiceDraftLineRecord.customer_name,
            FactoryProfileRecord.id,
            FactoryProfileRecord.short_name,
        )
        .join(
            ShipmentWorklistRowRecord,
            ShipmentWorklistRowRecord.id == InvoiceDraftLineRecord.source_worklist_row_id,
        )
        .join(
            PurchaseOrderLineRecord,
            PurchaseOrderLineRecord.id == ShipmentWorklistRowRecord.source_purchase_order_line_id,
        )
        .join(
            FactoryProfileRecord,
            FactoryProfileRecord.id == PurchaseOrderLineRecord.factory_profile_id,
        )
        .where(
            InvoiceDraftLineRecord.invoice_batch_id == batch_id,
            FactoryProfileRecord.status == "active",
            PurchaseOrderLineRecord.product_id == InvoiceDraftLineRecord.product_id,
        )
        .distinct()
    ).all()
    return [
        {"customerId": c, "customerName": n, "factoryId": f, "factoryName": fn}
        for c, n, f, fn in rows
    ]


def number(value, *, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,14}(?:\.\d{1,6})?", value):
        fail(422, "validation_failed", "码单数量/重量/体积必须是非负十进制字符串，缺失不得当零")
    try:
        return Decimal(value)
    except InvalidOperation:
        fail(422, "validation_failed", "码单数值无效")


def validate_packing(data, provenance, customer_id, factory_id):
    if data.get("sourceKind") == "category-workbook":
        from mu_contract_api.modules.collaboration.category_workbooks import validate_category

        return validate_category(data, provenance, customer_id, factory_id)
    packing = data["packing"]
    boxes = packing.get("boxes")
    if (
        packing.get("schemaVersion") != "1.0.0"
        or packing.get("factoryId") != factory_id
        or not isinstance(boxes, list)
        or not 1 <= len(boxes) <= 200
    ):
        fail(422, "validation_failed", "码单结构或工厂不符合当前契约")
    box_ids = set()
    row_ids = set()
    totals = {"grossWeight": Decimal(0), "netWeight": Decimal(0), "volumeM3": Decimal(0)}
    quantities = defaultdict(Decimal)
    by_purchase = defaultdict(Decimal)
    blockers = []
    details = []
    for box in boxes:
        if (
            not isinstance(box, dict)
            or not isinstance(box.get("id"), str)
            or not box["id"]
            or box["id"] in box_ids
        ):
            fail(422, "validation_failed", "物理箱ID缺失或重复")
        box_ids.add(box["id"])
        measures = {key: number(box.get(key), nullable=True) for key in totals}
        for key, value in measures.items():
            if value is None:
                totals[key] = None
                blockers.append(f"箱 {box.get('label', box['id'])} 缺少 {key}")
            elif totals[key] is not None:
                totals[key] += value
        gross, net = measures["grossWeight"], measures["netWeight"]
        if gross is not None and net is not None and net > gross:
            fail(422, "validation_failed", "箱净重不能大于毛重")
        dimensions = [
            number(box.get(key), nullable=True) for key in ("lengthCm", "widthCm", "heightCm")
        ]
        if all(value is not None for value in dimensions):
            calculated = (
                dimensions[0] * dimensions[1] * dimensions[2] / Decimal(1000000)
            ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            if number(box.get("calculatedVolumeM3"), nullable=True) != calculated:
                fail(422, "validation_failed", "箱尺寸与计算体积不一致")
            if (
                measures["volumeM3"] is not None
                and measures["volumeM3"] != calculated
                and not str(box.get("volumeReason") or "").strip()
            ):
                fail(422, "validation_failed", "实测体积覆盖必须保留原因")
        rows = box.get("rows")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 2000:
            fail(422, "validation_failed", "箱内产品行缺失或过多")
        customers = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("id"), str)
                or not row["id"]
                or row["id"] in row_ids
            ):
                fail(422, "validation_failed", "箱内行ID缺失或重复")
            row_ids.add(row["id"])
            purchase = provenance.get(row.get("purchaseOrderLineId"))
            if purchase is None or row.get("productId") != purchase["productId"]:
                fail(422, "outside_invoice", "码单包含当前发票之外的采购行或产品，不能拆箱/分摊")
            customers.update(purchase["customerIds"])
            quantity = number(row.get("quantity"))
            unit = row.get("unit")
            if quantity <= 0 or not isinstance(unit, str) or unit != purchase["unit"]:
                fail(422, "validation_failed", "箱内数量须大于零，单位须与源采购一致")
            style = row.get("styleImage")
            style_id = row.get("styleImageId")
            if (style_id is None) != (style is None) or (
                style is not None
                and (
                    not isinstance(style, dict)
                    or style.get("id") != style_id
                    or not re.fullmatch(r"[a-f0-9]{64}", str(style.get("hash", "")))
                )
            ):
                fail(422, "validation_failed", "款式图必须为空或有一致的不可变引用与hash")
            quantities[unit] += quantity
            by_purchase[row["purchaseOrderLineId"]] += quantity
            details.append(
                {
                    "boxId": box["id"],
                    "boxLabel": box.get("label"),
                    "purchaseOrderLineId": row["purchaseOrderLineId"],
                    "productId": row["productId"],
                    "productName": row.get("productName"),
                    "quantity": str(quantity),
                    "unit": unit,
                    "styleImageId": style_id,
                    "styleName": style.get("name") if style else None,
                }
            )
        if customers != {customer_id}:
            blockers.append(
                f"箱 {box.get('label', box['id'])} 跨客户PD分组或不属于所选客户；不复制整箱重量"
            )
    expected = packing.get("totals", {})
    actual = {
        "boxes": len(boxes),
        "quantities": {key: str(value) for key, value in quantities.items()},
        **{key: str(value) if value is not None else None for key, value in totals.items()},
    }
    if (
        expected.get("boxes") != len(boxes)
        or not isinstance(expected.get("quantities"), dict)
        or set(expected["quantities"]) != set(quantities)
        or any(number(expected["quantities"][unit]) != value for unit, value in quantities.items())
        or any(number(expected.get(key), nullable=True) != value for key, value in totals.items())
    ):
        fail(422, "validation_failed", "码单总计与物理箱逐项重算不一致")
    differences = [
        {
            "purchaseOrderLineId": key,
            "unit": provenance[key]["unit"],
            "actualQuantity": str(value),
            "purchaseQuantity": provenance[key]["purchaseQuantity"],
            "invoiceQuantity": str(provenance[key]["invoiceQuantity"]),
            "purchaseDifference": str(value - Decimal(provenance[key]["purchaseQuantity"])),
            "invoiceDifference": str(value - provenance[key]["invoiceQuantity"]),
        }
        for key, value in by_purchase.items()
    ]
    return {"totals": actual, "rows": details, "differences": differences, "blockers": blockers}


def summarize(reviews, provenance, customer_id):
    # A free workbook has no machine-verified physical quantities. Even when
    # mixed with structured PDs, don't label partial sums as the whole shipment.
    if any(review.get("sourceKind") == "category-workbook" for review in reviews):
        return {
            "totals": {
                "boxes": None,
                "grossWeight": None,
                "netWeight": None,
                "volumeM3": None,
                "quantities": {},
            },
            "differences": [],
            "unmeasuredFiles": sum(
                review.get("sourceKind") == "category-workbook" for review in reviews
            ),
        }
    totals = {key: Decimal(0) for key in ("grossWeight", "netWeight", "volumeM3")}
    quantities = defaultdict(Decimal)
    actual = defaultdict(Decimal)
    for review in reviews:
        for key in totals:
            value = review["totals"][key]
            totals[key] = (
                None if value is None or totals[key] is None else totals[key] + Decimal(value)
            )
        for unit, value in review["totals"]["quantities"].items():
            quantities[unit] += Decimal(value)
        for row in review["differences"]:
            actual[row["purchaseOrderLineId"]] += Decimal(row["actualQuantity"])
    return {
        "totals": {
            "boxes": sum(review["totals"]["boxes"] for review in reviews),
            "quantities": {unit: str(value) for unit, value in quantities.items()},
            **{key: str(value) if value is not None else None for key, value in totals.items()},
        },
        "differences": [
            {
                "purchaseOrderLineId": key,
                "unit": row["unit"],
                "actualQuantity": str(actual[key]),
                "purchaseQuantity": row["purchaseQuantity"],
                "invoiceQuantity": str(row["invoiceQuantity"]),
                "purchaseDifference": str(actual[key] - Decimal(row["purchaseQuantity"])),
                "invoiceDifference": str(actual[key] - row["invoiceQuantity"]),
            }
            for key, row in sorted(provenance.items())
            if customer_id in row["customerIds"]
        ],
    }


def preview(factory, batch_id, payload: PackingSelection, source):
    identities = [(r.source_kind, r.packing_list_id) for r in payload.references]
    if len(set(identities)) != len(identities):
        fail(422, "duplicate_packing", "同份码单只能选择一个明确版本，不能重复计入")
    scopes = {}
    with factory() as session:
        for ref in payload.references:
            factory_id = ref.factory_id or payload.factory_id
            if factory_id not in scopes:
                batch, scopes[factory_id] = context(
                    session, batch_id, payload.customer_id, factory_id
                )
        if batch.row_version != payload.expected_version:
            fail(409, "version_conflict", "发票已变化，请重新预览")
        previous = (
            (batch.header_snapshot or {}).get("packing_selections", {}).get(payload.customer_id)
        )
    versions = [
        source.version(
            ref, ref.factory_id or payload.factory_id, scopes[ref.factory_id or payload.factory_id]
        )
        for ref in payload.references
    ]
    reviews = [
        validate_packing(
            data,
            scopes[ref.factory_id or payload.factory_id],
            payload.customer_id,
            ref.factory_id or payload.factory_id,
        )
        for ref, data in zip(payload.references, versions, strict=True)
    ]
    provenance = {key: row for scope in scopes.values() for key, row in scope.items()}
    blockers = [message for review in reviews for message in review["blockers"]]
    if any(data.get("exportState") != "ready" for data in versions):
        blockers.append("所选版本的XLSX尚未就绪")
    return {
        "version": payload.expected_version,
        "previous": previous,
        "versions": versions,
        "reviews": reviews,
        "summary": summarize(reviews, provenance, payload.customer_id),
        "canSelect": not blockers,
        "blockers": blockers,
        "purchaseOrderLineIds": sorted(provenance),
        "purchaseOrderLineIdsByFactory": {key: sorted(scope) for key, scope in scopes.items()},
    }
