"use client";
import { useEffect, useRef, useState } from "react";
import { BusinessDialog, useBusinessNotice, useDatabaseMutationGuard } from "@/components/page";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { collaborationRequest } from "@/lib/collaboration";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import { changedCreditFields } from "@/lib/creditSelectionFields";

type CreditRecord = {
  creditRecordId: string; orderName: string | null; companyName: string | null;
  creditAmount: string | null; currency: string; address: string | null; phone: string | null;
  customerCode: string | null; creditCode: string | null; sourceVersion: string;
};
type CreditPage = { items: CreditRecord[]; hasMore: boolean; nextCursor: string | null };
type Mode = "confirm" | "override" | "writeback";
type Fields = Pick<CreditRecord, "orderName" | "companyName" | "creditAmount" | "address" | "phone" | "customerCode" | "creditCode">;
const labels = [
  ["orderName", "ORDER NAME"], ["creditAmount", "CREDIT（USD）"], ["companyName", "COMPANY NAME"],
  ["address", "COMPANY ADDRESS"], ["phone", "PHONE NUMBER"],
] as const;

function fieldsOf(record: CreditRecord): Fields {
  return { orderName: record.orderName ?? "", creditAmount: record.creditAmount ?? "", companyName: record.companyName ?? "",
    address: record.address ?? "", phone: record.phone ?? "", customerCode: record.customerCode, creditCode: record.creditCode };
}

export default function InvoiceCreditDialog({ apiBaseUrl, batchId, version, currentName, onSaved, onClose }: {
  apiBaseUrl: string; batchId: string; version: number; currentName?: string | null;
  onSaved: () => Promise<void>; onClose: () => void;
}) {
  const businessNotice = useBusinessNotice();
  const guard = useDatabaseMutationGuard();
  const [records, setRecords] = useState<CreditRecord[]>([]);
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<{ record: CreditRecord; mode: "override" | "writeback"; fields: Fields } | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retryLoad, setRetryLoad] = useState(0);
  const operation = useRef<{ key: string; id: string; attempted: boolean } | null>(null);
  const path = `/platform/collaboration/invoices/${encodeURIComponent(batchId)}/credit-insurance/`;

  useEffect(() => {
    const abort = new AbortController();
    setRecords([]); setLoading(true); setError("");
    void (async () => {
      let cursor: string | null = null;
      const seen = new Set<string>();
      const all = new Map<string, CreditRecord>();
      do {
        const params = new URLSearchParams();
        if (usesStaffLogin()) params.set("batch_id", batchId);
        if (cursor) params.set("cursor", cursor);
        const page: CreditPage = await collaborationRequest<CreditPage>(apiBaseUrl,
          `/platform/collaboration/credit-records${params.size ? `?${params}` : ""}`, undefined, abort.signal);
        for (const item of page.items) all.set(item.creditRecordId, item);
        if (abort.signal.aborted) return;
        setRecords([...all.values()]);
        cursor = page.hasMore ? page.nextCursor : null;
        if (page.hasMore && (!cursor || seen.has(cursor))) throw new Error("来源分页异常，尚未完整读取，请重试");
        if (cursor) seen.add(cursor);
      } while (cursor);
    })().catch(caught => { if (!abort.signal.aborted) setError(userFacingErrorMessage(caught)); })
      .finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [apiBaseUrl, batchId, retryLoad]);

  async function confirm(record: CreditRecord, mode: Mode, fields?: Fields) {
    if (busy || guard.blocked) return;
    const changes = fields ? changedCreditFields(record, fields) : undefined;
    const effectiveMode = changes && !Object.keys(changes).length ? "confirm" : mode;
    const choice = { creditRecordId: record.creditRecordId, sourceVersion: record.sourceVersion, mode: effectiveMode,
      ...(changes && Object.keys(changes).length ? { fields: changes } : {}) };
    const key = JSON.stringify(choice);
    if (operation.current?.key !== key) operation.current = { key, id: crypto.randomUUID(), attempted: false };
    const request = operation.current;
    const payload = { ...choice, requestId: request.id, expectedVersion: version };
    setBusy(true); setError("");
    try {
      // Preflight never writes Ledger. Exact retries use the durable receipt.
      if (!request.attempted) await collaborationRequest(apiBaseUrl, path + "preview", payload);
      if (usesStaffLogin() && effectiveMode === "writeback" && !request.attempted &&
          !await businessNotice.confirm({
            title: "确认写回 Ledger 客户信保资料？",
            summary: "本次修改会同时更新原客户资料。",
            confirmLabel: "确认写回", tone: "danger",
          })) return;
      request.attempted = true;
      await collaborationRequest(apiBaseUrl, path + "save", payload);
      await onSaved(); onClose();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
      // Keep edited facts/requestId while refreshing the optimistic version.
      try { await onSaved(); } catch { /* Keep the original error and draft. */ }
    } finally { setBusy(false); }
  }

  const search = query.trim().toLocaleLowerCase();
  const visible = records.filter(record => !search || [record.orderName, record.companyName, record.address, record.phone]
    .some(value => (value ?? "").toLocaleLowerCase().includes(search)));
  return <BusinessDialog title="整票信保抬头（必填）" size="wide" onCancel={busy ? undefined : onClose}
    description="独立保存本票信保选择，不参与客户匹配，不改变已生成文件。只有明确选择回写，才会修改 Ledger。"
    footer={<button type="button" disabled={busy} onClick={onClose}>关闭</button>}>
    <p>当前：{currentName || "未选择"}</p>
    {error ? <p role="alert">{error} <button type="button" disabled={busy || loading} onClick={() => setRetryLoad(value => value + 1)}>重新读取来源</button></p> : null}
    <input type="search" className="cellInput" aria-label="搜索信保抬头" placeholder="搜索简称、公司名称、地址或电话"
      value={query} onChange={event => setQuery(event.target.value)} disabled={busy} />
    <p role="status">{loading ? `正在读取信保来源，已读 ${records.length} 项…` : `已读取 ${records.length} 项，匹配 ${visible.length} 项`}</p>
    <div className="tableScrollFrame">
      <table className="denseBusinessTable" style={{ minWidth: 1000, tableLayout: "auto" }}>
        <thead><tr>{labels.map(([key, label]) => <th key={key}>{label}</th>)}<th>操作</th></tr></thead>
        <tbody>{visible.map(record => <tr key={record.creditRecordId}>
          {labels.map(([key]) => <td key={key} style={{ whiteSpace: "normal", overflowWrap: "anywhere" }}>{record[key] || "—"}</td>)}
          <td style={{ minWidth: 280 }}><div className="compactActionLine" style={{ flexWrap: "wrap" }}>
            <button type="button" disabled={busy || guard.blocked} onClick={() => void confirm(record, "confirm")}>确认</button>
            <button type="button" disabled={busy || guard.blocked} onClick={() => setEditing({ record, mode: "override", fields: fieldsOf(record) })}>修改后确认</button>
            {(!usesStaffLogin() || (staffCan("finance.write") && staffCan("customer.write"))) && <button type="button" disabled={busy || guard.blocked} onClick={() => setEditing({ record, mode: "writeback", fields: fieldsOf(record) })}>修改回写再确认</button>}
          </div></td>
        </tr>)}</tbody>
      </table>
    </div>
    {editing ? <section aria-label="修改本次信保信息">
      <h3>{editing.mode === "writeback" ? "修改 Ledger 来源后确认本票" : "仅修改本票信保信息"}</h3>
      <p>{editing.mode === "writeback" ? "提交后会修改 Ledger 的这条记录；信保选择仍不会改变发票客户识别。" : "以下修改仅属于本票，Ledger 原资料保持不变。"}</p>
      {labels.map(([key, label]) => <label key={key} style={{ display: "block" }}>{label}
        <input className="cellInput" value={editing.fields[key] ?? ""} disabled={busy}
          inputMode={key === "creditAmount" ? "decimal" : "text"}
          onChange={event => setEditing(previous => previous ? { ...previous, fields: { ...previous.fields, [key]: event.target.value } } : null)} />
      </label>)}
      {editing.mode === "writeback" ? <details open={!editing.fields.customerCode || !editing.fields.creditCode}>
        <summary>信用额度维护所需编码（普通名称、地址、电话修改不强制补填）</summary>
        <p>如果修改 CREDIT，Ledger 要求同时具备 CUSTOMER CODE 和 CREDIT CODE。可以在此明确填写，或先到 Ledger 补全；仅确认或仅修改本票不受影响。</p>
        {([['customerCode', 'CUSTOMER CODE'], ['creditCode', 'CREDIT CODE']] as const).map(([key, label]) =>
          <label key={key}>{label}<input className="cellInput" value={editing.fields[key] ?? ""} disabled={busy}
            onChange={event => setEditing(previous => previous ? { ...previous, fields: { ...previous.fields, [key]: event.target.value } } : null)} /></label>)}
      </details> : null}
      <div className="compactActionLine">
        <button type="button" disabled={busy} onClick={() => setEditing(null)}>取消修改</button>
        <button type="button" className="primaryButton" disabled={busy || guard.blocked}
          onClick={() => void confirm(editing.record, editing.mode, editing.fields)}>
          {busy ? "确认中…" : editing.mode === "writeback" ? "回写 Ledger 并确认" : "确认（仅本票）"}
        </button>
      </div>
    </section> : null}
  </BusinessDialog>;
}
