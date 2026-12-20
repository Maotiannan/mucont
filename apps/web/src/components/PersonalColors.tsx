"use client";

import { useEffect, useState } from "react";
import { useBusinessLeaveParticipant } from "./page";
import { apiRequest } from "@/lib/apiRequest";
import { resolveApiBaseUrl } from "@/lib/apiBase";

type Draft = {names:string; units:string; exceptions:string; prefix:boolean};
const format = (pairs:Record<string,string>)=>Object.entries(pairs).map(([key,value])=>key+"="+value).join("\n");
function parse(text:string) {
  const pairs=new Map<string,string>();
  for (const row of text.split(/\r?\n/)) {
    if (!row.trim()) continue;
    const [key,value,extra]=row.split("=").map(word=>word.trim());
    if (!key || !value || extra!==undefined || pairs.has(key.toLowerCase())) throw new Error("请按 原文=替换词 填写，每个原文只写一次。");
    pairs.set(key.toLowerCase(),value);
  }
  return Object.fromEntries(pairs);
}

export function PersonalColors({base,disabled}:{base:string;disabled:boolean}) {
  const url=resolveApiBaseUrl(base)+"/orders/contract-attachments/color-rules";
  const [rules,setRules]=useState<Draft>();
  const [message,setMessage]=useState("");
  const [saving,setSaving]=useState(false);
  const [dirty,setDirty]=useState(false);
  useBusinessLeaveParticipant({
    id:"personal-colors",label:"我的颜色转换规则",isDirty:()=>dirty,isSaving:()=>saving,
    save:async()=>{throw new Error("请先保存我的规则，或放弃更改。");},
  });
  useEffect(()=>{
    const ctl=new AbortController();
    void apiRequest(url,{signal:ctl.signal}).then(async response=>{
      if (!response.ok) throw new Error();
      const data=await response.json();
      if (!ctl.signal.aborted) setRules({names:format(data.names),units:format(data.units),prefix:data.prefix,exceptions:data.exceptions.join("、")});
    }).catch(()=>{if(!ctl.signal.aborted) setMessage("暂时无法读取我的规则，请重新打开。");});
    return ()=>ctl.abort();
  },[url]);
  async function save() {
    if (!rules || saving || disabled) return;
    setSaving(true);
    try {
      const exceptions=rules.exceptions.split(/[、，,\s]+/).filter(Boolean);
      if (exceptions.some(item=>!/^\d{3}$/.test(item))) throw new Error("例外请填写三位数字，用逗号分隔。");
      const body=JSON.stringify({names:parse(rules.names),units:parse(rules.units),prefix:rules.prefix,exceptions});
      const response=await apiRequest(url,{method:"PUT",headers:{"Content-Type":"application/json"},body});
      if (!response.ok) throw new Error("保存失败，请检查规则与权限。");
      setDirty(false);
      setMessage("我的规则已保存。重新提取来源时生效，已生成的文件保持不变。");
    } catch(error) { setMessage(error instanceof Error ? error.message : "保存失败，请重试。"); }
    finally { setSaving(false); }
  }
  function update(value:Partial<Draft>) { if (rules) {setDirty(true);setRules({...rules,...value});setMessage("修改尚未保存");} }
  return <section className="businessPanel settingsPanelBody" aria-label="我的颜色转换规则">
    <h2>我的颜色转换规则</h2>
    {rules && <form onSubmit={e=>{e.preventDefault(); void save();}}>
      <p className="settingsPanelHint">每行一条，格式为 原文=替换词。清空后保存即可停用该类替换。</p>
      <div className="attachmentHeaderFooterGrid">
        <label>颜色名称<textarea className="settingsColorUnitTextarea" rows={6} disabled={saving || disabled} value={rules.names} onChange={e=>update({names:e.target.value})}/></label>
        <label>单位替换规则<textarea className="settingsColorUnitTextarea" rows={6} disabled={saving || disabled} value={rules.units} onChange={e=>update({units:e.target.value})}/></label>
      </div>
      <label className="settingsCheckboxLine"><input type="checkbox" checked={rules.prefix} disabled={saving || disabled} onChange={e=>update({prefix:e.target.checked})}/>三位色号自动补 B</label>
      <label>不补 B 的三位色号<input disabled={saving || disabled} value={rules.exceptions} onChange={e=>update({exceptions:e.target.value})}/></label>
      <div className="compactActionLine"><button type="submit" disabled={disabled || saving}>{saving?"保存中…":"保存我的规则"}</button></div>
    </form>}
    <span role="status">{message}</span>
  </section>;
}
