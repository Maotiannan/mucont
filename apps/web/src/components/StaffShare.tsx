"use client";

import { useEffect, useState } from "react";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { apiRequest } from "@/lib/apiRequest";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { BusinessDialog } from "@/components/page";

type Person = { userId: string; displayName: string; eligible: boolean };
type Props = { resource: "product" | "worklist"; ids: string[]; base: string; disabled?: boolean; onShared?: () => void };
type Current = {count:number; assigned:Record<string,number>; eligible:string[]};
type Preview = { added:number; removed:number; count: number; changed: number; previewHash: string };

async function request(url: string, payload?: unknown, signal?: AbortSignal) {
  const response = await apiRequest(url, payload ? {
    method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(payload), signal,
  } : { signal });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "暂时无法核实共享范围，请刷新后重试");
  return data;
}

export function StaffShare(props: Props) {
  const [open, setOpen] = useState(false);
  const feature = props.resource;
  const authorized=usesStaffLogin() && staffCan(feature + ".write") && staffCan(feature + ".read");
  const [checked,setChecked]=useState("");
  const api=resolveApiBaseUrl(props.base)+"/platform/auth/staff";
  const key=JSON.stringify([props.resource,props.ids]);
  useEffect(()=>{
    if(!authorized || !props.ids.length) return;
    const controller=new AbortController();
    const [resource,ids]=JSON.parse(key);
    const timer=setTimeout(()=>void request(api+"/shares/preview",{resource,ids,operation:"inspect",recipients:[],audience:resource==="product"?"SELECTED":undefined},controller.signal)
      .then(()=>{if(!controller.signal.aborted)setChecked(key);})
      .catch(()=>{if(!controller.signal.aborted)setChecked("");}),100);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[key,authorized,api,props.ids.length]);
  if (!authorized || (props.ids.length ? checked!==key : props.resource==="worklist")) return null;
  return <>
    <button type="button" className="secondaryButton" disabled={props.disabled}
      onClick={() => setOpen(true)}>共享</button>
    {open && <ShareDialog {...props} key={JSON.stringify(props.ids)} close={() => setOpen(false)} />}
  </>;
}

function ShareDialog({ resource, ids, base, close, onShared }: Props & { close: () => void }) {
  const url = resolveApiBaseUrl(base) + "/platform/auth/staff";
  const [users, setUsers] = useState<Person[]>([]);
  const [options,setOptions]=useState<Record<string,string[]>>({});
  const [current,setCurrent]=useState<Current>();
  const [query, setQuery] = useState("");
  const [selection, setSelection] = useState<string[]>([]);
  const [mode, setMode] = useState("ids");
  const [filter, setFilter] = useState("");
  const [audience, setAudience] = useState("SELECTED");
  const [operation, setOperation] = useState("add");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [done, setDone] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    void request(url + "/directory", undefined, controller.signal).then(data => {if(!controller.signal.aborted){setUsers(data.users);setOptions(data.options??{});}})
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, [url]);

  const range=JSON.stringify({resource,[mode]:mode==="ids"?ids:filter.trim()});
  const hasRange=mode==="ids"?ids.length>0:!!options[mode]?.includes(filter.trim());
  useEffect(()=>{
    setCurrent(undefined);
    setSelection([]);
    setError("");
    if(!hasRange)return;
    const controller=new AbortController();
    void request(url+"/shares/preview",{...JSON.parse(range),operation:"inspect",recipients:[],audience:resource==="worklist"?undefined:"SELECTED"},controller.signal)
      .then(data=>{if(!controller.signal.aborted)setCurrent(data);})
      .catch(err=>{if(!controller.signal.aborted)setError(err.message);});
    return ()=>controller.abort();
  },[url,range,hasRange]);
  const recipients = operation === "clear" ? [] : selection;
  const valid = !!current && hasRange && (audience !== "SELECTED" || operation === "clear" || selection.length > 0);
  async function apply() {
    setBusy(true);
    setError("");
    try {
      const payload = { resource, [mode]: mode === "ids" ? ids : filter.trim(), recipients,
        audience: resource === "worklist" ? undefined : audience,
        operation: audience !== "SELECTED" || operation === "clear" ? "replace" : operation, previewHash: preview?.previewHash };
      const result = await request(url + "/shares/" + (preview ? "execute" : "preview"), payload);
      if (preview) { setDone(true); onShared?.(); }
      else setPreview(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作未完成");
      setPreview(null);
    } finally { setBusy(false); }
  }
  return <BusinessDialog title={resource === "product" ? "共享产品" : "共享配货行"} size="small" layer="confirmation"
    description={resource !== "worklist" ? "仅共享所选资料的查看和使用权。按范围替换当前共享，以确认时的账号为准，不改变负责人和上级权限。" : "共享原行和剩余数量。本次操作不会加入出货单。"}
    onCancel={busy ? undefined : close} footer={<>
      <button type="button" className="secondaryButton" disabled={busy} onClick={close}>{done ? "关闭" : "取消"}</button>
      {preview && !done && <button type="button" disabled={busy} className="secondaryButton" onClick={() => setPreview(null)}>返回修改</button>}
      {!done && <button className="primaryButton" type="button" disabled={busy || !valid} onClick={() => void apply()}>
        {busy ? "核对中…" : preview ? "确认变更" : "预览范围"}</button>}
    </>}>
    <fieldset disabled={busy || !!preview} style={{minWidth:0,border:0,display:"grid",gap:10,padding:0}}>
      <select aria-label="共享范围" value={mode} onChange={event => { setMode(event.target.value); setFilter(""); }}>
        <option value="ids">勾选的 {ids.length} 项</option>
        {resource === "product" && <><option value="category">按分类</option><option value="factory">按工厂</option></>}
      </select>
      {mode !== "ids" && <>
        <input aria-label="搜索产品范围" list="share-range-options" placeholder={mode === "category" ? "搜索或选择分类" : "搜索或选择工厂"} value={filter} onChange={e => setFilter(e.target.value)} />
        <datalist id="share-range-options">{options[mode]?.map(option=><option key={option} value={option}/>)}</datalist>
      </>}
      {current && !done && <div aria-label="当前共享对象">
        <strong>当前共享 · {current.count} 项</strong>
        {!Object.keys(current.assigned).length && <span> 暂无接收人</span>}
        {Object.entries(current.assigned).map(([id,count])=><div key={id}>{users.find(u=>u.userId===id)?.displayName || "原接收人"} · {count===current.count?"全部":"部分"}（{count}/{current.count}）</div>)}
      </div>}
      {resource !== "worklist" && <select aria-label="接收范围" value={audience} onChange={e => {setAudience(e.target.value); setSelection([]);setOperation("add");}}>
        <option value="SELECTED">指定账号</option>
        <option value="OWNER_UP">仅负责人及上级</option>
        <option value="TREE">负责人及上下级</option>
        <option value="BRANCH">所属分支</option>
        <option value="ALL">全部获准内部人员</option>
      </select>}
      {audience === "SELECTED" && <select aria-label="共享操作" value={operation} onChange={e => {setOperation(e.target.value);setSelection([]);}}>
        <option value="add">增加接收人</option><option value="remove">移除接收人</option><option value="clear">撤销全部共享</option>
      </select>}
      {audience === "SELECTED" && operation !== "clear" && <>
        <input aria-label="搜索账号" placeholder="搜索内部账号" value={query} onChange={e => setQuery(e.target.value)} />
        <div style={{display:"flex",flexWrap:"wrap",gap:4}}>{users.filter(u => selection.includes(u.userId)).map(u =>
          <button className="secondaryButton" type="button" key={u.userId} onClick={() => setSelection(s => s.filter(id => id !== u.userId))}>{u.displayName} ×</button>)}</div>
        <div style={{display:"grid",gap:8,maxHeight:"28dvh",overflowY:"auto"}}>
          {users.filter(u => u.displayName.toLowerCase().includes(query.trim().toLowerCase())).map(u =>
            <label key={u.userId}><input type="checkbox" checked={selection.includes(u.userId)} disabled={operation==="remove" ? !current?.assigned[u.userId] : !current?.eligible.includes(u.userId)}
              onChange={() => setSelection(s => s.includes(u.userId) ? s.filter(id => id !== u.userId) : [...s,u.userId])} />
              {u.displayName}{!u.eligible && "（不可接收）"}</label>)}
        </div>
      </>}
    </fieldset>
    {error && <p role="alert">{error}</p>}
    {preview && <p role="status">共 {preview.count} 项，{done ? "已变更" : "将变更"} {preview.changed} 项。新增 {preview.added} 项授权，移除 {preview.removed} 项授权。</p>}
  </BusinessDialog>;
}
