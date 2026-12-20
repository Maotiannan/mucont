"""Display-order conflict projection; Ledger owns formal invoice identity."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from mu_contract_api.modules.invoice_sync.prepayment_client import PrepaymentClient, PrepaymentError
from .staff_preview import interactive_reader
from mu_contract_api.modules.shipments.invoice_batches import _get_batch, _invoice_lines


class OrderConflictMatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['DISPLAY', 'SOURCE_HINT']
    invoiceId: str = Field(min_length=1,max_length=191)
    invNo: str = Field(min_length=1,max_length=191)
    orderId: str = Field(min_length=1,max_length=191)
    orderNo: str = Field(min_length=1,max_length=191)
    matchedOrderNo: str = Field(min_length=1,max_length=191)


class OrderConflictItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=1,max_length=191)
    matches: list[OrderConflictMatch]


class OrderConflictResponse(BaseModel):
    model_config = ConfigDict(extra='forbid')
    items: list[OrderConflictItem]


def preview_order_conflicts(batch_id, *, session_factory, settings, client=None):
    with session_factory() as session:
        batch=_get_batch(session,batch_id)
        labels=(batch.header_snapshot or {}).get('order_display_numbers') or {}
        orders=list(dict.fromkeys(line.order_no.strip() for line in _invoice_lines(session,batch.id) if line.order_no.strip()))
        version=batch.row_version
        items=[{'key':order,'displayOrderNo':labels.get(order.upper(),order),'sourceOrderNo':order} for order in orders]
    try:
        read = interactive_reader(settings, session_factory)
        sender = None if read else (client or PrepaymentClient(settings))
        results=[]
        for start in range(0,len(items),500):
            chunk=items[start:start+500]
            payload = {"invoiceBatchId": batch_id, "items": chunk}
            value = read("orderConflicts", payload) if read else sender._call(
                "POST", "/order-conflicts", OrderConflictResponse, payload=payload
            )
            value=OrderConflictResponse.model_validate(value)
            if len(value.items)!=len(chunk) or {x.key for x in value.items}!={x['key'] for x in chunk}:
                raise ValueError('incomplete_conflict_response')
            results.extend(row.model_dump() for row in value.items)
        return {'state':'ready','source_version':version,'items':results}
    except (PrepaymentError,ValueError):
        return {'state':'unavailable','source_version':version,'items':[],
            'message':'暂时无法核对账务订单，不能据此判断没有重复；可继续编辑'}
