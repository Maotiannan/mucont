"use client";

import { useEffect, useState } from "react";
import { Check, ExternalLink } from "lucide-react";
import { fetchInboundTemplates, inboundTemplateAssetUrl } from "@/lib/inboundTemplates";
import type { InboundTemplate } from "@/lib/inboundTemplates";

export function InboundTemplateSettings(props: {
  apiBaseUrl: string;
  selectedId: InboundTemplate["id"];
  savedId: InboundTemplate["id"];
  disabled: boolean;
  saving: boolean;
  onSelect: (id: InboundTemplate["id"]) => void;
  onSave: () => Promise<void>;
}) {
  const [templates, setTemplates] = useState<InboundTemplate[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    void fetchInboundTemplates(props.apiBaseUrl, controller.signal)
      .then(setTemplates)
      .catch((caught) => {
        if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "模板读取失败");
      });
    return () => controller.abort();
  }, [props.apiBaseUrl, reload]);

  return (
    <div className="businessPanel settingsPanelBody inboundTemplateSettings">
      {props.selectedId !== props.savedId && <div className="inboundTemplateActions">
        <p role="status">模板选择尚未保存</p>
        <button type="button" disabled={props.disabled || !templates.length || props.selectedId === props.savedId} onClick={() => void props.onSave()}>
          {props.saving ? "保存中" : "保存模板选择"}
        </button>
      </div>}
      {error ? <p role="alert">{error} <button type="button" className="secondaryButton" onClick={() => setReload((value) => value + 1)}>重试</button></p> : null}
      {!error && !templates.length ? <p role="status">正在读取模板…</p> : null}
      <div className="inboundTemplateGrid" role="radiogroup" aria-label="进仓单模板版本">
        {templates.map((template) => (
          <article className={`inboundTemplateCard${props.selectedId === template.id ? " isSelected" : ""}`} key={template.id}>
            <label className="inboundTemplateChoice">
              <input type="radio" name="inbound-template" value={template.id} checked={props.selectedId === template.id} disabled={props.disabled} onChange={() => props.onSelect(template.id)} />
              <strong>{template.name}</strong>
              {props.savedId === template.id ? <span className="inboundTemplateCurrent"><Check size={13} aria-hidden="true" /> 当前使用</span> : null}
            </label>
            <p className="inboundTemplateDate">添加时间：<time dateTime={template.added_on}>{template.added_on}</time> · 版本收录：<time dateTime={template.archived_on}>{template.archived_on}</time></p>
            <Preview template={template} apiBaseUrl={props.apiBaseUrl} />
            <details><summary>版本说明</summary>
              <ul className="inboundTemplateDifferences">{template.differences.map((difference) => <li key={difference}>{difference}</li>)}</ul>
            </details>
          </article>
        ))}
      </div>
    </div>
  );
}

function Preview({ template, apiBaseUrl }: { template: InboundTemplate; apiBaseUrl: string }) {
  const [failed, setFailed] = useState(false);
  return <div className="inboundTemplatePreview">
    {failed && <div role="alert">缩略图加载失败
      <button type="button" className="linkButton" onClick={() => setFailed(false)}>重试</button>
    </div>}
    <a href={inboundTemplateAssetUrl(apiBaseUrl, template.pdf_url)} target="_blank" rel="noreferrer" aria-label={`打开${template.name} PDF预览`}>
      {!failed && <img src={inboundTemplateAssetUrl(apiBaseUrl, template.preview_url)} alt={`${template.name}完整预览`}
        loading="lazy" width="990" height="1400" onError={() => setFailed(true)} />}
      <span><ExternalLink size={14} aria-hidden="true" /> 打开 PDF 预览</span>
    </a>
  </div>;
}
