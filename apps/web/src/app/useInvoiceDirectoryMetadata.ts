"use client";

import { useRef, useState } from "react";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { useBusinessLeaveParticipant } from "@/components/page";
import { createSerialMutationQueue } from "@/lib/autosaveScheduler";
import { saveInvoiceHeader, fetchInvoiceBatchDetail, ShipmentWorkflowApiError, type InvoiceBatch, type InvoiceBatchDetail } from "@/lib/shipmentWorkflow";
import { metadataFieldsUnchanged } from "@/lib/invoiceDirectoryMetadata";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";

export type InvoiceDateField = "departure_date" | "estimated_arrival_date" | "release_date";
type Draft = Partial<Record<InvoiceDateField, string>>;

/** Per-invoice saves serialize dates while other rows, reads and files remain usable. */
export function useInvoiceDirectoryMetadata(batches: InvoiceBatch[], onSaved: (value: InvoiceBatchDetail) => void,
  apiBaseUrl: string | undefined, actorAccountId: string) {
  const current = useRef({ batches, onSaved });
  current.current = { batches, onSaved };
  const pending = useRef(new Map<string, Draft>());
  const versions = useRef(new Map<string, number>());
  const bases = useRef(new Map<string, InvoiceBatch>());
  const queues = useRef(new Map<string, ReturnType<typeof createSerialMutationQueue>>());
  const active = useRef(new Set<string>());
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [feedback, setFeedback] = useState<Record<string, { text: string; failed: boolean; conflict?: boolean }>>({});
  const scheduler = useAutosaveScheduler(flush, () => undefined);

  function edit(batch: InvoiceBatch, field: InvoiceDateField, value: string) {
    if (!pending.current.has(batch.id)) {
      versions.current.set(batch.id, Math.max(batch.row_version, versions.current.get(batch.id) ?? 0));
      bases.current.set(batch.id, batch);
    }
    const next = { ...pending.current.get(batch.id), [field]: value };
    pending.current.set(batch.id, next);
    setDrafts(previous => ({ ...previous, [batch.id]: next }));
    setFeedback(previous => ({ ...previous, [batch.id]: { text: "待保存", failed: false } }));
    scheduler.schedule(batch.id, 500);
  }

  async function flush(id: string): Promise<void> {
    scheduler.cancel(id);
    if (!queues.current.has(id)) queues.current.set(id, createSerialMutationQueue());
    return queues.current.get(id)!.run(async () => {
      const sent = { ...pending.current.get(id) };
      if (!Object.keys(sent).length) return;
      active.current.add(id);
      setFeedback(previous => ({ ...previous, [id]: { text: "保存中", failed: false } }));
      try {
        const latest = bases.current.get(id) ?? current.current.batches.find(batch => batch.id === id);
        if (!latest) throw new Error("发票已不在当前目录，请保留修改并重新打开");
        const save = (version: number) => saveInvoiceHeader({ apiBaseUrl, payload: {
          invoice_batch_id: id, expected_version: version,
          actor_account_id: actorAccountId,
          ...Object.fromEntries(Object.entries(sent).map(([key, value]) => [key, value || null])),
        } });
        let next: InvoiceBatchDetail;
        try { next = await save(versions.current.get(id) ?? latest.row_version); }
        catch (error) {
          if (!(error instanceof ShipmentWorkflowApiError) || error.status !== 409) throw error;
          const fresh = await fetchInvoiceBatchDetail({ apiBaseUrl, fresh: true, payload: { invoice_batch_id: id } });
          current.current.onSaved(fresh);
          if (!metadataFieldsUnchanged(Object.keys(sent) as InvoiceDateField[], latest, fresh.batch)) {
            const conflict = new Error("日期已被其他操作修改，本次输入已保留。请核对最新资料后再修改。");
            Object.assign(conflict, { metadataConflict: true });
            throw conflict;
          }
          // Only rebase when every field we write is unchanged; unrelated local saves are safe.
          next = await save(fresh.batch.row_version);
        }
        versions.current.set(id, next.batch.row_version);
        bases.current.set(id, next.batch);
        const remaining = { ...pending.current.get(id) };
        for (const key of Object.keys(sent) as InvoiceDateField[]) {
          if (remaining[key] === sent[key]) delete remaining[key];
        }
        if (Object.keys(remaining).length) pending.current.set(id, remaining);
        else pending.current.delete(id);
        setDrafts(previous => ({ ...previous, [id]: remaining }));
        current.current.onSaved(next);
        setFeedback(previous => ({ ...previous, [id]: { text: Object.keys(remaining).length ? "待保存" : "已保存", failed: false } }));
      } catch (error) {
        setFeedback(previous => ({ ...previous, [id]: { text: userFacingErrorMessage(error), failed: true,
          conflict: Boolean((error as { metadataConflict?: boolean })?.metadataConflict) } }));
        throw error;
      } finally { active.current.delete(id); }
    });
  }

  async function flushAll() {
    do { await Promise.all([...new Set([...pending.current.keys(), ...active.current])].map(flush)); }
    while (pending.current.size > 0 || active.current.size > 0);
  }
  async function reload(id: string) {
    scheduler.cancel(id);
    const fresh = await fetchInvoiceBatchDetail({ apiBaseUrl, fresh: true, payload: { invoice_batch_id: id } });
    pending.current.delete(id);
    versions.current.set(id, fresh.batch.row_version);
    bases.current.set(id, fresh.batch);
    setDrafts(previous => ({ ...previous, [id]: {} }));
    setFeedback(previous => ({ ...previous, [id]: { text: "已读取最新资料，请重新修改", failed: false } }));
    current.current.onSaved(fresh);
  }
  useBusinessLeaveParticipant({ id: "invoice-directory-metadata", label: "发票目录资料",
    isDirty: () => pending.current.size > 0, isSaving: () => active.current.size > 0, save: flushAll });
  return { drafts, feedback, edit, flush, flushAll, reload };
}
