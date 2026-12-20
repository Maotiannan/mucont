import { userFacingErrorMessage } from "./userFacingErrors.ts";
import { apiRequest } from "./apiRequest.ts";
import type { DurableFileReference } from "./durableFileUpload.ts";

export type FactoryProfileAttachment = {
  id: string;
  file_name: string;
  storage_path: string;
  content_type?: string | null;
  file_size: number;
  created_at: string;
  recognition_status: string;
  last_recognized_at?: string | null;
  last_recognition_run_id?: string | null;
  download_url: string;
};

export type FactoryProfile = {
  creator_name?: string | null;
  creator_backfilled?: boolean;
  owner_name?: string | null;
  share_scope?: "OWNER_UP" | "SELECTED" | "TREE" | "BRANCH" | "ALL";
  can_manage?: boolean;
  can_disable?: boolean;
  id: string;
  short_name: string;
  full_name?: string | null;
  production_address?: string | null;
  unified_social_credit_code?: string | null;
  payment_name?: string | null;
  bank_account?: string | null;
  bank_name?: string | null;
  invoice_product_name?: string | null;
  invoice_address?: string | null;
  invoice_unit?: string | null;
  status: string;
  created_at: string;
  updated_at: string;
  attachments: FactoryProfileAttachment[];
};

export type FactoryProfileInput = {
  short_name: string;
  full_name?: string | null;
  production_address?: string | null;
  unified_social_credit_code?: string | null;
  payment_name?: string | null;
  bank_account?: string | null;
  bank_name?: string | null;
  invoice_product_name?: string | null;
  invoice_address?: string | null;
  invoice_unit?: string | null;
};

export type FactoryProfileList = {
  factories: FactoryProfile[];
  total: number;
};

export type FactoryAttachmentUploadInput = {
  file_name?: string;
  content_type?: string;
  content_base64?: string;
  durable_file_ref?: DurableFileReference;
};

export type AiVisionSettings = {
  provider: string;
  base_url: string;
  model: string;
  api_key?: string | null;
  api_key_masked: string;
  system_prompt: string;
};

export type FactoryRecognitionConflict = {
  field: keyof FactoryProfileInput;
  label: string;
  current_value: string;
  recognized_value: string;
};

export type FactoryRecognitionRun = {
  run_id: string;
  status: string;
  factory: FactoryProfile;
  attachment: FactoryProfileAttachment;
  auto_applied_fields: Record<string, string>;
  conflict_fields: FactoryRecognitionConflict[];
  warnings: string[];
};

export type ExternalApiCredential = {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  status: string;
  last_used_at?: string | null;
  created_at: string;
  disabled_at?: string | null;
  token?: string;
};

export type ExternalApiCredentialList = {
  credentials: ExternalApiCredential[];
};

export function factoryEndpoint(apiBaseUrl: string, path = ""): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/factories${path}`;
}

export function externalCredentialEndpoint(apiBaseUrl: string, path = ""): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/platform/external-api-credentials${path}`;
}

export function aiVisionSettingsEndpoint(apiBaseUrl: string, path = ""): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/platform/ai-vision-settings${path}`;
}

export function externalFactoryLookupEndpoint(apiBaseUrl: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/external/factory-profile`;
}

export function externalFactoryLookupPostEndpoint(apiBaseUrl: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/external/factory-profile/lookup`;
}

export async function fetchFactoryProfiles(input: {
  apiBaseUrl: string;
  query?: string;
  offset?: number;
  includeDisabled?: boolean;
  fetcher?: typeof fetch;
}): Promise<FactoryProfileList> {
  const params = new URLSearchParams();
  if (input.query?.trim()) {
    params.set("query", input.query.trim());
  }
  params.set("status", input.includeDisabled ? "all" : "active");
  if (input.offset) params.set("offset", String(input.offset));
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return fetchFactoryJson<FactoryProfileList>({
    fetcher: input.fetcher,
    url: `${factoryEndpoint(input.apiBaseUrl)}${suffix}`,
    action: "读取工厂信息",
  });
}

export async function createFactoryProfile(input: {
  apiBaseUrl: string;
  payload: FactoryProfileInput;
  fetcher?: typeof fetch;
}): Promise<FactoryProfile> {
  return fetchFactoryJson<FactoryProfile>({
    fetcher: input.fetcher,
    url: factoryEndpoint(input.apiBaseUrl),
    action: "新增工厂信息",
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input.payload),
    },
  });
}

export async function updateFactoryProfile(input: {
  apiBaseUrl: string;
  factoryId: string;
  payload: FactoryProfileInput;
  fetcher?: typeof fetch;
}): Promise<FactoryProfile> {
  return fetchFactoryJson<FactoryProfile>({
    fetcher: input.fetcher,
    url: factoryEndpoint(input.apiBaseUrl, `/${encodeURIComponent(input.factoryId)}`),
    action: "保存工厂信息",
    init: {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input.payload),
    },
  });
}

export async function setFactoryDisabled(apiBaseUrl: string, factoryId: string, disabled: boolean) {
  return fetchFactoryJson<FactoryProfile>({
    url: factoryEndpoint(apiBaseUrl, "/" + encodeURIComponent(factoryId) + (disabled ? "/disable" : "/enable")),
    action: disabled ? "停用工厂" : "恢复工厂",
    init: { method: "POST" },
  });
}

export async function deleteFactoryProfile(input: {
  apiBaseUrl: string;
  factoryId: string;
  fetcher?: typeof fetch;
}): Promise<FactoryProfile> {
  return fetchFactoryJson<FactoryProfile>({
    fetcher: input.fetcher,
    url: factoryEndpoint(input.apiBaseUrl, `/${encodeURIComponent(input.factoryId)}`),
    action: "删除工厂信息",
    init: { method: "DELETE" },
  });
}

export async function uploadFactoryAttachment(input: {
  apiBaseUrl: string;
  factoryId: string;
  payload: FactoryAttachmentUploadInput;
  fetcher?: typeof fetch;
}): Promise<FactoryProfileAttachment> {
  return fetchFactoryJson<FactoryProfileAttachment>({
    fetcher: input.fetcher,
    url: factoryEndpoint(input.apiBaseUrl, `/${encodeURIComponent(input.factoryId)}/attachments`),
    action: "上传工厂附件",
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input.payload),
    },
  });
}

export async function deleteFactoryAttachment(input: {
  apiBaseUrl: string;
  factoryId: string;
  attachmentId: string;
  fetcher?: typeof fetch;
}): Promise<{ deleted: boolean }> {
  return fetchFactoryJson<{ deleted: boolean }>({
    fetcher: input.fetcher,
    url: factoryEndpoint(
      input.apiBaseUrl,
      `/${encodeURIComponent(input.factoryId)}/attachments/${encodeURIComponent(input.attachmentId)}`,
    ),
    action: "删除工厂附件",
    init: { method: "DELETE" },
  });
}

export async function recognizeFactoryAttachment(input: {
  apiBaseUrl: string;
  factoryId: string;
  attachmentId: string;
  fetcher?: typeof fetch;
}): Promise<FactoryRecognitionRun> {
  return fetchFactoryJson<FactoryRecognitionRun>({
    fetcher: input.fetcher,
    url: factoryEndpoint(
      input.apiBaseUrl,
      `/${encodeURIComponent(input.factoryId)}/attachments/${encodeURIComponent(input.attachmentId)}/recognize`,
    ),
    action: "识别厂商附件",
    init: { method: "POST" },
  });
}

export async function uploadAndRecognizeFactoryAttachment(input: {
  apiBaseUrl: string;
  factoryId: string;
  payload: FactoryAttachmentUploadInput;
  fetcher?: typeof fetch;
}): Promise<FactoryRecognitionRun> {
  const attachment = await uploadFactoryAttachment(input);
  return recognizeFactoryAttachment({
    apiBaseUrl: input.apiBaseUrl,
    factoryId: input.factoryId,
    attachmentId: attachment.id,
    fetcher: input.fetcher,
  });
}

export async function applyFactoryRecognitionFields(input: {
  apiBaseUrl: string;
  factoryId: string;
  runId: string;
  fields: string[];
  fetcher?: typeof fetch;
}): Promise<FactoryRecognitionRun> {
  return fetchFactoryJson<FactoryRecognitionRun>({
    fetcher: input.fetcher,
    url: factoryEndpoint(
      input.apiBaseUrl,
      `/${encodeURIComponent(input.factoryId)}/recognition-runs/${encodeURIComponent(input.runId)}/apply`,
    ),
    action: "应用 AI 识别字段",
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fields: input.fields }),
    },
  });
}

export async function fetchAiVisionSettings(input: {
  apiBaseUrl: string;
  revealApiKey?: boolean;
  fetcher?: typeof fetch;
}): Promise<AiVisionSettings> {
  const params = new URLSearchParams();
  if (input.revealApiKey) {
    params.set("reveal_api_key", "true");
  }
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return fetchFactoryJson<AiVisionSettings>({
    fetcher: input.fetcher,
    url: `${aiVisionSettingsEndpoint(input.apiBaseUrl)}${suffix}`,
    action: "读取 AI 识图设置",
  });
}

export async function saveAiVisionSettings(input: {
  apiBaseUrl: string;
  payload: Partial<AiVisionSettings>;
  fetcher?: typeof fetch;
}): Promise<AiVisionSettings> {
  return fetchFactoryJson<AiVisionSettings>({
    fetcher: input.fetcher,
    url: aiVisionSettingsEndpoint(input.apiBaseUrl),
    action: "保存 AI 识图设置",
    init: {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input.payload),
    },
  });
}

export async function testAiVisionSettings(input: {
  apiBaseUrl: string;
  fetcher?: typeof fetch;
}): Promise<{ ok: boolean; message: string }> {
  return fetchFactoryJson<{ ok: boolean; message: string }>({
    fetcher: input.fetcher,
    url: aiVisionSettingsEndpoint(input.apiBaseUrl, "/test"),
    action: "测试 AI 识图设置",
    init: { method: "POST" },
  });
}

export async function fetchExternalApiCredentials(input: {
  apiBaseUrl: string;
  fetcher?: typeof fetch;
}): Promise<ExternalApiCredentialList> {
  return fetchFactoryJson<ExternalApiCredentialList>({
    fetcher: input.fetcher,
    url: externalCredentialEndpoint(input.apiBaseUrl),
    action: "读取外部查询凭证",
  });
}

export async function createExternalApiCredential(input: {
  apiBaseUrl: string;
  name: string;
  scopes?: string[];
  fetcher?: typeof fetch;
}): Promise<ExternalApiCredential> {
  return fetchFactoryJson<ExternalApiCredential>({
    fetcher: input.fetcher,
    url: externalCredentialEndpoint(input.apiBaseUrl),
    action: "生成外部查询凭证",
    init: {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: input.name, scopes: input.scopes ?? ["factory_profile:read"] }),
    },
  });
}

export async function disableExternalApiCredential(input: {
  apiBaseUrl: string;
  credentialId: string;
  fetcher?: typeof fetch;
}): Promise<ExternalApiCredential> {
  return fetchFactoryJson<ExternalApiCredential>({
    fetcher: input.fetcher,
    url: externalCredentialEndpoint(input.apiBaseUrl, `/${encodeURIComponent(input.credentialId)}/disable`),
    action: "停用外部查询凭证",
    init: { method: "POST" },
  });
}

export async function rotateExternalApiCredential(input: {
  apiBaseUrl: string;
  credentialId: string;
  fetcher?: typeof fetch;
}): Promise<ExternalApiCredential> {
  return fetchFactoryJson<ExternalApiCredential>({
    fetcher: input.fetcher,
    url: externalCredentialEndpoint(input.apiBaseUrl, `/${encodeURIComponent(input.credentialId)}/rotate`),
    action: "重新生成外部查询凭证",
    init: { method: "POST" },
  });
}

async function fetchFactoryJson<T>(input: {
  url: string;
  action: string;
  init?: RequestInit;
  fetcher?: typeof fetch;
}): Promise<T> {
  const fetcher = input.fetcher ?? apiRequest;
  let response: Response;
  try {
    response = await fetcher(input.url, input.init);
  } catch (error) {
    throw new Error(userFacingErrorMessage(error, { action: input.action }));
  }
  const text = await response.text();
  const payload = text ? safeJsonParse(text) : null;
  if (!response.ok) {
    throw new Error(userFacingErrorMessage(readErrorMessage(payload, response.statusText), { action: input.action }));
  }
  return payload as T;
}

function safeJsonParse(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function readErrorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
  }
  return fallback || "工厂信息请求失败";
}
