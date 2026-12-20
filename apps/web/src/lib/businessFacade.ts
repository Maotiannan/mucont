import type { DetailMaterializationResult, PersistedInvoiceSetResult, PersistedShipmentAllocationResult } from "./shipments.ts";
import { durableFileContentUrl } from "./durableFileUrl.ts";
import { fileDataUrl } from "./fileDownload.ts";

export type BusinessFacadeEndpointKind =
  | "contract-attachment-execute"
  | "shipment-allocation-execute"
  | "commercial-invoice-execute"
  | "commercial-invoice-files"
  | "official-export-execute"
  | "office-pdf-preview";

export type BusinessManualConfirmation = {
  confirmed: boolean;
  confirmed_by_account_id: string;
  confirmed_at: string;
  adjustment_notes?: string | null;
};

export type BusinessGeneratedFileMetadata = {
  output_kind: string;
  object_type: string;
  object_id: string;
  version_number: number;
  file_name: string;
  storage_path: string;
  mime_type: string;
  file_size: number;
  file_hash: string;
  document_job_id: string;
  snapshot: Record<string, unknown>;
  created_by_account_id?: string | null;
  created_at: string;
  storage_object_id?: string | null;
  version_id?: string | null;
  first_replica?: "r2" | "nas" | null;
  synchronization_state?: string | null;
};

export type BusinessGeneratedFileResult = {
  generated_file: BusinessGeneratedFileMetadata;
  content_base64?: string | null;
  generated_file_id?: string;
  storage_object_id?: string;
  version_id?: string;
};

export type BusinessOfficePdfPreviewPayload = {
  file_name: string;
  content_base64: string;
};

export type BusinessOfficePdfPreviewResult = {
  content_base64?: string | null;
  file_hash: string;
  file_name: string;
  file_size: number;
  mime_type: string;
  snapshot: Record<string, unknown>;
  storage_path: string;
};

export type BusinessAttachmentExecutePayload = {
  purchase_order_id: string;
  document_number: string;
  supplier_name: string;
  special_terms: string[];
  manual_confirmation: BusinessManualConfirmation;
  requested_by_account_id?: string;
  now: string;
  version_number?: number;
  include_content_base64?: boolean;
};

export type BusinessAttachmentExecuteResult = {
  purchase_order_id: string;
  contract_id: string;
  document_number: string;
  manual_review_evidence_id: string;
  generated_file: BusinessGeneratedFileMetadata;
  document_job: Record<string, unknown>;
  audit_record_id: string;
  storage_object_id: string;
  notification_event_id: string;
  content_base64?: string | null;
};

export type BusinessShipmentLineActual = {
  source_worklist_row_id?: string | null;
  item_no: string;
  actual_quantity?: string | number | null;
  actual_cartons?: string | number | null;
  max_quantity?: string | number | null;
  gross_weight_override?: string | number | null;
  net_weight_override?: string | number | null;
  cbm_override?: string | number | null;
};

export type BusinessShipmentAllocationExecutePayload = {
  purchase_order_id: string;
  shipment_id: string;
  shipment_no: string;
  invoice_no?: string | null;
  container_no?: string | null;
  total_freight?: string | number | null;
  freight_currency?: string | null;
  consignee?: string | null;
  shipped_at?: string | null;
  actual_quantity?: string | number | null;
  actual_cartons?: string | number | null;
  line_actuals?: BusinessShipmentLineActual[];
  manual_confirmation: BusinessManualConfirmation;
  requested_by_account_id?: string;
  now: string;
};

export type BusinessShipmentAllocationExecuteResult = {
  purchase_order_id: string;
  contract_id: string;
  contract_ids?: string[];
  shipment_id: string;
  detail_materialization: DetailMaterializationResult;
  manual_review_evidence_ids: string[];
  allocations: PersistedShipmentAllocationResult[];
  allocation?: PersistedShipmentAllocationResult["allocation"] | null;
};

export type BusinessCommercialInvoiceExecutePayload = {
  shipment_id: string;
  invoice_number_prefix: string;
  total_freight: string | number;
  currency: string;
  container_no?: string | null;
  consignee?: string | null;
  customer_id?: string | null;
  customer_name?: string | null;
  order_no?: string | null;
  customer_merge_key?: string | null;
  mark?: string | null;
  mark_image_url?: string | null;
  paid_amount?: string | number | null;
  paid_currency?: string | null;
  destination_port?: string | null;
  invoice_date?: string | null;
  route?: string | null;
  manual_confirmation: BusinessManualConfirmation;
  requested_by_account_id?: string;
  now: string;
  version_number?: number;
  include_content_base64?: boolean;
};

export type BusinessCommercialInvoiceExecuteResult = {
  shipment_id: string;
  manual_review_evidence_ids: string[];
  freight_allocation: {
    shipment_id: string;
    allocation_count: number;
    confirmed_count: number;
    can_generate_official_exports: boolean;
    allocations: Array<Record<string, unknown>>;
    audit_record_id: string;
    audit_event: Record<string, unknown>;
  };
  invoice_sets: PersistedInvoiceSetResult[];
  packing_details: Array<Record<string, unknown>>;
  invoice_workbooks: BusinessGeneratedFileResult[];
  total_packing_list: BusinessGeneratedFileResult;
};

export type BusinessCommercialInvoiceFileListPayload = {
  shipment_id: string;
  include_content_base64?: boolean;
};

export type BusinessCommercialInvoiceFileListResult = {
  shipment_id: string;
  files: BusinessGeneratedFileResult[];
};

export type BusinessOfficialExportExecutePayload = {
  shipment_id: string;
  manual_confirmation: BusinessManualConfirmation;
  requested_by_account_id?: string;
  now: string;
  version_number?: number;
  include_content_base64?: boolean;
};

export type BusinessOfficialExportExecuteResult = {
  shipment_id: string;
  manual_review_evidence_id: string;
  official_export_zip: BusinessGeneratedFileResult;
};

export type BuildBusinessManualConfirmationInput = {
  confirmed: boolean;
  confirmedByAccountId: string;
  confirmedAt: string;
  adjustmentNotes?: string | null;
};

export type BuildBusinessAttachmentExecuteInput = BuildBusinessManualConfirmationInput & {
  purchaseOrderId: string;
  documentNumber: string;
  supplierName: string;
  specialTerms: string;
  requestedByAccountId?: string | null;
  now: string;
};

export type BuildBusinessShipmentAllocationExecuteInput = BuildBusinessManualConfirmationInput & {
  purchaseOrderId: string;
  shipmentId: string;
  shipmentNo: string;
  invoiceNo?: string | null;
  containerNo?: string | null;
  totalFreight?: string | number | null;
  freightCurrency?: string | null;
  consignee?: string | null;
  shippedAt?: string | null;
  actualQuantity?: string | number | null;
  actualCartons?: string | number | null;
  lineActuals?: Array<{
    sourceWorklistRowId?: string | null;
    itemNo: string;
    actualQuantity?: string | number | null;
    actualCartons?: string | number | null;
    maxQuantity?: string | number | null;
    grossWeightOverride?: string | number | null;
    netWeightOverride?: string | number | null;
    cbmOverride?: string | number | null;
  }>;
  requestedByAccountId?: string | null;
  now: string;
};

export type BuildBusinessCommercialInvoiceExecuteInput = BuildBusinessManualConfirmationInput & {
  shipmentId: string;
  invoiceNumberPrefix: string;
  totalFreight: string | number;
  currency: string;
  containerNo?: string | null;
  consignee?: string | null;
  customerId?: string | null;
  customerName?: string | null;
  orderNo?: string | null;
  customerMergeKey?: string | null;
  mark?: string | null;
  markImageUrl?: string | null;
  paidAmount?: string | number | null;
  paidCurrency?: string | null;
  destinationPort?: string | null;
  invoiceDate?: string | null;
  route?: string | null;
  requestedByAccountId?: string | null;
  now: string;
};

export type BuildBusinessOfficialExportExecuteInput = BuildBusinessManualConfirmationInput & {
  shipmentId: string;
  versionNumber?: string | number | null;
  requestedByAccountId?: string | null;
  now: string;
};

export type FetchBusinessFacadeInput<TPayload> = {
  apiBaseUrl?: string | null;
  payload: TPayload;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export class BusinessFacadeApiError extends Error {
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "BusinessFacadeApiError";
    this.status = status;
  }
}

export function businessFacadeEndpoint(
  apiBaseUrl: string | null | undefined,
  kind: BusinessFacadeEndpointKind,
): string {
  const baseUrl = resolveBusinessFacadeApiBaseUrl(apiBaseUrl);
  const paths: Record<BusinessFacadeEndpointKind, string> = {
    "contract-attachment-execute": "/business/contract-attachments/from-purchase-order/execute",
    "shipment-allocation-execute": "/business/shipments/from-purchase-order/allocate/execute",
    "commercial-invoice-execute": "/business/commercial-invoices/from-shipment/execute",
    "commercial-invoice-files": "/business/commercial-invoices/from-shipment/files",
    "official-export-execute": "/business/official-exports/from-shipment/execute",
    "office-pdf-preview": "/documents/office/pdf/preview",
  };
  return `${baseUrl}${paths[kind]}`;
}

export function resolveBusinessFacadeApiBaseUrl(value?: string | null): string {
  return resolveApiBaseUrl(value);
}

export function buildBusinessManualConfirmation(
  input: BuildBusinessManualConfirmationInput,
): BusinessManualConfirmation {
  if (!input.confirmed) {
    throw new BusinessFacadeApiError("执行业务请求缺少确认标记");
  }
  return {
    confirmed: true,
    confirmed_by_account_id: requiredText(input.confirmedByAccountId, "操作账号"),
    confirmed_at: requiredText(input.confirmedAt, "操作时间"),
    adjustment_notes: optionalText(input.adjustmentNotes),
  };
}

export function buildBusinessAttachmentExecutePayload(
  input: BuildBusinessAttachmentExecuteInput,
): BusinessAttachmentExecutePayload {
  return {
    purchase_order_id: requiredText(input.purchaseOrderId, "采购订单 ID"),
    document_number: requiredText(input.documentNumber, "附页编号"),
    supplier_name: requiredText(input.supplierName, "供应商"),
    special_terms: splitLines(input.specialTerms),
    manual_confirmation: buildBusinessManualConfirmation(input),
    requested_by_account_id: optionalText(input.requestedByAccountId) ?? requiredText(input.confirmedByAccountId, "操作账号"),
    now: requiredText(input.now, "执行时间"),
    include_content_base64: false,
  };
}

export function buildBusinessShipmentAllocationExecutePayload(
  input: BuildBusinessShipmentAllocationExecuteInput,
): BusinessShipmentAllocationExecutePayload {
  return {
    purchase_order_id: requiredText(input.purchaseOrderId, "采购订单 ID"),
    shipment_id: requiredText(input.shipmentId, "出货批次 ID"),
    shipment_no: requiredText(input.shipmentNo, "出货批次号"),
    invoice_no: optionalText(input.invoiceNo),
    container_no: optionalText(input.containerNo),
    total_freight: optionalNumberish(input.totalFreight),
    freight_currency: optionalText(input.freightCurrency),
    consignee: optionalText(input.consignee),
    shipped_at: optionalText(input.shippedAt),
    actual_quantity: optionalNumberish(input.actualQuantity),
    actual_cartons: optionalNumberish(input.actualCartons),
    line_actuals: buildBusinessShipmentLineActuals(input.lineActuals),
    manual_confirmation: buildBusinessManualConfirmation(input),
    requested_by_account_id: optionalText(input.requestedByAccountId) ?? requiredText(input.confirmedByAccountId, "操作账号"),
    now: requiredText(input.now, "执行时间"),
  };
}

export function businessGeneratedFileDataUrl(result: BusinessGeneratedFileResult | null | undefined): string | null {
  if (!result?.content_base64) {
    return null;
  }
  return fileDataUrl(result.generated_file.mime_type, result.content_base64);
}

export function businessGeneratedFileDownloadUrl(
  result: BusinessGeneratedFileResult | null | undefined,
  apiBaseUrl?: string | null,
): string | null {
  if (!result) {
    return null;
  }
  return durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: result.generated_file.storage_object_id ?? result.storage_object_id,
    versionId: result.generated_file.version_id ?? result.version_id,
    disposition: "attachment",
  }) ?? businessGeneratedFileDataUrl(result);
}

export function businessOfficePdfPreviewDataUrl(result: BusinessOfficePdfPreviewResult | null | undefined): string | null {
  if (!result?.content_base64) {
    return null;
  }
  return fileDataUrl(result.mime_type, result.content_base64);
}

export function businessGeneratedFileSummary(result: BusinessGeneratedFileResult | null | undefined): string {
  if (!result) {
    return "未生成";
  }
  return `${result.generated_file.output_kind} · ${formatFileSize(result.generated_file.file_size)} · ${result.generated_file.file_hash}`;
}

function buildBusinessShipmentLineActuals(
  rows: BuildBusinessShipmentAllocationExecuteInput["lineActuals"],
): BusinessShipmentLineActual[] {
  return (rows ?? [])
    .map((row) => ({
      source_worklist_row_id: optionalText(row.sourceWorklistRowId),
      item_no: requiredText(row.itemNo, "货号"),
      actual_quantity: optionalNumberish(row.actualQuantity),
      actual_cartons: optionalNumberish(row.actualCartons),
      max_quantity: optionalNumberish(row.maxQuantity),
      gross_weight_override: optionalNumberish(row.grossWeightOverride),
      net_weight_override: optionalNumberish(row.netWeightOverride),
      cbm_override: optionalNumberish(row.cbmOverride),
    }))
    .filter(
      (row) =>
        row.actual_quantity != null ||
        row.actual_cartons != null ||
        row.gross_weight_override != null ||
        row.net_weight_override != null ||
        row.cbm_override != null,
    );
}

export function buildBusinessCommercialInvoiceExecutePayload(
  input: BuildBusinessCommercialInvoiceExecuteInput,
): BusinessCommercialInvoiceExecutePayload {
  return {
    shipment_id: requiredText(input.shipmentId, "出货批次 ID"),
    invoice_number_prefix: requiredText(input.invoiceNumberPrefix, "商业发票号"),
    total_freight: requiredText(String(input.totalFreight), "总运费"),
    currency: requiredText(input.currency, "币种"),
    container_no: optionalText(input.containerNo),
    consignee: optionalText(input.consignee),
    customer_id: optionalText(input.customerId),
    customer_name: optionalText(input.customerName),
    order_no: optionalText(input.orderNo),
    customer_merge_key: optionalText(input.customerMergeKey),
    mark: optionalText(input.mark),
    mark_image_url: optionalText(input.markImageUrl),
    paid_amount: optionalNumberish(input.paidAmount),
    paid_currency: optionalText(input.paidCurrency),
    destination_port: optionalText(input.destinationPort),
    invoice_date: optionalText(input.invoiceDate),
    route: optionalText(input.route),
    manual_confirmation: buildBusinessManualConfirmation(input),
    requested_by_account_id: optionalText(input.requestedByAccountId) ?? requiredText(input.confirmedByAccountId, "操作账号"),
    now: requiredText(input.now, "执行时间"),
    include_content_base64: false,
  };
}

export function buildBusinessOfficialExportExecutePayload(
  input: BuildBusinessOfficialExportExecuteInput,
): BusinessOfficialExportExecutePayload {
  return {
    shipment_id: requiredText(input.shipmentId, "出货批次 ID"),
    manual_confirmation: buildBusinessManualConfirmation(input),
    requested_by_account_id: optionalText(input.requestedByAccountId) ?? requiredText(input.confirmedByAccountId, "操作账号"),
    now: requiredText(input.now, "执行时间"),
    version_number: parsePositiveInteger(input.versionNumber ?? 1, "交付包版本"),
    include_content_base64: false,
  };
}

export async function fetchBusinessAttachmentExecute(
  input: FetchBusinessFacadeInput<BusinessAttachmentExecutePayload>,
): Promise<BusinessAttachmentExecuteResult> {
  return fetchBusinessFacadeJson<BusinessAttachmentExecutePayload, BusinessAttachmentExecuteResult>(
    "contract-attachment-execute",
    input,
  );
}

export async function fetchBusinessShipmentAllocationExecute(
  input: FetchBusinessFacadeInput<BusinessShipmentAllocationExecutePayload>,
): Promise<BusinessShipmentAllocationExecuteResult> {
  return fetchBusinessFacadeJson<BusinessShipmentAllocationExecutePayload, BusinessShipmentAllocationExecuteResult>(
    "shipment-allocation-execute",
    input,
  );
}

export async function fetchBusinessCommercialInvoiceExecute(
  input: FetchBusinessFacadeInput<BusinessCommercialInvoiceExecutePayload>,
): Promise<BusinessCommercialInvoiceExecuteResult> {
  return fetchBusinessFacadeJson<BusinessCommercialInvoiceExecutePayload, BusinessCommercialInvoiceExecuteResult>(
    "commercial-invoice-execute",
    input,
  );
}

export async function fetchBusinessCommercialInvoiceFiles(
  input: FetchBusinessFacadeInput<BusinessCommercialInvoiceFileListPayload>,
): Promise<BusinessCommercialInvoiceFileListResult> {
  return fetchBusinessFacadeJson<BusinessCommercialInvoiceFileListPayload, BusinessCommercialInvoiceFileListResult>(
    "commercial-invoice-files",
    input,
  );
}

export async function fetchBusinessOfficialExportExecute(
  input: FetchBusinessFacadeInput<BusinessOfficialExportExecutePayload>,
): Promise<BusinessOfficialExportExecuteResult> {
  return fetchBusinessFacadeJson<BusinessOfficialExportExecutePayload, BusinessOfficialExportExecuteResult>(
    "official-export-execute",
    input,
  );
}

export async function fetchBusinessOfficePdfPreview(
  input: FetchBusinessFacadeInput<BusinessOfficePdfPreviewPayload>,
): Promise<BusinessOfficePdfPreviewResult> {
  return fetchBusinessFacadeJson<BusinessOfficePdfPreviewPayload, BusinessOfficePdfPreviewResult>(
    "office-pdf-preview",
    input,
  );
}

async function fetchBusinessFacadeJson<TPayload, TResult>(
  kind: BusinessFacadeEndpointKind,
  input: FetchBusinessFacadeInput<TPayload>,
): Promise<TResult> {
  const url = businessFacadeEndpoint(input.apiBaseUrl, kind);
  const fetcher = input.fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));

  let response: Response;
  try {
    response = await fetcher(url, {
      method: "POST",
      headers: {
        accept: "application/json",
        "content-type": "application/json",
      },
      body: JSON.stringify(input.payload),
    });
  } catch (error) {
    throw new BusinessFacadeApiError(error instanceof Error ? error.message : "业务执行请求失败");
  }

  if (!response.ok) {
    throw await businessFacadeErrorFromResponse(response);
  }

  return (await response.json()) as TResult;
}

function splitLines(value: string): string[] {
  return value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function requiredText(value: string | null | undefined, label: string): string {
  const trimmed = typeof value === "string" ? value.trim() : "";
  if (!trimmed) {
    throw new BusinessFacadeApiError(`${label}不能为空`);
  }
  return trimmed;
}

function optionalText(value?: string | number | null): string | null {
  if (value == null) {
    return null;
  }
  const trimmed = typeof value === "string" ? value.trim() : String(value).trim();
  return trimmed ? trimmed : null;
}

function optionalNumberish(value?: string | number | null): string | number | null {
  if (value == null) {
    return null;
  }
  if (typeof value === "number") {
    return value;
  }
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

function parsePositiveInteger(value: string | number | null | undefined, label: string): number {
  const raw = value == null ? "" : String(value).trim();
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed <= 0) {
    throw new BusinessFacadeApiError(`${label}必须是正整数`);
  }
  return parsed;
}

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return "-";
  }
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  const kilobytes = bytes / 1024;
  if (kilobytes < 1024) {
    return `${Number.isInteger(kilobytes) ? kilobytes : kilobytes.toFixed(1)} KB`;
  }
  const megabytes = kilobytes / 1024;
  return `${Number.isInteger(megabytes) ? megabytes : megabytes.toFixed(1)} MB`;
}

async function businessFacadeErrorFromResponse(response: Response): Promise<BusinessFacadeApiError> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return new BusinessFacadeApiError(payload.detail, response.status);
    }
    if (Array.isArray(payload.detail)) {
      return new BusinessFacadeApiError("业务执行数据校验失败", response.status);
    }
  } catch {
    // Fall through to status text.
  }

  return new BusinessFacadeApiError(response.statusText || "业务执行请求失败", response.status);
}
import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
