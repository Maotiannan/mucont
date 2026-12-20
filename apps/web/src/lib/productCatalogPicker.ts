import type {
  FetchProductCatalogPageInput,
  ProductCatalogEntry,
  ProductCatalogListItem,
  ProductCatalogSearchScope,
  ProductCatalogSort,
} from "./products.ts";

export type ProductCatalogPickerRequestInput = {
  query: string;
  category?: string | null;
  customerKey?: string | null;
  pageSize?: number | null;
  cursor?: string | null;
  sort?: ProductCatalogSort | null;
  searchScope?: ProductCatalogSearchScope | null;
};

export type ProductCatalogPickerRequest = Pick<
  FetchProductCatalogPageInput,
  "query" | "category" | "customerKey" | "limit" | "cursor" | "sort" | "searchScope"
>;

export type ManualAllocationDraftPatch = {
  product_id: string;
  item_no: string;
  product_name: string;
  english_name: string;
  english_specification: string;
  english_packing: string;
  chinese_name: string;
  chinese_specification: string;
  chinese_packing: string;
  product_category: string;
  factory: string;
  unit: string;
  purchase_unit_price: string;
  sales_unit_price: string;
  outer_capacity: string;
  outer_gross_weight: string;
  outer_net_weight: string;
  outer_volume: string;
};

export function normalizeProductPickerQuery(query: string): string {
  return query.trim().replace(/\s+/g, " ");
}

export function buildProductCatalogPickerRequest({
  query,
  category,
  customerKey,
  pageSize,
  cursor,
  sort,
  searchScope,
}: ProductCatalogPickerRequestInput): ProductCatalogPickerRequest | null {
  const normalizedQuery = normalizeProductPickerQuery(query);
  if (!normalizedQuery) {
    return null;
  }
  const normalizedCategory = category?.trim();
  const normalizedCustomerKey = customerKey?.trim();
  return {
    query: normalizedQuery,
    category: normalizedCategory && normalizedCategory !== "all" ? normalizedCategory : null,
    customerKey: normalizedCustomerKey || null,
    limit: pageSize ?? 10,
    cursor: cursor?.trim() || null,
    sort: sort ?? null,
    searchScope: searchScope ?? null,
  };
}

export function productToManualAllocationDraftPatch(
  product: ProductCatalogListItem | ProductCatalogEntry,
): ManualAllocationDraftPatch {
  const englishName = product.display_name || "";
  return {
    product_id: product.product_id,
    item_no: product.item_no,
    product_name: englishName,
    english_name: englishName,
    english_specification: product.english_specification || "",
    english_packing: product.english_packing || "",
    chinese_name: product.chinese_name || "",
    chinese_specification: product.chinese_specification || "",
    chinese_packing: product.chinese_packing || "",
    product_category: product.category || product.product_type || "未分类",
    factory: product.default_factory || "",
    unit: product.unit || product.purchase_unit || product.english_unit || "",
    purchase_unit_price: product.default_purchase_unit_price || "",
    sales_unit_price: product.customer_quote_unit_price || product.default_quote_unit_price || "",
    outer_capacity: product.outer_capacity || "",
    outer_gross_weight: product.outer_gross_weight || "",
    outer_net_weight: product.outer_net_weight || "",
    outer_volume: product.outer_volume || "",
  };
}
