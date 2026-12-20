"use client";

import { useEffect, useState } from "react";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { apiRequest } from "@/lib/apiRequest";
import { BusinessDialog } from "./page";
import { audiences, GraphicShareDialog } from "./GraphicShareDialog";

type Row = { id: string; category: string; scope: keyof typeof audiences };

export function StandardShareDialog({base,close}:{base:string;close:()=>void}) {
  const [rows,setRows]=useState<Row[]>();
  const [error,setError]=useState(false);
  const [query,setQuery]=useState("");
  const [ids,setIds]=useState<string[]>([]);
  const [editing,setEditing]=useState(false);
  useEffect(()=>{
    const abort=new AbortController();
    void apiRequest(resolveApiBaseUrl(base)+"/products/attachment-standards",{signal:abort.signal})
      .then(async response=>{
        if (!response.ok) throw new Error();
        const data=await response.json();
        if (!abort.signal.aborted) setRows(data.items);
      }).catch(()=>{ if (!abort.signal.aborted) setError(true); });
    return ()=>abort.abort();
  },[base]);
  if (editing) return <GraphicShareDialog resource="standard" ids={ids} base={base} close={close} refresh={async()=>{}}/>;
  const visible=rows?.filter(row=>row.category.toLowerCase().includes(query.trim().toLowerCase())) ?? [];
  const all=visible.length>0 && visible.every(row=>ids.includes(row.id));
  return <BusinessDialog title="品类模板共享设置" layer="confirmation" className="graphicShareDialog"
    description="仅共享你上次保存的品类标准。对方已有自己的标准时，优先使用自己的版本。"
    onCancel={close} footer={<>
      <button type="button" className="secondaryButton" onClick={close}>关闭</button>
      <button type="button" className="primaryButton" disabled={!ids.length || ids.length>500}
        onClick={()=>setEditing(true)}>设置共享范围（{ids.length}）</button>
    </>}>
    <div className="graphicShareContent">
      <input type="search" aria-label="搜索我的品类" placeholder="搜索我的品类" value={query} onChange={e=>setQuery(e.target.value)}/>
      {error ? <p role="alert">读取失败，请关闭后重试。</p> : !rows ? <p>正在读取…</p> :
       !rows.length ? <p>还没有自己的品类模板。请先在维护页保存品类标准附页。</p> :
       !visible.length ? <p>未找到该品类。</p> : <>
        <label><input type="checkbox" checked={all} onChange={()=>setIds(all
          ? ids.filter(id=>!visible.some(row=>row.id===id)) : Array.from(new Set([...ids,...visible.map(row=>row.id)])))}/> 全选当前结果</label>
        <div style={{overflowY:"auto",maxHeight:"45dvh"}}>
          {visible.map(row=><label key={row.id} style={{display:"flex",alignItems:"center",gap:8,padding:"9px 0"}}>
            <input type="checkbox" checked={ids.includes(row.id)} onChange={e=>setIds(e.target.checked?[...ids,row.id]:ids.filter(id=>id!==row.id))}/>
            <span style={{overflowWrap:"anywhere",flex:1}}>{row.category}</span>
            <small>{audiences[row.scope]}</small>
          </label>)}
        </div>
      </>}
      {ids.length>500 && <p role="alert">每次最多选择 500 个模板。</p>}
    </div>
  </BusinessDialog>;
}
