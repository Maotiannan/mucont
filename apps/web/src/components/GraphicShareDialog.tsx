"use client";

import { Building2, Globe2, Network, Search, UserCheck, Users, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { apiRequest } from "@/lib/apiRequest";
import { BusinessDialog, useBusinessNotice } from "./page";

export const audiences = {
  SELECTED: "指定账号",
  OWNER_UP: "仅负责人及上级",
  TREE: "负责人及上下级",
  BRANCH: "所属分支",
  ALL: "全部获准内部人员",
};
type Audience = keyof typeof audiences;
const icons = { SELECTED: Users, OWNER_UP: UserCheck, TREE: Network, BRANCH: Building2, ALL: Globe2 };
const scopeHints = {
  OWNER_UP: "取消所选图形的所有额外共享。",
  TREE: "分别按每张图形负责人的管理树共享。",
  BRANCH: "分别按每张图形负责人的所属分支共享。",
  ALL: "包括其他分支内已获准使用本站的人员。",
};

type Current = {
  scopes?: Partial<Record<Audience, number>>;
  count: number;
  assigned: Record<string, number>;
  eligible: string[];
  alreadyOwned?: string[];
  users: { userId: string; displayName: string }[];
};
type Preview = { added: number; removed: number; changed: number; previewHash: string; skipped?: { userId: string; category: string }[] };
type Props = { resource?: "graphic" | "factory" | "standard"; ids: string[]; base: string; close: () => void; refresh: () => Promise<void> };

export function GraphicShareDialog({ ids, base, close, refresh, resource = "graphic" }: Props) {
  const standard = resource === "standard";
  const factory = resource !== "graphic";
  const unit = standard ? "份" : factory ? "家" : "张";
  const noun = standard ? "品类模板" : factory ? "工厂" : "图形";
  const notice = useBusinessNotice();
  const url = resolveApiBaseUrl(base) + "/platform/auth/staff/shares/";
  const [current, setCurrent] = useState<Current>();
  const [revision, setRevision] = useState(0);
  const [audience, setAudience] = useState<Audience>("SELECTED");
  const byAccount = audience === "SELECTED";
  const [operation, setOperation] = useState<"add" | "remove">("add");
  const [selected, setSelected] = useState<string[]>([]);
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [completed, setCompleted] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void apiRequest(url + "preview", {
      method: "POST", headers: {"Content-Type":"application/json"}, signal: controller.signal,
      body: JSON.stringify({ resource, ids, operation:"inspect", recipients:[] }),
    }).then(async response => {
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (!controller.signal.aborted) setCurrent(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("无法读取共享状态，请刷新后重试。");
    });
    return () => controller.abort();
  }, [url, ids, revision, resource]);

  const names = new Map(current?.users.map(person => [person.userId, person.displayName]));
  const people = Array.from(new Set([...Object.keys(current?.assigned ?? {}), ...current?.eligible ?? [], ...current?.alreadyOwned ?? []]));
  const label = (id: string) => names.get(id) ?? "原接收人 " + id;
  const canSubmit = !busy && !!current && (!byAccount || selected.length > 0) && preview?.changed !== 0;
  function resetSelection(next: Audience) {
    setAudience(next);
    setOperation("add");
    setSelected([]);
    setSelectedOnly(false);
    setQuery("");
    setPreview(undefined);
    setError("");
  }

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    setError("");
    try {
      const response = await apiRequest(url + (preview ? "execute" : "preview"), {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({
          resource, ids, previewHash: preview?.previewHash,
          ...(factory ? { audience, operation: "replace", recipients: byAccount ? selected : [] } : byAccount ? { operation, recipients: selected } : { audience, operation: "replace", recipients: [] }),
        }),
      });
      if (response.status === 409) {
        resetSelection("SELECTED");
        setCurrent(undefined);
        setError("共享状态已变化，已重新读取，请重新选择并预览。");
        setRevision(n => n + 1);
        await refresh();
        return;
      }
      if (!response.ok) throw new Error();
      if (preview) {
        if (standard && preview.skipped?.length) {
          setCompleted(true);
          return;
        }
        notice.succeed(resource + "-sharing", { title: `已更新 ${preview.changed} ${unit}${noun}的共享设置` });
        await refresh();
        close();
      } else setPreview(await response.json());
    } catch {
      if (preview) {
        setCurrent(undefined);
        resetSelection("SELECTED");
        setError("未能确认结果，请核对重新读取的共享状态。");
        setRevision(n => n + 1);
        await refresh();
      } else setError("预览失败，请重新核对权限。");
    } finally { setBusy(false); }
  }

  const focusTarget = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (current) focusTarget.current?.focus();
  }, [current, preview]);

  const adding = operation === "add";
  const visible = selectedOnly ? selected : people.filter(id => (adding || current?.assigned[id]) &&
    label(id).toLowerCase().includes(query.trim().toLowerCase()));
  const removing = !!preview?.removed;
  const changeLabel = byAccount && !factory ? (adding ? "新增共享" : "取消共享") : "更新共享范围";
  const confirmLabel = byAccount && !factory ? "确认" + changeLabel :
    audience === "OWNER_UP" ? "确认取消额外共享" : "确认更新范围";

  return <BusinessDialog title={completed ? "共享设置已更新" : preview ? "确认共享变更" : standard ? "品类模板共享设置" : factory ? "共享工厂资料" : "共享图形资产"} layer="confirmation"
    className="graphicShareDialog" onCancel={busy ? undefined : close}
    headerAction={<button type="button" className="graphicClose" aria-label="关闭" disabled={busy} onClick={close}><X size={18}/></button>}
    description={`已选 ${ids.length} ${unit}${noun}${factory && current?.scopes
      ? " · 当前 " + Object.entries(current.scopes).map(([key, count]) => audiences[key as Audience] + " " + count + " " + unit).join("、")
      : current ? " · 当前已共享 " + Object.keys(current.assigned).length + " 人" : ""}`}
    footer={completed ? <button type="button" className="primaryButton" onClick={close}>完成</button> : <>
      {!preview && byAccount && current && <button type="button" className="graphicChosen" disabled={busy || (!selectedOnly && !selected.length)}
        aria-pressed={selectedOnly} onClick={() => { setSelectedOnly(!selectedOnly); setQuery(""); }}>
        {selectedOnly ? "查看全部" : `已选 ${selected.length} 人`}
      </button>}
      <button type="button" className="secondaryButton graphicAction" disabled={busy}
        onClick={preview ? () => setPreview(undefined) : close}>{preview ? "返回修改" : "取消"}</button>
      <button type="button" className="primaryButton graphicAction" data-removing={removing} disabled={!canSubmit}
        onClick={() => void submit()}>{busy ? "核对中…" : !preview ? "预览变更" : preview.changed ? confirmLabel : "无需变更"}</button>
    </>}>
    {error && <p className="graphicWarning" role="alert">{error}</p>}
    {!current && !error && <p role="status">正在读取共享状态…</p>}
    {current && <div ref={focusTarget} tabIndex={-1} className="graphicShareContent" aria-label={preview ? "共享变更预览" : "接收范围"}>
      {preview ? <div className="graphicReview" role="status">
        <h3>{changeLabel} · {byAccount ? selected.length + " 人" : audiences[audience]}</h3>
        {byAccount && <div className="graphicNames">{selected.map(label).join("、")}</div>}
        <div className="graphicCounts">
          <span>变更{noun}<strong>{preview.changed} {unit}</strong></span>
          <span>新增授权<strong>{preview.added} 项</strong></span>
          <span data-removing={removing}>移除授权<strong>{preview.removed} 项</strong></span>
        </div>
        {standard && !!preview.skipped?.length && <div className="graphicWarning">
          {preview.skipped.map(({userId, category}) => <p key={JSON.stringify([userId, category])}>
            {label(userId)} 已有「{category}」模板，{completed ? "未共享" : "将跳过"}。
          </p>)}
        </div>}
        {completed ? <p>其余变更已保存。</p> : !preview.changed && preview.skipped?.length ? <p>没有可提交的变更。</p> : !preview.changed ? <p>所选{noun}的共享状态已符合要求，无需提交。</p> :
          removing && <p className="graphicWarning">{factory ? `范围外的账号将不再通过本次共享查看这些${noun}。` : byAccount ? "将取消对所选账号的共享。" :
            audience === "OWNER_UP" ? "将取消所选图形的所有额外共享。" : "范围外的账号将不再通过本次共享查看这些图形。"}原有权限不变。</p>}
      </div> : <fieldset className="graphicSharePeople" disabled={busy}>
        <div className="graphicScopes" role="radiogroup" aria-label="接收范围">
          <h3>接收范围</h3>
          {(Object.keys(audiences) as Audience[]).map(key => {
            const Icon = icons[key];
            return <label key={key}>
              <input type="radio" name="graphicAudience" value={key} checked={audience === key} onChange={() => resetSelection(key)} />
              <Icon size={16} aria-hidden="true"/>{audiences[key]}
            </label>;
          })}
        </div>
        {byAccount ? <div className="graphicRecipients">
          {!factory && <div className="graphicModes">{(["add","remove"] as const).map(mode =>
            <button type="button" key={mode} aria-pressed={operation === mode}
              onClick={() => { if (mode !== operation) { resetSelection("SELECTED"); setOperation(mode); } }}>
              {mode === "add" ? "新增共享人" : "取消共享"}
            </button>)}</div>}
          {selectedOnly ? <h3>已选 {selected.length} 人 · 取消勾选即可移除</h3> :
          <label className="graphicSearch"><Search size={16} aria-hidden="true"/>
            <input type="search" aria-label="搜索接收人" placeholder="搜索接收人" value={query} onChange={e => setQuery(e.target.value)} />
          </label>}
          <div className="graphicShareList" key={selectedOnly ? "chosen" : query}>
            {visible.map(id => {
              const count = current.assigned[id] ?? 0;
              const inactive = !current.eligible.includes(id);
              return <label key={id}>
                <input type="checkbox" checked={selected.includes(id)}
                  disabled={(adding && (inactive || (!factory && count === current.count))) || (selected.length >= 200 && !selected.includes(id))}
                  onChange={() => setSelected(old => old.includes(id) ? old.filter(item => item !== id) : [...old,id])} />
                <span>{label(id)}</span>
                <small data-state={count === current.count ? "full" : count ? "partial" : "none"}>
                  {current.alreadyOwned?.includes(id) ? (inactive ? "已有全部品类模板 · " : "已有部分模板，将跳过 · ") : inactive && "不可新增 · "}{count ? `已共享 ${count}/${current.count} ${unit}` : "未共享"}
                </small>
              </label>;
            })}
            {!visible.length && <p>{selectedOnly ? "还没有选择账号" : query ? "未找到匹配的账号" : adding ? "暂无可选账号" : "暂无可取消的共享"}</p>}
          </div>
          <small>{selected.length === 200 ? "已达单次 200 人上限" : factory ? "将以勾选名单替换原共享范围。取消全部共享请选择仅负责人及上级。" : "仅变更勾选的人，其他共享人不变。"}</small>
        </div> : <div className="graphicScopeDetail">
          <h3>{audiences[audience]}</h3>
          <p>{standard ? scopeHints[audience].replaceAll("图形","品类模板").replace("每张","每份") : factory ? scopeHints[audience].replace("每张图形", "每家工厂").replace("图形", "工厂") : scopeHints[audience]}</p>
          <p className="graphicWarning">更新共享范围后，范围外的账号将不再通过本次共享查看这些{noun}。</p>
          <small>{factory ? "随组织关系自动更新" : "按当前名单生效"}{standard ? "，仅共享已保存的品类标准，不包含产品或客户专属内容。" : "，负责人和上级的原有权限不变。"}</small>
        </div>}
      </fieldset>}
    </div>}
  </BusinessDialog>;
}
