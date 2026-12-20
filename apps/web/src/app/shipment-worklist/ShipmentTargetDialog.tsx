"use client";

import { StaffShare } from "@/components/StaffShare";
import { Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { BusinessDialog } from "@/components/page";
import { isBusinessRequestAbort } from "@/lib/businessQueryCache";
import { fetchShipmentOrderPage } from "@/lib/shipmentWorkflow";
import type { ShipmentOrderSummary } from "@/lib/shipmentWorkflow";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";

type Props = {
  apiBaseUrl?: string;
  selectedCount: number;
  selectedIds?: string[];
  busy: boolean;
  blockedReason?: string;
  onChooseCountry?: () => void;
  onCancel: () => void;
  onConfirm: (shipmentId: string | null, invoiceNo: string) => void;
};

export function ShipmentTargetDialog({ apiBaseUrl, selectedCount, selectedIds, busy, blockedReason, onChooseCountry, onCancel, onConfirm }: Props) {
  const [selected, setSelected] = useState<ShipmentOrderSummary | null>(null);
  const [invoiceNo, setInvoiceNo] = useState("");
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [items, setItems] = useState<ShipmentOrderSummary[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const searchPending = query.trim() !== appliedQuery;

  useEffect(() => {
    if (query.trim() === appliedQuery) return;
    const timer = window.setTimeout(() => {
      setAppliedQuery(query.trim());
      setCursor(null);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [query, appliedQuery]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchShipmentOrderPage({
      apiBaseUrl,
      payload: { query: appliedQuery || null, cursor, statuses: ["出货中"], page_size: 50 },
      signal: controller.signal,
    }).then(page => {
      if (controller.signal.aborted) return;
      setItems(current => {
        if (!cursor) return page.items;
        const merged = new Map(current.map(item => [item.id, item]));
        for (const item of page.items) merged.set(item.id, item);
        return [...merged.values()];
      });
      setNextCursor(page.hasMore ? page.nextCursor : null);
    }).catch(caught => {
      if (!controller.signal.aborted && !isBusinessRequestAbort(caught)) setError(userFacingErrorMessage(caught));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [apiBaseUrl, appliedQuery, cursor, retry]);

  const selectionLabel = selected ? selected.invoice_no?.trim() || "未填写发票号" : "新建出货单";

  return (
    <BusinessDialog
      className="shipmentTargetDialog"
      bodyClassName="shipmentTargetBody"
      closeOnBackdrop={false}
      closeOnEscape={!busy}
      description={`将已选的 ${selectedCount} 行配货加入一张出货单，仅列出“出货中”的单据。`}
      initialFocusRef={searchRef}
      size="large"
      title="选择出货单"
      onCancel={busy ? undefined : onCancel}
      headerAction={(
        <button aria-label="关闭出货单选择" className="iconButton" disabled={busy} type="button" onClick={onCancel}>
          <X aria-hidden="true" size={16} />
        </button>
      )}
      footer={(
        <>
          <div className="shipmentTargetSelection" role="status">
            <strong>{`已选：${selectionLabel}`}</strong>
            {selected ? <small>{selected.container_no?.trim() || "未填柜号"}</small> : null}
          </div>
          <StaffShare resource="worklist" ids={selectedIds ?? []} base={apiBaseUrl ?? ""} disabled={busy || Boolean(blockedReason)} />
          <button className="secondaryButton" disabled={busy} type="button" onClick={onCancel}>取消</button>
          <button className="primaryButton" disabled={busy || Boolean(blockedReason) || selectedCount === 0}
            title={blockedReason} type="button" onClick={() => onConfirm(selected?.id ?? null, invoiceNo.trim())}>
            {busy ? "正在加入…" : selected ? "加入所选出货单" : "新建并加入"}
          </button>
        </>
      )}
    >
      <div className={`shipmentTargetNew${selected === null ? " isSelected" : ""}`}>
        <label className="shipmentTargetNewChoice">
          <input checked={selected === null} disabled={busy} name="shipment-target" type="radio"
            onChange={() => setSelected(null)} />
          <strong>新建出货单</strong>
        </label>
        <label className="shipmentTargetInvoiceField">
          <span>发票号（可选）</span>
          <input className="cellInput" disabled={busy || selected !== null} placeholder="填写新出货单的发票号"
            value={invoiceNo} onChange={event => setInvoiceNo(event.target.value)} />
        </label>
      </div>
      {onChooseCountry && <button type="button" className="secondaryButton" disabled={busy || Boolean(blockedReason)}
        onClick={onChooseCountry}>按数量和目的国加入出货</button>}
      <div className="shipmentTargetToolbar">
        <div><h3>已有“出货中”出货单</h3><small>已加载 {items.length} 张</small></div>
        <label className="shipmentTargetSearch">
          <Search aria-hidden="true" size={16} />
          <input aria-label="搜索出货单" disabled={busy} placeholder="搜索发票号、柜号或收货人" ref={searchRef}
            type="search" value={query} onChange={event => setQuery(event.target.value)} />
        </label>
      </div>
      {error ? (
        <div className="shipmentTargetError" role="alert">
          <span>出货单读取失败：{error}{items.length ? "。当前保留上次读取结果。" : ""}</span>
          <button className="secondaryButton" disabled={loading || searchPending || busy} type="button"
            onClick={() => setRetry(value => value + 1)}>重试</button>
        </div>
      ) : null}
      <table aria-label="可选出货单" aria-busy={loading || searchPending} className="shipmentTargetTable">
        <thead><tr><th aria-label="选择" /><th>发票号</th><th>集装箱号</th><th>收货人</th><th>明细 / 体积</th></tr></thead>
        <tbody>
          {items.map(item => (
            <tr className={selected?.id === item.id ? "isSelected" : undefined} key={item.id}
              onClick={() => { if (!busy) setSelected(item); }}>
              <td><input aria-label={`选择 ${item.invoice_no?.trim() || "未填写发票号"} ${item.container_no?.trim() || "未填柜号"}`}
                checked={selected?.id === item.id} disabled={busy} name="shipment-target" type="radio"
                onChange={() => setSelected(item)} /></td>
              <td className="shipmentTargetInvoice"><strong>{item.invoice_no?.trim() || "未填写发票号"}</strong></td>
              <td data-label="柜号">{item.container_no?.trim() || "未填柜号"}</td>
              <td data-label="收货人">{item.consignee?.trim() || "未填写收货人"}</td>
              <td data-label="明细"><span>{item.line_count ?? 0} 行</span><small>{item.cbm || "0"} CBM</small></td>
            </tr>
          ))}
        </tbody>
      </table>
      {loading || searchPending ? <p className="shipmentTargetEmpty" role="status">正在读取出货单…</p> : null}
      {!loading && !searchPending && !error && !items.length ? (
        <p className="shipmentTargetEmpty">{appliedQuery ? "没有匹配的出货单" : "暂无进行中的出货单，可在上方新建。"}</p>
      ) : null}
      {nextCursor ? <button className="secondaryButton shipmentTargetMore" disabled={loading || searchPending || Boolean(error) || busy}
        type="button" onClick={() => setCursor(nextCursor)}>加载更多出货单</button> : null}
    </BusinessDialog>
  );
}
