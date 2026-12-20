"use client";
import { useEffect, useState } from "react";
import { BusinessDialog } from "@/components/page";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { apiRequest } from "@/lib/apiRequest";
import { fetchCustomerOptions, type CustomerOption } from "@/lib/customers";
import type { WorklistRow, ShipmentOrderDetail } from "@/lib/shipmentWorkflow";

type Preview = { previewHash: string; remaining?: string; country?: string; items?: {id:string; orderNo:string; quantity:string; buyer:string; unitPrice:string}[] };
type Props = { base?: string; row?: WorklistRow; detail?: ShipmentOrderDetail; after: (id: string) => void; blocked: boolean };
export function SharedShipment({base,detail,after,blocked}: Omit<Props, "row">) {
  const [open,setOpen] = useState(false);
  return <>
    <button className="primaryButton" type="button" disabled={blocked}
      onClick={() => setOpen(true)}>选择收款客户并出货</button>
    {open && <ShipmentConfirmation detail={detail} blocked={blocked} base={base} close={() => setOpen(false)}
      after={id => {setOpen(false); after(id);}} />}
  </>;
}

export function ShipmentConfirmation({base: apiBase,row,detail,blocked,close,after}: Props & {close: () => void}) {
  const base = resolveApiBaseUrl(apiBase);
  const [quantity,setQuantity] = useState(row?.remaining_quantity ?? "");
  const [country,setCountry] = useState("");
  const [invoice,setInvoice] = useState(detail?.shipment.invoice_no ?? "");
  const [buyers,setBuyers] = useState<Record<string,string>>({});
  const [preview,setPreview] = useState<Preview>();
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [target,setTarget] = useState("");
  const [orders,setOrders] = useState<{id:string;invoice_no?:string;shipment_no:string}[]>([]);
  useEffect(() => {
    if (!row) return;
    const controller = new AbortController();
    void apiRequest(base+"/shipments/workflow/orders/page",{method:"POST",signal:controller.signal,
      headers:{"Content-Type":"application/json"},body:JSON.stringify({statuses:["出货中"],page_size:100})})
      .then(async response => {if(response.ok) setOrders((await response.json()).items);else setError("读取出货单失败");})
      .catch(()=> {if(!controller.signal.aborted)setError("读取出货单失败");});
    return () => controller.abort();
  },[base,row]);
  async function submit() {
    setBusy(true);
    setError("");
    const payload = row ? {rowId:row.row_id, rowVersion:row.row_version, quantity, destinationCountry:country, shipmentId:target || null}
      : {shipmentId:detail?.shipment.id, expectedVersion:detail?.shipment.row_version, invoiceNo:invoice.trim(), customers:buyers};
    try {
      const path = base + "/shipments/workflow/shared/" + (row ? "" : "billing/") + (preview ? "execute" : "preview");
      const response = await apiRequest(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...payload,previewHash:preview?.previewHash})});
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail==="string" ? result.detail : "请核对数量、目的国和客户选择");
      if (preview) after(row ? result.shipmentId : result.id);
      else setPreview(result);
    } catch (e) {setPreview(undefined); setError(e instanceof Error ? e.message : "操作失败，请刷新核对");}
    finally {setBusy(false);}
  }
  return <BusinessDialog title={row ? (row.source_kind === "shared" ? "取用共享配货" : "加入出货") : "确认收款归属"} onCancel={busy ? undefined : close}
    footer={<><button className="secondaryButton" type="button" disabled={busy} onClick={close}>取消</button>
      {preview && <button type="button" disabled={busy} className="secondaryButton" onClick={()=>setPreview(undefined)}>修改</button>}
      <button type="button" className="primaryButton" disabled={busy || blocked || (row ? !quantity || !/^[A-Z]{2}$/.test(country) : !invoice.trim() || detail?.lines.some(line=>!buyers[line.shipment_line_id]))}
        onClick={()=>void submit()}>{preview ? (row ? "确认取用" : "确认出货") : "预览"}</button></>}>
    <fieldset disabled={busy || !!preview} style={{display:"grid",gap:10,border:0,minWidth:0}}>
      {row ? <>
        <p>{row.order_no} · {row.product_name} · 剩余 {row.remaining_quantity} {row.unit}</p>
        <label>本次取用数量 <input inputMode="decimal" value={quantity} onChange={e=>setQuantity(e.target.value)}/></label>
        <label>目的国两位代码 <input maxLength={2} placeholder="例如 GN" value={country} onChange={e=>setCountry(e.target.value.toUpperCase())}/></label>
        <select aria-label="目标出货单" value={target} onChange={e=>setTarget(e.target.value)}>
          <option value="">新建出货单</option>
          {orders.map(order=><option key={order.id} value={order.id}>{order.invoice_no || order.shipment_no}</option>)}
        </select>
      </> : <>
        <label>INV NO <input value={invoice} onChange={e=>setInvoice(e.target.value)} /></label>
        {detail?.lines.map(line=><div key={line.shipment_line_id}>
          {line.order_no} · {line.item_no} · {line.actual_quantity}
          <Buyer base={base} choose={id=>setBuyers(current=>({...current,[line.shipment_line_id]:id}))} />
        </div>)}
      </>}
    </fieldset>
    {preview && (row ? <p>将从同一行剩余的 {preview.remaining} 中取用 {quantity}，目的国 {country}。开票时需选择收款客户。</p> :
      <><p>目的国 {preview.country}，不抵扣来源订单预付款。</p>{preview.items?.map(i=><p key={i.id}>{i.orderNo} · {i.buyer} · {i.quantity} × {i.unitPrice}</p>)}</>)}
    {error && <p role="alert">{error}</p>}
  </BusinessDialog>;
}

function Buyer({base,choose}:{base?:string;choose:(id:string)=>void}) {
  const [q,setQ] = useState("");
  const [items,setItems] = useState<CustomerOption[]>([]);
  const [failed,setFailed] = useState(false);
  const [id,setId] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    const timeout=setTimeout(()=>void fetchCustomerOptions({apiBaseUrl:base,q,signal:controller.signal}).then(data=>{
      if(!controller.signal.aborted){setItems(data.items);setFailed(false);}
    }).catch(()=>{if(!controller.signal.aborted)setFailed(true);}),200);
    return ()=>{clearTimeout(timeout);controller.abort();};
  },[base,q]);
  return <div>
    <input placeholder="搜索获准客户" value={q} onChange={e=>{setQ(e.target.value);setItems([]);choose("");setId("");}} />
    <select aria-label="收款客户" value={id} onChange={e=>{choose(e.target.value);setId(e.target.value);}}>
      <option value="">{failed ? "未能核实客户" : "请选择收款客户"}</option>
      {items.map(c=><option key={c.customerId} value={c.customerId}>{c.companyName || c.name} · {c.mark}</option>)}
    </select>
  </div>;
}
