"use client";

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { apiRequest } from "@/lib/apiRequest";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import type { CustomerMasterRow } from "@/lib/customers";

type Fields = {name: string; company: string; aliases: string; address: string; phone: string; mark: string};
const labels = {name: "客户简称", company: "公司名称", aliases: "订单别名（ORDER NO）", phone: "电话", address: "公司地址", mark: "唛头"};
const keys = Object.keys(labels) as (keyof Fields)[];
export function LocalCustomerEditor({apiBaseUrl,row,onClose,onSaved}:{
  apiBaseUrl: string; row: CustomerMasterRow | null; onClose: () => void; onSaved: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [fields, setFields] = useState<Fields>({name:row?.display_name ?? "",company:row?.legal_name ?? "",
    aliases:row?.order_names.join(", ") ?? "", phone:row?.phone ?? "", address:row?.billing_address ?? "",mark:row?.marks?.[0] ?? ""});
  const [confirmation, setConfirmation] = useState<{preview:string;values:Omit<Fields,"aliases"> & {aliases:string[]}} | null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  useEffect(() => { const el=dialog.current!; el.showModal(); return () => el.close(); }, []);
  async function save() {
    if (busy) return;
    setBusy(true);setError("");
    const body = confirmation ? {...confirmation.values, preview: confirmation.preview} : {
      ...fields,id:row?.customer_id ?? null,revision:row?.source_updated_at ?? null,
      aliases:fields.aliases.split(/[,，;；\n]/).map(s=>s.trim()).filter(Boolean)};
    try {
      const response = await apiRequest(resolveApiBaseUrl(apiBaseUrl) + "/customers/local/" + (confirmation ? "execute" : "preview"), {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
      const data=await response.json();
      if (!response.ok) throw new Error(typeof data.detail==="string" ? data.detail : "请检查必填项和字段长度");
      if (confirmation) onSaved(); else setConfirmation(data);
    } catch (e) { setError(e instanceof Error ? e.message : "客户保存失败"); }
    finally { setBusy(false); }
  }
  return <dialog ref={dialog} className="mcDialog" aria-labelledby="customer-editor-title"
    onCancel={e=>{ e.preventDefault(); if(!busy)onClose(); }}>
    <form onSubmit={e=>{e.preventDefault();void save();}}>
      <header><h2 id="customer-editor-title">{confirmation ? "确认客户资料" : row ? "编辑客户" : "新建客户"}</h2>
        <button type="button" aria-label="关闭" className="mcIcon" disabled={busy} onClick={onClose}><X size={18}/></button></header>
      <div className="mcFields">{keys.map(key=>{
        const props={value:fields[key],onChange:(e:{target:{value:string}})=>setFields({...fields,[key]:e.target.value}),
          placeholder:key==="aliases"?"多个别名用逗号分隔":key==="company"?"留空时使用客户简称":undefined};
        const value=confirmation?.values[key];
        return <label key={key} data-field={key}><span>{labels[key]}</span>
          {confirmation ? <strong>{(Array.isArray(value)?value.join(" · "):value) || (key==="company"?confirmation.values.name:"—")}</strong>
            : key==="mark" || key==="address" ? <textarea {...props} rows={2} /> :
            <input {...props} required={key==="name"} maxLength={key==="name"?128:key==="company"?255:key==="phone"?64:1500}/>}</label>;
      })}</div>
      {error && <p role="alert" className="formError">{error}</p>}
      <footer><button type="button" className="secondaryButton" disabled={busy}
        onClick={()=>confirmation ? setConfirmation(null) : onClose()}>{confirmation?"返回修改":"取消"}</button>
        <button type="submit" className="primaryButton" disabled={busy}>{busy?"处理中…":confirmation?"确认保存":"预览资料"}</button></footer>
    </form>
  </dialog>;
}
