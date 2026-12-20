"""Manual freight summary values; product quantities and volume are untouched."""
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from mu_contract_api.core.database import session_scope
from mu_contract_api.modules.shipments import invoice_batches as batches
from mu_contract_api.modules.shipments.workflow_audit import audit_workflow_change, workflow_snapshot
from mu_contract_api.modules.shipments.workflow_schemas import InvoiceCustomerFreightInput


class FreightTableRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    customer_id: str
    freight_allocation: Decimal = Field(ge=0, le=Decimal('9999999999.99'), decimal_places=2, allow_inf_nan=False)
    volume: Decimal = Field(ge=0, le=Decimal('99999999.999999'), decimal_places=6, allow_inf_nan=False)
    packages: Decimal = Field(ge=0, le=Decimal('9999999999.9999'), decimal_places=4, allow_inf_nan=False)


class FreightTableSave(BaseModel):
    model_config = ConfigDict(extra='forbid')
    invoice_batch_id: str
    expected_version: int = Field(ge=1)
    actor_account_id: str
    rows: list[FreightTableRow] = Field(max_length=1000)


class FreightTablePreview(BaseModel):
    rows: list[FreightTableRow]
    totals: dict[str, str]


def _validate(batch, lines, payload):
    if batch.row_version != payload.expected_version:
        raise batches.InvoiceBatchConflictError('这张发票已被其他页面修改，请刷新后再操作')
    ids=[r.customer_id for r in payload.rows]
    if not lines or len(set(ids)) != len(ids) or set(ids) != {l.customer_id for l in lines}:
        raise batches.InvoiceBatchValidationError('运费分配必须完整包含当前客户，且不能重复')
    return {key: str(sum((getattr(row,key) for row in payload.rows),Decimal(0)))
        for key in ('freight_allocation','volume','packages')}


def preview_freight_table(payload, *, session_factory):
    with session_factory() as session:
        batch=batches._get_batch(session,payload.invoice_batch_id)
        totals=_validate(batch,batches._invoice_lines(session,batch.id),payload)
        return FreightTablePreview(rows=payload.rows, totals=totals)


def save_freight_table(payload, *, session_factory):
    with session_scope(session_factory) as session:
        batch=batches._get_batch_for_update(session,payload.invoice_batch_id,payload.expected_version)
        lines=batches._invoice_lines(session,batch.id)
        totals=_validate(batch,lines,payload)
        before=workflow_snapshot(batch)
        batch.total_freight=Decimal(totals['freight_allocation'])
        overrides={r.customer_id:{'volume':str(r.volume),'packages':str(r.packages)} for r in payload.rows}
        batch.header_snapshot={**(batch.header_snapshot or {}),'freight_summary_overrides':overrides}
        batches._replace_freight_allocations(session,batch,lines,[InvoiceCustomerFreightInput(
            customer_id=r.customer_id,cbm=r.volume,freight_allocation=r.freight_allocation,manually_adjusted=True)
            for r in payload.rows])
        batches._mark_batch_dirty(batch)
        batches._mark_shipment_waiting_after_invoice_change(session,batch)
        audit_workflow_change(session,action='invoice.freight_table.saved',record=batch,object_type='invoice_batch',
            before=before,actor_account_id=payload.actor_account_id,source='invoice_freight_table',
            metadata={'rows':[row.model_dump(mode='json') for row in payload.rows]})
        return batches._batch_detail(session,batch)
