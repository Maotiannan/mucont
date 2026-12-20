import type { BusinessSettings } from "./businessSettings.ts";
import { businessSettingsEndpoint } from "./businessSettings.ts";
import { apiRequest } from "./apiRequest.ts";

export type DocumentImageQualityModule = "pi" | "contract_attachment";
export type DocumentImageQualityRoute = "config" | "sample" | "preview";

export type DocumentImageProfileAnchor = {
  percentage: number;
  targetDpi: number;
  jpegQuality: number;
};

export type DocumentImageQualityConfig = {
  pipelineVersion: string;
  sampleVersion: string;
  profileAnchors: DocumentImageProfileAnchor[];
  sample: {
    width: number;
    height: number;
    mimeType: "image/jpeg";
    maxWidthInches: number;
    maxHeightInches: number;
  };
};

export function documentImageQualityEndpoint(apiBaseUrl: string, route: DocumentImageQualityRoute): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/platform/document-image-quality/${route}`;
}

export function documentImageQualitySampleUrl(apiBaseUrl: string, sampleVersion: string): string {
  const version = sampleVersion.trim();
  if (!version) {
    throw new Error("图片清晰度样图版本不能为空");
  }
  return `${documentImageQualityEndpoint(apiBaseUrl, "sample")}?v=${encodeURIComponent(version)}`;
}

export async function fetchDocumentImageQualityConfig(input: {
  apiBaseUrl: string;
  signal?: AbortSignal;
}): Promise<DocumentImageQualityConfig> {
  const response = await apiRequest(documentImageQualityEndpoint(input.apiBaseUrl, "config"), {
    signal: input.signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "图片清晰度配置读取失败"));
  }
  return parseDocumentImageQualityConfig(await response.json());
}

export function resolveDocumentImageProfile(
  config: DocumentImageQualityConfig,
  percentage: number,
): DocumentImageProfileAnchor {
  const normalized = normalizedPercentage(percentage);
  for (let index = 0; index < config.profileAnchors.length - 1; index += 1) {
    const lower = config.profileAnchors[index];
    const upper = config.profileAnchors[index + 1];
    if (!lower || !upper || normalized < lower.percentage || normalized > upper.percentage) {
      continue;
    }
    if (normalized === lower.percentage) {
      return { ...lower };
    }
    if (normalized === upper.percentage) {
      return { ...upper };
    }
    const ratio = (normalized - lower.percentage) / (upper.percentage - lower.percentage);
    return {
      percentage: normalized,
      targetDpi: roundHalfUp(lower.targetDpi + ratio * (upper.targetDpi - lower.targetDpi)),
      jpegQuality: roundHalfUp(lower.jpegQuality + ratio * (upper.jpegQuality - lower.jpegQuality)),
    };
  }
  throw new Error("图片清晰度配置未覆盖当前百分比");
}

export async function fetchDocumentImageQualityPreview(input: {
  apiBaseUrl: string;
  module: DocumentImageQualityModule;
  percentage: number;
  signal?: AbortSignal;
}): Promise<Blob> {
  const percentage = normalizedPercentage(input.percentage);
  const response = await apiRequest(documentImageQualityEndpoint(input.apiBaseUrl, "preview"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ module: input.module, percentage }),
    signal: input.signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "图片清晰度预览失败"));
  }
  return response.blob();
}

export async function saveDocumentImageQualitySettings(input: {
  apiBaseUrl: string;
  piPercentage: number;
  attachmentPercentage: number;
}): Promise<BusinessSettings> {
  const response = await apiRequest(businessSettingsEndpoint(input.apiBaseUrl), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      pi_document_image_quality: normalizedPercentage(input.piPercentage),
      attachment_document_image_quality: normalizedPercentage(input.attachmentPercentage),
    }),
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "图片清晰度保存失败"));
  }
  return (await response.json()) as BusinessSettings;
}

function normalizedPercentage(value: number): number {
  if (!Number.isInteger(value) || value < 0 || value > 100) {
    throw new Error("图片清晰度必须是 0 到 100 的整数");
  }
  return value;
}

function parseDocumentImageQualityConfig(value: unknown): DocumentImageQualityConfig {
  const payload = recordValue(value, "图片清晰度配置");
  const pipelineVersion = nonEmptyString(payload.pipeline_version, "pipeline_version");
  const sampleVersion = nonEmptyString(payload.sample_version, "sample_version");
  if (!Array.isArray(payload.profile_anchors) || payload.profile_anchors.length !== 4) {
    throw new Error("图片清晰度配置必须包含 4 个有序档位");
  }
  const profileAnchors = payload.profile_anchors.map((item, index) => {
    const anchor = recordValue(item, `profile_anchors[${index}]`);
    return {
      percentage: integerValue(anchor.percentage, `profile_anchors[${index}].percentage`, 0, 100),
      targetDpi: integerValue(anchor.target_dpi, `profile_anchors[${index}].target_dpi`, 1),
      jpegQuality: integerValue(anchor.jpeg_quality, `profile_anchors[${index}].jpeg_quality`, 1, 100),
    };
  });
  if (profileAnchors[0]?.percentage !== 0 || profileAnchors.at(-1)?.percentage !== 100) {
    throw new Error("图片清晰度档位必须从 0 覆盖到 100");
  }
  for (let index = 1; index < profileAnchors.length; index += 1) {
    if ((profileAnchors[index]?.percentage ?? 0) <= (profileAnchors[index - 1]?.percentage ?? 0)) {
      throw new Error("图片清晰度档位必须严格递增");
    }
  }
  const sample = recordValue(payload.sample, "sample");
  const mimeType = nonEmptyString(sample.mime_type, "sample.mime_type");
  if (mimeType !== "image/jpeg") {
    throw new Error("图片清晰度样图必须是 JPEG");
  }
  return {
    pipelineVersion,
    sampleVersion,
    profileAnchors,
    sample: {
      width: integerValue(sample.width, "sample.width", 1),
      height: integerValue(sample.height, "sample.height", 1),
      mimeType,
      maxWidthInches: positiveNumber(sample.max_width_inches, "sample.max_width_inches"),
      maxHeightInches: positiveNumber(sample.max_height_inches, "sample.max_height_inches"),
    },
  };
}

function recordValue(value: unknown, field: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error(`${field} 格式错误`);
  }
  return value as Record<string, unknown>;
}

function nonEmptyString(value: unknown, field: string): string {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(`${field} 不能为空`);
  }
  return value.trim();
}

function integerValue(value: unknown, field: string, minimum: number, maximum = Number.MAX_SAFE_INTEGER): number {
  if (!Number.isInteger(value) || (value as number) < minimum || (value as number) > maximum) {
    throw new Error(`${field} 格式错误`);
  }
  return value as number;
}

function positiveNumber(value: unknown, field: string): number {
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0) {
    throw new Error(`${field} 必须是正数`);
  }
  return value;
}

function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}

async function responseError(response: Response, fallback: string): Promise<string> {
  const payload = await response.json().catch(() => null);
  if (payload && typeof payload === "object" && "detail" in payload && typeof payload.detail === "string") {
    return payload.detail;
  }
  return fallback;
}
