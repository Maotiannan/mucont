import { triggerBlobFileDownload } from "./fileDownload.ts";
import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
import type { DurableFileReference } from "./durableFileUpload.ts";


export type InboundOrderTriggerKind = "parent" | "child";

export type InboundOrderTarget = {
  trigger_kind: InboundOrderTriggerKind;
  trigger_id: string;
};

export type InboundOrderIssue = {
  code: string;
  message: string;
  order_no?: string;
  source_row_ids?: string[];
};

export type InboundOrderPreview = {
  fingerprint: string;
  trigger_kind: InboundOrderTriggerKind;
  trigger_id: string;
  template_version: string;
  document_count: number;
  issues: InboundOrderIssue[];
};

export type InboundOrderGeneratedDownload = {
  blob: Blob;
  fileName: string;
  batchId: string;
  documentCount: number;
};

export type InboundOrderGenerationState = {
  trigger_kind: InboundOrderTriggerKind;
  trigger_id: string;
  green: boolean;
  current_fingerprint?: string | null;
  latest_batch_id?: string | null;
  latest_generated_at?: string | null;
};

export const INBOUND_ORDER_STATE_BATCH_SIZE = 200;

export function createInboundOrderRequestId(): string {
  const randomId = globalThis.crypto?.randomUUID?.();
  if (randomId) {
    return `inbound-${randomId}`;
  }
  return `inbound-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

export type InboundOrderEntry = {
  row_id: string;
  factory: string;
  category: string;
  order_no: string;
  inbound_number: string;
  cartons: string;
  mark: string;
  plate_number: string;
  driver_phone: string;
  sender_factory: string;
};

export type InboundOrderHistoryRecord = {
  id: string;
  generation_kind: "initial" | "regeneration";
  trigger_kind: string;
  trigger_id: string;
  source_kind: string;
  status: "pending" | "success" | "failure";
  order_nos: string[];
  inbound_numbers: string[];
  factories: string[];
  categories: string[];
  cartons: string;
  source_row_count: number;
  planned_document_count: number;
  document_count: number;
  actor_account_id?: string | null;
  result_summary: string;
  failure_stage?: string | null;
  template_version: string;
  requested_at: string;
  completed_at?: string | null;
};

export type InboundOrderHistoryPage = {
  items: InboundOrderHistoryRecord[];
  nextCursor: string | null;
  hasMore: boolean;
};

export type SuppliedInboundOrderPreview = InboundOrderPreview & {
  trigger_id: string;
  normalized_rows?: InboundOrderEntry[];
  headers?: string[];
  sample_rows?: Record<string, string>[];
  mapping?: Record<string, string>;
  missing_required?: string[];
};

function endpoint(apiBaseUrl: string | null | undefined, path: string): string {
  return `${resolveApiBaseUrl(apiBaseUrl)}/inbound-orders${path}`;
}

export async function generateWorklistInboundOrder(input: {
  apiBaseUrl?: string | null;
  triggerKind: InboundOrderTriggerKind;
  triggerId: string;
  actorAccountId?: string;
  requestId?: string;
}): Promise<InboundOrderGeneratedDownload> {
  const target = { trigger_kind: input.triggerKind, trigger_id: input.triggerId };
  const requestId = input.requestId ?? createInboundOrderRequestId();
  const previewResponse = await apiRequest(endpoint(input.apiBaseUrl, "/worklist/preview"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(target),
  });
  if (!previewResponse.ok) {
    throw new Error(await inboundOrderResponseError(previewResponse, "进仓单预览失败"));
  }
  const preview = (await previewResponse.json()) as InboundOrderPreview;
  const executeResponse = await apiRequest(endpoint(input.apiBaseUrl, "/worklist/execute"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...target,
      expected_fingerprint: preview.fingerprint,
      actor_account_id: input.actorAccountId,
      request_id: requestId,
    }),
  });
  if (!executeResponse.ok) {
    throw new Error(await inboundOrderResponseError(executeResponse, "进仓单生成失败"));
  }
  return {
    blob: await executeResponse.blob(),
    fileName: inboundOrderDownloadFileName(executeResponse.headers.get("Content-Disposition")),
    batchId: executeResponse.headers.get("X-Inbound-Order-Batch-Id") ?? "",
    documentCount: Number(executeResponse.headers.get("X-Inbound-Order-Document-Count") ?? "1"),
  };
}

export async function fetchInboundOrderStates(input: {
  apiBaseUrl?: string | null;
  targets: InboundOrderTarget[];
  signal?: AbortSignal;
}): Promise<InboundOrderGenerationState[]> {
  const targets = deduplicateInboundOrderTargets(input.targets);
  if (!targets.length) {
    return [];
  }
  const states: InboundOrderGenerationState[] = [];
  for (let offset = 0; offset < targets.length; offset += INBOUND_ORDER_STATE_BATCH_SIZE) {
    const response = await apiRequest(endpoint(input.apiBaseUrl, "/worklist/states"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ targets: targets.slice(offset, offset + INBOUND_ORDER_STATE_BATCH_SIZE) }),
      signal: input.signal,
    });
    if (!response.ok) {
      throw new Error(await inboundOrderResponseError(response, "进仓单状态读取失败"));
    }
    const payload = (await response.json()) as { items: InboundOrderGenerationState[] };
    states.push(...payload.items);
  }
  return states;
}

function deduplicateInboundOrderTargets(targets: InboundOrderTarget[]): InboundOrderTarget[] {
  const seen = new Set<string>();
  return targets.filter((target) => {
    const key = `${target.trigger_kind}:${target.trigger_id}`;
    if (seen.has(key)) {
      return false;
    }
    seen.add(key);
    return true;
  });
}

export async function fetchInboundOrderHistory(input: {
  apiBaseUrl?: string | null;
  query?: string;
  cursor?: string | null;
  pageSize?: number;
  statuses?: string[];
  sourceKinds?: string[];
  signal?: AbortSignal;
}): Promise<InboundOrderHistoryPage> {
  const response = await apiRequest(endpoint(input.apiBaseUrl, "/records/page"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query: input.query?.trim() || null,
      cursor: input.cursor ?? null,
      page_size: input.pageSize ?? 50,
      statuses: input.statuses ?? [],
      source_kinds: input.sourceKinds ?? [],
    }),
    signal: input.signal,
  });
  if (!response.ok) {
    throw new Error(await inboundOrderResponseError(response, "进仓单记录读取失败"));
  }
  return (await response.json()) as InboundOrderHistoryPage;
}

export async function previewManualInboundOrders(input: {
  apiBaseUrl?: string | null;
  rows: InboundOrderEntry[];
  triggerId?: string;
}): Promise<SuppliedInboundOrderPreview> {
  return previewSuppliedInboundOrders(input.apiBaseUrl, "/manual/preview", {
    rows: input.rows,
    trigger_id: input.triggerId,
  });
}

export async function previewImportedInboundOrders(input: {
  apiBaseUrl?: string | null;
  file: File;
  mapping?: Record<string, string>;
  signal?: AbortSignal;
}): Promise<SuppliedInboundOrderPreview> {
  const body = new FormData();
  body.append("file", input.file);
  if (input.mapping) {
    body.append("mapping", JSON.stringify(input.mapping));
  }
  const response = await apiRequest(endpoint(input.apiBaseUrl, "/import/preview"), {
    method: "POST",
    body,
    signal: input.signal,
  });
  if (!response.ok) {
    throw new Error(await inboundOrderResponseError(response, "进仓单导入预览失败"));
  }
  return (await response.json()) as SuppliedInboundOrderPreview;
}

export async function previewImportedInboundOrderRows(input: {
  apiBaseUrl?: string | null;
  rows: InboundOrderEntry[];
  triggerId: string;
}): Promise<SuppliedInboundOrderPreview> {
  return previewSuppliedInboundOrders(input.apiBaseUrl, "/import/rows/preview", {
    rows: input.rows,
    trigger_id: input.triggerId,
  });
}

export async function executeSuppliedInboundOrders(input: {
  apiBaseUrl?: string | null;
  sourceKind: "manual" | "import";
  rows: InboundOrderEntry[];
  triggerId: string;
  expectedFingerprint: string;
  actorAccountId?: string;
  sourceFileRef?: DurableFileReference;
  requestId?: string;
}): Promise<InboundOrderGeneratedDownload> {
  const requestId = input.requestId ?? createInboundOrderRequestId();
  const response = await apiRequest(endpoint(input.apiBaseUrl, `/${input.sourceKind}/execute`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      rows: input.rows,
      trigger_id: input.triggerId,
      expected_fingerprint: input.expectedFingerprint,
      actor_account_id: input.actorAccountId,
      source_file_ref: input.sourceFileRef,
      request_id: requestId,
    }),
  });
  if (!response.ok) {
    throw new Error(await inboundOrderResponseError(response, "进仓单生成失败"));
  }
  return generatedDownloadFromResponse(response);
}

export function downloadInboundOrder(download: InboundOrderGeneratedDownload): void {
  triggerBlobFileDownload(download.blob, download.fileName);
}

export function inboundOrderDownloadFileName(contentDisposition: string | null): string {
  const utf8 = contentDisposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (utf8) {
    try {
      return decodeURIComponent(utf8);
    } catch {
      return utf8;
    }
  }
  return contentDisposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? "进仓单下载.pdf";
}

async function previewSuppliedInboundOrders(
  apiBaseUrl: string | null | undefined,
  path: string,
  payload: Record<string, unknown>,
): Promise<SuppliedInboundOrderPreview> {
  const response = await apiRequest(endpoint(apiBaseUrl, path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new Error(await inboundOrderResponseError(response, "进仓单预览失败"));
  }
  return (await response.json()) as SuppliedInboundOrderPreview;
}

async function generatedDownloadFromResponse(response: Response): Promise<InboundOrderGeneratedDownload> {
  return {
    blob: await response.blob(),
    fileName: inboundOrderDownloadFileName(response.headers.get("Content-Disposition")),
    batchId: response.headers.get("X-Inbound-Order-Batch-Id") ?? "",
    documentCount: Number(response.headers.get("X-Inbound-Order-Document-Count") ?? "1"),
  };
}

async function inboundOrderResponseError(response: Response, fallback: string): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: string | { message?: string } };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
    if (payload.detail && typeof payload.detail === "object" && payload.detail.message) {
      return payload.detail.message;
    }
  } catch {
    // Binary and proxy error responses can have no JSON body.
  }
  return fallback;
}
