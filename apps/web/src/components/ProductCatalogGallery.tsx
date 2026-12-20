"use client";

import { memo, type ReactNode, useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowDownWideNarrow, ChevronDown, ChevronUp, Settings } from "lucide-react";

import { GallerySkeletonCards } from "@/components/BusinessSkeleton";
import { StorageAwareImage, useBusinessNotice } from "@/components/page";
import { apiRequest } from "@/lib/apiRequest";
import { normalizeProductThumbnailSource } from "@/lib/businessImageSources";
import type { BusinessListUrlState } from "@/lib/businessWorkflow";
import { normalizeProductPickerQuery } from "@/lib/productCatalogPicker";
import {
  businessQueryCache,
  businessQueryKey,
  createAbortableBusinessRequest,
} from "@/lib/businessQueryCache";
import {
  ProductApiError,
  fetchProductCatalogCategories,
  fetchProductCatalogPage,
  fetchProductCatalogSummary,
  resolveProductApiBaseUrl,
} from "@/lib/products";
import type {
  ProductCatalogCursorPage,
  ProductCatalogEntry,
  ProductCatalogListItem,
  ProductCatalogSort,
  ProductCatalogSummary,
  ProductMaintenanceFilter,
} from "@/lib/products";

const pageSizeOptions = [10, 20, 50];
const sortStorageKey = "mu-contract.product-catalog-sort.v1";
const sortOptions = [
  { value: "created_desc", label: "创建时间近→远" },
  { value: "pi_orders", label: "下单次数多→少" },
] as const;
const maintenanceFilterOptions: Array<{ value: ProductMaintenanceFilter; label: string }> = [
  { value: "all", label: "所有产品" },
  { value: "needs_maintenance", label: "待维护产品" },
  { value: "customized", label: "客制化" },
];

type ProductCatalogGalleryProps = {
  apiBaseUrl: string;
  autoLoad?: boolean;
  customerKey?: string | null;
  catalogSort?: ProductCatalogSort | null;
  listState?: BusinessListUrlState;
  selectedIds?: string[];
  selectable?: boolean;
  showCategoryFilter?: boolean;
  showMaintenanceFilters?: boolean;
  reloadSignal?: number;
  inlinePager?: boolean;
  collapsible?: boolean;
  pagerTrailingAction?: ReactNode;
  scrollContainerRef?: (element: HTMLElement | null) => void;
  onCatalogStateChange?: (state: ProductCatalogVisibleState) => void;
  onListStateChange?: (patch: Partial<BusinessListUrlState>) => void;
  onSelectionChange?: (products: ProductCatalogEntry[]) => void;
  onEditProduct?: (product: ProductCatalogEntry) => void;
  onPrefetchProduct?: (product: ProductCatalogEntry) => void;
};

export type ProductCatalogVisibleState = {
  products: ProductCatalogEntry[];
  categoryFilter: string;
  maintenanceFilter: ProductMaintenanceFilter;
  query: string;
  offset: number;
  pageSize: number;
  total: number;
};

export function ProductCatalogGallery({
  apiBaseUrl,
  autoLoad = true,
  customerKey,
  catalogSort = null,
  listState,
  selectedIds,
  selectable = false,
  showCategoryFilter = false,
  showMaintenanceFilters = false,
  reloadSignal = 0,
  inlinePager = false,
  collapsible = false,
  pagerTrailingAction,
  scrollContainerRef,
  onCatalogStateChange,
  onListStateChange,
  onSelectionChange,
  onEditProduct,
  onPrefetchProduct,
}: ProductCatalogGalleryProps) {
  const [query, setQuery] = useState(listState?.query ?? "");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [categoryOptions, setCategoryOptions] = useState<string[]>([]);
  const [selectedSort, setSelectedSort] = useState<ProductCatalogSort>(
    catalogSort === "pi_usage" ? "pi_orders" : catalogSort ?? "created_desc",
  );
  const [sortReady, setSortReady] = useState(false);
  const [maintenanceFilter, setMaintenanceFilter] = useState<ProductMaintenanceFilter>(() =>
    maintenanceFilterFromStatuses(listState?.statuses),
  );
  const [pageIndex, setPageIndex] = useState(Math.max(0, (listState?.page ?? 1) - 1));
  const [pageCursors, setPageCursors] = useState<Array<string | null>>([null]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [pageSize, setPageSize] = useState(50);
  const [products, setProducts] = useState<ProductCatalogEntry[]>([]);
  const [selectedProducts, setSelectedProducts] = useState<ProductCatalogEntry[]>([]);
  const selectionRef = useRef(selectedProducts);
  useEffect(() => { selectionRef.current = selectedProducts; }, [selectedProducts]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("等待读取产品");
  const [error, setError] = useState<string | null>(null);
  useBusinessNotice({ error });
  const [catalogCollapsed, setCatalogCollapsed] = useState(false);
  const [mobilePickerOpen, setMobilePickerOpen] = useState(false);
  const gridRef = useRef<HTMLDivElement>(null);
  const submittedQuery = useRef(query);
  const loadRunRef = useRef(0);
  const hasLoadedProductsRef = useRef(false);
  const requestScope = useId();
  const offset = pageIndex * pageSize;

  const normalizedApiBaseUrl = useMemo(() => resolveProductApiBaseUrl(apiBaseUrl), [apiBaseUrl]);
  const selectedIdSet = useMemo(() => new Set([...(selectedIds ?? []), ...selectedProducts.map(row => row.product_id)]), [selectedIds, selectedProducts]);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(sortStorageKey);
      if (stored === "created_desc" || stored === "pi_orders") setSelectedSort(stored);
    } catch {
      // Storage can be disabled; sorting remains available for this session.
    }
    setSortReady(true);
  }, []);

  useEffect(() => {
    if (!mobilePickerOpen) {
      return;
    }
    document.body.classList.add("mobileProductPickerOpen");
    return () => document.body.classList.remove("mobileProductPickerOpen");
  }, [mobilePickerOpen]);

  useEffect(() => {
    if (!showCategoryFilter) {
      setCategoryOptions([]);
      return;
    }
    const cacheKey = businessQueryKey(["products", "categories", normalizedApiBaseUrl]);
    const cached = businessQueryCache.get<string[]>(cacheKey);
    if (cached) {
      setCategoryOptions(cached);
    }
    let cancelled = false;
    fetchProductCatalogCategories({ apiBaseUrl: normalizedApiBaseUrl })
      .then((result) => {
        if (!cancelled) {
          businessQueryCache.set(cacheKey, result.categories, { ttlMs: 10 * 60_000 });
          setCategoryOptions(result.categories);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCategoryOptions([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [normalizedApiBaseUrl, showCategoryFilter, reloadSignal]);

  useEffect(() => {
    if (!sortReady) return;
    if (!autoLoad) {
      if (hasLoadedProductsRef.current) {
        void loadProducts();
        return;
      }
      loadRunRef.current += 1;
      setProducts([]);
      setTotal(0);
      setPageIndex(0);
      setPageCursors([null]);
      setNextCursor(null);
      setHasMore(false);
      setStatus("输入关键词后按回车或点击读取");
      onCatalogStateChange?.({
        products: [],
        categoryFilter: showCategoryFilter ? categoryFilter : "all",
        maintenanceFilter: showMaintenanceFilters ? maintenanceFilter : "all",
        query,
        offset: 0,
        pageSize,
        total: 0,
      });
      return;
    }
    void restoreProductCatalogPage();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [normalizedApiBaseUrl, customerKey, catalogSort, reloadSignal, sortReady]);

  useEffect(() => {
    if (selectedIds && selectedIds.length === 0) {
      setSelectedProducts([]);
    }
  }, [selectedIds]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === "visible" && hasLoadedProductsRef.current && !loading) {
        void loadProducts({ nextQuery: submittedQuery.current });
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  });

  useEffect(() => () => { loadRunRef.current += 1; }, []);

  async function loadProducts(options?: {
    nextPageIndex?: number;
    nextCursor?: string | null;
    nextQuery?: string;
    nextCategoryFilter?: string;
    nextMaintenanceFilter?: ProductMaintenanceFilter;
    nextPageSize?: number;
    nextSort?: ProductCatalogSort;
    resetCursorHistory?: boolean;
  }): Promise<ProductCatalogCursorPage | null> {
    const runId = loadRunRef.current + 1;
    loadRunRef.current = runId;
    const isStale = () => runId !== loadRunRef.current;
    const targetPageIndex = options?.nextPageIndex ?? pageIndex;
    const targetCursor =
      options && "nextCursor" in options
        ? options.nextCursor ?? null
        : pageCursors[targetPageIndex] ?? null;
    const nextQuery = options?.nextQuery ?? query;
    const nextCategoryFilter = options?.nextCategoryFilter ?? categoryFilter;
    const nextMaintenanceFilter = options?.nextMaintenanceFilter ?? maintenanceFilter;
    const nextPageSize = options?.nextPageSize ?? pageSize;
    const nextSort = options?.nextSort ?? selectedSort;
    const normalizedQuery = normalizeProductPickerQuery(nextQuery);
    const filters = {
      query: normalizedQuery || null,
      category: showCategoryFilter ? nextCategoryFilter : "all",
      customerKey: customerKey?.trim() || null,
      maintenanceFilter: showMaintenanceFilters ? nextMaintenanceFilter : "all",
    };
    const summaryCacheKey = businessQueryKey([
      "products",
      "summary",
      normalizedApiBaseUrl,
      filters,
    ]);
    setError(null);
    setLoading(true);
    setStatus("正在读取产品");
    try {
      const cachedSummary = businessQueryCache.get<ProductCatalogSummary>(summaryCacheKey);
      const summaryPromise: Promise<ProductCatalogSummary | null> = (
        cachedSummary
          ? Promise.resolve(cachedSummary)
          : createAbortableBusinessRequest(
              businessQueryKey(["products", "summary-request", requestScope]),
              (signal) =>
                fetchProductCatalogSummary({
                  apiBaseUrl: normalizedApiBaseUrl,
                  ...filters,
                  fetcher: (url, init) => apiRequest(url, { ...init, signal }),
                }),
            )
      ).catch(() => null);
      // Never reuse a prior page as proof of an active photo binding. The
      // category/summary caches and the browser's immutable image cache are independent.
      const response = await createAbortableBusinessRequest(
        businessQueryKey(["products", "catalog-request", requestScope]),
        (signal) => fetchProductCatalogPage({
          apiBaseUrl: normalizedApiBaseUrl, ...filters, limit: nextPageSize,
          cursor: targetCursor, sort: nextSort,
          fetcher: (url, init) => apiRequest(url, { ...init, signal, cache: "no-store" }),
        }),
      );
      if (isStale()) return null;
      submittedQuery.current = nextQuery;
      const visibleProducts = response.items.map(productCatalogListItemToEntry);
      const provisionalSummary = cachedSummary ?? response.summary;
      const targetOffset = targetPageIndex * nextPageSize;
      hasLoadedProductsRef.current = true;
      setProducts(visibleProducts);
      if (selectionRef.current.length) {
        const byId = new Map(visibleProducts.map(product => [product.product_id, product]));
        const refreshed = selectionRef.current.map(product => byId.get(product.product_id) ?? product);
        setSelectedProducts(refreshed);
        onSelectionChange?.(refreshed);
      }
      setTotal(provisionalSummary.total);
      setPageIndex(targetPageIndex);
      setNextCursor(response.nextCursor);
      setHasMore(response.hasMore);
      setPageCursors((current) => {
        const next = options?.resetCursorHistory ? [null] : [...current];
        next[targetPageIndex] = targetCursor;
        return next.slice(0, targetPageIndex + 1);
      });
      onCatalogStateChange?.({
        products: visibleProducts,
        categoryFilter: showCategoryFilter ? nextCategoryFilter : "all",
        maintenanceFilter: showMaintenanceFilters ? nextMaintenanceFilter : "all",
        query: normalizedQuery,
        offset: targetOffset,
        pageSize: nextPageSize,
        total: provisionalSummary.total,
      });
      setStatus(pageStatusText(targetPageIndex, nextPageSize, provisionalSummary.total));
      void summaryPromise
        .then((summary) => {
          if (!summary) {
            return;
          }
          if (isStale()) return;
          businessQueryCache.set(summaryCacheKey, summary);
          setTotal(summary.total);
          setStatus(pageStatusText(targetPageIndex, nextPageSize, summary.total));
        });
      return response;
    } catch (caught) {
      if (isStale()) {
        return null;
      }
      setProducts([]);
      setTotal(0);
      onCatalogStateChange?.({
        products: [],
        categoryFilter: showCategoryFilter ? nextCategoryFilter : "all",
        maintenanceFilter: showMaintenanceFilters ? nextMaintenanceFilter : "all",
        query: nextQuery,
        offset: 0,
        pageSize: nextPageSize,
        total: 0,
      });
      setError(errorMessage(caught));
      setStatus("产品读取失败");
      return null;
    } finally {
      if (!isStale()) {
        setLoading(false);
      }
    }
  }

  async function restoreProductCatalogPage() {
    const targetPage = Math.max(1, listState?.page ?? 1);
    let cursor: string | null = null;
    let reachedPage = 0;
    for (let targetPageIndex = 0; targetPageIndex < targetPage; targetPageIndex += 1) {
      const response = await loadProducts({
        nextPageIndex: targetPageIndex,
        nextCursor: cursor,
        resetCursorHistory: targetPageIndex === 0,
      });
      if (!response) {
        break;
      }
      reachedPage = targetPageIndex + 1;
      if (reachedPage >= targetPage || !response.nextCursor) {
        break;
      }
      cursor = response.nextCursor;
    }
    if (reachedPage && reachedPage !== targetPage) {
      onListStateChange?.({ page: reachedPage });
    }
  }

  function runSearch() {
    onListStateChange?.({
      query: normalizeProductPickerQuery(query),
      statuses: maintenanceFilter === "all" ? [] : [maintenanceFilter],
      page: 1,
    });
    void loadProducts({ nextPageIndex: 0, nextCursor: null, resetCursorHistory: true });
  }

  function changeSort(nextSort: ProductCatalogSort) {
    setSelectedSort(nextSort);
    try {
      window.localStorage.setItem(sortStorageKey, nextSort);
    } catch {
      // Persistence is optional; it must not block the catalog request.
    }
    onListStateChange?.({ page: 1 });
    void loadProducts({ nextSort, nextPageIndex: 0, nextCursor: null, resetCursorHistory: true });
  }

  function movePage(direction: "prev" | "next") {
    if (direction === "next") {
      if (!nextCursor) {
        return;
      }
      onListStateChange?.({ page: pageIndex + 2 });
      void loadProducts({ nextPageIndex: pageIndex + 1, nextCursor });
      return;
    }
    const previousPageIndex = Math.max(0, pageIndex - 1);
    onListStateChange?.({ page: previousPageIndex + 1 });
    void loadProducts({
      nextPageIndex: previousPageIndex,
      nextCursor: pageCursors[previousPageIndex] ?? null,
    });
  }

  function toggleProduct(product: ProductCatalogEntry, checked: boolean) {
    const nextRows = checked
      ? selectedProducts.some((row) => row.product_id === product.product_id)
        ? selectedProducts
        : [...selectedProducts, product]
      : selectedProducts.filter((row) => row.product_id !== product.product_id);
    setSelectedProducts(nextRows);
    onSelectionChange?.(nextRows);
  }

  // Keep the focused product in view as folding changes the number of columns.
  useEffect(() => {
    const grid = gridRef.current;
    if (!grid || typeof ResizeObserver === "undefined") return;
    let width = grid.clientWidth;
    const observer = new ResizeObserver(() => {
      if (!grid.clientWidth || grid.clientWidth === width) return;
      width = grid.clientWidth;
      const card = grid.querySelector(".productGalleryCard:focus-within");
      if (card) card.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    observer.observe(grid);
    return () => observer.disconnect();
  }, [catalogCollapsed]);

  useEffect(() => {
    if (!collapsible) return;
    const narrow = window.matchMedia("(max-width: 760px)");
    const adapt = () => {
      if (!narrow.matches) setMobilePickerOpen(false);
      else if (gridRef.current?.parentElement?.contains(document.activeElement)) setMobilePickerOpen(true);
    };
    narrow.addEventListener("change", adapt);
    return () => narrow.removeEventListener("change", adapt);
  }, [collapsible]);

  if (collapsible && catalogCollapsed) {
    return (
      <section
        aria-label="产品展览"
        className="productGallery productGalleryCollapsed"
        ref={scrollContainerRef}
      >
        <button
          aria-expanded="false"
          aria-label="展开产品浏览"
          className="secondaryButton productGalleryCollapseButton"
          title="展开产品浏览"
          type="button"
          onClick={() => {
            setCatalogCollapsed(false);
            setMobilePickerOpen(window.matchMedia("(max-width: 760px)").matches);
          }}
        >
          <ChevronDown aria-hidden="true" size={16} />
        </button>
      </section>
    );
  }

  const pagerControls = (
    <div className="productGalleryPagerControls">
      <select
        aria-label="每页产品数"
        disabled={loading}
        value={pageSize}
        onChange={(event) => {
          const nextPageSize = Number(event.target.value);
          setPageSize(nextPageSize);
          onListStateChange?.({ page: 1 });
          void loadProducts({
            nextPageIndex: 0,
            nextCursor: null,
            nextPageSize,
            resetCursorHistory: true,
          });
        }}
      >
        {pageSizeOptions.map((option) => (
          <option key={option} value={option}>
            每页 {option}
          </option>
        ))}
      </select>
      <button className="secondaryButton" disabled={loading || pageIndex <= 0} type="button" onClick={() => movePage("prev")}>
        上一页
      </button>
      <button
        className="secondaryButton"
        disabled={loading || !hasMore}
        type="button"
        onClick={() => movePage("next")}
      >
        下一页
      </button>
      {pagerTrailingAction ? (
        <div className="productGalleryPagerTrailingAction">{pagerTrailingAction}</div>
      ) : null}
    </div>
  );

  return (
    <>
      {collapsible ? (
        <button
          aria-expanded={mobilePickerOpen}
          aria-label="浏览产品"
          className="secondaryButton productGalleryMobileLauncher"
          type="button"
          onClick={() => setMobilePickerOpen(true)}
        >
          浏览产品{selectedProducts.length ? `（已选 ${selectedProducts.length}）` : ""}
        </button>
      ) : null}
      <section
        aria-label="产品展览"
        aria-modal={collapsible && mobilePickerOpen ? "true" : undefined}
        className={collapsible
          ? (mobilePickerOpen ? "productGallery productGalleryMobilePickerOpen" : "productGallery productGalleryMobilePicker")
          : "productGallery productLibrary"}
        ref={scrollContainerRef}
        role={collapsible && mobilePickerOpen ? "dialog" : undefined}
      >
      <div className={showCategoryFilter ? "productGalleryToolbar hasCategoryFilter" : "productGalleryToolbar"}>
        <button className="secondaryButton" disabled={loading} type="button" onClick={runSearch}>
          {loading ? "读取中" : query.trim() ? "搜索" : "读取全部"}
        </button>
        {collapsible ? (
          <button
            aria-expanded="true"
            aria-label={mobilePickerOpen ? "关闭产品浏览" : "收起产品浏览"}
            className="secondaryButton productGalleryCollapseButton"
            title={mobilePickerOpen ? "关闭产品浏览" : "收起产品浏览"}
            type="button"
            onClick={() => {
              setMobilePickerOpen(false);
              setCatalogCollapsed(true);
            }}
          >
            <ChevronUp aria-hidden="true" size={16} />
          </button>
        ) : null}
        {showCategoryFilter ? (
          <select
            aria-label="品类筛选"
            disabled={loading}
            value={categoryFilter}
            onChange={(event) => {
              const nextValue = event.target.value;
              setCategoryFilter(nextValue);
              onListStateChange?.({ page: 1 });
              void loadProducts({
                nextPageIndex: 0,
                nextCursor: null,
                nextCategoryFilter: nextValue,
                resetCursorHistory: true,
              });
            }}
          >
            <option value="all">全部品类</option>
            <option value="未分类">未分类</option>
            {categoryOptions
              .filter((category) => category && category !== "未分类")
              .map((category) => (
                <option key={category} value={category}>
                  {category}
                </option>
            ))}
          </select>
        ) : null}
        <input
          aria-label="产品搜索"
          disabled={loading}
          placeholder="搜索品名、货号、规格、客户、类型"
          value={query}
          onChange={(event) => {
            const nextQuery = event.target.value;
            setQuery(nextQuery);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              runSearch();
            }
          }}
        />
        <div className="productGalleryFilterControls">
          {showMaintenanceFilters ? (
            <select
              aria-label="维护筛选"
              disabled={loading}
              value={maintenanceFilter}
              onChange={(event) => {
                const nextValue = event.target.value as ProductMaintenanceFilter;
                setMaintenanceFilter(nextValue);
                onListStateChange?.({ statuses: nextValue === "all" ? [] : [nextValue], page: 1 });
                void loadProducts({
                  nextPageIndex: 0,
                  nextCursor: null,
                  nextMaintenanceFilter: nextValue,
                  resetCursorHistory: true,
                });
              }}
            >
              {maintenanceFilterOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          ) : null}
          <label
            className="productCatalogSortControl"
            title={`产品排序：${sortOptions.find((option) => option.value === selectedSort)?.label ?? "下单次数多→少"}`}
          >
            <ArrowDownWideNarrow aria-hidden="true" size={18} />
            <select
              aria-label="产品排序"
              disabled={loading || !sortReady}
              value={selectedSort}
              onChange={(event) => changeSort(event.target.value as ProductCatalogSort)}
            >
              {sortOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>
        {inlinePager ? <div className="productGalleryToolbarPager">{pagerControls}</div> : null}
      </div>
      {error ? <p className="errorLine">{error}</p> : null}
      <div className="productGalleryGrid" aria-busy={loading} ref={gridRef}>
          {loading && !products.length ? <GallerySkeletonCards cards={Math.min(pageSize, 10)} /> : null}
          {products.map((product) => {
            const selected = selectedIdSet.has(product.product_id);
            return (
              <article className="productGalleryCard" key={product.product_id}>
                <div className="productGalleryImage">
                  {selectable ? (
                    <label className="productGallerySelect">
                      <input
                        aria-label={`选择 ${product.item_no}`}
                        checked={selected}
                        disabled={loading}
                        type="checkbox"
                        onChange={(event) => toggleProduct(product, event.target.checked)}
                      />
                    </label>
                  ) : null}
                  <CatalogThumbnail source={product.photo_urls?.[0] ?? product.photos?.[0] ?? ""} name={product.display_name} apiBaseUrl={normalizedApiBaseUrl} />
                  <span
                    aria-label={product.maintenance_complete ? "维护完成" : "维护中"}
                    className={`productMaintenanceBadge ${product.maintenance_complete ? "approved" : "draft"}`}
                    role="img"
                    title={product.maintenance_complete ? "维护完成" : "维护中"}
                  />
                </div>
                <div className="productGalleryBody">
                  <div className="productGalleryTitle">
                    <strong>{product.display_name || "-"}</strong>
                    {onEditProduct ? (
                      <button
                        aria-label={`维护 ${product.item_no}`}
                        className="iconButton"
                        title="维护产品"
                        type="button"
                        onClick={() => onEditProduct(product)}
                        onFocus={() => onPrefetchProduct?.(product)}
                        onMouseEnter={() => onPrefetchProduct?.(product)}
                      >
                        <Settings aria-hidden="true" size={16} />
                      </button>
                    ) : null}
                  </div>
                  <p>{product.chinese_specification || "-"}</p>
                  <small>{product.item_no}</small>
                </div>
              </article>
            );
          })}
      </div>
      {!inlinePager ? (
        <div className="productGalleryPager">
          <span className="productCatalogMeta">
            {hasLoadedProductsRef.current
              ? `第 ${pageIndex + 1}/${Math.max(1, Math.ceil(total / pageSize))} 页 · 显示 ${products.length}/${total}`
              : status}
          </span>
          {pagerControls}
        </div>
      ) : null}
      </section>
    </>
  );
}

function pageStatusText(pageIndex: number, pageSize: number, total: number): string {
  return total ? `${pageIndex + 1} / ${Math.max(1, Math.ceil(total / pageSize))}` : "0 / 0";
}

function maintenanceFilterFromStatuses(statuses: string[] | undefined): ProductMaintenanceFilter {
  const status = statuses?.find((value) => maintenanceFilterOptions.some((option) => option.value === value));
  return (status as ProductMaintenanceFilter | undefined) ?? "all";
}

function productCatalogListItemToEntry(item: ProductCatalogListItem): ProductCatalogEntry {
  return {
    ...item,
    photos: item.photos ?? [],
    photo_urls: item.photo_urls ?? [],
  };
}

// One observer for all cards. A loaded thumbnail stays mounted when it scrolls away.
const pendingThumbnails = new WeakMap<Element, () => void>();
let thumbnailObserver: IntersectionObserver | undefined;
const CatalogThumbnail = memo(function CatalogThumbnail({ source, name, apiBaseUrl }: {
  source: string; name: string; apiBaseUrl: string;
}) {
  const placeholder = useRef<HTMLSpanElement>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const node = placeholder.current;
    if (!node || ready) return;
    if (typeof IntersectionObserver === "undefined") { setReady(true); return; }
    thumbnailObserver ??= new IntersectionObserver(entries => {
      for (const entry of entries) if (entry.isIntersecting) pendingThumbnails.get(entry.target)?.();
    }, { rootMargin: "160px 0px" });
    pendingThumbnails.set(node, () => setReady(true));
    thumbnailObserver.observe(node);
    return () => {
      thumbnailObserver?.unobserve(node);
      pendingThumbnails.delete(node);
    };
  }, [ready, source]);
  const url = normalizeProductThumbnailSource(source, apiBaseUrl, { width: 320, height: 320 });
  if (!url) {
    return <span className="emptyLine">无图</span>;
  }
  if (!ready) return <span className="productGalleryThumb" ref={placeholder} aria-hidden="true" />;
  return (
    <StorageAwareImage
      alt={name}
      className="productGalleryThumb"
      decoding="async"
      height={320}
      loading="lazy"
      src={url}
      width={320}
    />
  );
});

function errorMessage(caught: unknown): string {
  if (caught instanceof ProductApiError) {
    return caught.message;
  }
  if (caught instanceof Error) {
    return caught.message;
  }
  return "产品读取失败";
}
