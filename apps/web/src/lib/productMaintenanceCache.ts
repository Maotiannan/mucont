import { businessQueryCache, businessQueryKey } from "./businessQueryCache.ts";
import {
  fetchProductMaintenanceDetail,
  resolveProductApiBaseUrl,
  type FetchProductMaintenanceDetailInput,
  type ProductMaintenanceDetail,
} from "./products.ts";

const PRODUCT_MAINTENANCE_CACHE_TTL_MS = 5 * 60_000;
const inFlightDetailRequests = new Map<string, Promise<ProductMaintenanceDetail>>();
const detailCacheRevisions = new Map<string, number>();

export function productMaintenanceDetailCacheKey(
  apiBaseUrl: string | null | undefined,
  productId: string,
  customerKey?: string | null,
): string {
  return businessQueryKey([
    "products",
    "detail",
    productId.trim(),
    resolveProductApiBaseUrl(apiBaseUrl),
    customerKey?.trim() || null,
  ]);
}

export function getCachedProductMaintenanceDetail(
  apiBaseUrl: string | null | undefined,
  productId: string,
  customerKey?: string | null,
): ProductMaintenanceDetail | undefined {
  return businessQueryCache.get<ProductMaintenanceDetail>(
    productMaintenanceDetailCacheKey(apiBaseUrl, productId, customerKey),
  );
}

export function setCachedProductMaintenanceDetail(
  apiBaseUrl: string | null | undefined,
  productId: string,
  detail: ProductMaintenanceDetail,
  customerKey?: string | null,
): void {
  const cacheKey = productMaintenanceDetailCacheKey(apiBaseUrl, productId, customerKey);
  detailCacheRevisions.set(cacheKey, (detailCacheRevisions.get(cacheKey) ?? 0) + 1);
  writeProductMaintenanceDetailCache(cacheKey, detail);
}

export function loadProductMaintenanceDetail(
  input: FetchProductMaintenanceDetailInput,
): Promise<ProductMaintenanceDetail> {
  const cached = getCachedProductMaintenanceDetail(input.apiBaseUrl, input.productId, input.customerKey);
  return cached ? Promise.resolve(cached) : requestProductMaintenanceDetail(input);
}

export function refreshProductMaintenanceDetail(
  input: FetchProductMaintenanceDetailInput,
): Promise<ProductMaintenanceDetail> {
  return requestProductMaintenanceDetail(input);
}

export function prefetchProductMaintenanceDetail(
  input: FetchProductMaintenanceDetailInput,
): Promise<ProductMaintenanceDetail> {
  return loadProductMaintenanceDetail(input);
}

/** External product writes invalidate cached and in-flight maintenance reads. */
export function invalidateProductMaintenanceDetails(): void {
  const keys = new Set([...detailCacheRevisions.keys(), ...inFlightDetailRequests.keys()]);
  for (const key of keys) detailCacheRevisions.set(key, (detailCacheRevisions.get(key) ?? 0) + 1);
  inFlightDetailRequests.clear();
  businessQueryCache.invalidate(["products", "detail"]);
}

function requestProductMaintenanceDetail(
  input: FetchProductMaintenanceDetailInput,
): Promise<ProductMaintenanceDetail> {
  const cacheKey = productMaintenanceDetailCacheKey(input.apiBaseUrl, input.productId, input.customerKey);
  const inFlight = inFlightDetailRequests.get(cacheKey);
  if (inFlight) {
    return inFlight;
  }
  const requestRevision = detailCacheRevisions.get(cacheKey) ?? 0;
  const request = fetchProductMaintenanceDetail(input)
    .then((detail) => {
      if ((detailCacheRevisions.get(cacheKey) ?? 0) === requestRevision) {
        writeProductMaintenanceDetailCache(cacheKey, detail);
      }
      return detail;
    })
    .finally(() => {
      if (inFlightDetailRequests.get(cacheKey) === request) {
        inFlightDetailRequests.delete(cacheKey);
      }
    });
  inFlightDetailRequests.set(cacheKey, request);
  return request;
}

function writeProductMaintenanceDetailCache(cacheKey: string, detail: ProductMaintenanceDetail): void {
  businessQueryCache.set(cacheKey, detail, { ttlMs: PRODUCT_MAINTENANCE_CACHE_TTL_MS });
}
