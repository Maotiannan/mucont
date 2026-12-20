"use client";

import { useRef, useState } from "react";
import { Save, Settings2, X } from "lucide-react";
import { useBusinessLeaveParticipant } from "@/components/page";
import type { InvoiceBatchDetail } from "@/lib/shipmentWorkflow";
import { buildInvoiceFreightAllocationRows, freightTableTotals, freightTableValid, type InvoiceFreightTableRow } from "@/lib/invoiceFreightTable";

export function InvoiceFreightAllocationTable({ detail, disabled, onSave }: {
  detail: InvoiceBatchDetail; disabled: boolean; onSave: (rows: InvoiceFreightTableRow[]) => Promise<void>;
}) {
  const [draft, setDraft] = useState<InvoiceFreightTableRow[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const current = buildInvoiceFreightAllocationRows(detail);
  const rows = draft ?? current;
  const totals = freightTableTotals(rows);
  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(current.map(({customer_id,freight_allocation,volume,packages}) => ({customer_id,freight_allocation,volume,packages})));
  const latest = useRef({ dirty, saving }); latest.current = { dirty, saving };
  useBusinessLeaveParticipant({ id: `invoice-freight-table:${detail.batch.id}`, label: "手工运费分配",
    isDirty: () => latest.current.dirty, isSaving: () => latest.current.saving,
    save: async () => { if (latest.current.dirty) throw new Error("运费分配尚未保存，请先点击运费表旁的保存按钮，或放弃修改"); },
    discard: () => { setDraft(null); latest.current.dirty = false; },
  });
  async function save() {
    if (!draft || !freightTableValid(draft)) return;
    setSaving(true); setError("");
    try { await onSave(draft); setDraft(null); latest.current.dirty = false; }
    catch (caught) { setError(caught instanceof Error ? caught.message : "运费分配保存失败，请重试"); }
    finally { setSaving(false); }
  }
  const format = (value: number, digits: number, maxDigits = digits) => value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: maxDigits });
  return <section className="invoiceFreightAllocationSection" aria-label="运费分配明细">
    <div className="invoiceFreightAllocationHeader">
      <strong>运费分配明细</strong>
      <button type="button" className="iconMiniButton" aria-label="编辑运费分配" title="手动调整运费、体积和件数" disabled={disabled || saving || draft !== null}
        onClick={() => { setDraft(current.map(({customer_id,freight_allocation,volume,packages}) => ({customer_id,freight_allocation,volume,packages}))); setError(""); }}><Settings2 size={14} /></button>
      <button type="button" className="iconMiniButton" aria-label="保存运费分配" title="保存运费分配" disabled={disabled || saving || !draft || !freightTableValid(rows)} onClick={() => void save()}><Save size={14} /></button>
      {draft ? <button type="button" className="iconMiniButton" aria-label="取消运费修改" disabled={saving} onClick={() => { setDraft(null); setError(""); }}><X size={14} /></button> : null}
      <span>{saving ? "正在保存…" : draft ? "修改后点击保存；体积和件数仅用于运费分配表。" : "按客户汇总，生成文件时同步写入 INV。"}</span>
    </div>
    {error ? <p className="fieldError" role="alert">{error}</p> : null}
    <div className="denseBusinessTableWrap invoiceFreightAllocationWrap"><table className="denseBusinessTable invoiceFreightAllocationTable">
      <thead><tr><th>ORDER</th><th>FREIGHT CHARGE</th><th>VOLUME</th><th>PACKAGES</th></tr></thead>
      <tbody>{rows.map((row, index) => <tr key={row.customer_id}>
        <td className="invoiceFreightOrderCell">{current.find(c => c.customer_id === row.customer_id)?.orderText || "—"}</td>
        {(["freight_allocation", "volume", "packages"] as const).map((key, position) => <td key={key}>
          {draft ? <input className="cellInput" inputMode="decimal" aria-label={`${current.find(c => c.customer_id === row.customer_id)?.orderText} ${["FREIGHT CHARGE","VOLUME","PACKAGES"][position]}`}
            disabled={disabled || saving} value={row[key]} onChange={event => setDraft(values => values?.map((r,i) => i === index ? {...r,[key]:event.target.value} : r) ?? null)} />
                : position === 0 && !current[index]?.hasFreight ? "未分配" : `${position === 0 ? "USD " : ""}${format(Number(row[key]), position === 2 ? 0 : 2, [2,6,4][position])}`}
        </td>)}
      </tr>)}<tr className="invoiceFreightTotalRow"><td>TOTAL:</td><td>USD {format(totals.freight,2)}</td><td>{format(totals.volume,2,6)}</td><td>{format(totals.packages,0,4)}</td></tr></tbody>
    </table></div>
  </section>;
}
