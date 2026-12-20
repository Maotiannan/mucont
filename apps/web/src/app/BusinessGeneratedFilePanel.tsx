"use client";

import {
  BusinessGeneratedFileResult,
  businessGeneratedFileDownloadUrl,
  businessGeneratedFileSummary,
} from "@/lib/businessFacade";

type BusinessGeneratedFilePanelProps = {
  result: BusinessGeneratedFileResult;
  title: string;
  apiBaseUrl?: string | null;
};

export function BusinessGeneratedFilePanel({ apiBaseUrl, result, title }: BusinessGeneratedFilePanelProps) {
  const downloadUrl = businessGeneratedFileDownloadUrl(result, apiBaseUrl);
  return (
    <article className="businessGeneratedFileCard">
      <div>
        <p className="eyebrow">生成文件</p>
        <h3>{title}</h3>
      </div>
      <dl className="metadataList">
        <div>
          <dt>文件名</dt>
          <dd>{result.generated_file.file_name}</dd>
        </div>
        <div>
          <dt>文件摘要</dt>
          <dd>{businessGeneratedFileSummary(result)}</dd>
        </div>
        <div>
          <dt>存储路径</dt>
          <dd>{result.generated_file.storage_path}</dd>
        </div>
      </dl>
      {downloadUrl ? (
        <a className="downloadLink" download={result.generated_file.file_name} href={downloadUrl}>
          下载文件
        </a>
      ) : (
        <p className="emptyLine">当前文件尚未生成可下载版本。</p>
      )}
    </article>
  );
}
