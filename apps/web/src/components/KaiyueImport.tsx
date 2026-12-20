"use client";

import { useEffect, useRef, useState } from "react";
import { Upload } from "lucide-react";
import { BusinessDialog } from "@/components/page";
import { uploadImport } from "@/lib/importUpload";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { ProductCategoryOptions } from "./ProductCategoryOptions";
import styles from "./KaiyueImport.module.css";

const labels = { added: "新增", updated: "更新", skipped: "跳过", failed: "失败" };
type Status = keyof typeof labels;
const fieldLabels: Record<string, string> = {
  display_name:"英文品名", chinese_name:"中文品名", english_specification:"英文规格", chinese_specification:"中文规格",
  material:"材质", purchase_unit:"单位", english_unit:"英文单位", chinese_packing:"中文包装", english_packing:"英文包装",
  outer_capacity:"外箱装量", outer_length:"长 cm", outer_width:"宽 cm", outer_height:"高 cm",
  outer_volume:"体积 m³", outer_gross_weight:"毛重 kg", outer_net_weight:"净重 kg",
};
type Row = { originalCategory?: string; fields?: Record<string,string|null>; thumbnail?: string; line: number; record: string; originalRecord?: string; originalItem?: string; category: string; item: string; name: string; images: number; status: Status; message?: string };
type Report = Record<Status, number> & {
  preview?: string; runId?: string; total: number; matched: number; missing: number;
  owner: string; warnings: string[]; rows: Row[];
};
type Props = { base: string; blocked: boolean; onImported: () => void };

export function KaiyueImport(props: Props) {
  const [open, setOpen] = useState(false);
  if (!usesStaffLogin() || !staffCan("product.read") || !staffCan("product.write")) return null;
  return <>
    <button type="button" className="secondaryButton" disabled={props.blocked} onClick={() => setOpen(true)}>
      <Upload size={15} aria-hidden /> 批量导入
    </button>
    {open && <ImportDialog {...props} close={() => setOpen(false)} />}
  </>;
}

function ImportDialog({ base, blocked, onImported, close }: Props & { close: () => void }) {
  const [file, setFile] = useState<File>();
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [percent, setPercent] = useState<number | null>(null);
  const busy = percent !== null;
  const [filter, setFilter] = useState<Status | "all">("all");
  const [changes, setChanges] = useState<Record<number, {record: string; item: string}>>({});
  const [dirty, setDirty] = useState(false);
  const [defaultCategory, setDefaultCategory] = useState("");
  const [categories, setCategories] = useState<Record<number,string>>({});
  const [selected, setSelected] = useState<number[]>([]);
  const [batch, setBatch] = useState("");
  function assign(lines: number[], name: string) {
    setCategories(current => ({...current, ...Object.fromEntries(lines.map(line => [line,name]))}));
    setDirty(true);
  }
  function correct(row: Row, key: "item" | "record", value: string) {
    setChanges(current => ({...current, [row.line]: {
      ...(current[row.line] ?? {record: row.record, item: row.item}), [key]: value,
    }}));
    setDirty(true);
  }
  const [page, setPage] = useState(0);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const done = !!report?.runId;
  const rows = report?.rows.filter(row => filter === "all" || row.status === filter) ?? [];
  const canImport = report && !report.failed && report.added + report.updated > 0;
  const perPage = 25;
  const visible = rows.slice(page * perPage, (page + 1) * perPage);
  const selectable = visible.filter(row => row.fields).map(row => row.line);
  const execute = !!report?.preview && !dirty;
  async function submit() {
    if (!file || active.current || blocked || done) return;
    const controller = new AbortController();
    active.current = controller;
    setPercent(0);
    setError("");
    const data = new FormData();
    data.set("file", file);
    data.set("default_category", defaultCategory);
    data.set("categories", JSON.stringify(categories));
    data.set("corrections", JSON.stringify(changes));
    if (execute && report?.preview) {
      data.set("preview", report.preview);
      data.set("confirmed", "true");
    }
    try {
      const response = await uploadImport(
        base + (execute ? "/products/kaiyue/execute" : "/products/kaiyue/preview"),
        data, controller.signal, setPercent,
      );
      const payload = await response.json();
      if (controller.signal.aborted) return;
      if (!response.ok || !(execute ? payload.runId : payload.preview)) {
        setReport(undefined);
        if (response.status >= 500 || response.ok) throw new Error("Unconfirmed response");
        const detail = payload?.detail;
        setError(typeof detail === "string" && detail !== "There was an error parsing the body"
          ? detail : "未能完整接收 ZIP，请检查网络后重新预览。");
        return;
      }
      setDirty(false);
      setReport(payload);
      setSelected([]);
      setFilter(payload.failed ? "failed" : "all");
      setPage(0);
      if (payload.runId) onImported();
    } catch {
      if (!controller.signal.aborted) {
        setReport(undefined);
        setError(execute ? "未能确认导入结果，请先重新预览，核对产品库变化。" : "预览未完成，请检查文件和网络后重试。");
      }
    } finally {
      active.current = null;
      setPercent(null);
    }
  }
  return <BusinessDialog title={done ? "导入完成" : "批量导入产品"} size="medium"
    onCancel={busy && execute ? undefined : close} closeOnBackdrop={false}
    footer={<>
      <button type="button" className="secondaryButton" disabled={busy && execute} onClick={close}>{done ? "完成" : busy && !execute ? "取消预览" : "取消"}</button>
      {!done && <button type="button" className="primaryButton" disabled={!file || blocked || busy || (!!report && !dirty && !canImport)}
        onClick={() => void submit()}>{busy ? (execute ? "导入中…" : "预览中…") : dirty ? "重新核对" : report ? "确认导入" : "预览导入"}</button>}
    </>}>
    <div className={styles.body}>
      {!done && <>
        <div>每次选择本人的一份凯越 ERP 导出包，导入后归当前账号，不自动共享。</div>
        <label className={styles.upload}>
          <strong>{file ? "重新选择 ZIP" : "选择 ZIP 文件"}</strong>
          <span>{file?.name ?? "最大 96 MiB · 最多 3,000 行"}</span>
          <input aria-label="选择 ZIP 文件" type="file" accept=".zip,application/zip" disabled={busy}
            onChange={e => {
              const picked = e.target.files?.[0];
              e.target.value = "";
              if (!picked) return;
              setChanges({}); setCategories({}); setSelected([]); setBatch("");
              setDirty(false);
              setReport(undefined);
              const valid = /\.zip$/i.test(picked.name) && picked.size > 0 && picked.size <= 96 * 1024 ** 2;
              setFile(valid ? picked : undefined);
              setError(valid ? "" : "请选择不超过 96 MiB 的非空 ZIP 文件。");
            }} />
        </label>
        {busy && <div className={styles.progress} role="status">
          {percent < 100 ? <>
            <span>正在上传 ZIP · {percent}%</span>
            <progress aria-label="ZIP 上传进度" max={100} value={percent} />
          </> : <span>{execute ? "上传完成，正在确认导入结果，请勿重复提交。" : "上传完成，正在核对产品和图片，尚未导入。"}</span>}
        </div>}
        <ProductCategoryOptions base={base} id="import-categories" />
        <div className={styles.controls}>
          <label>默认品类 <input list="import-categories" maxLength={128} disabled={busy} placeholder="搜索或输入新品类" value={defaultCategory}
            onChange={e => { setDefaultCategory(e.target.value); if (report) setDirty(true); }} /></label>
          <small>仅填充未分类产品，可留空。逐行或勾选设置优先。</small>
        </div>
        <details><summary>压缩包里需要哪些文件？</summary>
          <p>客户产品_姓名.csv（UTF-8，保留英文表头）和 MU-KaiYue_Photos 文件夹放在同一层。文件夹内放 photo_map.csv 和原图，单图最多 12 MiB。</p>
          <p>图片按 RecordID、货号和文件名核对。没有图片也能导入，原有图片不会因此删除。</p>
        </details>
      </>}
      {error && <div role="alert" className={styles.error}>{error}</div>}
      {report && <>
        {!done && !busy && <div className={styles.stage}>
          {dirty ? "内容已修改，请重新核对" : report.failed ? "预览发现问题，尚未导入" : "预览完成，尚未导入"}
        </div>}
        <strong role="status">{done ? "已导入" : "将导入"}到 {report.owner} 的产品库 · 共 {report.total} 行</strong>
        <div className={styles.stats}>
          {(Object.keys(labels) as Status[]).map(key => <button type="button" key={key} aria-pressed={filter === key}
            onClick={() => { setFilter(filter === key ? "all" : key); setPage(0); }}>
            {!done && (key === "added" || key === "updated") ? "预计" : ""}{labels[key]} <b>{report[key]}</b></button>)}
        </div>
        <div>匹配 {report.matched} 张图片 · {report.missing} 行无图</div>
        {!!report.warnings.length && <details><summary>查看 {report.warnings.length} 条图片和文件提示</summary>
          <div className={styles.warnings}>{report.warnings.map((w,i) => <div key={i}>{w}</div>)}</div>
        </details>}
        {!done && (report.failed ? <div role="alert" className={styles.error}>本批未写入。可在下方修正冲突编号并重新核对。其他错误请修正原表后重选 ZIP。全部通过后才能导入。</div>
          : canImport ? <div>请核对英文品名和分类。相同 RecordID 与货号将更新 ERP 资料和来源图，保留人工维护值及模板设置。</div>
          : <div>没有需要导入的变化。</div>)}
        {!done && (!!selectable.length || !!selected.length) && <div className={styles.controls}>
          <label><input type="checkbox" disabled={busy || !selectable.length} checked={!!selectable.length && selectable.every(line=>selected.includes(line))}
            onChange={e => setSelected(e.target.checked ? [...new Set([...selected,...selectable])] : selected.filter(line=>!selectable.includes(line)))} /> 本页全选</label>
          <input aria-label="批量品类" list="import-categories" maxLength={128} placeholder="选择或输入品类" disabled={busy} value={batch} onChange={e=>setBatch(e.target.value)} />
          <button type="button" className="secondaryButton" disabled={busy || !batch.trim() || !selected.length}
            onClick={()=>{assign(selected,batch.trim()); setSelected([]);}}>应用到已选 {selected.length} 行</button>
          {!!selected.length && <button type="button" className="secondaryButton" onClick={()=>setSelected([])}>取消选择</button>}
        </div>}
        {dirty && <strong>已修改，请重新核对后确认最终结果。</strong>}
        <div className={styles.rows}>
          {visible.map(row => <div key={row.line}>
            <span className={row.status === "failed" ? styles.error : ""}>{!done && row.fields && <input type="checkbox" aria-label={`选择第${row.line}行`} disabled={busy} checked={selected.includes(row.line)}
              onChange={e=>setSelected(e.target.checked ? [...selected,row.line] : selected.filter(n=>n!==row.line))} />}
              {labels[row.status]} · 第 {row.line} 行
              {row.thumbnail && <img width="56" height="56" alt="来源图片" src={`data:image/jpeg;base64,${row.thumbnail}`} />}</span>
            <div><b>{row.item}</b> {row.name} {row.record && <small>RecordID {row.record} · {done && (row.category || "未分类")} {row.images} 张图</small>}
              {row.fields && <>
                {!done && <input aria-label={`第${row.line}行品类`} maxLength={128} list="import-categories" disabled={busy}
                  value={categories[row.line] ?? (row.originalCategory || defaultCategory)} placeholder="未分类" onChange={e=>assign([row.line],e.target.value)} />}
                <details><summary>查看产品资料</summary><dl className={styles.fields}>
                  {Object.entries(fieldLabels).map(([key,label])=><div key={key}><dt>{label}</dt><dd>{row.fields?.[key] ?? "—"}</dd></div>)}
                </dl></details>
              </>}
              {row.originalRecord && <small>原编号 {row.originalRecord} · 原货号 {row.originalItem}</small>}
              {row.message && <div>{row.message}</div>}
              {!done && row.status === "failed" && row.record && <div className={styles.fix}>
                <label>RecordID<input maxLength={64} disabled={busy} value={changes[row.line]?.record ?? row.record}
                  onChange={e => correct(row,"record",e.target.value)} /></label>
                <label>货号<input maxLength={64} disabled={busy} value={changes[row.line]?.item ?? row.item}
                  onChange={e => correct(row,"item",e.target.value)} /></label>
              </div>}</div>
          </div>)}
          {!rows.length && <span>此分类没有记录</span>}
        </div>
        {rows.length > perPage && <div className={styles.pages}>
          <button className="secondaryButton" type="button" disabled={!page} onClick={() => setPage(page - 1)}>上一页</button>
          {page + 1} / {Math.ceil(rows.length / perPage)}
          <button className="secondaryButton" type="button" disabled={(page + 1)*perPage >= rows.length} onClick={() => setPage(page + 1)}>下一页</button>
        </div>}
      </>}
    </div>
  </BusinessDialog>;
}
