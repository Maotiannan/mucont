"""Exercise the actual generic templates with synthetic customer and shipment facts."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from mu_contract_api.modules.inbound_orders.catalog import template_preview_pdf
from mu_contract_api.modules.shipments import invoice_documents as documents
from mu_contract_api.modules.shipments.invoice_document_model import (
    InvoiceCustomerDocumentContext,
    InvoiceDocumentLine,
)


def sample_shipment():
    return InvoiceCustomerDocumentContext(
        invoice_batch_id="sample-batch",
        invoice_number="INV-TEST-1",
        invoice_date="2026-03-14",
        customer_id="sample-buyer",
        customer_name="Example Buyer",
        order_numbers=["SAMPLE-01"],
        carrier="Example Carrier",
        container_no="TEST-001",
        consignee="Sample Consignee",
        lines=[
            InvoiceDocumentLine(
                line_id="sample-line",
                order_no="SAMPLE-01",
                item_no="SAMPLE-A",
                product_name="Cotton",
                packing="10 PCS/CTN",
                quantity=20,
                unit="PC",
                unit_price="1.25",
                packages=2,
                gross_weight=12,
                net_weight=10,
                cbm="0.2",
                shipping_mark="TEST MARK",
            )
        ],
    )


def test_generic_invoice_and_packing_templates():
    context = sample_shipment()
    for renderer, sheets in [
        (documents.render_customer_inv_xlsx, ["INV"]),
        (documents.render_customer_pl_xlsx, ["PL"]),
        (documents.render_customer_ci_xlsx, ["INV", "PL"]),
        (documents.render_customer_pd_xlsx, ["PD"]),
    ]:
        content = renderer(context).content
        with ZipFile(BytesIO(content)) as archive:
            assert not any(name.startswith(("xl/media/", "xl/externalLinks/")) for name in archive.namelist())
        workbook = load_workbook(BytesIO(content))
        assert workbook.sheetnames == sheets
        if "INV" in sheets:
            assert workbook["INV"]["H1"].value == context.invoice_number
            assert workbook["INV"]["G7"].value == "TEST MARK"
        if "PL" in sheets:
            packing = workbook["PL"]
            # The carrier header also selects the layout of subsequent merged rows.
            assert packing["F6"].value == "CARRIER:"
            assert packing["H5"].value == context.container_no
            assert packing["H6"].value == context.carrier
            assert packing["A11"].value == "TEST MARK"
            assert packing["E11"].value == context.consignee
            assert packing["A14"].value == "SAMPLE-01"
        if "PD" in sheets:
            assert workbook["PD"]["A3"].value == "SAMPLE-01"
            assert workbook["PD"]["A4"].value == "Cotton 10 PCS/CTN"


@pytest.mark.parametrize("template", ["legacy-2026", "warehouse-2026"])
def test_generic_inbound_previews(template):
    document = PdfReader(BytesIO(template_preview_pdf(template)))
    assert len(document.pages) == 1
    assert "DEMO" in document.pages[0].extract_text()
