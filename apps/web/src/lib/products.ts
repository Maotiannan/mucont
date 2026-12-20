export type ProductEndpointKind =
  | "catalog"
  | "catalog-page"
  | "catalog-summary"
  | "catalog-categories"
  | "business-defaults"
  | "create"
  | "copy"
  | "delete"
  | "delete-preview"
  | "delete-execute"
  | "maintenance"
  | "attachment-customizations"
  | "attachment-customization-delete"
  | "category-attachment-default"
  | "category-display-preference"
  | "transaction-history"
  | "attachment-asset-upload"
  | "attachment-asset-upload-binary"
  | "contract-graphic-assets"
  | "contract-graphic-asset-delete"
  | "contract-graphic-asset-upsert";

export type ProductCatalogEntry = {
  product_id: string;
  item_no: string;
  product_type: string;
  display_name: string;
  chinese_name?: string | null;
  display_specification?: string | null;
  english_specification?: string | null;
  chinese_specification?: string | null;
  customer_item_no?: string | null;
  customer_short_name?: string | null;
  material?: string | null;
  packing?: string | null;
  chinese_packing?: string | null;
  unit?: string | null;
  carton_unit?: string | null;
  outer_capacity?: string;
  outer_length?: string;
  outer_width?: string;
  outer_height?: string;
  outer_volume?: string;
  outer_gross_weight?: string;
  outer_net_weight?: string;
  photos?: string[];
  photo_urls?: string[];
  category?: string | null;
  default_factory?: string | null;
  default_purchase_unit_price?: string | null;
  purchase_unit?: string | null;
  english_unit?: string | null;
  purchase_currency?: string | null;
  default_quote_unit_price?: string | null;
  customer_quote_unit_price?: string | null;
  customer_quote_currency?: string | null;
  english_packing?: string | null;
  pending_english_packing?: string | null;
  english_packing_confirmed?: boolean;
  moq_remark?: string | null;
  maintenance_status?: ProductMaintenanceStatus;
  maintenance_complete?: boolean;
  maintenance_note?: string | null;
  attachment_default_side_mark_text?: string | null;
  attachment_default_mark_image_path?: string | null;
  has_customer_attachment_defaults?: boolean;
  pi_large_image_override?: boolean | null;
  pi_large_image_effective?: boolean;
  is_active: boolean;
};

export type ProductCatalogPage = {
  query: string | null;
  category?: string | null;
  maintenance_filter?: ProductMaintenanceFilter | null;
  limit: number;
  offset: number;
  total: number;
  products: ProductCatalogEntry[];
};

export type ProductCatalogListItem = ProductCatalogEntry & {
  photos?: string[];
  photo_urls?: string[];
};

export type ProductCatalogSummary = {
  total: number;
  maintenance_counts: Record<string, number>;
  category_counts: Record<string, number>;
  exception_count: number;
};

export type ProductCatalogCursorPage = {
  items: ProductCatalogListItem[];
  nextCursor: string | null;
  hasMore: boolean;
  summary: ProductCatalogSummary;
};

export type ProductCatalogCategories = {
  categories: string[];
};

export type ProductBusinessDefaultsPayload = {
  display_name?: string | null;
  display_specification?: string | null;
  english_specification?: string | null;
  chinese_name?: string | null;
  chinese_specification?: string | null;
  chinese_packing?: string | null;
  material?: string | null;
  packing?: string | null;
  outer_capacity?: string | null;
  outer_length?: string | null;
  outer_width?: string | null;
  outer_height?: string | null;
  outer_volume?: string | null;
  outer_gross_weight?: string | null;
  outer_net_weight?: string | null;
  category?: string | null;
  default_factory?: string | null;
  default_purchase_unit_price?: string | null;
  purchase_unit?: string | null;
  english_unit?: string | null;
  purchase_currency?: string | null;
  default_quote_unit_price?: string | null;
  english_packing?: string | null;
  english_packing_confirmed?: boolean | null;
  moq_remark?: string | null;
  pi_large_image_override?: boolean | null;
};

export type ProductMaintenanceStatus = "draft" | "approved";
export type ProductMaintenanceFilter =
  | "all"
  | "needs_maintenance"
  | "draft"
  | "approved"
  | "missing_category"
  | "missing_factory"
  | "missing_chinese_fields"
  | "missing_attachment_defaults"
  | "customized";

export type ProductAttachmentDefaultPayload = {
  customer_key?: string | null;
  override_fields?: string[];
  delivery_place?: string | null;
  color_quantity_note?: string | null;
  show_color_quantity_note: boolean;
  product_image_paths: string[];
  packing_text?: string | null;
  packing_image_paths: string[];
  quality_text?: string | null;
  product_requirements: Array<Record<string, unknown>>;
  other_requirements: Array<Record<string, unknown>>;
  mark_image_path?: string | null;
  side_mark_image_path?: string | null;
  side_mark_text?: string | null;
  durable_file_refs?: DurableFileReference[];
};

export type ProductCategoryAttachmentDefaultPayload = {
  category: string;
  delivery_place?: string | null;
  color_quantity_note?: string | null;
  show_color_quantity_note: boolean;
  packing_text?: string | null;
  packing_image_paths: string[];
  quality_text?: string | null;
  other_requirements: Array<Record<string, unknown>>;
  side_mark_text?: string | null;
  side_mark_image_path?: string | null;
  show_purchase_contract_no_in_header: boolean;
  updated_by_account_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  durable_file_refs?: DurableFileReference[];
};

export type ProductCategoryDisplayPreference = {
  category: string;
  pi_large_image_default: boolean;
  updated_by_account_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
};

export type ProductMaintenanceReviewPayload = {
  maintenance_status: ProductMaintenanceStatus;
  maintenance_note?: string | null;
  maintenance_reviewed_by_account_id?: string | null;
};

export type ProductMaintenancePayload = {
  item_no?: string | null;
  business_defaults: ProductBusinessDefaultsPayload;
  attachment_defaults: ProductAttachmentDefaultPayload;
  review: ProductMaintenanceReviewPayload;
  bulk_target_product_ids?: string[];
  updated_at?: string | null;
};

export type ProductCopyResult = {
  source_product_id: string | null;
  new_product_id: string;
  message: string;
  product: ProductCatalogEntry;
};

export type ProductDeleteResult = {
  product_id: string;
  is_active: boolean;
  message: string;
};

export type ProductDeleteImpact = {
  product_id: string;
  item_no: string;
  pi_line_count: number;
  purchase_line_count: number;
  attachment_file_count: number;
  worklist_row_count: number;
  downstream_row_count: number;
  historical_photo_count: number;
};

export type ProductDeletePreview = {
  impacts: ProductDeleteImpact[];
};

export type ProductDeleteExecuteResult = {
  deleted_product_ids: string[];
  released_item_nos: string[];
  retained_photo_count: number;
};

export type ProductMaintenanceDetail = {
  product: {
    product_id: string;
    item_no: string;
    product_type: string;
    source_record_id: string;
    english_name: string;
    chinese_name?: string | null;
    customer_item_no?: string | null;
    customer_short_name?: string | null;
    is_active: boolean;
    photos: string[];
    photo_urls: string[];
  };
  business_defaults: ProductBusinessDefaultsPayload;
  attachment_defaults: ProductAttachmentDefaultPayload;
  effective_attachment_defaults: Record<string, unknown>;
  attachment_field_sources: Record<
    string,
    { source?: string | null; source_id?: string | null; source_updated_at?: string | null }
  >;
  category_attachment_default: ProductCategoryAttachmentDefaultPayload;
  pi_large_image_override?: boolean | null;
  pi_large_image_effective: boolean;
  review: ProductMaintenanceReviewPayload & {
    maintenance_updated_at?: string | null;
    maintenance_reviewed_at?: string | null;
  };
};

export type FetchProductInput = {
  apiBaseUrl?: string | null;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export type ProductCatalogSort = "pi_usage" | "pi_orders" | "created_desc";
export type ProductCatalogSearchScope = "picker_visible";

export type FetchProductCatalogInput = FetchProductInput & {
  query?: string | null;
  category?: string | null;
  customerKey?: string | null;
  maintenanceFilter?: ProductMaintenanceFilter | null;
  limit?: number;
  offset?: number;
};

export type FetchProductCatalogPageInput = Omit<FetchProductCatalogInput, "offset"> & {
  cursor?: string | null;
  sort?: ProductCatalogSort | null;
  searchScope?: ProductCatalogSearchScope | null;
};

export type FetchProductCatalogSummaryInput = Omit<FetchProductCatalogInput, "limit" | "offset">;

export type FetchProductBusinessDefaultsInput = FetchProductInput & {
  productId: string;
  payload: ProductBusinessDefaultsPayload;
};

export type FetchProductCopyInput = FetchProductInput & {
  productId: string;
};

export type FetchProductCreateInput = FetchProductInput;

export type FetchProductDeleteInput = FetchProductInput & {
  productId: string;
};

export type FetchProductDeleteBatchInput = FetchProductInput & {
  productIds: string[];
  requestedByAccountId?: string | null;
};

export type FetchProductMaintenanceDetailInput = FetchProductInput & {
  productId: string;
  customerKey?: string | null;
};

export type FetchProductCategoryInput = FetchProductInput & {
  category: string;
};

export type ProductAttachmentCustomizationSummary = {
  product_id: string;
  customer_key: string;
  customized_fields: string[];
  updated_at: string;
};

export type ProductAttachmentCustomizationListResult = {
  product_id: string;
  customizations: ProductAttachmentCustomizationSummary[];
};

export type ProductAttachmentCustomizationDeleteResult = {
  product_id: string;
  customer_key: string;
  deleted: boolean;
};

export type FetchProductAttachmentCustomizationsInput = FetchProductInput & {
  productId: string;
};

export type FetchProductAttachmentCustomizationDeleteInput = FetchProductInput & {
  productId: string;
  customerKey: string;
};

export type ProductTransactionRow = {
  order_no: string;
  factory: string;
  unit_price: string;
  purchase_unit_price: string;
  unit: string;
  specification: string;
  english_packing: string;
  order_quantity: string;
};

export type ProductTransactionHistory = {
  sales: ProductTransactionRow[];
  purchases: ProductTransactionRow[];
};

export type FetchProductTransactionHistoryInput = FetchProductInput & {
  productId: string;
};

export type FetchProductMaintenanceUpdateInput = FetchProductInput & {
  productId: string;
  payload: ProductMaintenancePayload;
};

export type ProductAttachmentAssetUploadPayload = {
  product_id: string;
  file_name: string;
  content_base64: string;
  content_type: string;
  kind?: string;
};

export type ProductAttachmentAssetUploadResult = {
  storage_path: string;
  file_name: string;
  file_size: number;
  file_hash: string;
  asset_url: string;
  thumbnail_url?: string;
};

export type ProductAttachmentUploadXhr = {
  abort: () => void;
  withCredentials: boolean;
  onabort: ((event?: unknown) => void) | null;
  onerror: ((event?: unknown) => void) | null;
  onload: ((event?: unknown) => void) | null;
  open: (method: string, url: string, async?: boolean) => void;
  responseText: string;
  send: (body: XMLHttpRequestBodyInit | Document | null) => void;
  setRequestHeader: (name: string, value: string) => void;
  status: number;
  statusText: string;
  upload: {
    onprogress: ((event: { lengthComputable: boolean; loaded: number; total: number }) => void) | null;
  };
};

export type ProductAttachmentAssetBinaryUploadInput = {
  apiBaseUrl?: string | null;
  file: File;
  productId: string;
  kind?: string;
  onProgress?: (percentage: number) => void;
  requestId?: string;
  signal?: AbortSignal;
  xhrFactory?: () => ProductAttachmentUploadXhr;
};

export type ContractGraphicAssetType = "产品图" | "商标图" | "标签图" | "纸盒图" | "其它图";

export type ContractGraphicAssetVersion = {
  version_id: string;
  version_no: number;
  file_name: string;
  content_type: string;
  original_storage_path: string;
  preview_storage_path: string;
  file_size: number;
  file_hash: string;
  conversion_status: "converted" | "placeholder" | string;
  created_at: string;
  preview_url: string;
};

export type ContractGraphicAsset = {
  share_count?: number | null;
  shared_read_only?: boolean;
  asset_id: string;
  reference_name: string;
  display_name: string;
  asset_type: ContractGraphicAssetType;
  categories: string[];
  product_ids: string[];
  item_nos: string[];
  customer_keys: string[];
  is_active: boolean;
  notes?: string | null;
  match_level?: string | null;
  created_at: string;
  updated_at: string;
  active_version?: ContractGraphicAssetVersion | null;
  conversion_status: string;
};

export type ContractGraphicAssetListResult = {
  assets: ContractGraphicAsset[];
};

export type FetchContractGraphicAssetsInput = FetchProductInput & {
  query?: string | null;
  customerKey?: string | null;
  productId?: string | null;
  itemNo?: string | null;
  category?: string | null;
  module?: "packing" | "quality" | "other" | "side_mark" | "color_quantity" | string | null;
};

export type ContractGraphicAssetUpsertPayload = {
  asset_id?: string | null;
  reference_name: string;
  display_name?: string | null;
  asset_type: ContractGraphicAssetType;
  categories: string[];
  product_ids?: string[];
  item_nos?: string[];
  customer_keys?: string[];
  is_active?: boolean;
  notes?: string | null;
  file_name?: string | null;
  content_base64?: string | null;
  content_type?: string | null;
  durable_file_ref?: DurableFileReference | null;
};

export type FetchContractGraphicAssetUpsertInput = FetchProductInput & {
  payload: ContractGraphicAssetUpsertPayload;
};

export type ContractGraphicAssetDeleteResult = {
  asset_id: string;
  is_active: boolean;
  message: string;
};

export type FetchContractGraphicAssetDeleteInput = FetchProductInput & {
  assetId: string;
};

export type ContractAttachmentTemplateResult = {
  template_id: string;
  scope: string;
  product_id?: string | null;
  category: string;
  customer_key?: string | null;
  customer_exclusive: boolean;
  delivery_place?: string | null;
  color_quantity_note?: string | null;
  show_color_quantity_note: boolean;
  packing_text?: string | null;
  quality_text?: string | null;
  other_requirements_text?: string | null;
  side_mark_text?: string | null;
  is_active: boolean;
  updated_at: string;
};

export function graphicAssetProductBindingCount(
  asset: Pick<ContractGraphicAsset, "product_ids" | "item_nos">,
): number {
  const productIdCount = Array.from(new Set(asset.product_ids.map((value) => value.trim()).filter(Boolean))).length;
  const itemNoCount = Array.from(new Set(asset.item_nos.map((value) => value.trim()).filter(Boolean))).length;
  return Math.max(productIdCount, itemNoCount);
}

export class ProductApiError extends Error {
  readonly status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "ProductApiError";
    this.status = status;
  }
}

export function productEndpoint(
  apiBaseUrl: string | null | undefined,
  kind: ProductEndpointKind,
  options?: {
    productId?: string | null;
    query?: string | null;
    category?: string | null;
    customerKey?: string | null;
    maintenanceFilter?: ProductMaintenanceFilter | null;
    sort?: ProductCatalogSort | null;
    searchScope?: ProductCatalogSearchScope | null;
    limit?: number;
    offset?: number;
    cursor?: string | null;
    assetId?: string | null;
  },
): string {
  const baseUrl = resolveProductApiBaseUrl(apiBaseUrl);
  if (kind === "catalog" || kind === "catalog-page" || kind === "catalog-summary") {
    const params = new URLSearchParams();
    const query = options?.query?.trim();
    if (query) {
      params.set("query", query);
    }
    const customerKey = options?.customerKey?.trim();
    if (customerKey) {
      params.set("customer_key", customerKey);
    }
    const category = options?.category?.trim();
    if (category && category !== "all") {
      params.set("category", category);
    }
    const maintenanceFilter = options?.maintenanceFilter?.trim();
    if (maintenanceFilter && maintenanceFilter !== "all") {
      params.set("maintenance_filter", maintenanceFilter);
    }
    const sort = options?.sort?.trim();
    if (kind === "catalog-page" && sort) {
      params.set("sort", sort);
    }
    const searchScope = options?.searchScope?.trim();
    if (kind === "catalog-page" && searchScope) {
      params.set("search_scope", searchScope);
    }
    if (kind !== "catalog-summary" && options?.limit !== undefined) {
      params.set("limit", String(normalizeLimit(options.limit)));
    }
    if (kind === "catalog" && options?.offset !== undefined) {
      params.set("offset", String(normalizeOffset(options.offset)));
    }
    if (kind === "catalog-page" && options?.cursor?.trim()) {
      params.set("cursor", options.cursor.trim());
    }
    const queryString = params.toString();
    const path =
      kind === "catalog-page"
        ? "/products/catalog/page"
        : kind === "catalog-summary"
          ? "/products/catalog/summary"
          : "/products/catalog";
    return `${baseUrl}${path}${queryString ? `?${queryString}` : ""}`;
  }
  if (kind === "catalog-categories") {
    return `${baseUrl}/products/catalog/categories`;
  }
  if (kind === "business-defaults") {
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/business-defaults`;
  }
  if (kind === "create") {
    return `${baseUrl}/products/new`;
  }
  if (kind === "copy") {
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/copy`;
  }
  if (kind === "delete") {
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}`;
  }
  if (kind === "delete-preview") {
    return `${baseUrl}/products/delete/preview`;
  }
  if (kind === "delete-execute") {
    return `${baseUrl}/products/delete/execute`;
  }
  if (kind === "maintenance") {
    const params = new URLSearchParams();
    const customerKey = options?.customerKey?.trim();
    if (customerKey) {
      params.set("customer_key", customerKey);
    }
    const queryString = params.toString();
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/maintenance${queryString ? `?${queryString}` : ""}`;
  }
  if (kind === "attachment-customizations") {
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/attachment-customizations`;
  }
  if (kind === "attachment-customization-delete") {
    const params = new URLSearchParams();
    params.set("customer_key", requiredText(options?.customerKey ?? "", "customer key"));
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/attachment-customizations?${params.toString()}`;
  }
  if (kind === "category-attachment-default") {
    return `${baseUrl}/products/contract-attachment-category-defaults/${encodeURIComponent(requiredText(options?.category ?? "", "category"))}`;
  }
  if (kind === "category-display-preference") {
    return `${baseUrl}/products/category-display-preferences/${encodeURIComponent(requiredText(options?.category ?? "", "category"))}`;
  }
  if (kind === "transaction-history") {
    return `${baseUrl}/products/${requiredText(options?.productId ?? "", "product id")}/transaction-history`;
  }
  if (kind === "attachment-asset-upload-binary") {
    return `${baseUrl}/products/attachment-assets/upload-binary`;
  }
  if (kind === "contract-graphic-assets") {
    const params = new URLSearchParams();
    const query = options?.query?.trim();
    if (query) {
      params.set("query", query);
    }
    return `${baseUrl}/products/contract-graphic-assets${params.toString() ? `?${params.toString()}` : ""}`;
  }
  if (kind === "contract-graphic-asset-upsert") {
    return `${baseUrl}/products/contract-graphic-assets/upsert`;
  }
  if (kind === "contract-graphic-asset-delete") {
    return `${baseUrl}/products/contract-graphic-assets/${requiredText(options?.assetId ?? "", "asset id")}`;
  }
  return `${baseUrl}/products/attachment-assets/upload`;
}

export function resolveProductApiBaseUrl(value?: string | null): string {
  return resolveApiBaseUrl(value);
}

export function nextProductInVisibleQueue(
  products: ProductCatalogEntry[],
  currentProductId?: string | null,
): ProductCatalogEntry | null {
  if (products.length === 0) {
    return null;
  }
  const currentIndex = products.findIndex((product) => product.product_id === currentProductId);
  if (currentIndex === -1) {
    return products[0] ?? null;
  }
  return products[currentIndex + 1] ?? null;
}

export async function fetchProductCatalog(input: FetchProductCatalogInput): Promise<ProductCatalogPage> {
  return fetchProductJson<ProductCatalogPage>({
    url: productEndpoint(input.apiBaseUrl, "catalog", {
      query: input.query,
      category: input.category,
      customerKey: input.customerKey,
      maintenanceFilter: input.maintenanceFilter,
      limit: input.limit ?? 50,
      offset: input.offset ?? 0,
    }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductCatalogPage(input: FetchProductCatalogPageInput): Promise<ProductCatalogCursorPage> {
  return fetchProductJson<ProductCatalogCursorPage>({
    url: productEndpoint(input.apiBaseUrl, "catalog-page", {
      query: input.query,
      category: input.category,
      customerKey: input.customerKey,
      maintenanceFilter: input.maintenanceFilter,
      limit: input.limit ?? 50,
      cursor: input.cursor,
      sort: input.sort,
      searchScope: input.searchScope,
    }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductCatalogSummary(input: FetchProductCatalogSummaryInput): Promise<ProductCatalogSummary> {
  return fetchProductJson<ProductCatalogSummary>({
    url: productEndpoint(input.apiBaseUrl, "catalog-summary", {
      query: input.query,
      category: input.category,
      customerKey: input.customerKey,
      maintenanceFilter: input.maintenanceFilter,
    }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductCatalogCategories(input: {
  apiBaseUrl?: string | null;
  fetcher?: typeof fetch;
}): Promise<ProductCatalogCategories> {
  return fetchProductJson<ProductCatalogCategories>({
    url: productEndpoint(input.apiBaseUrl, "catalog-categories"),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductBusinessDefaultsUpdate(
  input: FetchProductBusinessDefaultsInput,
): Promise<ProductCatalogEntry> {
  return fetchProductJson<ProductCatalogEntry>({
    url: productEndpoint(input.apiBaseUrl, "business-defaults", { productId: input.productId }),
    method: "PUT",
    body: input.payload,
    fetcher: input.fetcher,
  });
}

export async function fetchProductCopy(input: FetchProductCopyInput): Promise<ProductCopyResult> {
  return fetchProductJson<ProductCopyResult>({
    url: productEndpoint(input.apiBaseUrl, "copy", { productId: input.productId }),
    method: "POST",
    fetcher: input.fetcher,
  });
}

export async function fetchProductCreate(input: FetchProductCreateInput): Promise<ProductCopyResult> {
  return fetchProductJson<ProductCopyResult>({
    url: productEndpoint(input.apiBaseUrl, "create"),
    method: "POST",
    fetcher: input.fetcher,
  });
}

export async function fetchProductDelete(input: FetchProductDeleteInput): Promise<ProductDeleteResult> {
  return fetchProductJson<ProductDeleteResult>({
    url: productEndpoint(input.apiBaseUrl, "delete", { productId: input.productId }),
    method: "DELETE",
    fetcher: input.fetcher,
  });
}

export async function fetchProductDeletePreview(
  input: FetchProductDeleteBatchInput,
): Promise<ProductDeletePreview> {
  return fetchProductJson<ProductDeletePreview>({
    url: productEndpoint(input.apiBaseUrl, "delete-preview"),
    method: "POST",
    body: { product_ids: normalizedProductIds(input.productIds) },
    fetcher: input.fetcher,
  });
}

export async function fetchProductDeleteExecute(
  input: FetchProductDeleteBatchInput,
): Promise<ProductDeleteExecuteResult> {
  return fetchProductJson<ProductDeleteExecuteResult>({
    url: productEndpoint(input.apiBaseUrl, "delete-execute"),
    method: "POST",
    body: {
      product_ids: normalizedProductIds(input.productIds),
      requested_by_account_id: optionalText(input.requestedByAccountId),
    },
    fetcher: input.fetcher,
  });
}

export function formatProductDeletePreview(preview: ProductDeletePreview): string {
  const impactLines = preview.impacts.map(
    (impact) =>
      `- ${impact.item_no || "未填写货号"}：PI ${impact.pi_line_count} 行，` +
      `采购明细 ${impact.purchase_line_count} 行，合同附页 ${impact.attachment_file_count} 个，` +
      `配货清单 ${impact.worklist_row_count} 行，后续记录 ${impact.downstream_row_count} 条，` +
      `历史图片 ${impact.historical_photo_count} 张`,
  );
  return [
    `即将彻底删除 ${preview.impacts.length} 个产品并释放货号：`,
    ...impactLines,
    "",
    "删除后：",
    "- 历史图片和已有业务数据会保留，但不再连接产品库。",
    "- 未完成的 PI 和采购明细需要删除后重新导入。",
    "- 已进入合同附页及后续流程的数据可继续使用现有快照，缺少的实际出货信息需要手动补充。",
    "",
    "此操作不能直接撤销，是否继续？",
  ].join("\n");
}

export async function fetchProductMaintenanceDetail(
  input: FetchProductMaintenanceDetailInput,
): Promise<ProductMaintenanceDetail> {
  return fetchProductJson<ProductMaintenanceDetail>({
    url: productEndpoint(input.apiBaseUrl, "maintenance", {
      productId: input.productId,
      customerKey: input.customerKey,
    }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductCategoryAttachmentDefault(
  input: FetchProductCategoryInput,
): Promise<ProductCategoryAttachmentDefaultPayload> {
  return fetchProductJson<ProductCategoryAttachmentDefaultPayload>({
    url: productEndpoint(input.apiBaseUrl, "category-attachment-default", { category: input.category }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function saveProductCategoryAttachmentDefault(
  input: FetchProductCategoryInput & { payload: ProductCategoryAttachmentDefaultPayload },
): Promise<ProductCategoryAttachmentDefaultPayload> {
  const { category: _category, created_at: _createdAt, ...payload } = input.payload;
  return fetchProductJson<ProductCategoryAttachmentDefaultPayload>({
    url: productEndpoint(input.apiBaseUrl, "category-attachment-default", { category: input.category }),
    method: "PUT",
    body: { ...payload, updated_at: new Date().toISOString() },
    fetcher: input.fetcher,
  });
}

export async function fetchProductCategoryDisplayPreference(
  input: FetchProductCategoryInput,
): Promise<ProductCategoryDisplayPreference> {
  return fetchProductJson<ProductCategoryDisplayPreference>({
    url: productEndpoint(input.apiBaseUrl, "category-display-preference", { category: input.category }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function saveProductCategoryDisplayPreference(
  input: FetchProductCategoryInput & { piLargeImageDefault: boolean },
): Promise<ProductCategoryDisplayPreference> {
  return fetchProductJson<ProductCategoryDisplayPreference>({
    url: productEndpoint(input.apiBaseUrl, "category-display-preference", { category: input.category }),
    method: "PUT",
    body: {
      pi_large_image_default: input.piLargeImageDefault,
      updated_at: new Date().toISOString(),
    },
    fetcher: input.fetcher,
  });
}

export async function fetchProductAttachmentCustomizations(
  input: FetchProductAttachmentCustomizationsInput,
): Promise<ProductAttachmentCustomizationListResult> {
  return fetchProductJson<ProductAttachmentCustomizationListResult>({
    url: productEndpoint(input.apiBaseUrl, "attachment-customizations", { productId: input.productId }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductAttachmentCustomizationDelete(
  input: FetchProductAttachmentCustomizationDeleteInput,
): Promise<ProductAttachmentCustomizationDeleteResult> {
  return fetchProductJson<ProductAttachmentCustomizationDeleteResult>({
    url: productEndpoint(input.apiBaseUrl, "attachment-customization-delete", {
      productId: input.productId,
      customerKey: input.customerKey,
    }),
    method: "DELETE",
    fetcher: input.fetcher,
  });
}

export async function fetchProductTransactionHistory(
  input: FetchProductTransactionHistoryInput,
): Promise<ProductTransactionHistory> {
  return fetchProductJson<ProductTransactionHistory>({
    url: productEndpoint(input.apiBaseUrl, "transaction-history", {
      productId: input.productId,
    }),
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function fetchProductMaintenanceUpdate(
  input: FetchProductMaintenanceUpdateInput,
): Promise<ProductMaintenanceDetail> {
  return fetchProductJson<ProductMaintenanceDetail>({
    url: productEndpoint(input.apiBaseUrl, "maintenance", { productId: input.productId }),
    method: "PUT",
    body: input.payload,
    fetcher: input.fetcher,
  });
}

export async function fetchProductAttachmentAssetUpload(
  input: FetchProductInput & { payload: ProductAttachmentAssetUploadPayload },
): Promise<ProductAttachmentAssetUploadResult> {
  return fetchProductJson<ProductAttachmentAssetUploadResult>({
    url: productEndpoint(input.apiBaseUrl, "attachment-asset-upload"),
    method: "POST",
    body: input.payload,
    fetcher: input.fetcher,
  });
}

export function uploadProductAttachmentAssetBinary(
  input: ProductAttachmentAssetBinaryUploadInput,
): Promise<ProductAttachmentAssetUploadResult> {
  const productId = input.productId.trim();
  if (!productId) {
    return Promise.reject(new ProductApiError("product id is required"));
  }
  if (input.signal?.aborted) {
    return Promise.reject(new DOMException("图片上传已取消", "AbortError"));
  }
  const xhr = input.xhrFactory?.() ?? new XMLHttpRequest();
  const formData = new FormData();
  formData.append("file", input.file);
  formData.append("product_id", productId);
  formData.append("kind", input.kind?.trim() || "attachment");

  return new Promise<ProductAttachmentAssetUploadResult>((resolve, reject) => {
    let settled = false;
    let lastProgress = -1;
    const abortUpload = () => xhr.abort();
    const cleanup = () => input.signal?.removeEventListener("abort", abortUpload);
    const finish = (callback: () => void) => {
      if (settled) {
        return;
      }
      settled = true;
      cleanup();
      callback();
    };

    xhr.upload.onprogress = (event: { lengthComputable: boolean; loaded: number; total: number }) => {
      if (!event.lengthComputable || event.total <= 0) {
        return;
      }
      const progress = Math.max(0, Math.min(100, Math.round((event.loaded / event.total) * 100)));
      if (progress !== lastProgress) {
        lastProgress = progress;
        input.onProgress?.(progress);
      }
    };
    xhr.onerror = () => finish(() => reject(new ProductApiError("无法连接后端服务，请稍后重试")));
    xhr.onabort = () => finish(() => reject(new DOMException("图片上传已取消", "AbortError")));
    xhr.onload = () => {
      let payload: unknown = null;
      try {
        payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch {
        payload = null;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        finish(() => reject(new ProductApiError(readErrorMessage(payload, xhr.statusText), xhr.status)));
        return;
      }
      finish(() => resolve(payload as ProductAttachmentAssetUploadResult));
    };
    input.signal?.addEventListener("abort", abortUpload, { once: true });
    xhr.withCredentials = true;
    xhr.open("POST", productEndpoint(input.apiBaseUrl, "attachment-asset-upload-binary"), true);
    if (input.requestId?.trim()) {
      xhr.setRequestHeader("X-Request-ID", input.requestId.trim());
    }
    xhr.send(formData);
  });
}

export async function fetchContractGraphicAssets(
  input: FetchContractGraphicAssetsInput,
): Promise<ContractGraphicAssetListResult> {
  const baseUrl = resolveProductApiBaseUrl(input.apiBaseUrl);
  const params = new URLSearchParams();
  if (input.query?.trim()) {
    params.set("query", input.query.trim());
  }
  if (input.customerKey?.trim()) {
    params.set("customer_key", input.customerKey.trim());
  }
  if (input.productId?.trim()) {
    params.set("product_id", input.productId.trim());
  }
  if (input.itemNo?.trim()) {
    params.set("item_no", input.itemNo.trim());
  }
  if (input.category?.trim()) {
    params.set("category", input.category.trim());
  }
  if (input.module?.trim()) {
    params.set("module", input.module.trim());
  }
  return fetchProductJson<ContractGraphicAssetListResult>({
    url: `${baseUrl}/products/contract-graphic-assets${params.toString() ? `?${params.toString()}` : ""}`,
    method: "GET",
    fetcher: input.fetcher,
  });
}

export const CONTRACT_GRAPHICS_CHANGED_EVENT = "mu-contract:graphics-changed";
export type ContractGraphicCandidateModule = "packing" | "quality" | "other" | "side_mark";
export type ContractGraphicCandidateReference = { asset_id: string; match_level: string };
export type ContractGraphicCandidateBatch = {
  assets: Record<string, ContractGraphicAsset>;
  contexts: Record<string, Record<ContractGraphicCandidateModule, ContractGraphicCandidateReference[]>>;
  globals: Partial<Record<ContractGraphicCandidateModule, { all: ContractGraphicCandidateReference[]; otherGlobal: ContractGraphicCandidateReference[] }>>;
};
export function fetchContractGraphicCandidateBatch(input: {
  apiBaseUrl: string; signal?: AbortSignal;
  payload: { contexts: Array<{ key: string; customer_key: string; product_id: string; item_no: string; category: string }>;
    modules: ContractGraphicCandidateModule[]; include_globals: boolean };
}): Promise<ContractGraphicCandidateBatch> {
  return fetchProductJson({ url: `${resolveProductApiBaseUrl(input.apiBaseUrl)}/products/contract-graphic-assets/candidates`,
    method: "POST", body: input.payload, signal: input.signal });
}

function notifyContractGraphicsChanged() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CONTRACT_GRAPHICS_CHANGED_EVENT));
}

export async function fetchContractGraphicAssetUpsert(
  input: FetchContractGraphicAssetUpsertInput,
): Promise<ContractGraphicAsset> {
  const result = await fetchProductJson<ContractGraphicAsset>({
    url: productEndpoint(input.apiBaseUrl, "contract-graphic-asset-upsert"),
    method: "POST",
    body: input.payload,
    fetcher: input.fetcher,
  });
  notifyContractGraphicsChanged();
  return result;
}

export async function fetchContractGraphicAssetDelete(
  input: FetchContractGraphicAssetDeleteInput,
): Promise<ContractGraphicAssetDeleteResult> {
  const result = await fetchProductJson<ContractGraphicAssetDeleteResult>({
    url: productEndpoint(input.apiBaseUrl, "contract-graphic-asset-delete", { assetId: input.assetId }),
    method: "DELETE",
    fetcher: input.fetcher,
  });
  notifyContractGraphicsChanged();
  return result;
}

async function fetchProductJson<T>(input: {
  signal?: AbortSignal;
  url: string;
  method: "DELETE" | "GET" | "POST" | "PUT";
  body?: unknown;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<T> {
  const fetcher = input.fetcher ?? apiRequest;
  const response = await fetcher(input.url, {
    signal: input.signal,
    method: input.method,
    headers: input.body === undefined ? undefined : { "content-type": "application/json" },
    body: input.body === undefined ? undefined : JSON.stringify(input.body),
  });
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ProductApiError(readErrorMessage(payload, response.statusText), response.status);
  }
  return payload as T;
}

function readErrorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail)) {
      return detail
        .map((entry) => {
          if (entry && typeof entry === "object" && "msg" in entry) {
            return String((entry as { msg: unknown }).msg);
          }
          return JSON.stringify(entry);
        })
        .join("; ");
    }
  }
  return fallback || "Product API request failed";
}

function requiredText(value: string, fieldName: string): string {
  const normalized = value.trim();
  if (!normalized) {
    throw new ProductApiError(`${fieldName} is required`);
  }
  return normalized;
}

function normalizedProductIds(productIds: string[]): string[] {
  const normalized = Array.from(new Set(productIds.map((productId) => productId.trim()).filter(Boolean)));
  if (!normalized.length) {
    throw new ProductApiError("请选择要删除的产品");
  }
  return normalized;
}

function optionalText(value: string | null | undefined): string | null {
  const normalized = value?.trim() ?? "";
  return normalized || null;
}

function normalizeLimit(value: number): number {
  if (!Number.isFinite(value)) {
    return 50;
  }
  return Math.min(100, Math.max(1, Math.trunc(value)));
}

function normalizeOffset(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }
  return Math.max(0, Math.trunc(value));
}
import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
import type { DurableFileReference } from "./durableFileUpload.ts";
