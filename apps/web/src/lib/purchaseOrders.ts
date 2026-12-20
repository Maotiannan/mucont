import { purchaseEditKeys, purchaseEditValue } from "./purchaseAutosave.ts";
import { isBusinessRequestAbort } from "./businessQueryCache.ts";
import { apiRequest } from "./apiRequest.ts";
import { durableFileContentUrl, type DurableFileDisposition } from "./durableFileUrl.ts";
import { fileDataUrl } from "./fileDownload.ts";
import { translateSystemError } from "./userFacingErrors.ts";
import type { DurableFileReference } from "./durableFileUpload.ts";

export const PURCHASE_DELETED_PRODUCT_MESSAGE = "来源产品已删除，不能生成合同附页。请先删除采购明细，再返回 PI 删除旧行并重新选择产品。";

export type PurchaseOrderEndpointKind =
  | "purchase-order-list"
  | "purchase-order-line-pool"
  | "purchase-order-line-pool-page"
  | "purchase-order-line-pool-children"
  | "purchase-order-delete"
  | "purchase-order-line-delete"
  | "purchase-order-line-update"
  | "from-pi-preview"
  | "from-pi-execute"
  | "contract-attachment-preview"
  | "contract-attachment-lines-preview"
  | "contract-attachment-lines-queue"
  | "contract-attachment-generate"
  | "contract-attachment-category-defaults-save"
  | "contract-attachment-category-defaults-get"
  | "contract-attachment-product-defaults-save"
  | "contract-attachment-customer-field-defaults-save"
  | "contract-attachment-drafts-save"
  | "contract-attachment-drafts-list"
  | "contract-attachment-drafts-detail"
  | "contract-attachment-drafts-delete"
  | "contract-attachment-directory-page"
  | "contract-attachment-directories-batch-delete"
  | "contract-attachment-links-refresh"
  | "contract-attachment-purchase-contract-nos-refresh"
  | "contract-attachment-batches-list"
  | "contract-attachment-batches-update"
  | "contract-attachment-file-regenerate"
  | "contract-attachment-file-delete"
  | "contract-attachment-file-download"
  | "contract-attachment-file-docx-download"
  | "contract-attachment-file-snapshot"
  | "contract-attachment-file-pdf-preview"
  | "contract-attachment-batch-download";

export type SourcePiLineInput = {
  line_id?: string | null;
  product_id: string;
  item_no: string;
  product_name?: string | null;
  quantity: string | number;
  unit: string;
  unit_price: string | number;
  packing?: string | null;
  snapshot?: Record<string, unknown>;
  source_product_deleted: boolean;
  source_product_deleted_message?: string | null;
};

export type SourcePiSnapshotInput = {
  pi_id: string;
  customer_id: string;
  customer_merge_key?: string | null;
  customer_name?: string | null;
  customer_address?: string | null;
  customer_phone?: string | null;
  consignee?: string | null;
  order_no?: string | null;
  mark?: string | null;
  mark_image_url?: string | null;
  mark_image_path?: string | null;
  shipment?: string | null;
  destination_port?: string | null;
  paid_amount?: string | null;
  paid_currency?: string | null;
  purchase_contract_no?: string | null;
  ledger_defaults?: Record<string, unknown>;
  currency: string;
  trade_terms: string;
  payment_terms: string;
  delivery_date?: string | null;
  pi_file_id?: string | null;
  items: SourcePiLineInput[];
};

export type PurchaseOrderFromPiPayload = {
  purchase_order_id: string;
  purchase_order_no: string;
  source_pi: SourcePiSnapshotInput;
  confirmed_by_account_id?: string | null;
  confirmed_at: string;
  remarks?: string | null;
};

export type PurchaseOrderActor = {
  account_id: string;
  account_kind: "internal" | "service" | "customer";
  internal_role?: string | null;
  customer_id?: string | null;
  permissions: string[];
};

export type PurchaseOrderFromPiExecutePayload = PurchaseOrderFromPiPayload & {
  remember_product_defaults?: boolean;
  expected_source_updated_at?: string;
  expected_source_order_no?: string;
  actor: PurchaseOrderActor;
  requested_by_account_id: string;
};

export type PurchaseOrderLineOutput = {
  id: string;
  product_id: string;
  item_no: string;
  product_name?: string | null;
  quantity: string;
  unit: string;
  unit_price: string;
  currency: string;
  amount: string;
  packing?: string | null;
  snapshot: Record<string, unknown>;
};

export type PurchaseOrderOutput = {
  purchase_order_id: string;
  purchase_order_no: string;
  source_pi_id: string;
  source_pi_file_id?: string | null;
  customer_id: string;
  customer_name?: string | null;
  status: string;
  currency: string;
  trade_terms: string;
  payment_terms: string;
  delivery_date?: string | null;
  total_amount: string;
  confirmed_by_account_id?: string | null;
  confirmed_at: string;
  remarks?: string | null;
  lines: PurchaseOrderLineOutput[];
  snapshot: Record<string, unknown>;
};

export type PurchaseOrderSummary = {
  purchase_order_id: string;
  source_pi_id?: string;
  source_pi_exists?: boolean;
  order_no: string;
  purchase_total: string;
  total_amount?: string;
  mark: string;
  status: string;
  confirmed_at: string;
};

export type PurchaseOrderListResult = {
  orders: PurchaseOrderSummary[];
};

export type PurchaseOrderLinePoolRow = {
  row_version: number;
  edit_baseline?: string | null;
  edit_context?: string | null;
  line_id: string;
  purchase_order_id: string;
  purchase_order_no: string;
  source_pi_id: string;
  source_pi_exists: boolean;
  order_no: string;
  line_created_at: string;
  source_pi_sequence: number;
  readded_at: string;
  product_id: string;
  english_product_name?: string;
  chinese_product_name?: string;
  product_name: string;
  factory: string;
  specification: string;
  quantity: string;
  unit: string;
  purchase_unit_price: string;
  purchase_total: string;
  color_detail: string;
  product_requirement?: string;
  mark: string;
  mark_image_path: string;
  source_product_deleted: boolean;
  source_product_deleted_message?: string | null;
  missing_fields: string[];
  ready_for_attachment: boolean;
  status: string;
  status_rank: number;
  attachment_file_id?: string | null;
  attachment_file_name?: string | null;
  attachment_batch_id?: string | null;
  attachment_batch_name?: string | null;
};

export type PurchaseOrderLinePoolOrderSummary = {
  mark_sync?: {state: string};
  order_no: string;
  earliest_line_created_at: string;
  line_count: number;
  purchase_total: string;
  mark: string;
  mark_image_path: string;
  mark_inconsistent: boolean;
  status: string;
  status_rank: number;
  selectable_count: number;
  missing_line_count?: number;
};

export type PurchaseOrderLinePoolListResult = {
  rows: PurchaseOrderLinePoolRow[];
  order_summaries?: PurchaseOrderLinePoolOrderSummary[];
};

export type PurchaseOrderLinePoolSummary = {
  missing_line_count?: number;
  mark_search_incomplete?: boolean;
  total: number;
  order_count: number;
  status_counts: Record<string, number>;
};

export type PurchaseOrderLinePoolCursorPage = {
  items: PurchaseOrderLinePoolOrderSummary[];
  nextCursor?: string | null;
  hasMore: boolean;
  summary: PurchaseOrderLinePoolSummary;
};

export type PurchaseOrderLinePoolChildrenResult = {
  order_no: string;
  rows: PurchaseOrderLinePoolRow[];
  nextCursor?: string | null;
  hasMore: boolean;
  summary?: PurchaseOrderLinePoolOrderSummary | null;
};

export type PurchaseOrderLineUpdatePayload = {
  expected_version?: number;
  edit_baseline?: string | null;
  product_name?: string;
  chinese_product_name?: string;
  factory?: string;
  specification?: string;
  quantity?: string | number;
  purchase_unit_price?: string | number;
  color_detail?: string;
  product_requirement?: string;
  mark?: string;
};

export type PurchaseOrderDeleteResult = {
  deleted: boolean;
  purchase_order_id: string;
  deleted_lines: number;
  deleted_attachment_batches: number;
  deleted_attachment_files: number;
  deleted_shipment_rows: number;
  deleted_files: number;
};

export type PurchaseOrderLineDeleteResult = {
  deleted: boolean;
  line_id: string;
  purchase_order_id: string;
  purchase_order_deleted: boolean;
  remaining_lines: number;
  deleted_attachment_batches?: number;
  deleted_attachment_files?: number;
  deleted_attachment_drafts?: number;
  deleted_shipment_rows?: number;
  deleted_files?: number;
};

export type ContractAttachmentFromPurchaseOrderPreviewPayload = {
  purchase_order_id: string;
  document_number: string;
  supplier_name: string;
  special_terms: string[];
};

export type ContractAttachmentFromPurchaseLinesPreviewPayload = {
  line_ids: string[];
  document_number: string;
  special_terms: string[];
};

export type ContractAttachmentFromPurchaseOrderItemOutput = {
  line_id?: string;
  purchase_order_id?: string;
  purchase_order_no?: string;
  order_no?: string;
  purchase_contract_no?: string;
  product_id: string;
  item_no: string;
  product_name?: string | null;
  quantity: string;
  unit: string;
  unit_price: string;
  currency: string;
  amount: string;
  packing?: string | null;
  source_pi_sequence?: number;
  readded_at?: string;
};

export type ContractAttachmentRequirementRow = {
  text: string;
  font_size: number;
  bold: boolean;
  alignment: "left" | "center" | "right" | string;
};

export type ContractAttachmentSpecificationLine = {
  line_id: string;
  purchase_order_id?: string;
  purchase_order_no?: string;
  order_no?: string;
  product_id: string;
  item_no: string;
  specification: string;
  chinese_packing: string;
  quantity: string;
  unit: string;
  outer_count: string;
  mark: string;
  mark_image_path: string;
  image_paths: string[];
  image_urls: string[];
  requirements: ContractAttachmentRequirementRow[];
  color_detail: string;
  subtotal_text: string;
  moq_remark: string;
  source_pi_sequence?: number;
  readded_at?: string;
  edited_fields?: string[];
};

export type ContractAttachmentFactoryDraft = {
  draft: ContractAttachmentFromPurchaseOrderOutput;
  batchName: string;
};

export const UNCATEGORIZED_PRODUCT_CATEGORY = "未分类";
const DEFAULT_CONTRACT_ATTACHMENT_PACKING_TEXT = "按产品规格包装执行，包装方式变更需提前确认。";
const DEFAULT_CONTRACT_ATTACHMENT_QUALITY_TEXT = "按确认样/订单要求生产，出货前按双方确认标准检验。";

export type ContractAttachmentDirectoryDraft = ContractAttachmentFactoryDraft & {
  directoryKey: string;
  factory: string;
  orderNos: string[];
  purchaseContractNos: string[];
  productCategory: string;
  templateSignature: string;
  hasUncategorizedCategory: boolean;
  groupCount: number;
  lineCount: number;
  enteredAt?: string;
  firstLineCreatedAt?: string;
  readdedAt?: string;
};

export type ContractAttachmentProductGroup = {
  group_id: string;
  factory: string;
  product_name: string;
  product_category: string;
  delivery_date: string;
  delivery_place: string;
  color_quantity_note: string;
  show_color_quantity_note: boolean;
  mark_text: string;
  mark_image_path: string;
  mark_image_paths?: string[];
  side_mark_image_path: string;
  side_mark_text: string;
  side_mark_candidates?: string[];
  side_mark_selected?: string;
  side_mark_image_candidates?: string[];
  side_mark_image_selected?: string;
  total_quantity: string;
  unit: string;
  subtotal_text: string;
  lines: ContractAttachmentSpecificationLine[];
  packing_text: string;
  packing_image_paths: string[];
  quality_text: string;
  other_requirements: ContractAttachmentRequirementRow[];
  source_baseline?: Record<string, unknown>;
  edited_fields?: string[];
};

type ContractAttachmentDirectoryTemplateValues = {
  packingText: string;
  packingImagePaths: string[];
  qualityText: string;
  otherRequirements: Array<[string, number, boolean, string]>;
};

export type ContractAttachmentDeliverySection = {
  delivery_date: string;
  delivery_place: string;
};

export type ContractAttachmentMarkSection = {
  mark_text: string;
  mark_image_path: string;
  cache_key: string;
};

export type ContractAttachmentFromPurchaseOrderOutput = {
  mark_sync?: Record<string, {state: string; message?: string}>;
  purchase_order_id: string;
  purchase_order_no: string;
  document_number: string;
  document_kind: string;
  supplier_name: string;
  customer_id: string;
  customer_name?: string | null;
  currency: string;
  trade_terms: string;
  payment_terms: string;
  delivery_date?: string | null;
  special_terms: string[];
  items: ContractAttachmentFromPurchaseOrderItemOutput[];
  title: string;
  delivery: ContractAttachmentDeliverySection;
  goods_name: string;
  color_quantity_note: string;
  groups: ContractAttachmentProductGroup[];
  mark_section: ContractAttachmentMarkSection;
  manual_review_required: boolean;
  manual_review_reason: string;
  document_other_requirements: ContractAttachmentRequirementRow[];
  durable_file_refs?: DurableFileReference[];
  show_purchase_contract_no_in_header: boolean;
  snapshot: Record<string, unknown>;
};

export type ContractAttachmentGeneratedFile = {
  file_name: string;
  storage_path: string;
  mime_type: string;
  file_size: number;
  file_hash: string;
  storage_object_id?: string | null;
  version_id?: string | null;
  first_replica?: "r2" | "nas" | null;
  synchronization_state?: string | null;
  content_base64?: string | null;
};

export type ContractAttachmentGeneratePayload = {
  request_id?: string;
  draft: ContractAttachmentFromPurchaseOrderOutput;
  requested_by_account_id?: string | null;
  now: string;
  include_content_base64: boolean;
  batch_id?: string | null;
  batch_name?: string | null;
  is_collapsed?: boolean;
  draft_id?: string | null;
};

export type ContractAttachmentDirectorySummary = {
  mark_sync?: {state: string};
  purchase_order_id?: string;
  purchase_order_no?: string;
  document_number?: string;
  entered_at?: string;
  first_line_created_at?: string;
  supplier_name?: string;
  batch_name?: string;
  factory?: string;
  order_nos?: string[];
  purchase_contract_nos?: string[];
  product_category?: string;
  has_uncategorized_category?: boolean;
  goods_name?: string;
  mark_text?: string;
  mark_image_path?: string;
  mark_image_paths?: string[];
  group_count?: number;
  line_count?: number;
  group_ids?: string[];
  line_ids?: string[];
  source_pi_sequences?: number[];
  readded_at?: string;
  side_mark_candidates?: string[];
  side_mark_selected?: string;
  side_mark_image_candidates?: string[];
  side_mark_image_selected?: string;
};

export type ContractAttachmentDraftSavePayload = {
  draft: ContractAttachmentFromPurchaseOrderOutput;
  draft_id?: string | null;
  draft_key?: string | null;
  selected_directory_key?: string | null;
  batch_name?: string | null;
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentCategoryDefaultSavePayload = {
  draft: ContractAttachmentFromPurchaseOrderOutput;
  group_id: string;
  customer_key?: string | null;
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentCategoryDefaultSaveResult = {
  group_id: string;
  product_ids: string[];
  customer_key?: string | null;
  updated_at: string;
};

export type ContractAttachmentCategoryDefaultGetPayload = {
  category: string;
};

export type ContractAttachmentCategoryDefaultSharedFields = {
  category: string;
  delivery_place: string;
  color_quantity_note: string;
  show_color_quantity_note: boolean;
  packing_text: string;
  packing_image_paths: string[];
  quality_text: string;
  other_requirements: ContractAttachmentRequirementRow[];
  side_mark_text: string;
  side_mark_image_path: string;
  show_purchase_contract_no_in_header: boolean;
  updated_by_account_id?: string | null;
  created_at: string;
  updated_at: string;
};

export type ContractAttachmentCategoryDefaultGetResult = {
  category: string;
  found: boolean;
  default?: ContractAttachmentCategoryDefaultSharedFields | null;
};

export type ContractAttachmentCustomerFieldDefaultSavePayload = {
  purchase_line_ids?: string[];
  product_id: string;
  customer_key: string;
  field: "packing_text" | "quality_text" | "side_mark_text";
  value: string;
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentCustomerFieldDefaultSaveResult = {
  product_id: string;
  customer_key: string;
  field: "packing_text" | "quality_text" | "side_mark_text";
  updated_at: string;
};

export type ContractAttachmentDraftListPayload = {
  purchase_order_id?: string | null;
  status?: string | null;
  include_generated?: boolean;
};

export type ContractAttachmentDraftDeletePayload = {
  draft_id: string;
};

export type ContractAttachmentDraftDetailPayload = {
  draft_id: string;
};

export type ContractAttachmentBatchDeleteDraftGroupRemoval = {
  draft_id: string;
  group_ids: string[];
};

export type ContractAttachmentBatchDeleteDirectoriesPayload = {
  file_ids?: string[];
  draft_group_removals?: ContractAttachmentBatchDeleteDraftGroupRemoval[];
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentBatchDeleteDirectoriesResult = {
  deleted_files: number;
  deleted_file_ids: string[];
  deleted_drafts: number;
  deleted_draft_ids: string[];
  updated_drafts: number;
  updated_draft_ids: string[];
  locked_skipped: number;
  locked_file_ids: string[];
  affected_line_ids: string[];
  deleted_shipment_rows: number;
  deleted_storage_files: number;
};

export type ContractAttachmentRefreshLinksPayload = {
  draft_id?: string | null;
  file_id?: string | null;
  batch_id?: string | null;
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentRefreshLinksResult = {
  drafts: ContractAttachmentDraftOutput[];
  refreshed_draft_ids: string[];
  refreshed_file_ids: string[];
  refreshed_batch_ids: string[];
  updated_fields: number;
  preserved_fields: number;
  updated_field_labels: string[];
  preserved_field_labels: string[];
};

export type ContractAttachmentPurchaseContractNosRefreshPayload = {
  line_ids: string[];
  requested_by_account_id?: string | null;
  now?: string | null;
};

export type ContractAttachmentPurchaseContractNosRefreshResult = {
  line_ids: string[];
  updated_line_ids: string[];
  purchase_contract_no_by_order_no: Record<string, string>;
  purchase_contract_nos: string[];
};

export type ContractAttachmentBatchFileOutput = {
  file_id: string;
  document_number: string;
  file_name: string;
  storage_path: string;
  mime_type: string;
  file_size: number;
  file_hash: string;
  storage_object_id?: string | null;
  version_id?: string | null;
  docx_storage_object_id?: string | null;
  docx_version_id?: string | null;
  pdf_download_error?: string | null;
  docx_download_error?: string | null;
  created_at: string;
  status?: string;
  invalidated_at?: string | null;
  snapshot?: Record<string, unknown>;
  directory_summary?: ContractAttachmentDirectorySummary;
  shipment_statuses?: string[];
  shipment_delete_locked?: boolean;
  shipment_delete_locked_reason?: string | null;
};

export type ContractAttachmentBatchOutput = {
  batch_id: string;
  batch_name: string;
  purchase_order_id: string;
  purchase_order_no: string;
  supplier_name: string;
  status: string;
  is_collapsed: boolean;
  file_count: number;
  created_by_account_id?: string | null;
  created_at: string;
  updated_at: string;
  archive_storage_object_id?: string | null;
  archive_version_id?: string | null;
  files: ContractAttachmentBatchFileOutput[];
  snapshot: Record<string, unknown>;
};

export type ContractAttachmentDraftOutput = {
  draft_id: string;
  draft_key: string;
  purchase_order_id: string;
  purchase_order_no: string;
  document_number: string;
  batch_name?: string | null;
  supplier_name: string;
  status: string;
  selected_directory_key?: string | null;
  line_ids: string[];
  draft: ContractAttachmentFromPurchaseOrderOutput;
  generated_batch_id?: string | null;
  generated_file_id?: string | null;
  updated_by_account_id?: string | null;
  created_at: string;
  updated_at: string;
};

export type ContractAttachmentDraftListResult = {
  drafts: ContractAttachmentDraftOutput[];
};

export type ContractAttachmentDraftDeleteResult = {
  deleted: boolean;
  draft_id: string;
};

export type ContractAttachmentBatchListPayload = {
  purchase_order_id?: string | null;
  batch_name_contains?: string | null;
};

export type ContractAttachmentBatchListResult = {
  batches: ContractAttachmentBatchOutput[];
};

export type ContractAttachmentDirectoryPagePayload = {
  purchase_order_id?: string | null;
  batch_name_contains?: string | null;
  status?: string | null;
  query?: string | null;
  statuses?: string[];
  include_generated?: boolean;
  include_drafts?: boolean;
  limit?: number;
  cursor?: string | null;
};

export type ContractAttachmentDirectoryPageItem = {
  kind: "generated" | "draft";
  id: string;
  purchase_order_id: string;
  purchase_order_no: string;
  document_number: string;
  batch_name?: string | null;
  supplier_name: string;
  status: string;
  created_at: string;
  updated_at: string;
  line_ids: string[];
  directory_key: string;
  directory_summary: ContractAttachmentDirectorySummary;
  batch_id?: string | null;
  file_id?: string | null;
  file_name?: string | null;
  storage_object_id?: string | null;
  version_id?: string | null;
  docx_storage_object_id?: string | null;
  docx_version_id?: string | null;
  pdf_download_error?: string | null;
  docx_download_error?: string | null;
  draft_id?: string | null;
  shipment_statuses?: string[];
  shipment_delete_locked?: boolean;
  shipment_delete_locked_reason?: string | null;
};

export type ContractAttachmentDirectoryPageSummary = {
  mark_search_incomplete?: boolean;
  total: number;
  generated_count: number;
  draft_count: number;
  status_counts: Record<string, number>;
};

export type ContractAttachmentDirectoryPageResult = {
  items: ContractAttachmentDirectoryPageItem[];
  nextCursor?: string | null;
  hasMore: boolean;
  summary: ContractAttachmentDirectoryPageSummary;
};

export type ContractAttachmentBatchUpdatePayload = {
  batch_id: string;
  batch_name?: string | null;
  supplier_name?: string | null;
  is_collapsed?: boolean | null;
};

export type ContractAttachmentDownloadFilePayload = {
  file_id: string;
};

export type ContractAttachmentRegenerateFilePayload = {
  file_id: string;
  requested_by_account_id?: string | null;
  now: string;
  include_content_base64: boolean;
};

export type ContractAttachmentDeleteFilePayload = {
  file_id: string;
};

export type ContractAttachmentDownloadBatchPayload = {
  batch_id: string;
};

export type ContractAttachmentDownloadResult = {
  file_name: string;
  mime_type: string;
  content_base64?: string | null;
  file_size: number;
  file_hash: string;
  storage_object_id?: string | null;
  version_id?: string | null;
};

export type ContractAttachmentPdfPreviewResult = ContractAttachmentDownloadResult;

export type ContractAttachmentFileSnapshotResult = {
  file_id: string;
  snapshot: Record<string, unknown>;
};

export type ContractAttachmentGenerateResult = {
  purchase_order_id: string;
  purchase_order_no: string;
  document_number: string;
  status: string;
  snapshot: Record<string, unknown>;
  file: ContractAttachmentGeneratedFile;
  batch: ContractAttachmentBatchOutput;
  shipment_rows: Array<Record<string, unknown>>;
};

export type ContractAttachmentDeleteResult = {
  deleted: boolean;
  file_id: string;
  batch_deleted: boolean;
  deleted_shipment_rows: number;
  deleted_files: number;
};

export type BuildPurchaseOrderFromPiInput = {
  purchaseOrderId: string;
  purchaseOrderNo: string;
  piId: string;
  customerId: string;
  customerName: string;
  customerMergeKey?: string | null;
  customerAddress?: string | null;
  customerPhone?: string | null;
  consignee?: string | null;
  orderNo?: string | null;
  mark?: string | null;
  markImageUrl?: string | null;
  markImagePath?: string | null;
  shipment?: string | null;
  destinationPort?: string | null;
  paidAmount?: string | null;
  paidCurrency?: string | null;
  purchaseContractNo?: string | null;
  ledgerDefaults?: Record<string, unknown>;
  currency: string;
  tradeTerms: string;
  paymentTerms: string;
  deliveryDate: string;
  confirmedByAccountId: string;
  confirmedAt: string;
  itemsJson: string;
  remarks?: string;
  piFileId?: string;
};

export type FetchPurchaseOrderInput<TPayload> = {
  apiBaseUrl?: string | null;
  payload: TPayload;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export class PurchaseOrderApiError extends Error {
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "PurchaseOrderApiError";
    this.status = status;
  }
}

export function purchaseOrderEndpoint(apiBaseUrl: string | null | undefined, kind: PurchaseOrderEndpointKind): string {
  const baseUrl = resolvePurchaseOrderApiBaseUrl(apiBaseUrl);
  const paths: Record<PurchaseOrderEndpointKind, string> = {
    "purchase-order-list": "/orders/purchase-orders",
    "purchase-order-line-pool": "/orders/purchase-order-lines/pool",
    "purchase-order-line-pool-page": "/orders/purchase-order-lines/pool/page",
    "purchase-order-line-pool-children": "/orders/purchase-order-lines/pool/children",
    "purchase-order-delete": "/orders/purchase-orders",
    "purchase-order-line-delete": "/orders/purchase-order-lines",
    "purchase-order-line-update": "/orders/purchase-order-lines",
    "from-pi-preview": "/orders/purchase-orders/from-pi/preview",
    "from-pi-execute": "/orders/purchase-orders/from-pi/execute",
    "contract-attachment-preview": "/orders/contract-attachments/from-purchase-order/preview",
    "contract-attachment-lines-queue": "/orders/contract-attachments/from-purchase-lines/queue",
    "contract-attachment-lines-preview": "/orders/contract-attachments/from-purchase-lines/preview",
    "contract-attachment-generate": "/orders/contract-attachments/from-purchase-order/generate",
    "contract-attachment-category-defaults-save": "/orders/contract-attachments/category-defaults/save",
    "contract-attachment-category-defaults-get": "/orders/contract-attachments/category-defaults/get",
    "contract-attachment-product-defaults-save": "/orders/contract-attachments/product-defaults/save",
    "contract-attachment-customer-field-defaults-save": "/orders/contract-attachments/customer-field-defaults/save",
    "contract-attachment-drafts-save": "/orders/contract-attachments/drafts/save",
    "contract-attachment-drafts-list": "/orders/contract-attachments/drafts/list",
    "contract-attachment-drafts-detail": "/orders/contract-attachments/drafts/detail",
    "contract-attachment-drafts-delete": "/orders/contract-attachments/drafts/delete",
    "contract-attachment-directory-page": "/orders/contract-attachments/directory/page",
    "contract-attachment-directories-batch-delete": "/orders/contract-attachments/directories/batch-delete",
    "contract-attachment-links-refresh": "/orders/contract-attachments/links/refresh",
    "contract-attachment-purchase-contract-nos-refresh": "/orders/contract-attachments/purchase-contract-nos/refresh",
    "contract-attachment-batches-list": "/orders/contract-attachments/batches/list",
    "contract-attachment-batches-update": "/orders/contract-attachments/batches/update",
    "contract-attachment-file-regenerate": "/orders/contract-attachments/files/regenerate",
    "contract-attachment-file-delete": "/orders/contract-attachments/files/delete",
    "contract-attachment-file-download": "/orders/contract-attachments/files/download",
    "contract-attachment-file-docx-download": "/orders/contract-attachments/files/docx-download",
    "contract-attachment-file-snapshot": "/orders/contract-attachments/files/snapshot",
    "contract-attachment-file-pdf-preview": "/orders/contract-attachments/files/pdf-preview",
    "contract-attachment-batch-download": "/orders/contract-attachments/batches/download",
  };
  return `${baseUrl}${paths[kind]}`;
}

export function resolvePurchaseOrderApiBaseUrl(value?: string | null): string {
  return resolveApiBaseUrl(value);
}

export function isMissingPurchaseLinePreviewError(message: string): boolean {
  const normalized = String(message || "").trim();
  return /采购明细行不存在|purchase order line .*was not found|purchase line .*was not found/i.test(normalized);
}

export function purchaseLinePayloadIsSavable(payload: PurchaseOrderLineUpdatePayload): boolean {
  const quantity = Number(payload.quantity);
  return Number.isFinite(quantity) && quantity > 0;
}

export function purchaseLinePayloadsEqual(
  a: PurchaseOrderLineUpdatePayload,
  b: PurchaseOrderLineUpdatePayload,
): boolean {
  return purchaseEditKeys.every((key) => purchaseEditValue(key, a[key]) === purchaseEditValue(key, b[key]));
}

export function buildPurchaseOrderFromPiPayload(input: BuildPurchaseOrderFromPiInput): PurchaseOrderFromPiPayload {
  return {
    purchase_order_id: requiredTrim(input.purchaseOrderId, "采购订单 ID"),
    purchase_order_no: requiredTrim(input.purchaseOrderNo, "采购订单号"),
    source_pi: {
      pi_id: requiredTrim(input.piId, "PI 编号"),
      customer_id: requiredTrim(input.customerId, "客户 ID"),
      customer_merge_key: optionalTrim(input.customerMergeKey),
      customer_name: optionalTrim(input.customerName),
      customer_address: optionalTrim(input.customerAddress),
      customer_phone: optionalTrim(input.customerPhone),
      consignee: optionalTrim(input.consignee),
      order_no: optionalTrim(input.orderNo),
      mark: optionalTrim(input.mark),
      mark_image_url: optionalTrim(input.markImageUrl),
      mark_image_path: optionalTrim(input.markImagePath),
      shipment: optionalTrim(input.shipment),
      destination_port: optionalTrim(input.destinationPort),
      paid_amount: optionalTrim(input.paidAmount),
      paid_currency: optionalTrim(input.paidCurrency),
      purchase_contract_no: optionalTrim(input.purchaseContractNo),
      ledger_defaults: input.ledgerDefaults ?? undefined,
      currency: requiredTrim(input.currency, "币种"),
      trade_terms: requiredTrim(input.tradeTerms, "贸易条款"),
      payment_terms: requiredTrim(input.paymentTerms, "付款条款"),
      delivery_date: optionalTrim(input.deliveryDate),
      pi_file_id: optionalTrim(input.piFileId),
      items: parseJsonArray(input.itemsJson, "产品行 JSON").map((item) => ensureRecord(item, "产品行") as SourcePiLineInput),
    },
    confirmed_by_account_id: optionalTrim(input.confirmedByAccountId),
    confirmed_at: requiredTrim(input.confirmedAt, "确认时间"),
    remarks: optionalTrim(input.remarks),
  };
}

export function buildPurchaseOrderExecutePayload(input: {
  previewPayload: PurchaseOrderFromPiPayload;
  requestedByAccountId: string;
  actor?: PurchaseOrderActor;
}): PurchaseOrderFromPiExecutePayload {
  const requestedByAccountId = requiredTrim(input.requestedByAccountId, "操作账号");
  return {
    ...input.previewPayload,
    actor:
      input.actor ??
      {
        account_id: requestedByAccountId,
        account_kind: "internal",
        internal_role: "sales",
        permissions: ["purchase_order.create"],
      },
    requested_by_account_id: requestedByAccountId,
  };
}

export async function fetchPurchaseOrderFromPiPreview(
  input: FetchPurchaseOrderInput<PurchaseOrderFromPiPayload>,
): Promise<PurchaseOrderOutput> {
  return fetchPurchaseOrderJson<PurchaseOrderFromPiPayload, PurchaseOrderOutput>("from-pi-preview", input);
}

export async function fetchPurchaseOrderFromPiExecute(
  input: FetchPurchaseOrderInput<PurchaseOrderFromPiExecutePayload>,
): Promise<PurchaseOrderOutput> {
  return fetchPurchaseOrderJson<PurchaseOrderFromPiExecutePayload, PurchaseOrderOutput>("from-pi-execute", input);
}

export async function fetchPurchaseOrderList(input: {
  apiBaseUrl?: string | null;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
} = {}): Promise<PurchaseOrderListResult> {
  return fetchPurchaseOrderGet<PurchaseOrderListResult>(purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-list"), input.fetcher);
}

export async function fetchPurchaseOrderLinePool(input: {
  apiBaseUrl?: string | null;
  status?: string | null;
  query?: string | null;
  statuses?: string[];
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
} = {}): Promise<PurchaseOrderLinePoolListResult> {
  const url = new URL(purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-line-pool"));
  if (input.status?.trim()) {
    url.searchParams.set("status", input.status.trim());
  }
  if (input.query?.trim()) {
    url.searchParams.set("query", input.query.trim());
  }
  for (const status of input.statuses ?? []) {
    if (status.trim()) {
      url.searchParams.append("statuses", status.trim());
    }
  }
  return fetchPurchaseOrderGet<PurchaseOrderLinePoolListResult>(url.toString(), input.fetcher);
}

export async function fetchPurchaseOrderLinePoolPage(input: {
  missingOnly?: boolean;
  apiBaseUrl?: string | null;
  status?: string | null;
  limit?: number;
  cursor?: string | null;
  query?: string | null;
  statuses?: string[];
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
} = {}): Promise<PurchaseOrderLinePoolCursorPage> {
  const url = new URL(purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-line-pool-page"));
  if (input.missingOnly) url.searchParams.set("missing_only", "true");
  if (input.status?.trim()) {
    url.searchParams.set("status", input.status.trim());
  }
  if (input.limit) {
    url.searchParams.set("limit", String(input.limit));
  }
  if (input.cursor?.trim()) {
    url.searchParams.set("cursor", input.cursor.trim());
  }
  if (input.query?.trim()) {
    url.searchParams.set("query", input.query.trim());
  }
  for (const status of input.statuses ?? []) {
    if (status.trim()) {
      url.searchParams.append("statuses", status.trim());
    }
  }
  return fetchPurchaseOrderGet<PurchaseOrderLinePoolCursorPage>(url.toString(), input.fetcher);
}

export async function fetchPurchaseOrderLinePoolChildren(input: {
  apiBaseUrl?: string | null;
  orderNo: string;
  status?: string | null;
  limit?: number;
  cursor?: string | null;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<PurchaseOrderLinePoolChildrenResult> {
  const url = new URL(purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-line-pool-children"));
  url.searchParams.set("order_no", requiredTrim(input.orderNo, "ORDER NO"));
  if (input.status?.trim()) {
    url.searchParams.set("status", input.status.trim());
  }
  if (input.limit) {
    url.searchParams.set("limit", String(input.limit));
  }
  if (input.cursor?.trim()) {
    url.searchParams.set("cursor", input.cursor.trim());
  }
  return fetchPurchaseOrderGet<PurchaseOrderLinePoolChildrenResult>(url.toString(), input.fetcher);
}

export async function fetchPurchaseOrderDetail(input: {
  apiBaseUrl?: string | null;
  purchaseOrderId: string;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<PurchaseOrderOutput> {
  const id = requiredTrim(input.purchaseOrderId, "采购订单 ID");
  const url = `${resolvePurchaseOrderApiBaseUrl(input.apiBaseUrl)}/orders/purchase-orders/${encodeURIComponent(id)}`;
  return fetchPurchaseOrderGet<PurchaseOrderOutput>(url, input.fetcher);
}

export async function fetchPurchaseOrderDelete(input: {
  apiBaseUrl?: string | null;
  purchaseOrderId: string;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<PurchaseOrderDeleteResult> {
  const id = requiredTrim(input.purchaseOrderId, "采购订单 ID");
  const url = `${resolvePurchaseOrderApiBaseUrl(input.apiBaseUrl)}/orders/purchase-orders/${encodeURIComponent(id)}`;
  return fetchPurchaseOrderDeleteRequest<PurchaseOrderDeleteResult>(url, input.fetcher);
}

export async function fetchPurchaseOrderLineDelete(input: {
  apiBaseUrl?: string | null;
  lineId: string;
  cascadeAttachment?: boolean;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<PurchaseOrderLineDeleteResult> {
  const id = requiredTrim(input.lineId, "采购明细行 ID");
  const cascadeQuery = input.cascadeAttachment ? "?cascade_attachment=true" : "";
  const url = `${purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-line-delete")}/${encodeURIComponent(id)}${cascadeQuery}`;
  return fetchPurchaseOrderDeleteRequest<PurchaseOrderLineDeleteResult>(url, input.fetcher);
}

export async function fetchPurchaseOrderLineUpdate(input: {
  apiBaseUrl?: string | null;
  lineId: string;
  payload: PurchaseOrderLineUpdatePayload;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<PurchaseOrderLinePoolRow> {
  const id = requiredTrim(input.lineId, "采购明细行 ID");
  const url = `${purchaseOrderEndpoint(input.apiBaseUrl, "purchase-order-line-update")}/${encodeURIComponent(id)}`;
  return fetchPurchaseOrderPatchRequest<PurchaseOrderLineUpdatePayload, PurchaseOrderLinePoolRow>(url, input.payload, input.fetcher);
}

export async function fetchContractAttachmentFromPurchaseOrderPreview(
  input: FetchPurchaseOrderInput<ContractAttachmentFromPurchaseOrderPreviewPayload>,
): Promise<ContractAttachmentFromPurchaseOrderOutput> {
  return fetchPurchaseOrderJson<ContractAttachmentFromPurchaseOrderPreviewPayload, ContractAttachmentFromPurchaseOrderOutput>(
    "contract-attachment-preview",
    input,
  );
}

export async function fetchContractAttachmentFromPurchaseLinesPreview(
  input: FetchPurchaseOrderInput<ContractAttachmentFromPurchaseLinesPreviewPayload>,
): Promise<ContractAttachmentFromPurchaseOrderOutput> {
  const preview = await fetchPurchaseOrderJson<ContractAttachmentFromPurchaseLinesPreviewPayload,
    ContractAttachmentFromPurchaseOrderOutput | { drafts: ContractAttachmentFromPurchaseOrderOutput[] }>(
    "contract-attachment-lines-preview", input,
  );
  if ("drafts" in preview) throw new Error("来源涉及多个客户，请从采购明细重新加入附页");
  return preview;
}

export async function fetchContractAttachmentFromPurchaseOrderGenerate(
  input: FetchPurchaseOrderInput<ContractAttachmentGeneratePayload>,
): Promise<ContractAttachmentGenerateResult> {
  return fetchPurchaseOrderJson<ContractAttachmentGeneratePayload, ContractAttachmentGenerateResult>(
    "contract-attachment-generate",
    input,
  );
}

type ContractAttachmentQueuePayload = ContractAttachmentFromPurchaseLinesPreviewPayload & {
  requested_by_account_id: string | null;
  now: string;
};

export async function queuePurchaseLinesForAttachment(input: FetchPurchaseOrderInput<ContractAttachmentQueuePayload>) {
  return fetchPurchaseOrderJson<ContractAttachmentQueuePayload, { directory_count: number }>(
    "contract-attachment-lines-queue", input,
  );
}

export async function fetchContractAttachmentDraftSave(
  input: FetchPurchaseOrderInput<ContractAttachmentDraftSavePayload>,
): Promise<ContractAttachmentDraftOutput> {
  return fetchPurchaseOrderJson<ContractAttachmentDraftSavePayload, ContractAttachmentDraftOutput>(
    "contract-attachment-drafts-save",
    input,
  );
}

export async function fetchContractAttachmentCategoryDefaultSave(
  input: FetchPurchaseOrderInput<ContractAttachmentCategoryDefaultSavePayload>,
): Promise<ContractAttachmentCategoryDefaultSaveResult> {
  return fetchPurchaseOrderJson<ContractAttachmentCategoryDefaultSavePayload, ContractAttachmentCategoryDefaultSaveResult>(
    "contract-attachment-category-defaults-save",
    input,
  );
}

export async function fetchContractAttachmentCategoryDefaultGet(
  input: FetchPurchaseOrderInput<ContractAttachmentCategoryDefaultGetPayload>,
): Promise<ContractAttachmentCategoryDefaultGetResult> {
  return fetchPurchaseOrderJson<ContractAttachmentCategoryDefaultGetPayload, ContractAttachmentCategoryDefaultGetResult>(
    "contract-attachment-category-defaults-get",
    input,
  );
}

export async function fetchContractAttachmentProductDefaultSave(
  input: FetchPurchaseOrderInput<ContractAttachmentCategoryDefaultSavePayload>,
): Promise<ContractAttachmentCategoryDefaultSaveResult> {
  return fetchPurchaseOrderJson<ContractAttachmentCategoryDefaultSavePayload, ContractAttachmentCategoryDefaultSaveResult>(
    "contract-attachment-product-defaults-save",
    input,
  );
}

export async function fetchContractAttachmentCustomerFieldDefaultSave(
  input: FetchPurchaseOrderInput<ContractAttachmentCustomerFieldDefaultSavePayload>,
): Promise<ContractAttachmentCustomerFieldDefaultSaveResult> {
  return fetchPurchaseOrderJson<
    ContractAttachmentCustomerFieldDefaultSavePayload,
    ContractAttachmentCustomerFieldDefaultSaveResult
  >("contract-attachment-customer-field-defaults-save", input);
}

export async function fetchContractAttachmentDraftList(
  input: FetchPurchaseOrderInput<ContractAttachmentDraftListPayload>,
): Promise<ContractAttachmentDraftListResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDraftListPayload, ContractAttachmentDraftListResult>(
    "contract-attachment-drafts-list",
    input,
  );
}

export async function fetchContractAttachmentDraftDetail(
  input: FetchPurchaseOrderInput<ContractAttachmentDraftDetailPayload>,
): Promise<ContractAttachmentDraftOutput> {
  return fetchPurchaseOrderJson<ContractAttachmentDraftDetailPayload, ContractAttachmentDraftOutput>(
    "contract-attachment-drafts-detail",
    input,
  );
}

export async function fetchContractAttachmentDraftDelete(
  input: FetchPurchaseOrderInput<ContractAttachmentDraftDeletePayload>,
): Promise<ContractAttachmentDraftDeleteResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDraftDeletePayload, ContractAttachmentDraftDeleteResult>(
    "contract-attachment-drafts-delete",
    input,
  );
}

export async function fetchContractAttachmentBatchDeleteDirectories(
  input: FetchPurchaseOrderInput<ContractAttachmentBatchDeleteDirectoriesPayload>,
): Promise<ContractAttachmentBatchDeleteDirectoriesResult> {
  return fetchPurchaseOrderJson<
    ContractAttachmentBatchDeleteDirectoriesPayload,
    ContractAttachmentBatchDeleteDirectoriesResult
  >("contract-attachment-directories-batch-delete", input);
}

export async function fetchContractAttachmentRefreshLinks(
  input: FetchPurchaseOrderInput<ContractAttachmentRefreshLinksPayload>,
): Promise<ContractAttachmentRefreshLinksResult> {
  return fetchPurchaseOrderJson<ContractAttachmentRefreshLinksPayload, ContractAttachmentRefreshLinksResult>(
    "contract-attachment-links-refresh",
    input,
  );
}

export async function fetchContractAttachmentPurchaseContractNosRefresh(
  input: FetchPurchaseOrderInput<ContractAttachmentPurchaseContractNosRefreshPayload>,
): Promise<ContractAttachmentPurchaseContractNosRefreshResult> {
  return fetchPurchaseOrderJson<
    ContractAttachmentPurchaseContractNosRefreshPayload,
    ContractAttachmentPurchaseContractNosRefreshResult
  >("contract-attachment-purchase-contract-nos-refresh", input);
}

export async function fetchContractAttachmentBatchList(
  input: FetchPurchaseOrderInput<ContractAttachmentBatchListPayload>,
): Promise<ContractAttachmentBatchListResult> {
  return fetchPurchaseOrderJson<ContractAttachmentBatchListPayload, ContractAttachmentBatchListResult>(
    "contract-attachment-batches-list",
    input,
  );
}

export async function fetchContractAttachmentDirectoryPage(
  input: FetchPurchaseOrderInput<ContractAttachmentDirectoryPagePayload>,
): Promise<ContractAttachmentDirectoryPageResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDirectoryPagePayload, ContractAttachmentDirectoryPageResult>(
    "contract-attachment-directory-page",
    input,
  );
}

export async function fetchContractAttachmentBatchUpdate(
  input: FetchPurchaseOrderInput<ContractAttachmentBatchUpdatePayload>,
): Promise<ContractAttachmentBatchOutput> {
  return fetchPurchaseOrderJson<ContractAttachmentBatchUpdatePayload, ContractAttachmentBatchOutput>(
    "contract-attachment-batches-update",
    input,
  );
}

export async function fetchContractAttachmentFileRegenerate(
  input: FetchPurchaseOrderInput<ContractAttachmentRegenerateFilePayload>,
): Promise<ContractAttachmentGenerateResult> {
  return fetchPurchaseOrderJson<ContractAttachmentRegenerateFilePayload, ContractAttachmentGenerateResult>(
    "contract-attachment-file-regenerate",
    input,
  );
}

export async function fetchContractAttachmentFileDelete(
  input: FetchPurchaseOrderInput<ContractAttachmentDeleteFilePayload>,
): Promise<ContractAttachmentDeleteResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDeleteFilePayload, ContractAttachmentDeleteResult>(
    "contract-attachment-file-delete",
    input,
  );
}

export async function fetchContractAttachmentFileDownload(
  input: FetchPurchaseOrderInput<ContractAttachmentDownloadFilePayload>,
): Promise<ContractAttachmentDownloadResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDownloadFilePayload, ContractAttachmentDownloadResult>(
    "contract-attachment-file-download",
    input,
  );
}

export async function fetchContractAttachmentFileDocxDownload(
  input: FetchPurchaseOrderInput<ContractAttachmentDownloadFilePayload>,
): Promise<ContractAttachmentDownloadResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDownloadFilePayload, ContractAttachmentDownloadResult>(
    "contract-attachment-file-docx-download",
    input,
  );
}

export async function fetchContractAttachmentFileSnapshot(
  input: FetchPurchaseOrderInput<ContractAttachmentDownloadFilePayload>,
): Promise<ContractAttachmentFileSnapshotResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDownloadFilePayload, ContractAttachmentFileSnapshotResult>(
    "contract-attachment-file-snapshot",
    input,
  );
}

export async function fetchContractAttachmentFilePdfPreview(
  input: FetchPurchaseOrderInput<ContractAttachmentDownloadFilePayload>,
): Promise<ContractAttachmentPdfPreviewResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDownloadFilePayload, ContractAttachmentPdfPreviewResult>(
    "contract-attachment-file-pdf-preview",
    input,
  );
}

export async function fetchContractAttachmentBatchDownload(
  input: FetchPurchaseOrderInput<ContractAttachmentDownloadBatchPayload>,
): Promise<ContractAttachmentDownloadResult> {
  return fetchPurchaseOrderJson<ContractAttachmentDownloadBatchPayload, ContractAttachmentDownloadResult>(
    "contract-attachment-batch-download",
    input,
  );
}

export function contractAttachmentGeneratedFileDataUrl(file: ContractAttachmentGeneratedFile | null | undefined): string | null {
  if (!file?.content_base64) {
    return null;
  }
  return fileDataUrl(file.mime_type, file.content_base64);
}

export function contractAttachmentFileDownloadName(fileName: string, format: "pdf" | "docx"): string {
  if (format === "docx" && !/\.docx$/i.test(fileName)) {
    return fileName.replace(/\.pdf$/i, "") + ".docx";
  }
  return fileName;
}

export function contractAttachmentFileContentUrl(
  file: Pick<
    ContractAttachmentBatchFileOutput,
    "storage_object_id" | "version_id" | "docx_storage_object_id" | "docx_version_id"
  > & { file_name?: string } | null | undefined,
  apiBaseUrl?: string | null,
  disposition: DurableFileDisposition = "inline",
  format: "pdf" | "docx" = "pdf",
): string | null {
  return durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: format === "docx" ? file?.docx_storage_object_id : file?.storage_object_id,
    versionId: format === "docx" ? file?.docx_version_id : file?.version_id,
    disposition,
    downloadName: disposition === "attachment" && file?.file_name
      ? contractAttachmentFileDownloadName(file.file_name, format)
      : undefined,
  });
}

export function contractAttachmentBatchArchiveContentUrl(
  batch: Pick<ContractAttachmentBatchOutput, "archive_storage_object_id" | "archive_version_id"> | null | undefined,
  apiBaseUrl?: string | null,
  disposition: DurableFileDisposition = "attachment",
): string | null {
  return durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: batch?.archive_storage_object_id,
    versionId: batch?.archive_version_id,
    disposition,
  });
}

export function contractAttachmentDownloadDataUrl(file: ContractAttachmentDownloadResult | null | undefined): string | null {
  return fileDataUrl(file?.mime_type, file?.content_base64);
}

export function contractAttachmentPdfPreviewDataUrl(file: ContractAttachmentPdfPreviewResult | null | undefined): string | null {
  if (!file?.content_base64) {
    return null;
  }
  return fileDataUrl(file.mime_type, file.content_base64);
}

export function splitContractAttachmentDraftByFactory(
  draft: ContractAttachmentFromPurchaseOrderOutput,
  options: { documentNumber: string; batchName?: string | null },
): ContractAttachmentFactoryDraft[] {
  return buildContractAttachmentDirectoryDrafts(draft, options).map(({ draft, batchName }) => ({ draft, batchName }));
}

export function buildContractAttachmentBatchDeleteDirectoriesPayload(
  selections: Array<{
    directory: ContractAttachmentDirectoryDraft;
    draft?: ContractAttachmentDraftOutput | null;
    file?: Pick<ContractAttachmentBatchFileOutput, "file_id"> | null;
  }>,
  options: { requestedByAccountId?: string | null; now?: string | null } = {},
): ContractAttachmentBatchDeleteDirectoriesPayload {
  const fileIds: string[] = [];
  const draftGroupRemovals: ContractAttachmentBatchDeleteDraftGroupRemoval[] = [];
  for (const selection of selections) {
    const fileId = selection.file?.file_id?.trim();
    if (fileId) {
      fileIds.push(fileId);
    }
    const draftId = selection.draft?.draft_id?.trim();
    if (!draftId) {
      continue;
    }
    const groupIds = uniqueText(selection.directory.draft.groups.map((group) => group.group_id));
    if (groupIds.length) {
      draftGroupRemovals.push({ draft_id: draftId, group_ids: groupIds });
    }
  }
  return {
    file_ids: uniqueText(fileIds),
    draft_group_removals: draftGroupRemovals,
    requested_by_account_id: optionalTrim(options.requestedByAccountId),
    now: optionalTrim(options.now),
  };
}

export function buildContractAttachmentDirectoryDrafts(
  draft: ContractAttachmentFromPurchaseOrderOutput,
  options: { documentNumber: string; batchName?: string | null },
): ContractAttachmentDirectoryDraft[] {
  const enteredAt = readSnapshotText(draft.snapshot, "attachment_directory_entered_at");
  if (!draft.groups.length) {
    const supplierName = draft.supplier_name.trim() || "供应商";
    const orderNos = contractAttachmentOrderNos(draft);
    const titleOrderNos = contractAttachmentHeaderOrderNos(draft, orderNos);
    const title = titleOrderNos.length ? `${titleOrderNos.join("/")} 合同附页` : draft.title;
    return [
      {
        directoryKey: directoryKey(supplierName, ""),
        factory: supplierName,
        orderNos,
        purchaseContractNos: contractAttachmentPurchaseContractNosForOrderNos(draft.snapshot, orderNos),
        productCategory: "",
        templateSignature: "",
        hasUncategorizedCategory: false,
        groupCount: 0,
        lineCount: 0,
        enteredAt,
        readdedAt: readSnapshotText(draft.snapshot, "attachment_directory_readded_at"),
        draft: {
          ...draft,
          document_number: options.documentNumber,
          supplier_name: supplierName,
          title,
          snapshot: {
            ...draft.snapshot,
            supplier_name: supplierName,
            document_number: options.documentNumber,
            order_no: orderNos.join("/"),
            order_nos: orderNos,
            title,
          },
        },
        batchName: (options.batchName?.trim() || `${draft.purchase_order_no} ${supplierName}`).trim(),
      },
    ];
  }

  const directories: Array<{
    factory: string;
    productCategory: string;
    templateSignature: string;
    hasUncategorizedCategory: boolean;
    templateValues: ContractAttachmentDirectoryTemplateValues;
    groups: ContractAttachmentProductGroup[];
  }> = [];
  for (const group of draft.groups) {
    const factory = group.factory.trim() || draft.supplier_name.trim() || "供应商";
    const rawCategory = group.product_category.trim();
    const productCategory = rawCategory || UNCATEGORIZED_PRODUCT_CATEGORY;
    const templateValues = contractAttachmentDirectoryTemplateValues(group);
    const directory = directories.find((candidate) =>
      candidate.factory === factory &&
      candidate.productCategory === productCategory &&
      contractAttachmentTemplateValuesAreCompatible(candidate.templateValues, templateValues),
    ) ?? {
      factory,
      productCategory,
      templateSignature: contractAttachmentDirectoryTemplateSignature(templateValues),
      hasUncategorizedCategory: !rawCategory,
      templateValues,
      groups: [],
    };
    if (!directories.includes(directory)) {
      directories.push(directory);
    } else {
      directory.templateValues = mergeContractAttachmentTemplateValues(directory.templateValues, templateValues);
      directory.templateSignature = contractAttachmentDirectoryTemplateSignature(directory.templateValues);
    }
    directory.hasUncategorizedCategory = directory.hasUncategorizedCategory || !rawCategory;
    directory.groups.push(group);
  }
  const orderedDirectories = [...directories].sort((left, right) => {
    const leftSequence = groupsEarliestPiSequence(left.groups);
    const rightSequence = groupsEarliestPiSequence(right.groups);
    if (leftSequence === 1_000_000 && rightSequence === 1_000_000) {
      return 0;
    }
    const sequenceDiff = leftSequence - rightSequence;
    if (sequenceDiff) return sequenceDiff;
    return `${left.factory}::${left.productCategory}`.localeCompare(`${right.factory}::${right.productCategory}`, "zh-Hans-CN");
  });
  return orderedDirectories.map((directory, index) => {
    const multipleDirectories = directories.length > 1;
    const documentNumber = multipleDirectories ? `${options.documentNumber}-${index + 1}` : options.documentNumber;
    const { factory, productCategory, templateSignature, groups } = directory;
    const normalizedGroups = groups.map((group) => applyContractAttachmentDirectoryTemplate(group, directory.templateValues));
    const key = directoryKey(factory, productCategory, templateSignature);
    const supplierName = factory;
    const orderNos = contractAttachmentOrderNos({ ...draft, groups: normalizedGroups });
    const orderNo = orderNos.join("/") || readSnapshotText(draft.snapshot, "order_no") || draft.purchase_order_no;
    const titleOrderNos = contractAttachmentHeaderOrderNos(draft, orderNos);
    const title = titleOrderNos.length ? `${titleOrderNos.join("/")} 合同附页` : draft.title;
    const goodsName = uniqueText(normalizedGroups.map((group) => group.product_name)).join(" / ");
    const directoryTitle = uniqueText([productCategory, goodsName]).join(" ");
    const batchName = multipleDirectories
      ? `${orderNo} ${supplierName} ${directoryTitle}`.trim()
      : (options.batchName?.trim() || `${orderNo} ${supplierName} ${directoryTitle}`).trim();
    return {
      directoryKey: key,
      factory,
      orderNos,
      purchaseContractNos: contractAttachmentPurchaseContractNosForOrderNos(draft.snapshot, orderNos),
      productCategory,
      templateSignature,
      hasUncategorizedCategory: directory.hasUncategorizedCategory,
      groupCount: groups.length,
      lineCount: normalizedGroups.reduce((total, group) => total + group.lines.length, 0),
      enteredAt,
      readdedAt: readSnapshotText(draft.snapshot, "attachment_directory_readded_at"),
      draft: {
        ...draft,
        document_number: documentNumber,
        supplier_name: supplierName,
        goods_name: goodsName,
        groups: normalizedGroups,
        title,
        snapshot: {
          ...draft.snapshot,
          supplier_name: supplierName,
          document_number: documentNumber,
          groups: normalizedGroups.map((group) => group),
          order_no: orderNos.join("/"),
          order_nos: orderNos,
          title,
        },
      },
      batchName,
    };
  });
}

export function sortContractAttachmentDirectoryDrafts(
  directories: ContractAttachmentDirectoryDraft[],
): ContractAttachmentDirectoryDraft[] {
  const groups = new Map<string, ContractAttachmentDirectoryDraft[]>();
  for (const directory of directories) {
    const orderNo = directory.orderNos[0] ?? "";
    groups.set(orderNo, [...(groups.get(orderNo) ?? []), directory]);
  }
  return sortContractAttachmentDirectoryParentGroups(
    [...groups.entries()].map(([orderNo, groupDirectories]) => ({
      orderNo,
      directories: groupDirectories,
    })),
  ).flatMap((group) => [...group.directories].sort(compareContractAttachmentDirectoryChildren));
}

export function sortContractAttachmentDirectoryParentGroups<
  T extends { orderNo: string; directories: ContractAttachmentDirectoryDraft[] },
>(groups: T[]): T[] {
  return [...groups].sort((left, right) => {
    const createdAtDiff =
      contractAttachmentDirectoryEnteredSortValue(right.directories)
      - contractAttachmentDirectoryEnteredSortValue(left.directories);
    if (createdAtDiff) return createdAtDiff;
    return left.orderNo.localeCompare(right.orderNo, "zh-Hans-CN");
  });
}

function compareContractAttachmentDirectoryChildren(
  left: ContractAttachmentDirectoryDraft,
  right: ContractAttachmentDirectoryDraft,
): number {
  const sequenceDiff = directoryEarliestPiSequence(left) - directoryEarliestPiSequence(right);
  if (sequenceDiff) return sequenceDiff;
  const lineIdDiff = compareTextLists(directoryLineIdSortValues(left), directoryLineIdSortValues(right));
  if (lineIdDiff) return lineIdDiff;
  return compareStableText(left.directoryKey, right.directoryKey);
}

function contractAttachmentDirectoryEnteredSortValue(
  directories: ContractAttachmentDirectoryDraft[],
): number {
  const timestamps = directories
    .map((directory) => timestampSortValue(directory.enteredAt || directory.firstLineCreatedAt || ""))
    .filter((value) => value > 0);
  return timestamps.length ? Math.min(...timestamps) : 0;
}

function directoryEarliestPiSequence(directory: ContractAttachmentDirectoryDraft): number {
  const sequences = directory.draft.groups.flatMap((group) =>
    group.lines.map((line) => sourcePiSequenceValue(line.source_pi_sequence)).filter((sequence) => sequence > 0),
  );
  return sequences.length ? Math.min(...sequences) : 1_000_000;
}

function directoryLineIdSortValues(directory: ContractAttachmentDirectoryDraft): string[] {
  return directory.draft.groups
    .flatMap((group) => group.lines.map((line) => String(line.line_id ?? "").trim()))
    .filter(Boolean)
    .sort(compareStableText);
}

function compareTextLists(left: string[], right: string[]): number {
  const length = Math.min(left.length, right.length);
  for (let index = 0; index < length; index += 1) {
    const diff = compareStableText(left[index], right[index]);
    if (diff) return diff;
  }
  return left.length - right.length;
}

function groupsEarliestPiSequence(groups: ContractAttachmentProductGroup[]): number {
  const sequences = groups.flatMap((group) =>
    group.lines.map((line) => sourcePiSequenceValue(line.source_pi_sequence)).filter((sequence) => sequence > 0),
  );
  return sequences.length ? Math.min(...sequences) : 1_000_000;
}

function sourcePiSequenceValue(value: unknown): number {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? Math.max(0, Math.trunc(parsed)) : 0;
}

function timestampSortValue(value: string): number {
  const parsed = new Date(value).getTime();
  return Number.isNaN(parsed) ? 0 : parsed;
}

function compareStableText(left: string, right: string): number {
  return left.localeCompare(right, "zh-Hans-CN", { numeric: true, sensitivity: "base" });
}

function contractAttachmentOrderNos(draft: Pick<ContractAttachmentFromPurchaseOrderOutput, "purchase_order_no" | "groups" | "snapshot">): string[] {
  const lineOrderNos = uniqueText(
    draft.groups.flatMap((group) => group.lines.map((line) => (line.order_no ?? "").trim())),
  );
  if (lineOrderNos.length) {
    return lineOrderNos;
  }
  const snapshotOrderNos = draft.snapshot["order_nos"];
  if (Array.isArray(snapshotOrderNos)) {
    const normalized = uniqueText(snapshotOrderNos.map((value) => String(value ?? "").trim()));
    if (normalized.length) {
      return normalized;
    }
  }
  // 只显示真实 ORDER NO；purchase_order_no 往往是内部草稿号（如 PO-draft-xxx），不应展示给用户，
  // 仅当完全没有 order_no 时才退回它兜底。
  const snapshotOrderNo = readSnapshotText(draft.snapshot, "order_no");
  if (snapshotOrderNo) {
    return uniqueText([snapshotOrderNo]);
  }
  return uniqueText([draft.purchase_order_no]);
}

function contractAttachmentHeaderOrderNos(
  draft: Pick<ContractAttachmentFromPurchaseOrderOutput, "show_purchase_contract_no_in_header" | "snapshot">,
  orderNos: string[],
): string[] {
  if (!draft.show_purchase_contract_no_in_header) {
    return orderNos;
  }
  const mapping = purchaseContractNoByOrderNo(draft.snapshot);
  return orderNos.map((orderNo) => {
    const purchaseContractNo = mapping[orderNo]?.trim();
    return purchaseContractNo ? `${orderNo}(${purchaseContractNo})` : orderNo;
  });
}

function purchaseContractNoByOrderNo(snapshot: Record<string, unknown>): Record<string, string> {
  const rawMapping = snapshot["purchase_contract_no_by_order_no"];
  if (rawMapping && typeof rawMapping === "object" && !Array.isArray(rawMapping)) {
    return Object.fromEntries(
      Object.entries(rawMapping)
        .map(([orderNo, value]) => [orderNo.trim(), String(value ?? "").trim()])
        .filter(([orderNo, value]) => orderNo && value),
    );
  }
  const items = snapshot["items"];
  if (!Array.isArray(items)) {
    return {};
  }
  const entries: Array<[string, string]> = [];
  for (const item of items) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      continue;
    }
    const record = item as Record<string, unknown>;
    const orderNo = String(record.order_no ?? "").trim();
    const purchaseContractNo = String(record.purchase_contract_no ?? "").trim();
    if (orderNo && purchaseContractNo) {
      entries.push([orderNo, purchaseContractNo]);
    }
  }
  return Object.fromEntries(entries);
}

export function contractAttachmentPurchaseContractNosForOrderNos(
  snapshot: Record<string, unknown>,
  orderNos: string[],
): string[] {
  const mapping = purchaseContractNoByOrderNo(snapshot);
  return uniqueText(orderNos.map((orderNo) => mapping[orderNo]?.trim() ?? ""));
}

function directoryKey(factory: string, productCategory: string, templateSignature = ""): string {
  return `${factory.trim() || "供应商"}::${productCategory.trim()}::${templateSignature}`;
}

function contractAttachmentDirectoryTemplateValues(
  group: ContractAttachmentProductGroup,
): ContractAttachmentDirectoryTemplateValues {
  return {
    packingText: normalizeOptionalTemplateText(group.packing_text, DEFAULT_CONTRACT_ATTACHMENT_PACKING_TEXT),
    packingImagePaths: normalizeTemplateList(group.packing_image_paths),
    qualityText: normalizeOptionalTemplateText(group.quality_text, DEFAULT_CONTRACT_ATTACHMENT_QUALITY_TEXT),
    otherRequirements: group.other_requirements
      .filter((requirement) => normalizeTemplateText(requirement.text))
      .map((requirement) => [
        normalizeTemplateText(requirement.text),
        requirement.font_size,
        Boolean(requirement.bold),
        normalizeTemplateText(requirement.alignment),
      ]),
  };
}

function contractAttachmentDirectoryTemplateSignature(values: ContractAttachmentDirectoryTemplateValues): string {
  return JSON.stringify([
    stripSlashAssetReferencesForGrouping(values.packingText),
    stripSlashAssetReferencesForGrouping(values.qualityText),
    values.otherRequirements.map(([text, fontSize, bold, alignment]) => [
      stripSlashAssetReferencesForGrouping(text),
      fontSize,
      bold,
      alignment,
    ]),
  ]);
}

function contractAttachmentTemplateValuesAreCompatible(
  left: ContractAttachmentDirectoryTemplateValues,
  right: ContractAttachmentDirectoryTemplateValues,
): boolean {
  return templateValueCompatible(left.packingText, right.packingText) &&
    templateValueCompatible(left.qualityText, right.qualityText) &&
    templateValueCompatible(left.otherRequirements, right.otherRequirements);
}

function templateValueCompatible(left: unknown, right: unknown): boolean {
  return !templateValuePresent(left) || !templateValuePresent(right) ||
    JSON.stringify(templateValueForGrouping(left)) === JSON.stringify(templateValueForGrouping(right));
}

function mergeContractAttachmentTemplateValues(
  left: ContractAttachmentDirectoryTemplateValues,
  right: ContractAttachmentDirectoryTemplateValues,
): ContractAttachmentDirectoryTemplateValues {
  return {
    packingText: mergeTemplateTextPreferAssetReferences(left.packingText, right.packingText),
    packingImagePaths: uniqueText([...left.packingImagePaths, ...right.packingImagePaths]),
    qualityText: mergeTemplateTextPreferAssetReferences(left.qualityText, right.qualityText),
    otherRequirements: templateValuePresent(left.otherRequirements) ? left.otherRequirements : right.otherRequirements,
  };
}

function applyContractAttachmentDirectoryTemplate(
  group: ContractAttachmentProductGroup,
  values: ContractAttachmentDirectoryTemplateValues,
): ContractAttachmentProductGroup {
  return {
    ...group,
    packing_text: values.packingText || group.packing_text,
    packing_image_paths: values.packingImagePaths.length ? values.packingImagePaths : group.packing_image_paths,
    quality_text: values.qualityText || group.quality_text,
    other_requirements: values.otherRequirements.length
      ? values.otherRequirements.map(([text, font_size, bold, alignment]) => ({ text, font_size, bold, alignment }))
      : group.other_requirements,
  };
}

function normalizeOptionalTemplateText(value: unknown, defaultValue: string): string {
  const text = normalizeTemplateText(value);
  return text === defaultValue ? "" : text;
}

function normalizeTemplateText(value: unknown): string {
  return String(value ?? "").trim();
}

function stripSlashAssetReferencesForGrouping(value: unknown): string {
  return normalizeTemplateText(value).replace(/(^|\s)\/([A-Za-z0-9_\-\u4e00-\u9fff]+)/gm, "$1").trim();
}

function slashAssetReferenceCount(value: unknown): number {
  return Array.from(normalizeTemplateText(value).matchAll(/(^|\s)\/([A-Za-z0-9_\-\u4e00-\u9fff]+)/gm)).length;
}

function templateValueForGrouping(value: unknown): unknown {
  if (typeof value === "string") {
    return stripSlashAssetReferencesForGrouping(value);
  }
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (!Array.isArray(item)) {
        return item;
      }
      return item.map((part, index) => (index === 0 ? stripSlashAssetReferencesForGrouping(part) : part));
    });
  }
  return value;
}

function mergeTemplateTextPreferAssetReferences(left: string, right: string): string {
  if (!templateValuePresent(left)) {
    return right;
  }
  if (!templateValuePresent(right)) {
    return left;
  }
  if (
    stripSlashAssetReferencesForGrouping(left) === stripSlashAssetReferencesForGrouping(right) &&
    slashAssetReferenceCount(right) > slashAssetReferenceCount(left)
  ) {
    return right;
  }
  return left;
}

function normalizeTemplateList(values: unknown[] | null | undefined): string[] {
  return (values ?? []).map((value) => normalizeTemplateText(value)).filter(Boolean);
}

function templateValuePresent(value: unknown): boolean {
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  return Boolean(normalizeTemplateText(value));
}

function readSnapshotText(snapshot: Record<string, unknown>, key: string): string {
  const value = snapshot[key];
  return typeof value === "string" ? value.trim() : "";
}

async function fetchPurchaseOrderJson<TPayload, TResult>(
  kind: PurchaseOrderEndpointKind,
  input: FetchPurchaseOrderInput<TPayload>,
): Promise<TResult> {
  const url = purchaseOrderEndpoint(input.apiBaseUrl, kind);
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
    if (isBusinessRequestAbort(error)) {
      throw error;
    }
    throw new PurchaseOrderApiError(translateSystemError(error instanceof Error ? error.message : "采购订单请求失败"));
  }

  if (!response.ok) {
    throw await purchaseOrderErrorFromResponse(response);
  }

  return (await response.json()) as TResult;
}

async function fetchPurchaseOrderGet<TResult>(
  url: string,
  fetcher?: (url: string, init: RequestInit) => Promise<Response>,
): Promise<TResult> {
  const runFetch = fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));
  let response: Response;
  try {
    response = await runFetch(url, {
      method: "GET",
      headers: { accept: "application/json" },
    });
  } catch (error) {
    if (isBusinessRequestAbort(error)) {
      throw error;
    }
    throw new PurchaseOrderApiError(translateSystemError(error instanceof Error ? error.message : "采购订单请求失败"));
  }
  if (!response.ok) {
    throw await purchaseOrderErrorFromResponse(response);
  }
  return (await response.json()) as TResult;
}

async function fetchPurchaseOrderPatchRequest<TPayload, TResult>(
  url: string,
  payload: TPayload,
  fetcher?: (url: string, init: RequestInit) => Promise<Response>,
): Promise<TResult> {
  const runFetch = fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));
  let response: Response;
  try {
    response = await runFetch(url, {
      method: "PATCH",
      headers: {
        accept: "application/json",
        "content-type": "application/json",
      },
      body: JSON.stringify(payload),
    });
  } catch (error) {
    if (isBusinessRequestAbort(error)) {
      throw error;
    }
    throw new PurchaseOrderApiError(translateSystemError(error instanceof Error ? error.message : "采购明细保存失败"));
  }
  if (!response.ok) {
    throw await purchaseOrderErrorFromResponse(response);
  }
  return (await response.json()) as TResult;
}

async function fetchPurchaseOrderDeleteRequest<TResult>(
  url: string,
  fetcher?: (url: string, init: RequestInit) => Promise<Response>,
): Promise<TResult> {
  const runFetch = fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));
  let response: Response;
  try {
    response = await runFetch(url, {
      method: "DELETE",
      headers: { accept: "application/json" },
    });
  } catch (error) {
    if (isBusinessRequestAbort(error)) {
      throw error;
    }
    throw new PurchaseOrderApiError(translateSystemError(error instanceof Error ? error.message : "采购订单删除失败"));
  }
  if (!response.ok) {
    throw await purchaseOrderErrorFromResponse(response);
  }
  return (await response.json()) as TResult;
}

function parseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch (error) {
    throw new PurchaseOrderApiError(`JSON 格式不正确：${error instanceof Error ? error.message : "解析失败"}`);
  }
}

function parseJsonArray(value: string, label: string): unknown[] {
  const parsed = parseJson(value || "[]");
  if (!Array.isArray(parsed)) {
    throw new PurchaseOrderApiError(`${label} 必须是数组`);
  }
  return parsed;
}

function ensureRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new PurchaseOrderApiError(`${label} 必须是对象`);
  }
  return value as Record<string, unknown>;
}

function requiredTrim(value: string | null | undefined, label: string): string {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) {
    throw new PurchaseOrderApiError(`${label}不能为空`);
  }
  return trimmed;
}

function optionalTrim(value: string | null | undefined): string | null {
  const trimmed = value?.trim() ?? "";
  return trimmed || null;
}

function uniqueText(values: string[]): string[] {
  const seen = new Set<string>();
  return values
    .map((value) => value.trim())
    .filter((value) => {
      if (!value || seen.has(value)) {
        return false;
      }
      seen.add(value);
      return true;
    });
}

async function purchaseOrderErrorFromResponse(response: Response): Promise<PurchaseOrderApiError> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return new PurchaseOrderApiError(normalizePurchaseOrderErrorMessage(payload.detail), response.status);
    }
    if (Array.isArray(payload.detail)) {
      return new PurchaseOrderApiError("采购订单数据校验失败", response.status);
    }
  } catch {
    // Fall through to status-based message when the backend did not return JSON.
  }

  return new PurchaseOrderApiError(translateSystemError(`Request failed with ${response.status}`), response.status);
}

function normalizePurchaseOrderErrorMessage(message: string): string {
  const normalized = message.trim().toLowerCase();
  if (normalized === "purchase order number already exists") {
    return "采购订单号已存在，请修改采购订单号后重新保存。";
  }
  return message;
}
import { resolveApiBaseUrl } from "./apiBase.ts";
