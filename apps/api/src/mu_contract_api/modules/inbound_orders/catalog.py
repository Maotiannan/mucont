"""Published template metadata and previews, using synthetic data only."""
from decimal import Decimal

from mu_contract_api.modules.inbound_orders.planning import plan_inbound_orders
from mu_contract_api.modules.inbound_orders.rendering import InboundOrderPdfRenderer
from mu_contract_api.modules.inbound_orders.schemas import InboundOrderSettingsSnapshot, InboundOrderSourceRow
from mu_contract_api.modules.inbound_orders.template import (
    TEMPLATE_CATALOG,
    load_inbound_order_template,
)


def template_catalog() -> dict[str, object]:
    return {
        "items": [
            {
                **item,
                "preview_url": f"/inbound-orders/templates/{item['id']}/preview.png",
                "pdf_url": f"/inbound-orders/templates/{item['id']}/preview.pdf",
            }
            for item in TEMPLATE_CATALOG
        ]
    }


def template_preview_pdf(template_id: str, salesperson: str = "示例业务员", contact_phone: str = "") -> bytes:
    renderer = InboundOrderPdfRenderer(load_inbound_order_template(template_id))
    plan = plan_inbound_orders(
        [InboundOrderSourceRow(
            source_row_id="template-preview",
            factory="示例工厂",
            category="网布",
            order_no="DEMO-01",
            cartons=Decimal(20),
            purchase_contract_no="DEMO2026",
            mark="DEMO",
            sender_factory="示例工厂",
        )],
        settings=InboundOrderSettingsSnapshot(salesperson=salesperson, contact_phone=contact_phone),
        template_version=renderer.template_version,
        trigger_kind="manual",
        trigger_id="template-preview",
    )
    return renderer.render(plan.documents[0]).content
