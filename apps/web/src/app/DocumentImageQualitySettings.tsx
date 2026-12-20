"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import {
  documentImageQualitySampleUrl,
  fetchDocumentImageQualityConfig,
  type DocumentImageQualityConfig,
  type DocumentImageQualityModule,
} from "@/lib/documentImageQuality";
import {
  DocumentImagePreviewController,
  type DocumentImagePreviewResult,
} from "@/lib/documentImagePreview";

type DocumentImageQualitySettingsProps = {
  apiBaseUrl: string;
  piPercentage: number;
  attachmentPercentage: number;
  saving: boolean;
  onPiPercentageChange: (percentage: number) => void;
  onAttachmentPercentageChange: (percentage: number) => void;
  onSave: () => void | Promise<void>;
};

export function DocumentImageQualitySettings({
  apiBaseUrl,
  piPercentage,
  attachmentPercentage,
  saving,
  onPiPercentageChange,
  onAttachmentPercentageChange,
  onSave,
}: DocumentImageQualitySettingsProps) {
  const [activeModule, setActiveModule] = useState<DocumentImageQualityModule>("pi");
  const [config, setConfig] = useState<DocumentImageQualityConfig | null>(null);
  const [preview, setPreview] = useState<DocumentImagePreviewResult | null>(null);
  const [initialLoading, setInitialLoading] = useState(true);
  const [previewRefreshing, setPreviewRefreshing] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const previewControllerRef = useRef<DocumentImagePreviewController | null>(null);
  const sampleUrl = useMemo(
    () => (config ? documentImageQualitySampleUrl(apiBaseUrl, config.sampleVersion) : ""),
    [apiBaseUrl, config],
  );
  const percentage = activeModule === "pi" ? piPercentage : attachmentPercentage;

  useEffect(() => {
    const controller = new AbortController();
    setConfig(null);
    setPreview(null);
    setInitialLoading(true);
    setPreviewError("");
    void fetchDocumentImageQualityConfig({ apiBaseUrl, signal: controller.signal })
      .then((loadedConfig) => {
        if (!controller.signal.aborted) {
          setConfig(loadedConfig);
        }
      })
      .catch((caught) => {
        if (controller.signal.aborted || isAbortError(caught)) {
          return;
        }
        setPreviewError(caught instanceof Error ? caught.message : "图片清晰度配置读取失败");
        setInitialLoading(false);
      });
    return () => {
      controller.abort();
    };
  }, [apiBaseUrl]);

  useEffect(() => {
    if (!config || !sampleUrl) {
      return;
    }
    const controller = new DocumentImagePreviewController();
    previewControllerRef.current = controller;
    return () => {
      if (previewControllerRef.current === controller) {
        previewControllerRef.current = null;
      }
      controller.dispose();
    };
  }, [config, sampleUrl]);

  useEffect(() => {
    const controller = previewControllerRef.current;
    if (!config || !sampleUrl || !controller) {
      return;
    }
    let active = true;
    setPreviewRefreshing(true);
    setPreviewError("");
    void controller
      .render({ config, percentage, sampleUrl })
      .then((result) => {
        if (active && result) {
          setPreview(result);
        }
      })
      .catch((caught) => {
        if (!active || isAbortError(caught)) {
          return;
        }
        setPreviewError(caught instanceof Error ? caught.message : "图片清晰度预览失败");
      })
      .finally(() => {
        if (active) {
          setInitialLoading(false);
          setPreviewRefreshing(false);
        }
      });
    return () => {
      active = false;
    };
  }, [activeModule, config, percentage, sampleUrl]);

  function updatePercentage(nextPercentage: number) {
    if (activeModule === "pi") {
      onPiPercentageChange(nextPercentage);
    } else {
      onAttachmentPercentageChange(nextPercentage);
    }
  }

  return (
    <section className="businessPanel settingsPanelBody documentImageQualitySettings" aria-label="输出图片清晰度">
      <div className="documentImageQualityToolbar">
        <div className="documentImageQualityModuleTabs" role="tablist" aria-label="输出模块">
          <button
            aria-selected={activeModule === "pi"}
            className={activeModule === "pi" ? "documentImageQualityModuleTab active" : "documentImageQualityModuleTab"}
            role="tab"
            type="button"
            onClick={() => setActiveModule("pi")}
          >
            PI PDF
          </button>
          <button
            aria-selected={activeModule === "contract_attachment"}
            className={activeModule === "contract_attachment" ? "documentImageQualityModuleTab active" : "documentImageQualityModuleTab"}
            role="tab"
            type="button"
            onClick={() => setActiveModule("contract_attachment")}
          >
            合同附页 PDF / Word
          </button>
        </div>
        <div className="documentImageQualityValue">
          {previewRefreshing && !initialLoading ? <span aria-live="polite">正在更新</span> : null}
          <strong>{percentage}%</strong>
        </div>
      </div>

      <label className="documentImageQualityRange">
        <span>{activeModule === "pi" ? "PI 业务图片清晰度" : "合同附页业务图片清晰度"}</span>
        <input
          aria-label={activeModule === "pi" ? "PI 业务图片清晰度" : "合同附页业务图片清晰度"}
          max={100}
          min={0}
          step={1}
          type="range"
          value={percentage}
          onChange={(event) => updatePercentage(Number(event.target.value))}
        />
      </label>

      <div className="documentImageQualityPreviewGrid">
        <figure>
          <figcaption>原图</figcaption>
          <div className="documentImageQualityPreviewFrame">
            {sampleUrl ? (
              <img
                alt="文档图片原图样例"
                className="documentImageQualityPreviewImage"
                crossOrigin="anonymous"
                src={sampleUrl}
              />
            ) : null}
          </div>
        </figure>
        <figure>
          <figcaption>
            输出效果
            {preview ? <small>{preview.outputWidth} × {preview.outputHeight}px</small> : null}
          </figcaption>
          <div className="documentImageQualityPreviewFrame">
            {preview?.outputUrl ? (
              <img alt="当前清晰度输出效果" className="documentImageQualityPreviewImage" src={preview.outputUrl} />
            ) : null}
            {initialLoading ? <span className="documentImageQualityPreviewState">正在准备预览</span> : null}
            {previewError ? <span className="documentImageQualityPreviewState errorText">{previewError}</span> : null}
          </div>
        </figure>
        <figure>
          <figcaption>原图 1:1 细节</figcaption>
          <div className="documentImageQualityPreviewFrame documentImageQualityDetailFrame">
            {preview?.originalDetailUrl ? (
              <img alt="原图像素细节" className="documentImageQualityDetailImage" src={preview.originalDetailUrl} />
            ) : null}
          </div>
        </figure>
        <figure>
          <figcaption>输出 1:1 细节</figcaption>
          <div className="documentImageQualityPreviewFrame documentImageQualityDetailFrame">
            {preview?.outputDetailUrl ? (
              <img alt="输出像素细节" className="documentImageQualityDetailImage" src={preview.outputDetailUrl} />
            ) : null}
          </div>
        </figure>
      </div>

      <div className="compactActionLine documentImageQualityActions">
        <button disabled={saving || initialLoading || Boolean(previewError)} type="button" onClick={() => void onSave()}>
          {saving ? "保存中" : "保存图片清晰度"}
        </button>
      </div>
    </section>
  );
}

function isAbortError(value: unknown): boolean {
  return value instanceof Error && value.name === "AbortError";
}
