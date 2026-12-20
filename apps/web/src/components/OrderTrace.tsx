"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { apiRequest } from "@/lib/apiRequest";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { BusinessDialog } from "./page";
import styles from "./OrderTrace.module.css";

type Root = { kind: "pi" | "invoice"; id: string };
type Path = {
  piId?: string; orderNo?: string; piNumber?: string; purchaseNumber?: string; item?: string;
  attachments: Array<{ id: string; number: string }>; worklistId?: string; worklistStatus?: string;
  splitFrom?: string; copiedFrom?: string; shipmentNumber?: string; shipmentStatus?: string;
  invoiceBatchId?: string; invoiceOrder?: string; invoiceNumber?: string; customer?: string; manual: boolean;
  packing: Array<{ sourceKind: string; packingListId: string; version: number; storedVersionId: string }>;
  billVersion?: string; unresolved: boolean;
};
type Finance = { status: "forbidden" | "stale" | "unavailable" | "not_found" }
  | { status: "available"; currency: string; invoiceCents: number; receivableCents: number; prepaymentCents: number; receivedCents: number; transferredCents: number; outstandingCents: number };
type Result = { matches: Array<Root & { name: string }> } | {
  name: string; paths: Path[]; groups: Array<{ invoiceBatchId: string; billingGroupId: string; customer: string; finance: Finance }>;
};

function money(info: Finance) {
  if (info.status !== "available") return {
    forbidden: "本站未接入财务查询或账号无权查看", stale: "发布版本待核实", unavailable: "财务服务暂不可用", not_found: "未查到财务记录",
  }[info.status];
  const amount = (value: number) => (value / 100).toFixed(2);
  return [info.currency, "原票 " + amount(info.invoiceCents), "当前应收 " + amount(info.receivableCents), "预付款 " + amount(info.prepaymentCents),
    "开票后直接收款 " + amount(info.receivedCents), "内部转入 " + amount(info.transferredCents), "未收 " + amount(info.outstandingCents)].join(" · ");
}

function TraceDialog({ root, close }: { root: Root; close: () => void }) {
  const [term, setTerm] = useState("");
  const [target, setTarget] = useState<Root | { query: string }>(root);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setResult(undefined);
    setError("");
    const params = new URLSearchParams("query" in target ? { query: target.query }
      : { [target.kind === "pi" ? "pi_id" : "batch_id"]: target.id });
    const base = resolveApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
    void apiRequest(base + "/real-flow/order-trace?" + params, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        if (!response.ok) throw new Error(response.status === 403 ? "无权查看跨单据追踪" :
          response.status === 404 ? "未找到已保存的单据" : "暂时无法读取订单追踪");
        const data = await response.json();
        if (!controller.signal.aborted) setResult(data);
      }).catch(reason => {
        if (!controller.signal.aborted) setError(reason instanceof TypeError ? "连接失败，请稍后重试" : reason.message);
      });
    return () => controller.abort();
  }, [target]);
  return <BusinessDialog title="订单追踪" size="large" onCancel={close}
    footer={<button className="secondaryButton" type="button" onClick={close}>关闭</button>}>
    <div className={styles.body}>
      <form className={styles.search} onSubmit={event => {
        event.preventDefault();
        if (term.trim()) setTarget({ query: term.trim() });
      }}>
        <input aria-label="查找单据" placeholder="完整 ORDER NO、PI 号或发票号" maxLength={128}
          value={term} onChange={event => setTerm(event.target.value)} />
        <button className="primaryButton" disabled={!term.trim()}>查找</button>
        <button className="secondaryButton" type="button" onClick={() => { setTerm(""); setTarget(root); }}>当前单据</button>
      </form>
      {error ? <p role="alert">{error}</p> : !result ? <p role="status">正在查询已保存的单据…</p>
        : "matches" in result ? (result.matches.length ? result.matches.map(match =>
          <button className="secondaryButton" type="button" key={match.kind + match.id} onClick={() => setTarget(match)}>
            {match.kind === "pi" ? "PI" : "发票"} · {match.name} · {match.id}
          </button>) : <p>未找到匹配的单据</p>) : <>
          <strong>{result.name} · 已保存的单据关系</strong>
          {result.paths.map((path, index) => <article key={index} className={styles.path}>
            <strong>{[path.orderNo, path.piNumber || path.piId, path.item].filter(Boolean).join(" · ") || "来源待核实"}</strong>
            {path.purchaseNumber && <span>采购 {path.purchaseNumber}</span>}
            {path.attachments.length > 0 && <span>合同附页 {path.attachments.map(f => f.number).join("、")}</span>}
            {path.worklistId && <span>配货 {path.worklistStatus} · {path.worklistId}
              {path.splitFrom && " · 拆自 " + path.splitFrom}{path.copiedFrom && " · 复制自 " + path.copiedFrom}</span>}
            {path.shipmentNumber && <span>出货 {path.shipmentNumber} · {path.shipmentStatus}</span>}
            {path.invoiceBatchId && <span>发票 {path.invoiceNumber || "待编号"} · {path.invoiceOrder} · {path.manual && "换客开票 · "}{path.customer}</span>}
            {path.packing.map(ref => <span key={ref.storedVersionId}>{ref.sourceKind === "category-workbook" ? "品类码单" : "结构化码单"} {ref.packingListId} · 第 {ref.version} 版</span>)}
            {path.billVersion && <span>提单版本 {path.billVersion}</span>}
            {path.unresolved && <span>历史来源关联不完整，未推断归属</span>}
            {!path.purchaseNumber && !path.invoiceBatchId && <span>暂无关联采购单</span>}
          </article>)}
          {result.groups.length > 0 && <strong>财务摘要 · 按整票客户组显示</strong>}
          {result.groups.map(group => <div key={group.invoiceBatchId + "/" + group.billingGroupId}>
            {result.paths.find(p => p.invoiceBatchId === group.invoiceBatchId)?.invoiceNumber} · {group.customer} · {money(group.finance)}
          </div>)}
        </>}
    </div>
  </BusinessDialog>;
}

export function OrderTrace(root: Root) {
  const [open, setOpen] = useState(false);
  return <>
    <button className="secondaryButton" type="button" onClick={() => setOpen(true)}>订单追踪</button>
    {open && createPortal(<TraceDialog key={root.id} root={root} close={() => setOpen(false)} />, document.body)}
  </>;
}
