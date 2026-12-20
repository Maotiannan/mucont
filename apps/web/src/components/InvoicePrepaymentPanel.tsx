"use client";
import { staffCan, usesStaffLogin } from "@/lib/auth";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { fetchInvoicePrepayments, type InvoiceBatchDetail, type InvoicePrepaymentPreview } from "@/lib/shipmentWorkflow";
import { invoiceFreightByOrder, prepaymentDisplayValue } from "@/lib/invoiceCustomerMoney";
import type { ShipmentOrderSubtotal, SubtotalColumn } from "@/components/ShipmentOrderSubtotals";

export function InvoicePrepaymentPanel({ detail, apiBaseUrl, draft, disabled, onChange, children }: {
  detail: InvoiceBatchDetail; apiBaseUrl?: string; draft: Record<`prepayment_display:${string}`, string>;
  disabled: boolean; onChange: (customerId: string, enabled: boolean) => void;
  children: (columns: SubtotalColumn[]) => ReactNode;
}) {
  const latest = useRef(detail);
  latest.current = detail;
  const [value, setValue] = useState<InvoicePrepaymentPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const queryKey = useMemo(() => JSON.stringify({ id: detail.batch.id, no: detail.batch.invoice_number,
    freight: detail.batch.total_freight, fees: detail.batch.order_fees,
    customers: detail.customer_summaries.map(c => [c.customer_id, c.freight_allocation]),
    lines: detail.lines.map(l => [l.customer_id, l.order_no, l.quantity, l.sales_unit_price, l.cbm]),
    delivery: detail.batch.ledger_delivery?.state,
  }), [detail]);
  useEffect(() => {
    if (usesStaffLogin() && !(staffCan("finance.read") && staffCan("customer.read"))) {
      setValue({ enabled: false });
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setValue(null);
    setLoading(true);
    const timer = setTimeout(() => {
      void fetchInvoicePrepayments({ apiBaseUrl, payload: { invoice_batch_id: latest.current.batch.id }, signal: controller.signal })
        .then(result => { if (!controller.signal.aborted) setValue(result); })
        .catch(() => { if (!controller.signal.aborted) setValue({ enabled: true, state: "unavailable", message: "暂时无法核对预付款，可继续编辑明细" }); })
        .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, 300);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [apiBaseUrl, queryKey, refresh]);
  if (value?.enabled === false) return <>{children([])}</>;
  const plan = value?.current_plan;
  const matchingPlan = plan && plan.financialHash === value?.preview?.financialHash && ["APPLIED", "RESERVED"].includes(plan.state) ? plan : null;
  const byOrder = invoiceFreightByOrder(detail.lines, detail.customer_summaries);
  const cell = (subtotal: ShipmentOrderSubtotal, kind: string) => (byOrder.get(subtotal.orderNo) ?? []).map(customer => {
    if (customer.firstOrder !== subtotal.orderNo) return <div key={customer.customerId}>—</div>;
    const group = value?.preview?.groups.find(g => g.billingGroupId === customer.customerId);
    const frozen = matchingPlan?.groups.find(g => g.billingGroupId === customer.customerId);
    let content: ReactNode;
    if (kind === "total") content = group?.totalAmount ?? "—";
    else if (kind === "available") content = <>{group?.availableAmount ?? "—"}{group?.sources.length ? <details>
      <summary>款项来源</summary>{group.sources.map((source, index) => <div key={index}>
        {source.sourceOrderNo}：可用 {source.availableAmount}{source.receiptNo ? `（${source.receiptNo}）` : ""}
      </div>)}</details> : null}</>;
    else if (kind === "used") content = frozen?.prepaymentAmount ?? group?.additionalAmount ?? "—";
    else if (kind === "remaining") content = frozen?.remainingAmount ?? group?.remainingAmount ?? "—";
    else content = <input type="checkbox" aria-label={`${customer.customerName} 在发票中显示已付预付款`}
      checked={prepaymentDisplayValue(draft[`prepayment_display:${customer.customerId}`])} disabled={disabled}
      onChange={event => onChange(customer.customerId, event.target.checked)} />;
    return <div key={customer.customerId} title={`${customer.customerName}（同客户仅计一次）`}>{content}</div>;
  });
  const columns: SubtotalColumn[] = [
    { key: "total", label: <>客户应收<br />USD</> },
    { key: "available", label: <>可用预付款<br />USD</> },
    { key: "used", label: <>{matchingPlan?.state === "APPLIED" ? "本票已用" : matchingPlan ? "本票预留" : "预计使用"}<br />USD</> },
    { key: "remaining", label: <>客户未付<br />USD</> },
    { key: "display", label: <>在发票中显示<br />已付预付款</> },
  ].map(column => ({...column, renderCell: subtotal => cell(subtotal, column.key)}));
  return <section className="invoicePrepaymentPanel" aria-label="客户预付款" aria-busy={loading}>
    <div className="invoicePrepaymentHeading">
      <strong>TOTAL</strong><span>预付款按客户计一次；显示开关不改变账上抵扣</span>
      <button type="button" className="iconMiniButton" aria-label="重新查询预付款" title="只查询，不占用或扣款"
        disabled={loading} onClick={() => setRefresh(n => n + 1)}><RefreshCw size={14} aria-hidden="true" /></button>
    </div>
    {loading || value?.state !== "ready" ? <p role="status">{loading ? "正在核对预付款…" : value?.message ?? "暂时无法核对预付款"}</p> : null}
    <div className="invoicePrepaymentTableWrap">{children(columns)}</div>
    {matchingPlan ? <p>本票付款快照：{new Date(matchingPlan.paymentSnapshotAt).toLocaleString("zh-CN")}。仅重新生成文件会沿用本次用款。</p> : null}
  </section>;
}
