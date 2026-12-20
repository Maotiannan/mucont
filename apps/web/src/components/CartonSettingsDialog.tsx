"use client";

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { BusinessDialog, useBusinessLeaveParticipant, useBusinessNotice, useDatabaseMutationGuard } from "@/components/page";
import { fetchCartonSettings, previewCartonSettings, saveCartonSettings,
  type CartonSettings, type CartonParameters, type CartonSettingsAction, type CartonSettingsTarget } from "@/lib/shipmentWorkflow";
import { isBusinessRequestAbort } from "@/lib/businessQueryCache";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import { volumeFromDimensionsText } from "@/lib/businessPiCalculations";

const fields: Array<[keyof CartonParameters, string]> = [
  ["outer_capacity", "外箱装量"], ["outer_gross_weight", "单箱毛重（kg）"], ["outer_net_weight", "单箱净重（kg）"],
  ["outer_length", "长（cm）"], ["outer_width", "宽（cm）"], ["outer_height", "高（cm）"], ["outer_volume", "单箱体积（m³）"],
];
const metricFields = [["packages", "外箱数"], ["gross_weight", "总毛重（kg）"], ["net_weight", "总净重（kg）"], ["cbm", "总体积（m³）"]] as const;
const display = (value: string) => Number(value).toLocaleString("zh-CN", { maximumFractionDigits: 6 });

export function CartonSettingsDialog({ target, row_id, label, apiBaseUrl, actorAccountId, onSaved, onClose }: CartonSettingsTarget & {
  label: string; apiBaseUrl?: string; actorAccountId: string; onSaved: (saved: CartonSettings) => Promise<void>; onClose: () => void;
}) {
  const [current, setCurrent] = useState<CartonSettings | null>(null);
  const [draft, setDraft] = useState<CartonParameters | null>(null);
  const [preview, setPreview] = useState<CartonSettings | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadRevision, setLoadRevision] = useState(0);
  const busyRef = useRef(false);
  const draftRef = useRef(draft);
  const currentRef = useRef(current);
  const storage = useDatabaseMutationGuard();
  const notice = useBusinessNotice();
  draftRef.current = draft;
  currentRef.current = current;
  const dirty = () => Boolean(currentRef.current && draftRef.current
    && JSON.stringify(currentRef.current.parameters) !== JSON.stringify(draftRef.current));

  useBusinessLeaveParticipant({ id: `cartons:${target}:${row_id}`, label: `外箱设置 ${label}`,
    isDirty: dirty, isSaving: () => busyRef.current, save: () => persist("save") });

  useEffect(() => {
    const controller = new AbortController();
    setCurrent(null); setDraft(null); setError(null);
    fetchCartonSettings({ apiBaseUrl, payload: { target, row_id }, signal: controller.signal })
      .then((result) => { setCurrent(result); setDraft(result.parameters); })
      .catch((caught) => { if (!isBusinessRequestAbort(caught)) setError(userFacingErrorMessage(caught)); });
    return () => controller.abort();
  }, [apiBaseUrl, target, row_id, loadRevision]);

  useEffect(() => {
    if (!current || !draft || !current.editable) return;
    const controller = new AbortController();
    setPreview(null); setPreviewBusy(true);
    const timer = setTimeout(() => {
      previewCartonSettings({ apiBaseUrl, signal: controller.signal, payload: request("save", current, draft) })
        .then((result) => { setPreview(result); setError(null); })
        .catch((caught) => { if (!isBusinessRequestAbort(caught)) setError(userFacingErrorMessage(caught)); })
        .finally(() => { if (!controller.signal.aborted) setPreviewBusy(false); });
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [apiBaseUrl, current, draft]);

  function request(action: CartonSettingsAction, detail: CartonSettings, values: CartonParameters) {
    return { target, row_id, action, parameters: Object.fromEntries(Object.entries(values).map(([key, value]) => [key, value.trim() || "0"])) as CartonParameters,
      expected_version: detail.row_version, expected_product_digest: detail.product_digest, actor_account_id: actorAccountId };
  }

  async function persist(action: CartonSettingsAction) {
    if (busyRef.current) throw new Error("外箱参数正在保存，请稍候");
    if (!current || !draft || !storage.ensureWritable()) throw new Error(storage.reason || "外箱参数尚未加载");
    busyRef.current = true; setBusy(true); setError(null);
    try {
      const payload = request(action, current, action === "read_product" ? current.product_parameters! : draft);
      // Save revalidates version, product digest and metrics in one transaction.
      const result = await notice.run({ pending: { title: "正在保存外箱参数" }, success: { title: "外箱参数和物流总量已保存" } },
        () => saveCartonSettings({ apiBaseUrl, payload }));
      setCurrent(result); setDraft(result.parameters);
      currentRef.current = result; draftRef.current = result.parameters;
      try {
        await onSaved(result);
      } catch (caught) {
        notice.warn("carton-refresh", { title: "外箱参数已保存，显示刷新失败", summary: userFacingErrorMessage(caught) });
      }
      onClose();
    } finally { busyRef.current = false; setBusy(false); }
  }

  function save(action: CartonSettingsAction) { void persist(action).catch((caught) => setError(userFacingErrorMessage(caught))); }
  async function close() {
    if (busyRef.current) return;
    if (!dirty() || await notice.confirm({ title: "放弃未保存的外箱参数？", summary: "本行和产品库都不会写入。", confirmLabel: "放弃修改" })) onClose();
  }
  const dimensionsComplete = draft && [draft.outer_length, draft.outer_width, draft.outer_height].every((value) => Number(value) > 0);
  const volume = dimensionsComplete && draft
    ? volumeFromDimensionsText(`${draft.outer_length}×${draft.outer_width}×${draft.outer_height}`)?.outerVolume
    : draft?.outer_volume;
  const disabled = busy || storage.blocked || !current?.editable;

  return <BusinessDialog title="外箱设置" description={label} size="medium" onCancel={() => void close()}
    headerAction={<button className="iconButton" aria-label="关闭外箱设置" disabled={busy} onClick={() => void close()}><X size={18} /></button>}
    footer={<>
      <button className="secondaryButton" disabled={busy} onClick={() => void close()}>取消</button>
      <button className="secondaryButton" disabled={disabled || !current?.product_parameters} title={!current?.product_parameters ? "当前行没有有效的关联产品" : "读取产品库参数并立即保存当前行"} onClick={() => save("read_product")}>从产品库同步并保存</button>
      <button className="secondaryButton" disabled={disabled || !preview || previewBusy || !current?.product_parameters} onClick={() => save("write_product")}>写入产品库并保存</button>
      <button className="primaryButton" disabled={disabled || !preview || previewBusy} onClick={() => save("save")}>{busy ? "保存中…" : "保存当前行"}</button>
    </>}>
    {error ? <p className="errorBanner" role="alert">{error}</p> : null}
    {!current ? <p>{error ? <button className="secondaryButton" onClick={() => setLoadRevision((value) => value + 1)}>重新读取</button> : "正在读取外箱参数…"}</p> : <>
      {current.blocked_reason || storage.blocked ? <p role="status">{current.blocked_reason || storage.reason}</p> : null}
      <p className="cartonSettingsHint">{target === "worklist" ? "待出货" : "本次出货"}数量 {display(current.quantity)}。保存会重算下列物流总量，覆盖原人工值；产品数量保持不变。</p>
      <div className="cartonSettingsGrid">{fields.map(([key, text]) => <label key={key}>{text}<input inputMode="decimal" aria-label={text}
        disabled={disabled || (key === "outer_volume" && Boolean(dimensionsComplete))} value={key === "outer_volume" ? volume ?? "" : draft?.[key] ?? ""}
        onChange={(event) => setDraft((value) => {
          if (!value) return value;
          const next = { ...value, [key]: event.target.value };
          if (["outer_length", "outer_width", "outer_height"].includes(key)) {
            const computed = volumeFromDimensionsText(`${next.outer_length}×${next.outer_width}×${next.outer_height}`);
            if (computed) next.outer_volume = computed.outerVolume;
          }
          return next;
        })} /></label>)}</div>
      <p className="cartonSettingsHint">长宽高完整且大于 0 时，体积自动计算；尺寸不完整时可手填单箱体积。</p>
      <div className="cartonSettingsMetrics" aria-live="polite">{metricFields.map(([key, text]) => <div key={key}><span>{text}</span><strong>{previewBusy ? "…" : preview ? display(preview.metrics[key]) : "—"}</strong></div>)}</div>
      {!current.product_parameters ? <p className="cartonSettingsHint">当前行没有有效的关联产品，可保存当前行，产品库双向同步不可用。</p> : null}
    </>}
  </BusinessDialog>;
}
