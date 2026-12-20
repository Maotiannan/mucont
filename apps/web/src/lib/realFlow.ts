import type { PiSaveTiming } from "./piSaveTiming.ts";
import type { BusinessPiDraft, BusinessPiLineDraft } from "./businessHandoff";
import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
import { durableFileContentUrl } from "./durableFileUrl.ts";
import { fileDataUrl, triggerFileDownload } from "./fileDownload.ts";
import { translateSystemError } from "./userFacingErrors.ts";

export const PI_DELETED_PRODUCT_MESSAGE = "来源产品已删除，不能生成采购明细。请删除该行并重新选择产品。";

export type RealFlowFile = {
  file_name: string;
  storage_path: string;
  mime_type: string;
  file_size: number;
  file_hash: string;
  source_content_hash?: string | null;
  storage_object_id?: string | null;
  version_id?: string | null;
  first_replica?: "r2" | "nas" | null;
  synchronization_state?: string | null;
  content_base64?: string | null;
};

export type PiFileKind = "pdf" | "xlsx";

const PI_FILE_MIME_TYPES: Record<PiFileKind, string> = {
  pdf: "application/pdf",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};

export type PiGenerationTask = {
  object_id?: string;
  object_type?: string;
  task_type?: string;
  task_id: string;
  status: string;
  files?: {
    error_summary?: string | null;
    output_kind?: string;
    status?: string;
    downloadable?: boolean;
    storage_object_id?: string | null;
    version_id?: string | null;
  }[];
  pi_result?: {
    pi_id: string;
    task_id: string;
    state: "current" | "superseded" | "unavailable";
    updated_at?: string;
    generated_files?: RealFlowFile[];
    generated_files_stale?: boolean;
    price_modified_after_handoff?: boolean;
    price_changed_since_generation?: boolean;
  };
};

export type RealFlowGenerateResult = {
  task?: PiGenerationTask | null;
  workflow_run_id: string;
  workflow_kind: "pi";
  business_key: string;
  status: string;
  snapshot: Record<string, unknown>;
  files: RealFlowFile[];
};

export type PiRecordSummary = {
  pi_id: string;
  order_no: string;
  customer_name?: string | null;
  status: string;
  total_amount: string;
  total_volume: string;
  purchase_contract_no: string;
  remark: string;
  price_changed_since_generation?: boolean;
  created_at: string;
  updated_at: string;
};

export type PiRecordDetail = PiRecordSummary & {
  save_baseline?: PiSaveBaselineMetadata | null;
  pi: Record<string, unknown>;
  snapshot: Record<string, unknown>;
  generated_files: RealFlowFile[];
  generated_files_stale: boolean;
  price_modified_after_handoff: boolean;
};

export type PiFieldDelta = {
  fields: Record<string, unknown>;
  customer: Record<string, unknown>;
  lines: { line_id: string; fields: Record<string, unknown> }[];
};
export type PiSaveBaselineMetadata = {
  schema: 1;
  defaults: { fields: Record<string, unknown>; customer: Record<string, unknown>; line: Record<string, unknown> };
  persisted: PiFieldDelta;
};
export type PiSaveAck = PiRecordSummary & {
  kind: "delta";
  accepted: PiFieldDelta;
  generated_files_stale: boolean;
  price_modified_after_handoff: boolean;
};
export type PiRecordSaveResult = PiRecordDetail | PiSaveAck;

export type PiLineProductSourceRefreshResult = {
  record: PiRecordDetail;
  refreshed_fields: string[];
};

export type PiLinePriceUpdateResult = {
  record: PiRecordDetail;
  updated_counts: Record<string, number>;
  preserved_manual_counts: Record<string, number>;
};

export type PiLineImagesAttachResult = {
  pi_id: string;
  line_id: string;
  image_paths: string[];
  updated_at: string;
  generated_files_stale: boolean;
};

export type PiRecordListResult = {
  records: PiRecordSummary[];
};

export type PiRecordListSummary = {
  total: number;
  status_counts: Record<string, number>;
};

export type PiRecordCursorPage = {
  items: PiRecordSummary[];
  nextCursor: string | null;
  hasMore: boolean;
  summary: PiRecordListSummary;
};

export type PiRecordIdentity = {
  pi_id: string;
  order_no: string;
  exists: boolean;
};

export type BusinessPiProductImage = {
  path: string;
  url: string;
};

export type BusinessPiProductImageGroup = {
  pi_id: string;
  order_no: string;
  created_at: string;
  images: BusinessPiProductImage[];
  source_kind?: "pi" | "shipment";
  invoice_no?: string | null;
};

export type BusinessPiProductImagesResult = {
  groups: BusinessPiProductImageGroup[];
  page: number;
  page_size: number;
  has_more: boolean;
  total_pi_count: number;
};

export type PiRecordDeleteResult = {
  deleted: boolean;
  pi_id: string;
  deleted_files: number;
};

export function resolveRealFlowApiBaseUrl(value: string | undefined): string {
  return resolveApiBaseUrl(value);
}

export async function fetchRealFlowPiGenerate({
  apiBaseUrl,
  draft,
  expectedSourceUpdatedAt,
}: {
  apiBaseUrl: string;
  draft: BusinessPiDraft;
  expectedSourceUpdatedAt?: string;
}): Promise<RealFlowGenerateResult> {
  return postRealFlowPi({
    apiBaseUrl,
    draft,
    endpoint: "/real-flow/pi/generate",
    includeContentBase64: false,
    background: true,
    expectedSourceUpdatedAt,
  });
}

export async function fetchLatestPiGenerationTask(input: {
  apiBaseUrl: string; piId: string; signal?: AbortSignal;
}): Promise<PiGenerationTask | null> {
  const query = new URLSearchParams({ task_type: "pi", object_type: "business_pi", object_id: input.piId, limit: "1" });
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(input.apiBaseUrl)}/platform/document-jobs?${query}`, {
    headers: { accept: "application/json" }, signal: input.signal,
  });
  if (!response.ok) throw Object.assign(new Error(await readError(response)), { status: response.status });
  const page = await response.json() as { items: PiGenerationTask[] };
  return page.items[0] ?? null;
}

export async function fetchPiGenerationTask(input: {
  apiBaseUrl: string; taskId: string; signal?: AbortSignal;
}): Promise<PiGenerationTask> {
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(input.apiBaseUrl)}/platform/document-jobs/${encodeURIComponent(input.taskId)}`, {
    headers: { accept: "application/json" }, signal: input.signal,
  });
  if (!response.ok) throw Object.assign(new Error(await readError(response)), { status: response.status });
  return response.json();
}

export async function fetchRealFlowPiPdfPreview({
  apiBaseUrl,
  draft,
}: {
  apiBaseUrl: string;
  draft: BusinessPiDraft;
}): Promise<RealFlowGenerateResult> {
  return postRealFlowPi({
    apiBaseUrl,
    draft,
    endpoint: "/real-flow/pi/pdf-preview",
    includeContentBase64: true,
  });
}

export async function fetchPiRecordList({
  apiBaseUrl,
  limit,
}: {
  apiBaseUrl: string;
  limit?: number;
}): Promise<PiRecordListResult> {
  const query = limit ? `?limit=${encodeURIComponent(String(limit))}` : "";
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records${query}`, {
    headers: { accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordPage({
  apiBaseUrl,
  limit,
  cursor,
  query: searchQuery,
  statuses,
  signal,
}: {
  apiBaseUrl: string;
  limit?: number;
  cursor?: string | null;
  query?: string | null;
  statuses?: string[];
  signal?: AbortSignal;
}): Promise<PiRecordCursorPage> {
  const query = new URLSearchParams();
  if (limit) {
    query.set("limit", String(limit));
  }
  if (cursor?.trim()) {
    query.set("cursor", cursor.trim());
  }
  if (searchQuery?.trim()) {
    query.set("query", searchQuery.trim());
  }
  for (const status of statuses ?? []) {
    if (status.trim()) {
      query.append("statuses", status.trim());
    }
  }
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/page${query.toString() ? `?${query.toString()}` : ""}`,
    {
      headers: { accept: "application/json" },
      signal,
    },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordSummary({
  apiBaseUrl,
  query: searchQuery,
  statuses,
  signal,
}: {
  apiBaseUrl: string;
  query?: string | null;
  statuses?: string[];
  signal?: AbortSignal;
}): Promise<PiRecordListSummary> {
  const query = new URLSearchParams();
  if (searchQuery?.trim()) {
    query.set("query", searchQuery.trim());
  }
  for (const status of statuses ?? []) {
    if (status.trim()) {
      query.append("statuses", status.trim());
    }
  }
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/summary${query.toString() ? `?${query.toString()}` : ""}`, {
    headers: { accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordIdentity({
  apiBaseUrl,
  orderNo,
  piId,
  signal,
}: {
  apiBaseUrl: string;
  orderNo?: string | null;
  piId?: string | null;
  signal?: AbortSignal;
}): Promise<PiRecordIdentity> {
  const query = new URLSearchParams();
  if (orderNo?.trim()) {
    query.set("order_no", orderNo.trim());
  }
  if (piId?.trim()) {
    query.set("pi_id", piId.trim());
  }
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/identity?${query.toString()}`,
    {
      headers: { accept: "application/json" },
      signal,
    },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchRecentPiProductImages({
  apiBaseUrl,
  payload,
}: {
  apiBaseUrl: string;
  payload: {
    product_id?: string | null;
    item_no?: string | null;
    page?: number;
    page_size?: number;
    customer_id?: string;
    muledger_customer_id?: string;
  };
}): Promise<BusinessPiProductImagesResult> {
  const query = new URLSearchParams();
  const productId = payload.product_id?.trim();
  const itemNo = payload.item_no?.trim();
  if (productId) {
    query.set("product_id", productId);
  }
  if (itemNo) {
    query.set("item_no", itemNo);
  }
  query.set("page", String(payload.page ?? 1));
  query.set("page_size", String(payload.page_size ?? 10));
  if (payload.muledger_customer_id?.trim()) query.set("muledger_customer_id", payload.muledger_customer_id.trim());
  else if (payload.customer_id?.trim()) query.set("customer_id", payload.customer_id.trim());
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/product-images?${query}`, {
    headers: { accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordDetail({
  apiBaseUrl,
  piId,
  signal,
}: {
  apiBaseUrl: string;
  piId: string;
  signal?: AbortSignal;
}): Promise<PiRecordDetail> {
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}`, {
    headers: { accept: "application/json" },
    signal,
  });
  if (!response.ok) {
    throw Object.assign(new Error(await readError(response)), { status: response.status });
  }
  return response.json();
}

export async function fetchPiLineProductSourceRefresh({
  apiBaseUrl,
  piId,
  lineId,
}: {
  apiBaseUrl: string;
  piId: string;
  lineId: string;
}): Promise<PiLineProductSourceRefreshResult> {
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}/lines/${encodeURIComponent(lineId)}/refresh-product-source`,
    { method: "POST", headers: { accept: "application/json" } },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiLinePriceUpdate(input: {
  apiBaseUrl: string;
  piId: string;
  lineId: string;
  unitPrice?: string;
  purchaseUnitPrice?: string;
}): Promise<PiLinePriceUpdateResult> {
  const body: Record<string, string> = { actor_account_id: "admin-1" };
  if (input.unitPrice !== undefined) {
    body.unit_price = input.unitPrice;
  }
  if (input.purchaseUnitPrice !== undefined) {
    body.purchase_unit_price = input.purchaseUnitPrice;
  }
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(input.apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(input.piId)}/lines/${encodeURIComponent(input.lineId)}/prices`,
    {
      method: "PATCH",
      headers: { accept: "application/json", "content-type": "application/json" },
      body: JSON.stringify(body),
    },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiLineImagesAttach(input: {
  apiBaseUrl: string;
  piId: string;
  lineId: string;
  storagePaths: string[];
}): Promise<PiLineImagesAttachResult> {
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(input.apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(input.piId)}/lines/${encodeURIComponent(input.lineId)}/images/attach`,
    {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ storage_paths: input.storagePaths }),
    },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordPdf({
  apiBaseUrl,
  piId,
}: {
  apiBaseUrl: string;
  piId: string;
}): Promise<RealFlowFile> {
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}/pdf`, {
    headers: { accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordFile({
  apiBaseUrl,
  piId,
  kind,
}: {
  apiBaseUrl: string;
  piId: string;
  kind: PiFileKind;
}): Promise<RealFlowFile> {
  const response = await apiRequest(
    `${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}/files/${kind}`,
    { headers: { accept: "application/json" } },
  );
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export function currentPiFile(
  files: RealFlowFile[] | null | undefined,
  kind: PiFileKind,
): RealFlowFile | null {
  const mimeMatch = files?.find((file) => file.mime_type.toLowerCase() === PI_FILE_MIME_TYPES[kind]);
  if (mimeMatch) {
    return mimeMatch;
  }
  return files?.find((file) => file.file_name.toLowerCase().endsWith(`.${kind}`)) ?? null;
}

export async function fetchPiRecordDirectoryFieldsUpdate({
  apiBaseUrl,
  piId,
  purchaseContractNo,
  remark,
}: {
  apiBaseUrl: string;
  piId: string;
  purchaseContractNo?: string;
  remark?: string;
}): Promise<PiRecordDetail> {
  const body: Record<string, string> = {};
  if (purchaseContractNo !== undefined) {
    body.purchase_contract_no = purchaseContractNo;
  }
  if (remark !== undefined) {
    body.remark = remark;
  }
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}/directory-fields`, {
    method: "PATCH",
    headers: {
      accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordDelete({
  apiBaseUrl,
  piId,
}: {
  apiBaseUrl: string;
  piId: string;
}): Promise<PiRecordDeleteResult> {
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}`, {
    method: "DELETE",
    headers: { accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchPiRecordSave({
  apiBaseUrl, draft, status = "编辑中", timing, expectedSourceUpdatedAt,
}: {
  apiBaseUrl: string; draft: BusinessPiDraft; status?: string; timing?: PiSaveTiming; expectedSourceUpdatedAt?: string | null;
}): Promise<PiRecordDetail> {
  const piId = resolvePiRecordId(draft);
  const body = JSON.stringify({ pi_id: piId, status, expected_source_updated_at: expectedSourceUpdatedAt, requested_by_account_id: "ops-1", pi: toApiPi(draft) });
  timing?.requestBytes(body);
  const send = () => apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}`, {
    method: "PUT", headers: { accept: "application/json", "Content-Type": "application/json" }, body,
  });
  const response = timing ? await timing.measure("request", send) : await send();
  timing?.response(response);
  if (!response.ok) throw Object.assign(new Error(await readError(response)), { status: response.status });
  return timing ? timing.measure("parse", () => response.json()) : response.json();
}

export async function fetchPiRecordPatch({ apiBaseUrl, piId, delta, status, expectedSourceUpdatedAt, timing }: {
  apiBaseUrl: string; piId: string; delta: PiFieldDelta; status: string;
  expectedSourceUpdatedAt: string; timing?: PiSaveTiming;
}): Promise<PiSaveAck> {
  const body = JSON.stringify({ ...delta, status, expected_source_updated_at: expectedSourceUpdatedAt, requested_by_account_id: "ops-1" });
  timing?.requestBytes(body);
  const send = () => apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}/real-flow/pi-records/${encodeURIComponent(piId)}`, {
    method: "PATCH", headers: { accept: "application/json", "Content-Type": "application/json" }, body,
  });
  const response = timing ? await timing.measure("request", send) : await send();
  timing?.response(response);
  if (!response.ok) throw Object.assign(new Error(await readError(response)), { status: response.status });
  return timing ? timing.measure("parse", () => response.json()) : response.json();
}

async function postRealFlowPi({
  apiBaseUrl,
  draft,
  endpoint,
  includeContentBase64,
  background = false,
  expectedSourceUpdatedAt,
}: {
  apiBaseUrl: string;
  draft: BusinessPiDraft;
  endpoint: string;
  includeContentBase64: boolean;
  background?: boolean;
  expectedSourceUpdatedAt?: string;
}): Promise<RealFlowGenerateResult> {
  const response = await apiRequest(`${resolveRealFlowApiBaseUrl(apiBaseUrl)}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      workflow_run_id: resolvePiRecordId(draft),
      requested_by_account_id: "ops-1",
      now: new Date().toISOString(),
      include_content_base64: includeContentBase64,
      background,
      expected_source_updated_at: expectedSourceUpdatedAt,
      pi: toApiPi(draft),
    }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export function toApiPi(draft: BusinessPiDraft) {
  return {
    order_no: draft.orderNo,
    purchase_contract_no: draft.purchaseContractNo ?? draft.ledgerDefaults?.purchaseContractNo ?? "",
    pi_number: "",
    pi_date: beijingDate(new Date()),
    delivery_date: draft.deliveryDate,
    customer: {
      name: draft.customerName,
      profile_read_id: draft.customerRead?.read_id ?? draft.savedProfileReadId,
      customer_id: draft.customerId,
      customer_key: draft.customerMergeKey ?? (draft.customerName || draft.orderNo),
      muledger_customer_id: draft.muledgerCustomerId || draft.ledgerDefaults?.muledgerCustomerId || undefined,
      address: draft.customerAddress,
      phone: draft.customerPhone,
      consignee: draft.consignee,
      mark: draft.mark,
    },
    payment_terms: draft.paymentTerms,
    trade_terms: draft.tradeTerms,
    port_of_departure: "NINGBO CHINA",
    port_of_destination: draft.destinationPort ?? "",
    shipment: draft.shipment ?? "By sea",
    currency: draft.currency,
    discount_amount: draft.discountAmount ?? "0",
    detail_remark: draft.detailRemark ?? "",
    lines: (draft.items ?? []).map(toApiLine),
  };
}

function resolvePiRecordId(draft: BusinessPiDraft): string {
  const existingPiId = draft.piId?.trim();
  if (existingPiId) {
    return existingPiId;
  }
  return `pi-${safeId(draft.orderNo)}`;
}

function toApiLine(line: BusinessPiLineDraft, index: number) {
  return {
    sequence: index + 1,
    enabled: line.enabled === false ? false : undefined,
    line_id: line.lineId,
    product_id: line.productId,
    item_no: line.itemNo,
    product_name: line.productName,
    chinese_name: line.chineseName || "",
    // 规格以「单元格里编辑的值」(line.specification)为准，产品库冻结值(englishSpecification)仅兜底；
    // 否则保存后重进 PI，规格会被产品库的值覆盖回去。
    specification: line.specification || line.englishSpecification || "",
    display_specification: line.specification || line.englishSpecification || "",
    english_specification: line.specification || line.englishSpecification || "",
    chinese_specification: line.chineseSpecification || "",
    chinese_packing: line.chinesePacking || "",
    specification_packing: line.englishPacking || line.packing || line.specification,
    color_detail: line.colorDetail,
    order_quantity: line.quantity || "0",
    unit: line.unit,
    // 单位同理：编辑值优先，产品库英文单位仅兜底，避免重进 PI 被覆盖。
    english_unit: line.unit || line.englishUnit,
    purchase_unit: line.purchaseUnit || "",
    unit_price: line.unitPrice || "0",
    outer_capacity: line.outerCapacity || "0",
    outer_length: line.outerLength || "0",
    outer_width: line.outerWidth || "0",
    outer_height: line.outerHeight || "0",
    carton_volume: line.outerVolume || "0",
    carton_gross_weight: line.outerGrossWeight || "0",
    carton_net_weight: line.outerNetWeight || "0",
    package_unit: "packages",
    packages: line.packages || undefined,
    volume: line.volume || undefined,
    gross_weight: line.grossWeight || undefined,
    net_weight: line.netWeight || undefined,
    amount: String(Number(line.quantity || "0") * Number(line.unitPrice || "0")),
    image_paths: line.photos,
    large_image: line.largeImage === true,
    moq_remark: formatMoqRemark(line.moqRemark),
    factory: line.factory,
    purchase_unit_price: line.purchaseUnitPrice || undefined,
    product_category: line.productCategory,
    product_fact_baseline: line.productFactBaseline,
    source_product_deleted: line.sourceProductDeleted === true,
    source_product_deleted_message: line.sourceProductDeletedMessage || undefined,
  };
}

function formatMoqRemark(value: string | null | undefined): string {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) {
    return "";
  }
  const normalized = trimmed.replace(/^(?:color\s+)?moq\s*[:：=]?\s*/i, "").trim();
  return normalized ? `MOQ=${normalized}` : "MOQ=";
}

export function downloadGeneratedFile(file: RealFlowFile, apiBaseUrl?: string | null): void {
  const href = durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: file.storage_object_id,
    versionId: file.version_id,
    disposition: "attachment",
  }) ?? generatedFileDataUrl(file);
  triggerFileDownload(href, file.file_name);
}

export function generatedFileDataUrl(file: RealFlowFile, apiBaseUrl?: string | null): string | null {
  if (apiBaseUrl) {
    const durableUrl = durableFileContentUrl({
      apiBaseUrl,
      storageObjectId: file.storage_object_id,
      versionId: file.version_id,
      disposition: "inline",
    });
    if (durableUrl) {
      return durableUrl;
    }
  }
  if (!file.content_base64) {
    return null;
  }
  return fileDataUrl(file.mime_type, file.content_base64);
}

export function hasDurableFileIdentity(file: RealFlowFile | null | undefined): boolean {
  return Boolean(file?.storage_object_id?.trim() && file.version_id?.trim());
}

function safeId(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "draft";
}

function beijingDate(value: Date): string {
  const formatter = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
  return formatter.format(value);
}

async function readError(response: Response): Promise<string> {
  try {
    const payload = await response.json();
    return translateSystemError(typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload));
  } catch {
    return translateSystemError(`Request failed with ${response.status}`);
  }
}
