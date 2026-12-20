export const invoiceCarrierOptions = ["CMA", "MSK", "HPL", "COSCO"] as const;
export type InvoiceCarrier = (typeof invoiceCarrierOptions)[number];

import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
import {
  businessQueryCache,
  businessQueryKey,
  createAbortableBusinessRequest,
  isBusinessRequestAbort,
} from "./businessQueryCache.ts";
import type { DurableFileReference } from "./durableFileUpload.ts";
import { durableFileContentUrl } from "./durableFileUrl.ts";
import { translateSystemError } from "./userFacingErrors.ts";
import { invalidateProductMaintenanceDetails } from "./productMaintenanceCache.ts";

export type DecimalInput = string | number;

export type WorkflowFetchInput<TPayload> = {
  apiBaseUrl?: string | null;
  payload: TPayload;
  signal?: AbortSignal;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export type ShipmentWorkflowEndpointKind =
  | "invoice-line-delete-preview"
  | "invoice-line-delete"
  | "carton-settings-detail"
  | "carton-settings-preview"
  | "carton-settings-save"
  | "worklist-page"
  | "worklist-groups-page"
  | "worklist-groups-children"
  | "worklist-groups-delete"
  | "worklist-groups-pin"
  | "worklist-search"
  | "worklist-selection-resolve"
  | "worklist-customers-search"
  | "worklist-import-candidates"
  | "worklist-import"
  | "worklist-row-manual-create"
  | "worklist-row-save"
  | "worklist-row-duplicate"
  | "worklist-row-delete"
  | "worklist-row-force-complete"
  | "worklist-row-force-toggle-batch"
  | "shipment-orders-page"
  | "shipment-orders-detail"
  | "shipment-orders-delete-preview"
  | "shipment-orders-add-lines"
  | "shipment-orders-header-save"
  | "shipment-orders-group-order-save"
  | "shipment-orders-group-order-preview"
  | "shipment-orders-line-save"
  | "shipment-orders-line-images"
  | "shipment-orders-line-images-save"
  | "shipment-orders-line-images-preview"
  | "shipment-orders-line-delete"
  | "shipment-orders-confirm"
  | "shipment-orders-delete"
  | "invoice-batches-page"
  | "invoice-batches-detail"
  | "invoice-prepayments-preview"
  | "invoice-freight-table-save"
  | "invoice-order-conflicts-preview"
  | "invoice-batches-header-save"
  | "invoice-batches-line-save"
  | "invoice-batches-order-save"
  | "invoice-batches-order-preview"
  | "invoice-batches-refresh-products"
  | "invoice-batches-confirm"
  | "invoice-batches-delete-preview"
  | "invoice-batches-delete"
  | "invoice-batches-generate"
  | "invoice-general-documents-generate"
  | "invoice-general-documents-preview"
  | "invoice-batches-packing-detail-replace"
  | "invoice-batches-files"
  | "invoice-batches-files-download";

export type CursorPage<TItem> = {
  items: TItem[];
  nextCursor: string | null;
  hasMore: boolean;
  summary?: Record<string, unknown>;
};

export type WorklistPageRequest = {
  query?: string | null;
  cursor?: string | null;
  page_size?: number;
  statuses?: string[];
};

export type WorklistGroupPageRequest = {
  share_scope?: string;
  query?: string | null;
  cursor?: string | null;
  page_size?: number;
  statuses?: string[];
  include_completed_groups?: boolean;
};

export type WorklistGroupChildrenRequest = {
  share_scope?: string;
  group_id?: string | null;
  purchase_order_id?: string | null;
  query?: string | null;
  statuses?: string[];
};

export type WorklistSearchRequest = {
  share_scope?: string;
  query: string;
  cursor?: string | null;
  page_size?: number;
  statuses?: string[];
  include_completed_groups?: boolean;
};

export type WorklistGroupDeleteRequest = {
  group_id?: string | null;
  purchase_order_id?: string | null;
  actor_account_id?: string | null;
};

export type WorklistGroupPinRequest = {
  group_id?: string | null;
  purchase_order_id?: string | null;
  pinned: boolean;
  actor_account_id?: string | null;
};

export type WorklistSelectionResolveRequest = {
  share_scope?: string;
  group_ids: string[];
  query?: string | null;
  statuses?: string[];
  mode?: "select" | "manage";
};

export type WorklistSelectionResolvedRow = {
  row_id: string;
  group_id: string;
};

export type WorklistSelectionResolveResult = {
  row_ids: string[];
  rows: WorklistSelectionResolvedRow[];
  group_counts: Record<string, number>;
  total_count: number;
  skipped_count: number;
};

export type WorklistImportCandidateRequest = {
  query?: string | null;
  cursor?: string | null;
  page_size?: number;
};

export type WorklistImportCandidate = {
  purchase_order_line_id: string;
  purchase_order_id: string;
  purchase_order_no: string;
  order_no: string;
  factory: string;
  product_category: string;
  product_name?: string | null;
  item_no: string;
  quantity: string;
  unit: string;
};

export type WorklistImportRequest = {
  purchase_order_line_ids: string[];
  actor_account_id?: string | null;
};

export type WorklistCustomerSearchRequest = {
  query?: string | null;
  page_size?: number;
};

export type WorklistCustomerOption = {
  customer_id: string;
  label: string;
  customer_code?: string | null;
  short_name?: string | null;
  legal_name?: string | null;
};

export type WorklistManualCreateRequest = {
  customer_profile_read_id?: string; customer_profile_target_id?: string;
  customer_name?: string; customer_address?: string; customer_phone?: string; mark?: string; consignee?: string;
  order_no: string;
  customer_id?: string | null;
  muledger_customer_id?: string | null;
  product_id: string;
  quantity: DecimalInput;
  factory?: string | null;
  purchase_unit_price?: DecimalInput | null;
  sales_unit_price?: DecimalInput | null;
  product_category?: string | null;
  product_name?: string | null;
  item_no?: string | null;
  unit?: string | null;
  outer_capacity?: DecimalInput | null;
  outer_gross_weight?: DecimalInput | null;
  outer_net_weight?: DecimalInput | null;
  outer_volume?: DecimalInput | null;
  actor_account_id?: string | null;
};

export type WorklistRowPatch = {
  specification?: string | null;
  packing?: string | null;
  purchase_unit_price?: string | null;
  sales_unit_price?: string | null;
  row_id: string;
  expected_version: number;
  actual_quantity?: DecimalInput | null;
  actual_packages?: DecimalInput | null;
  actual_gross_weight?: DecimalInput | null;
  actual_net_weight?: DecimalInput | null;
  actual_cbm?: DecimalInput | null;
  production_completed?: boolean;
  inbound_operation_no?: string | null;
  actor_account_id?: string | null;
  mark_actual_quantity_overridden?: boolean;
  restore_fields?: Array<"actual_quantity" | "packages" | "gross_weight" | "net_weight" | "cbm">;
};

export type WorklistDuplicateRequest = {
  row_id: string;
  actor_account_id?: string | null;
};

export type WorklistDeleteRequest = {
  row_id: string;
  expected_version: number;
  actor_account_id?: string | null;
};

export type WorklistForceCompleteRequest = {
  row_id: string;
  expected_version: number;
  force_completed: boolean;
  actor_account_id?: string | null;
};

export type WorklistForceToggleItem = {
  row_id: string;
  expected_version: number;
  expected_force_completed: boolean;
};

export type WorklistForceToggleBatchRequest = {
  items: WorklistForceToggleItem[];
  actor_account_id?: string | null;
};

export type WorklistRow = {
  specification?: string | null;
  packing?: string | null;
  share_origin?: string | null;
  row_id: string;
  source_kind?: string;
  manual_sequence?: number | null;
  source_attachment_batch_id?: string | null;
  source_attachment_file_id?: string | null;
  purchase_order_id?: string | null;
  source_purchase_order_line_id?: string | null;
  source_pi_line_id?: string | null;
  customer_id?: string | null;
  product_id?: string | null;
  order_no?: string;
  factory?: string;
  product_category?: string;
  product_name?: string | null;
  chinese_product_name?: string | null;
  purchase_contract_no?: string;
  item_no?: string | null;
  pi_quantity?: string;
  actual_quantity?: string;
  remaining_quantity?: string;
  remaining_packages?: string;
  remaining_gross_weight?: string;
  remaining_net_weight?: string;
  remaining_cbm?: string;
  calculation_warnings?: string[];
  unit?: string;
  purchase_unit_price?: string | null;
  sales_unit_price?: string | null;
  unit_gross_weight?: string | null;
  unit_net_weight?: string | null;
  unit_cbm?: string | null;
  purchase_total?: string;
  sales_total?: string;
  actual_packages?: string | null;
  actual_gross_weight?: string;
  actual_net_weight?: string;
  actual_cbm?: string | null;
  actual_quantity_overridden?: boolean;
  actual_packages_overridden?: boolean;
  actual_gross_weight_overridden?: boolean;
  actual_net_weight_overridden?: boolean;
  actual_cbm_overridden?: boolean;
  status?: string;
  force_completed?: boolean;
  force_completed_by_account_id?: string | null;
  force_completed_at?: string | null;
  production_completed?: boolean;
  inbound_operation_no?: string | null;
  copied_from_row_id?: string | null;
  row_version: number;
  created_at?: string;
  updated_at?: string;
  snapshot?: Record<string, unknown>;
};

export type WorklistPage = CursorPage<WorklistRow>;
export type WorklistGroupSummary = {
  group_id?: string;
  purchase_order_id?: string | null;
  order_no: string;
  purchase_contract_no?: string;
  first_attachment_generated_at: string;
  entered_at: string;
  pinned_at?: string | null;
  is_pinned?: boolean;
  child_count: number;
  selectable_count: number;
  completed?: boolean;
  production_completed?: boolean;
  remaining_packages: string;
  remaining_gross_weight: string;
  remaining_net_weight: string;
  remaining_cbm: string;
  purchase_total: string;
  sales_total: string;
  status_counts: Record<string, number>;
  calculation_warnings?: string[];
};
export type WorklistGroupPage = CursorPage<WorklistGroupSummary>;
export type WorklistGroupChildrenPage = CursorPage<WorklistRow>;
export type WorklistSearchGroupItem = {
  kind: "group";
  group: WorklistGroupSummary;
  child_mode: "all" | "matched";
  matched_child_ids: string[];
};
export type WorklistSearchRowItem = {
  kind: "row";
  row: WorklistRow;
  group_id: string;
};
export type WorklistSearchItem = WorklistSearchGroupItem | WorklistSearchRowItem;
export type WorklistSearchPage = CursorPage<WorklistSearchItem> & {
  cursorConsistency: "live_cursor";
};
export type WorklistForceToggleBatchResult = {
  rows: WorklistRow[];
};
export type WorklistImportCandidatePage = CursorPage<WorklistImportCandidate>;
export type WorklistImportResult = {
  created_count: number;
  skipped_count: number;
  rows: WorklistRow[];
};

export type ShipmentOrderPageRequest = {
  query?: string | null;
  cursor?: string | null;
  page_size?: number;
  statuses?: string[];
};

export type ShipmentOrderDetailRequest = {
  shipment_id: string;
};

export type ShipmentAddLinesRequest = {
  shipment_id?: string | null;
  worklist_row_ids: string[];
  preserve_manual_metrics?: boolean;
  invoice_no?: string | null;
  consignee?: string | null;
  actor_account_id?: string | null;
};

export type ShipmentHeaderPatch = {
  shipment_id: string;
  expected_version: number;
  invoice_no?: string | null;
  container_no?: string | null;
  bill_of_lading_no?: string | null;
  total_freight?: DecimalInput | null;
  freight_currency?: string | null;
  consignee?: string | null;
  remarks?: string | null;
  actor_account_id?: string | null;
};

export type ShipmentGroupOrderPatch = {
  shipment_id: string;
  expected_version: number;
  order_no_sequence: string[];
  actor_account_id?: string | null;
};

export type ShipmentLinePatch = {
  shipment_line_id: string;
  expected_version: number;
  actor_account_id?: string | null;
  product_name?: string | null;
  unit?: string | null;
  factory?: string | null;
  purchase_unit_price?: DecimalInput | null;
  sales_unit_price?: DecimalInput | null;
  actual_quantity?: DecimalInput | null;
  packages?: DecimalInput | null;
  gross_weight?: DecimalInput | null;
  net_weight?: DecimalInput | null;
  cbm?: DecimalInput | null;
};

export type ShipmentLineMutation = {
  shipment_line_id: string;
  expected_version: number;
  actor_account_id?: string | null;
};

export type ShipmentConfirmRequest = {
  shipment_id: string;
  expected_version: number;
  actor_account_id: string;
};

export type ShipmentDeleteRequest = {
  shipment_id: string;
  expected_version: number;
  actor_account_id?: string | null;
};

export type ShipmentDeletePreview = {
  shipment_id: string;
  shipment_no: string;
  status: string;
  line_count: number;
  invoice_batch_count: number;
  invoice_line_count: number;
  file_count: number;
};

export type ShipmentOrderSummary = {
  id: string;
  shipment_no?: string;
  invoice_no?: string | null;
  container_no?: string | null;
  bill_of_lading_no?: string | null;
  consignee?: string | null;
  total_freight?: string | null;
  freight_currency?: string;
  status?: string;
  line_count?: number;
  packages?: string;
  purchase_total?: string;
  sales_total?: string;
  gross_weight?: string;
  net_weight?: string;
  cbm?: string;
  created_at?: string | null;
  row_version: number;
};

export type ShipmentLine = {
  shipment_line_id: string;
  shipment_id: string;
  worklist_row_id?: string | null;
  source_pi_line_id?: string | null;
  customer_id?: string;
  order_no?: string;
  item_no?: string;
  product_name?: string | null;
  actual_quantity?: string;
  reserved_quantity?: string;
  pending_return_quantity?: string;
  unit?: string;
  packages?: string;
  gross_weight?: string;
  net_weight?: string;
  cbm?: string;
  packages_overridden?: boolean;
  gross_weight_overridden?: boolean;
  net_weight_overridden?: boolean;
  cbm_overridden?: boolean;
  status?: string;
  row_version: number;
  source_snapshot?: Record<string, unknown>;
};

export type ShipmentLineSaveResult = ShipmentLine & {
  shipment_update?: ShipmentOrderSummary;
  shipment_totals?: Record<string, string>;
};

export type ShipmentLineImages = {
  shipment_line_id: string;
  source_pi_id: string | null;
  source_pi_line_id: string | null;
  image_paths: string[];
  reason: string | null;
  image_source?: "shipment" | "pi" | "product" | "none";
  image_revision: number;
  uploaded_images: DurableFileReference[];
};

export type ShipmentOrderDetail = {
  shipment: ShipmentOrderSummary;
  lines: ShipmentLine[];
  totals: Record<string, string>;
  order_no_sequence?: string[];
};

export type ShipmentOrderPage = CursorPage<ShipmentOrderSummary>;

export type InvoiceBatchPageRequest = {
  query?: string | null;
  cursor?: string | null;
  page_size?: number;
  statuses?: string[];
};

export type InvoiceBatchDetailRequest = {
  invoice_batch_id: string;
};

export type InvoiceBatchHeaderPatch = {
  billing_order?: { source_order_no: string; customer_id: string; order_no: string };
  departure_date?: string | null;
  estimated_arrival_date?: string | null;
  release_date?: string | null;
  order_fees?: Record<string, DecimalInput>;
  prepayment_display?: Record<string, boolean>;
  order_display_numbers?: Record<string, string>;
  volume_adjustment_enabled?: boolean;
  volume_adjustment_target?: DecimalInput;
  invoice_batch_id: string;
  expected_version: number;
  invoice_number?: string | null;
  invoice_date?: string | null;
  carrier?: InvoiceCarrier | null;
  container_no?: string | null;
  bill_of_lading_no?: string | null;
  consignee?: string | null;
  total_freight?: DecimalInput | null;
  actor_account_id: string;
};

export type InvoiceLinePatch = {
  customer_profile_read_id?: string;
  apply_customer_to_order?: boolean;
  expected_batch_version?: number;
  invoice_batch_id: string;
  line_id: string;
  expected_version: number;
  customer_id?: string | null;
  customer_name?: string | null;
  order_no?: string | null;
  product_name?: string | null;
  specification?: string | null;
  packing?: string | null;
  quantity?: DecimalInput | null;
  unit?: string | null;
  purchase_unit_price?: DecimalInput | null;
  sales_unit_price?: DecimalInput | null;
  packages?: DecimalInput | null;
  gross_weight?: DecimalInput | null;
  net_weight?: DecimalInput | null;
  cbm?: DecimalInput | null;
  actor_account_id: string;
};

export type InvoiceCustomerFreightInput = {
  customer_id: string;
  cbm: DecimalInput;
  freight_allocation: DecimalInput;
  manually_adjusted?: boolean;
};

export type InvoiceConfirmRequest = {
  invoice_batch_id: string;
  expected_version: number;
  writeback_quantities: boolean;
  reallocate_freight: boolean;
  expand_worklist_actual: boolean;
  freight_rows?: InvoiceCustomerFreightInput[];
  actor_account_id: string;
};

export type InvoiceBatchDeleteRequest = {
  supports_payment_returns?: boolean;
  confirmation?: string;
  invoice_batch_id: string;
  expected_version: number;
  actor_account_id?: string | null;
};

export type InvoiceProductRefreshRequest = {
  invoice_batch_id: string;
  expected_version: number;
  actor_account_id?: string | null;
};

export type InvoiceBatch = {
  deletion_pending?: boolean;
  cancellation_task_id?: string | null;
  cancellation_state?: "pending" | "syncing" | "applied" | null;
  removal_pending?: boolean;
  ledger_delivery?: { generation_id: string; state: string; attempts: number; error_code: string | null;
    message: string | null; next_attempt_at: string | null } | null;
  order_display_numbers?: Record<string, string>;
  bill_of_lading_copy?: { versionId: string; fileName: string; contentHash: string; byteSize: number; createdAt: string } | null;
  credit_insurance?: { creditRecordId: string; companyName: string; sourceVersion: string } | null;
  departure_date?: string | null;
  estimated_arrival_date?: string | null;
  release_date?: string | null;
  order_fees?: Record<string, string>;
  prepayment_display?: Record<string, boolean>;
  freight_summary_overrides?: Record<string, { volume: string; packages: string }>;
  volume_adjustment?: { enabled?: boolean; target?: string; original_total?: string };
  id: string;
  shipment_id: string;
  invoice_number?: string | null;
  invoice_date?: string | null;
  carrier?: InvoiceCarrier | null;
  container_no?: string | null;
  bill_of_lading_no?: string | null;
  consignee?: string | null;
  total_freight?: string | null;
  freight_currency?: string;
  status?: string;
  edit_state?: string;
  working_version?: number;
  confirmed_version?: number | null;
  published_version?: number | null;
  row_version: number;
  updated_at?: string;
};

export type InvoiceLine = {
  muledger_customer_id?: string | null;
  line_id: string;
  invoice_batch_id: string;
  shipment_allocation_id?: string;
  source_worklist_row_id?: string;
  source_pi_line_id?: string | null;
  customer_id?: string;
  customer_name?: string;
  customer_match_type?: string;
  customer_match_reason?: string;
  customer_match_candidates?: Array<Record<string, unknown>>;
  order_no?: string;
  pi_sequence?: number;
  item_no?: string;
  product_name?: string | null;
  specification?: string | null;
  packing?: string | null;
  quantity?: string;
  unit?: string;
  purchase_unit_price?: string;
  sales_unit_price?: string;
  packages?: string;
  gross_weight?: string;
  net_weight?: string;
  cbm?: string;
  row_version: number;
  updated_at?: string;
  snapshot?: Record<string, unknown>;
};

export type InvoiceCustomerSummary = {
  customer_id: string;
  customer_name: string;
  cbm: string;
  freight_allocation?: string | null;
  manually_adjusted?: boolean;
};

export type InvoiceFileState = {
  legacy_downloads_allowed: boolean;
  current_downloads_ready: boolean;
};

export type InvoiceBatchDetail = {
  editable_billing_orders?: string[];
  mark_sync?: Record<string, {state: string; sourceVersion?: string | null}>;
  customer_profiles?: Record<string, import("./customers").CustomerProfileRead & {text: import("./customers").CustomerText}>;
  customer_profiles_required?: boolean;
  batch: InvoiceBatch;
  shipment_status: string;
  shipment_writeback_available?: boolean;
  freight_reallocation_required?: boolean;
  lines: InvoiceLine[];
  customer_summaries: InvoiceCustomerSummary[];
  files: InvoiceFileState;
};

export type InvoiceBatchPage = CursorPage<InvoiceBatch>;
export type InvoiceConfirmResult = InvoiceBatchDetail;
export type InvoiceProductRefreshResult = {
  detail: InvoiceBatchDetail;
  refreshed_count: number;
  skipped_count: number;
  skipped_messages: string[];
};

export type InvoiceBatchGenerateRequest = {
  scope_key?: string;
  confirmed_version?: number;
  background?: boolean;
  invoice_batch_id: string;
  actor_account_id?: string | null;
};

export type InvoiceBatchFileListRequest = {
  invoice_batch_id: string;
};

export type InvoiceBatchFileDownloadRequest = {
  file_slot_id: string;
};

export type InvoiceBatchPackingDetailReplaceRequest = {
  invoice_batch_id: string;
  customer_id: string;
  confirmed_version: number;
  durable_file_ref: DurableFileReference;
};

export type InvoiceBatchFile = {
  stale?: boolean;
  file_slot_id: string;
  invoice_batch_id: string;
  version_number: number;
  scope_key: string;
  customer_id?: string | null;
  output_kind: string;
  status: string;
  file_name?: string | null;
  mime_type?: string | null;
  file_size?: number | null;
  storage_object_id?: string | null;
  version_id?: string | null;
  error_message?: string | null;
  attempt_count: number;
  is_placeholder?: boolean;
};

export type InvoiceBatchGenerationResult = {
  files: InvoiceBatchFile[];
  batch_status: string;
  task?: { task_id: string; status: string; execution_mode: string } | null;
};

export type InvoiceBatchFileList = {
  files: InvoiceBatchFile[];
};

export type InvoiceBatchFileDownload = {
  file_name: string;
  mime_type: string;
  content?: string | null;
  storage_object_id?: string | null;
  version_id?: string | null;
};

type InvoiceDownloadFile = Pick<InvoiceBatchFile, "file_name"> & Partial<Pick<InvoiceBatchFile, "output_kind">>;

export function currentInvoiceFileOutputs(files: InvoiceBatchFile[]): InvoiceBatchFile[] {
  const ciScopes = new Set(files.filter(file => file.output_kind === "ci_xlsx")
    .map(file => `${file.version_number}:${file.scope_key}`));
  return files.filter(file => !(file.scope_key === "general" && file.output_kind === "general_inv_xlsx") && !(
    ciScopes.has(`${file.version_number}:${file.scope_key}`)
    && (file.output_kind === "inv_xlsx" || file.output_kind === "pl_xlsx")
  ));
}

export type InvoiceGenerationWatch = {
  batchId: string;
  version: number;
  slots: Map<string, number>;
};

export function trackInvoiceGenerations(
  previous: InvoiceGenerationWatch[],
  filesByBatch: Record<string, InvoiceBatchFile[]>,
): InvoiceGenerationWatch[] {
  const additions: InvoiceGenerationWatch[] = [];
  for (const [batchId, files] of Object.entries(filesByBatch)) {
    const version = files.reduce((latest, file) => Math.max(latest, file.version_number), 0);
    const running = currentInvoiceFileOutputs(files.filter(file => file.version_number === version))
      .filter(file => file.status === "生成中");
    // The invoice worker and the on-demand General INV/PI worker can run independently.
    const invoice = running.filter(file => file.scope_key !== "general_documents");
    const general = running.filter(file => file.scope_key === "general_documents");
    for (const group of [invoice, general]) {
      if (!group.length) continue;
      const alreadyTracked = previous.some(watch => watch.batchId === batchId && watch.version === version
        && group.every(file => watch.slots.get(file.file_slot_id) === file.attempt_count));
      if (!alreadyTracked) {
        additions.push({ batchId, version, slots: new Map(group.map(file => [file.file_slot_id, file.attempt_count])) });
      }
    }
  }
  return additions.length ? [...previous, ...additions] : previous;
}

export function invoiceGenerationOutcome(watch: InvoiceGenerationWatch, files: InvoiceBatchFile[]):
  { state: "pending" | "superseded" } | { state: "finished"; files: InvoiceBatchFile[] } {
  if (files.some(file => file.version_number > watch.version)) return { state: "superseded" };
  const byId = new Map(files.filter(file => file.version_number === watch.version).map(file => [file.file_slot_id, file]));
  const finished: InvoiceBatchFile[] = [];
  for (const [id, attempt] of watch.slots) {
    const file = byId.get(id);
    if (file && file.attempt_count > attempt) return { state: "superseded" };
    // While payment is being confirmed the API may still expose the previous downloadable attempt.
    if (file?.attempt_count === attempt && (file.status === "已生成" || file.status === "生成失败")) finished.push(file);
  }
  return finished.length === watch.slots.size ? { state: "finished", files: finished } : { state: "pending" };
}

export function invoiceBatchFileDownloadName(file: InvoiceDownloadFile): string | null {
  const name = file.file_name ?? null;
  if (file.output_kind === "general_inv_xlsx" && name?.endsWith("INV.xlsx")) {
    return `${name.slice(0, -"INV.xlsx".length).trimEnd()} INV.xlsx`;
  }
  if (file.output_kind === "customer_combined_pdf" && name?.endsWith(" INV.pdf")) {
    return `${name.slice(0, -" INV.pdf".length)}_Commercial Invoice.pdf`;
  }
  return name;
}

export function invoiceBatchFileContentUrl(
  file: Pick<InvoiceBatchFile, "storage_object_id" | "version_id"> & InvoiceDownloadFile,
  apiBaseUrl?: string | null,
): string | null {
  return durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: file.storage_object_id,
    versionId: file.version_id,
    disposition: "attachment",
    downloadName: invoiceBatchFileDownloadName(file) !== (file.file_name ?? null)
      ? invoiceBatchFileDownloadName(file) : null,
  });
}

export type MutationResult = {
  deleted: boolean;
};

export class ShipmentWorkflowApiError extends Error {
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "ShipmentWorkflowApiError";
    this.status = status;
  }
}

const endpointPaths: Record<ShipmentWorkflowEndpointKind, string> = {
  "carton-settings-detail": "/shipments/workflow/carton-settings/detail",
  "carton-settings-preview": "/shipments/workflow/carton-settings/preview",
  "carton-settings-save": "/shipments/workflow/carton-settings/save",
  "worklist-page": "/shipments/workflow/worklist/page",
  "worklist-groups-page": "/shipments/workflow/worklist/groups/page",
  "worklist-groups-children": "/shipments/workflow/worklist/groups/children",
  "worklist-groups-delete": "/shipments/workflow/worklist/groups/delete",
  "worklist-groups-pin": "/shipments/workflow/worklist/groups/pin",
  "worklist-search": "/shipments/workflow/worklist/search",
  "worklist-selection-resolve": "/shipments/workflow/worklist/selection/resolve",
  "worklist-customers-search": "/shipments/workflow/worklist/customers/search",
  "worklist-import-candidates": "/shipments/workflow/worklist/import-candidates",
  "worklist-import": "/shipments/workflow/worklist/import",
  "worklist-row-manual-create": "/shipments/workflow/worklist/rows/manual-create",
  "worklist-row-save": "/shipments/workflow/worklist/rows/save",
  "worklist-row-duplicate": "/shipments/workflow/worklist/rows/duplicate",
  "worklist-row-delete": "/shipments/workflow/worklist/rows/delete",
  "worklist-row-force-complete": "/shipments/workflow/worklist/rows/force-complete",
  "worklist-row-force-toggle-batch": "/shipments/workflow/worklist/rows/force-toggle-batch",
  "shipment-orders-page": "/shipments/workflow/orders/page",
  "shipment-orders-detail": "/shipments/workflow/orders/detail",
  "shipment-orders-delete-preview": "/shipments/workflow/orders/delete-preview",
  "shipment-orders-add-lines": "/shipments/workflow/orders/add-lines",
  "shipment-orders-header-save": "/shipments/workflow/orders/header/save",
  "shipment-orders-group-order-save": "/shipments/workflow/orders/group-order/save",
  "shipment-orders-group-order-preview": "/shipments/workflow/orders/group-order/preview",
  "shipment-orders-line-save": "/shipments/workflow/orders/lines/save",
  "shipment-orders-line-images": "/shipments/workflow/orders/lines/images",
  "shipment-orders-line-images-save": "/shipments/workflow/orders/lines/images/save",
  "shipment-orders-line-images-preview": "/shipments/workflow/orders/lines/images/preview",
  "shipment-orders-line-delete": "/shipments/workflow/orders/lines/delete",
  "shipment-orders-confirm": "/shipments/workflow/orders/confirm",
  "shipment-orders-delete": "/shipments/workflow/orders/delete",
  "invoice-batches-page": "/shipments/workflow/invoice-batches/page",
  "invoice-batches-detail": "/shipments/workflow/invoice-batches/detail",
  "invoice-order-conflicts-preview": "/shipments/workflow/invoice-batches/order-conflicts/preview",
  "invoice-freight-table-save": "/shipments/workflow/invoice-batches/freight-table/save",
  "invoice-prepayments-preview": "/shipments/workflow/invoice-batches/prepayments/preview",
  "invoice-batches-header-save": "/shipments/workflow/invoice-batches/header/save",
  "invoice-batches-line-save": "/shipments/workflow/invoice-batches/lines/save",
  "invoice-line-delete-preview": "/shipments/workflow/invoice-batches/lines/delete-preview",
  "invoice-line-delete": "/shipments/workflow/invoice-batches/lines/delete",
  "invoice-batches-order-save": "/shipments/workflow/invoice-batches/order/save",
  "invoice-batches-order-preview": "/shipments/workflow/invoice-batches/order/preview",
  "invoice-batches-refresh-products": "/shipments/workflow/invoice-batches/lines/refresh-products",
  "invoice-batches-confirm": "/shipments/workflow/invoice-batches/confirm",
  "invoice-batches-delete-preview": "/shipments/workflow/invoice-batches/delete-preview",
  "invoice-batches-delete": "/shipments/workflow/invoice-batches/delete",
  "invoice-batches-generate": "/shipments/workflow/invoice-batches/generate",
  "invoice-general-documents-generate": "/shipments/workflow/invoice-batches/general-documents/generate",
  "invoice-general-documents-preview": "/shipments/workflow/invoice-batches/general-documents/preview",
  "invoice-batches-packing-detail-replace": "/shipments/workflow/invoice-batches/packing-details/replace",
  "invoice-batches-files": "/shipments/workflow/invoice-batches/files",
  "invoice-batches-files-download": "/shipments/workflow/invoice-batches/files/download",
};

const decimalFieldNames = new Set([
  "actual_quantity",
  "actual_packages",
  "actual_gross_weight",
  "actual_net_weight",
  "actual_cbm",
  "cbm",
  "freight_allocation",
  "gross_weight",
  "net_weight",
  "outer_capacity",
  "outer_gross_weight",
  "outer_net_weight",
  "outer_volume",
  "packages",
  "purchase_unit_price",
  "quantity",
  "sales_unit_price",
  "total_freight",
]);

export function shipmentWorkflowEndpoint(
  apiBaseUrl: string | null | undefined,
  kind: ShipmentWorkflowEndpointKind,
): string {
  return `${resolveApiBaseUrl(apiBaseUrl)}${endpointPaths[kind]}`;
}

export type CartonParameters = Record<
  "outer_capacity" | "outer_gross_weight" | "outer_net_weight" | "outer_length" | "outer_width" | "outer_height" | "outer_volume", string>;
export type CartonSettingsTarget = { target: "worklist" | "shipment"; row_id: string };
export type CartonSettingsAction = "save" | "write_product" | "read_product";
export type CartonSettingsRequest = CartonSettingsTarget & {
  expected_version: number; parameters: CartonParameters; expected_product_digest: string | null;
  action: CartonSettingsAction; actor_account_id?: string;
};
export type CartonSettings = CartonSettingsTarget & {
  row_version: number; quantity: string; parameters: CartonParameters;
  product_parameters: CartonParameters | null; product_digest: string | null;
  metrics: Record<"packages" | "gross_weight" | "net_weight" | "cbm", string>;
  editable: boolean; blocked_reason: string | null;
  worklist_row?: WorklistRow | null;
  shipment_line?: ShipmentLineSaveResult | null;
};
export function fetchCartonSettings(input: WorkflowFetchInput<CartonSettingsTarget>): Promise<CartonSettings> {
  return workflowRequest("carton-settings-detail", input);
}
export function previewCartonSettings(input: WorkflowFetchInput<CartonSettingsRequest>): Promise<CartonSettings> {
  return workflowRequest("carton-settings-preview", input);
}
export async function saveCartonSettings(input: WorkflowFetchInput<CartonSettingsRequest>): Promise<CartonSettings> {
  const result = await workflowRequest<CartonSettingsRequest, CartonSettings>("carton-settings-save", input);
  businessQueryCache.invalidate(["shipment-workflow"]);
  if (input.payload.action === "write_product") {
    invalidateProductMaintenanceDetails();
    businessQueryCache.invalidate(["products"]);
  }
  return result;
}

export async function fetchWorklistPage(input: WorkflowFetchInput<WorklistPageRequest>): Promise<WorklistPage> {
  return cachedWorkflowRequest("worklist-page", input, ["shipment-workflow", "worklist", "page", input.payload]);
}

export async function fetchWorklistGroupPage(
  input: WorkflowFetchInput<WorklistGroupPageRequest>,
): Promise<WorklistGroupPage> {
  return cachedWorkflowRequest("worklist-groups-page", input, [
    "shipment-workflow",
    "worklist",
    "groups",
    "page",
    input.payload,
  ]);
}

export async function fetchWorklistGroupChildren(
  input: WorkflowFetchInput<WorklistGroupChildrenRequest>,
): Promise<WorklistGroupChildrenPage> {
  return cachedWorkflowRequest("worklist-groups-children", input, [
    "shipment-workflow",
    "worklist",
    "groups",
    "children",
    input.payload.group_id ?? input.payload.purchase_order_id ?? "",
    input.payload.query ?? null,
    input.payload.statuses ?? [],
  ]);
}

export async function fetchWorklistSearch(
  input: WorkflowFetchInput<WorklistSearchRequest>,
): Promise<WorklistSearchPage> {
  return cachedWorkflowRequest("worklist-search", input, [
    "shipment-workflow",
    "worklist",
    "search",
    input.payload,
  ]);
}

export async function deleteWorklistGroup(
  input: WorkflowFetchInput<WorklistGroupDeleteRequest>,
): Promise<MutationResult> {
  const result = await workflowRequest<WorklistGroupDeleteRequest, MutationResult>("worklist-groups-delete", input);
  invalidateWorklist();
  return result;
}

export async function toggleWorklistGroupPin(
  input: WorkflowFetchInput<WorklistGroupPinRequest>,
): Promise<WorklistGroupSummary> {
  const result = await workflowRequest<WorklistGroupPinRequest, WorklistGroupSummary>("worklist-groups-pin", input);
  invalidateWorklist();
  return result;
}

export async function resolveShipmentWorklistSelection(
  input: WorkflowFetchInput<WorklistSelectionResolveRequest>,
): Promise<WorklistSelectionResolveResult> {
  return workflowRequest<WorklistSelectionResolveRequest, WorklistSelectionResolveResult>(
    "worklist-selection-resolve",
    input,
  );
}

export async function fetchWorklistImportCandidates(
  input: WorkflowFetchInput<WorklistImportCandidateRequest>,
): Promise<WorklistImportCandidatePage> {
  return cachedWorkflowRequest("worklist-import-candidates", input, [
    "shipment-workflow",
    "worklist",
    "import-candidates",
    input.payload,
  ]);
}

export async function fetchWorklistCustomerOptions(
  input: WorkflowFetchInput<WorklistCustomerSearchRequest>,
): Promise<WorklistCustomerOption[]> {
  return workflowRequest<WorklistCustomerSearchRequest, WorklistCustomerOption[]>("worklist-customers-search", input);
}

export async function importWorklistRows(
  input: WorkflowFetchInput<WorklistImportRequest>,
): Promise<WorklistImportResult> {
  const result = await workflowRequest<WorklistImportRequest, WorklistImportResult>("worklist-import", input);
  invalidateWorklist();
  return result;
}

export async function createManualWorklistRow(
  input: WorkflowFetchInput<WorklistManualCreateRequest>,
): Promise<WorklistRow> {
  const result = await workflowRequest<WorklistManualCreateRequest, WorklistRow>("worklist-row-manual-create", input);
  invalidateWorklist();
  return result;
}

export async function saveWorklistRow(input: WorkflowFetchInput<WorklistRowPatch>): Promise<WorklistRow> {
  const result = await workflowRequest<WorklistRowPatch, WorklistRow>("worklist-row-save", input);
  invalidateWorklist();
  return result;
}

export async function duplicateWorklistRow(
  input: WorkflowFetchInput<WorklistDuplicateRequest>,
): Promise<WorklistRow> {
  const result = await workflowRequest<WorklistDuplicateRequest, WorklistRow>("worklist-row-duplicate", input);
  invalidateWorklist();
  return result;
}

export async function deleteWorklistRow(
  input: WorkflowFetchInput<WorklistDeleteRequest>,
): Promise<MutationResult> {
  const result = await workflowRequest<WorklistDeleteRequest, MutationResult>("worklist-row-delete", input);
  invalidateWorklist();
  return result;
}

export async function setWorklistForceCompleted(
  input: WorkflowFetchInput<WorklistForceCompleteRequest>,
): Promise<WorklistRow> {
  const result = await workflowRequest<WorklistForceCompleteRequest, WorklistRow>(
    "worklist-row-force-complete",
    input,
  );
  invalidateWorklist();
  return result;
}

export async function toggleWorklistForceCompletedBatch(
  input: WorkflowFetchInput<WorklistForceToggleBatchRequest>,
): Promise<WorklistForceToggleBatchResult> {
  const result = await workflowRequest<WorklistForceToggleBatchRequest, WorklistForceToggleBatchResult>(
    "worklist-row-force-toggle-batch",
    input,
  );
  invalidateWorklist();
  return result;
}

export async function fetchShipmentOrderPage(
  input: WorkflowFetchInput<ShipmentOrderPageRequest>,
): Promise<ShipmentOrderPage> {
  return cachedWorkflowRequest("shipment-orders-page", input, [
    "shipment-workflow",
    "shipment-order",
    "page",
    input.payload,
  ]);
}

export async function fetchShipmentOrderDetail(
  input: WorkflowFetchInput<ShipmentOrderDetailRequest>,
): Promise<ShipmentOrderDetail> {
  return cachedWorkflowRequest("shipment-orders-detail", { ...input, payload: { ...input.payload, projection: "editor" } }, [
    "shipment-workflow",
    "shipment-order",
    "detail",
    input.payload.shipment_id,
  ]);
}

export async function previewShipmentOrderDelete(
  input: WorkflowFetchInput<ShipmentOrderDetailRequest>,
): Promise<ShipmentDeletePreview> {
  return workflowRequest<ShipmentOrderDetailRequest, ShipmentDeletePreview>("shipment-orders-delete-preview", input);
}

export async function addWorklistRowsToShipment(
  input: WorkflowFetchInput<ShipmentAddLinesRequest>,
): Promise<ShipmentOrderDetail> {
  const result = await workflowRequest<ShipmentAddLinesRequest, ShipmentOrderDetail>("shipment-orders-add-lines", input);
  invalidateWorklist();
  invalidateShipmentOrder(result.shipment.id);
  return result;
}

export async function saveShipmentHeader(
  input: WorkflowFetchInput<ShipmentHeaderPatch>,
): Promise<ShipmentOrderDetail> {
  const result = await workflowRequest<ShipmentHeaderPatch, ShipmentOrderDetail>("shipment-orders-header-save", input);
  invalidateShipmentOrder(input.payload.shipment_id);
  return result;
}

export async function saveShipmentLine(input: WorkflowFetchInput<ShipmentLinePatch>): Promise<ShipmentLineSaveResult> {
  const result = await workflowRequest("shipment-orders-line-save", { ...input, payload: { ...input.payload, projection: "editor" } }) as ShipmentLineSaveResult;
  invalidateShipmentOrder(result.shipment_id);
  invalidateWorklist();
  return result;
}

export async function saveShipmentGroupOrder(input: WorkflowFetchInput<ShipmentGroupOrderPatch>): Promise<ShipmentOrderDetail> {
  // Preview never writes; execute revalidates the same version under the root lock.
  await workflowRequest<ShipmentGroupOrderPatch, Omit<ShipmentGroupOrderPatch, "actor_account_id">>("shipment-orders-group-order-preview", input);
  const result = await workflowRequest<ShipmentGroupOrderPatch, ShipmentOrderDetail>("shipment-orders-group-order-save", input);
  invalidateShipmentOrder(input.payload.shipment_id);
  return result;
}

// Deliberately bypass the business query cache: every opening reads the saved PI row.
export async function fetchShipmentLineImages(input: WorkflowFetchInput<{ shipment_line_id: string }>): Promise<ShipmentLineImages> {
  return workflowRequest("shipment-orders-line-images", input);
}

export async function saveShipmentLineImages(input: WorkflowFetchInput<{ shipment_line_id: string; expected_revision: number; images: DurableFileReference[] }>): Promise<ShipmentLineImages> {
  await workflowRequest("shipment-orders-line-images-preview", input);
  return workflowRequest("shipment-orders-line-images-save", input);
}

export async function deleteShipmentLine(
  input: WorkflowFetchInput<ShipmentLineMutation>,
): Promise<ShipmentOrderDetail> {
  const result = await workflowRequest<ShipmentLineMutation, ShipmentOrderDetail>("shipment-orders-line-delete", input);
  invalidateShipmentOrder(result.shipment.id);
  invalidateWorklist();
  return result;
}

export async function confirmShipmentOrder(
  input: WorkflowFetchInput<ShipmentConfirmRequest>,
): Promise<InvoiceBatch> {
  const result = await workflowRequest<ShipmentConfirmRequest, InvoiceBatch>("shipment-orders-confirm", input);
  invalidateShipmentOrder(input.payload.shipment_id);
  invalidateWorklist();
  invalidateInvoiceBatch(result.id);
  return result;
}

export async function deleteShipmentOrder(
  input: WorkflowFetchInput<ShipmentDeleteRequest>,
): Promise<MutationResult> {
  const result = await workflowRequest<ShipmentDeleteRequest, MutationResult>("shipment-orders-delete", input);
  invalidateShipmentOrder(input.payload.shipment_id);
  invalidateWorklist();
  invalidateInvoiceBatches();
  return result;
}

export async function fetchInvoiceBatchPage(
  input: WorkflowFetchInput<InvoiceBatchPageRequest>,
): Promise<InvoiceBatchPage> {
  return cachedWorkflowRequest("invoice-batches-page", input, [
    "shipment-workflow",
    "invoice-batch",
    "page",
    input.payload,
  ]);
}

export type InvoicePaymentGroup = {
  billingGroupId: string; muledgerCustomerId: string; totalAmount: string;
  paidAmount: string; availableAmount: string; additionalAmount: string; remainingAmount: string;
  sources: Array<{ sourceOrderNo: string; receiptNo: string | null; availableAmount: string; usedAmount: string; reservedAmount: string }>;
};
export type InvoicePrepaymentPreview = {
  enabled: boolean; state?: "ready" | "unavailable"; message?: string; source_version?: number;
  preview?: { calculatedAt: string; financialHash: string; revision: string; groups: InvoicePaymentGroup[] };
  current_plan?: { state: string; paymentSnapshotAt: string; financialHash: string;
    groups: Array<{ billingGroupId: string; prepaymentAmount: string; remainingAmount: string; unusedAmount: string }> } | null;
};
export async function fetchInvoicePrepayments(input: WorkflowFetchInput<InvoiceBatchDetailRequest>): Promise<InvoicePrepaymentPreview> {
  return workflowRequest("invoice-prepayments-preview", input);
}

// Only the two reads made when opening an invoice use this recovery.
export async function readInvoiceOnOpen<T>(read: () => Promise<T>, signal: AbortSignal): Promise<T> {
  try {
    return await read();
  } catch (error) {
    if (!(error instanceof ShipmentWorkflowApiError) || ![502, 503, 504].includes(error.status ?? 0)) throw error;
    signal.throwIfAborted();
    await new Promise<void>(resolve => setTimeout(resolve, 300));
    signal.throwIfAborted();
    return read();
  }
}

export async function fetchInvoiceBatchDetail(
  input: WorkflowFetchInput<InvoiceBatchDetailRequest> & { fresh?: boolean },
): Promise<InvoiceBatchDetail> {
  if (input.fresh) {
    invalidateInvoiceBatch(input.payload.invoice_batch_id);
    return workflowRequest("invoice-batches-detail", input);
  }
  return cachedWorkflowRequest("invoice-batches-detail", input, [
    "shipment-workflow",
    "invoice-batch",
    "detail",
    input.payload.invoice_batch_id,
  ]);
}

export type InvoiceOrderConflicts = { state: "ready" | "unavailable"; source_version: number; message?: string;
  items: Array<{ key: string; matches: Array<{ kind: "DISPLAY" | "SOURCE_HINT"; invoiceId: string; invNo: string; orderId: string; orderNo: string; matchedOrderNo: string }> }> };
export async function fetchInvoiceOrderConflicts(input: WorkflowFetchInput<InvoiceBatchDetailRequest>): Promise<InvoiceOrderConflicts> {
  return workflowRequest("invoice-order-conflicts-preview", input);
}

export async function saveInvoiceFreightTable(input: WorkflowFetchInput<{
  invoice_batch_id: string; expected_version: number; actor_account_id: string;
  rows: Array<{ customer_id: string; freight_allocation: string; volume: string; packages: string }>;
}>): Promise<InvoiceBatchDetail> {
  const result = await workflowRequest<typeof input.payload, InvoiceBatchDetail>("invoice-freight-table-save", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id); invalidateShipmentOrder(result.batch.shipment_id);
  return result;
}

export async function saveInvoiceHeader(
  input: WorkflowFetchInput<InvoiceBatchHeaderPatch>,
): Promise<InvoiceBatchDetail> {
  const result = await workflowRequest<InvoiceBatchHeaderPatch, InvoiceBatchDetail>(
    "invoice-batches-header-save",
    input,
  );
  const metadataOnly = Object.keys(input.payload).every(key => ["invoice_batch_id", "expected_version", "actor_account_id",
    "departure_date", "estimated_arrival_date", "release_date"].includes(key));
  if (metadataOnly) {
    invalidateInvoiceBatches();
    businessQueryCache.invalidate(["shipment-workflow", "invoice-batch", "detail", input.payload.invoice_batch_id]);
  } else {
    invalidateInvoiceBatch(input.payload.invoice_batch_id);
    invalidateShipmentOrder(result.batch.shipment_id);
  }
  return result;
}

export type InvoiceOrderPatch = {
  invoice_batch_id: string;
  expected_version: number;
  scope: "group" | "line";
  line_ids: string[];
  actor_account_id: string;
};

export async function saveInvoiceOrder(input: WorkflowFetchInput<InvoiceOrderPatch>): Promise<InvoiceBatchDetail> {
  await workflowRequest<InvoiceOrderPatch, InvoiceOrderPatch>("invoice-batches-order-preview", input);
  const result = await workflowRequest<InvoiceOrderPatch, InvoiceBatchDetail>("invoice-batches-order-save", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  return result;
}

export async function saveInvoiceLine(input: WorkflowFetchInput<InvoiceLinePatch>): Promise<InvoiceBatchDetail> {
  const result = await workflowRequest<InvoiceLinePatch, InvoiceBatchDetail>("invoice-batches-line-save", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  return result;
}

export type InvoiceLineDelete = { invoice_batch_id: string; line_id: string; expected_version: number;
  expected_line_version: number; actor_account_id?: string };
export type InvoiceLineDeletePreview = { released_quantity: string; remaining_lines: number;
  cancel_invoice: boolean; ledger_sync_required: boolean; total_freight: string; removed_customer_ids: string[] };

export async function previewInvoiceLineDelete(input: WorkflowFetchInput<InvoiceLineDelete>): Promise<InvoiceLineDeletePreview> {
  return workflowRequest<InvoiceLineDelete, InvoiceLineDeletePreview>("invoice-line-delete-preview", input);
}
export async function deleteInvoiceLine(input: WorkflowFetchInput<InvoiceLineDelete>): Promise<InvoiceBatchDetail> {
  const result = await workflowRequest<InvoiceLineDelete, InvoiceBatchDetail>("invoice-line-delete", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  invalidateShipmentOrder(result.batch.shipment_id);
  return result;
}

export async function refreshInvoiceBatchProducts(
  input: WorkflowFetchInput<InvoiceProductRefreshRequest>,
): Promise<InvoiceProductRefreshResult> {
  const result = await workflowRequest<InvoiceProductRefreshRequest, InvoiceProductRefreshResult>(
    "invoice-batches-refresh-products",
    input,
  );
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  invalidateShipmentOrder(result.detail.batch.shipment_id);
  return result;
}

export async function confirmInvoiceBatch(
  input: WorkflowFetchInput<InvoiceConfirmRequest>,
): Promise<InvoiceConfirmResult> {
  const result = await workflowRequest<InvoiceConfirmRequest, InvoiceConfirmResult>("invoice-batches-confirm", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  invalidateShipmentOrder(result.batch.shipment_id);
  invalidateWorklist();
  return result;
}

export function previewInvoiceBatchDelete(input: WorkflowFetchInput<InvoiceBatchDeleteRequest>) {
  return workflowRequest<InvoiceBatchDeleteRequest, {
    state: "LOCAL" | "POSTED" | "RESUME" | "RECEIPT";
    confirmation: string;
    invoice_number: string | null;
    ledger_invoice_no: string | null;
    receivable_amount: string | null;
    deposit_return_amount?: string | null;
    unassociated_return_amount?: string | null;
    ledger_revision: string | null;
    request_id: string | null;
  }>("invoice-batches-delete-preview", { ...input, payload: { ...input.payload, supports_payment_returns: true } });
}

export async function deleteInvoiceBatch(
  input: WorkflowFetchInput<InvoiceBatchDeleteRequest>,
): Promise<MutationResult> {
  const shipmentId = cachedInvoiceBatchShipmentId(input.payload.invoice_batch_id);
  const result = await workflowRequest<InvoiceBatchDeleteRequest, MutationResult>("invoice-batches-delete", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  invalidateShipmentOrder(shipmentId);
  return result;
}

export async function generateInvoiceBatch(
  input: WorkflowFetchInput<InvoiceBatchGenerateRequest>,
): Promise<InvoiceBatchGenerationResult> {
  const shipmentId = cachedInvoiceBatchShipmentId(input.payload.invoice_batch_id);
  const result = await workflowRequest<InvoiceBatchGenerateRequest, InvoiceBatchGenerationResult>(
    "invoice-batches-generate",
    { ...input, payload: { ...input.payload, background: true } },
  );
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  invalidateShipmentOrder(shipmentId);
  return result;
}

export async function fetchInvoiceBatchFiles(
  input: WorkflowFetchInput<InvoiceBatchFileListRequest> & { fresh?: boolean },
): Promise<InvoiceBatchFileList> {
  if (input.fresh) return workflowRequest("invoice-batches-files", input);
  return cachedWorkflowRequest("invoice-batches-files", input, [
    "shipment-workflow",
    "invoice-batch",
    "files",
    input.payload.invoice_batch_id,
  ]);
}

export type GeneralDocumentKind = "general_inv_xlsx" | "general_pi_xlsx";

export async function generateInvoiceGeneralDocuments(
  input: WorkflowFetchInput<{ invoice_batch_id: string; expected_version: number; force?: boolean }>,
): Promise<InvoiceBatchGenerationResult> {
  const result = await workflowRequest<typeof input.payload, InvoiceBatchGenerationResult>(
    "invoice-general-documents-generate", input);
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  return result;
}

export async function replaceInvoiceBatchPackingDetail(
  input: WorkflowFetchInput<InvoiceBatchPackingDetailReplaceRequest>,
): Promise<InvoiceBatchFile> {
  const result = await workflowRequest<InvoiceBatchPackingDetailReplaceRequest, InvoiceBatchFile>(
    "invoice-batches-packing-detail-replace",
    input,
  );
  invalidateInvoiceBatch(input.payload.invoice_batch_id);
  return result;
}

export async function downloadInvoiceBatchFile(
  input: WorkflowFetchInput<InvoiceBatchFileDownloadRequest>,
): Promise<InvoiceBatchFileDownload> {
  return workflowRequest<InvoiceBatchFileDownloadRequest, InvoiceBatchFileDownload>(
    "invoice-batches-files-download",
    input,
  );
}

async function cachedWorkflowRequest<TPayload, TResult>(
  kind: ShipmentWorkflowEndpointKind,
  input: WorkflowFetchInput<TPayload>,
  keyParts: readonly unknown[],
): Promise<TResult> {
  const cacheKey = businessQueryKey(keyParts);
  const cached = businessQueryCache.get<TResult>(cacheKey);
  if (cached !== undefined) {
    return cached;
  }
  const result = await workflowRequest<TPayload, TResult>(kind, input, cacheKey);
  input.signal?.throwIfAborted();
  businessQueryCache.set(cacheKey, result);
  return result;
}

async function workflowRequest<TPayload, TResult>(
  kind: ShipmentWorkflowEndpointKind,
  input: WorkflowFetchInput<TPayload>,
  requestKey = businessQueryKey(["shipment-workflow", kind, input.payload]),
): Promise<TResult> {
  const run = (signal: AbortSignal) => fetchWorkflowJson<TPayload, TResult>(kind, input, signal);
  if (input.signal) {
    return run(input.signal);
  }
  return createAbortableBusinessRequest(`shipment-workflow:${requestKey}`, run);
}

async function fetchWorkflowJson<TPayload, TResult>(
  kind: ShipmentWorkflowEndpointKind,
  input: WorkflowFetchInput<TPayload>,
  signal: AbortSignal,
): Promise<TResult> {
  const fetcher = input.fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));
  let response: Response;
  try {
    response = await fetcher(shipmentWorkflowEndpoint(input.apiBaseUrl, kind), {
      method: "POST",
      headers: {
        accept: "application/json",
        "content-type": "application/json",
      },
      body: JSON.stringify(normalizeWorkflowPayload(input.payload)),
      signal,
    });
  } catch (error) {
    if (isBusinessRequestAbort(error)) {
      throw error;
    }
    throw new ShipmentWorkflowApiError(translateSystemError(error instanceof Error ? error.message : "出货流程请求失败"));
  }

  if (!response.ok) {
    throw await workflowErrorFromResponse(response);
  }

  return (await response.json()) as TResult;
}

async function workflowErrorFromResponse(response: Response): Promise<ShipmentWorkflowApiError> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return new ShipmentWorkflowApiError(translateSystemError(payload.detail), response.status);
    }
    const validationMessage = validationIssuesMessage(payload.detail);
    if (validationMessage) {
      return new ShipmentWorkflowApiError(validationMessage, response.status);
    }
  } catch {
    // Fall through to status-based message.
  }
  return new ShipmentWorkflowApiError(translateSystemError(`Request failed with ${response.status}`), response.status);
}

function validationIssuesMessage(detail: unknown): string | null {
  if (!Array.isArray(detail)) {
    return null;
  }
  const messages = detail
    .map((entry) => {
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
        return null;
      }
      const record = entry as Record<string, unknown>;
      const msg = typeof record.msg === "string" ? record.msg : null;
      const loc = Array.isArray(record.loc)
        ? record.loc.filter((part) => part !== "body").map((part) => String(part)).join(".")
        : "";
      return msg ? `${loc || "request"}: ${msg}` : null;
    })
    .filter((message): message is string => Boolean(message));
  return messages.length ? messages.join("; ") : null;
}

function normalizeWorkflowPayload(value: unknown, key?: string): unknown {
  if (typeof value === "number" && key && decimalFieldNames.has(key)) {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.map((item) => normalizeWorkflowPayload(item));
  }
  if (!value || typeof value !== "object") {
    return value;
  }
  const output: Record<string, unknown> = {};
  for (const [childKey, childValue] of Object.entries(value as Record<string, unknown>)) {
    output[childKey] = normalizeWorkflowPayload(childValue, childKey);
  }
  return output;
}

function invalidateWorklist(): void {
  businessQueryCache.invalidate(["shipment-workflow", "worklist"]);
}

function invalidateShipmentOrders(): void {
  businessQueryCache.invalidate(["shipment-workflow", "shipment-order", "page"]);
}

function invalidateShipmentOrder(shipmentId?: string | null): void {
  invalidateShipmentOrders();
  if (shipmentId?.trim()) {
    businessQueryCache.invalidate(["shipment-workflow", "shipment-order", "detail", shipmentId.trim()]);
  }
}

function invalidateInvoiceBatches(): void {
  businessQueryCache.invalidate(["shipment-workflow", "invoice-batch", "page"]);
}

function invalidateInvoiceBatch(invoiceBatchId?: string | null): void {
  invalidateInvoiceBatches();
  if (invoiceBatchId?.trim()) {
    businessQueryCache.invalidate(["shipment-workflow", "invoice-batch", "detail", invoiceBatchId.trim()]);
    businessQueryCache.invalidate(["shipment-workflow", "invoice-batch", "files", invoiceBatchId.trim()]);
  }
}

function cachedInvoiceBatchShipmentId(invoiceBatchId: string): string | null {
  const detail = businessQueryCache.get<InvoiceBatchDetail>(
    businessQueryKey(["shipment-workflow", "invoice-batch", "detail", invoiceBatchId.trim()]),
  );
  return detail?.batch.shipment_id ?? null;
}

export async function fetchInvoiceCancellationTask(input: {
  apiBaseUrl?: string | null; taskId: string; signal?: AbortSignal;
}): Promise<{ status: string; current_phase?: string }> {
  const response = await apiRequest(`${resolveApiBaseUrl(input.apiBaseUrl)}/platform/document-jobs/${encodeURIComponent(input.taskId)}`, {
    headers: { accept: "application/json" }, signal: input.signal,
  });
  if (!response.ok) throw new Error("取消入账状态读取失败，请稍后重试");
  return response.json();
}
