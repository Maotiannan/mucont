"use client";

import { CircleAlert } from "lucide-react";
import { uniqueText, groupPurchaseLinePoolRows, isPurchaseLineSelectable, type PurchaseLinePoolGroup } from "@/lib/purchaseCatalog";
import { linePoolRowToUpdatePayload, purchaseSavePatch, rebasePurchaseDraft, reconcilePurchaseReload } from "@/lib/purchaseAutosave";
import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { reconcileRecoveryPatch } from "@/lib/editorRecovery";

import { useEffect, useRef, useState } from "react";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import { apiRequest } from "@/lib/apiRequest";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import {
  StorageAwareImage,
  useBusinessLeaveParticipant,
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  WorkspacePage,
} from "@/components/page";
import { STEP_BLURBS } from "@/lib/uiGlossary";

import { PersistentTableCells, TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import { DenseEditableCell, DenseReadonlyCell } from "@/components/DenseEditableCell";
import { TableSkeletonRows } from "@/components/BusinessSkeleton";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { ProductMaintenanceModal } from "@/components/ProductMaintenanceModal";
import { buildInitialBusinessNumber, type BusinessAttachmentDraft } from "@/lib/businessHandoff";
import {
  fetchPurchaseOrderDelete,
  fetchPurchaseOrderLineDelete,
  fetchPurchaseOrderLinePoolChildren,
  fetchPurchaseOrderLinePoolPage,
  fetchPurchaseOrderLineUpdate,
  PURCHASE_DELETED_PRODUCT_MESSAGE,
  purchaseLinePayloadIsSavable,
  purchaseLinePayloadsEqual,
  resolvePurchaseOrderApiBaseUrl,
} from "@/lib/purchaseOrders";
import type {
  PurchaseOrderLineDeleteResult,
  PurchaseOrderLinePoolChildrenResult,
  PurchaseOrderLinePoolCursorPage,
  PurchaseOrderLinePoolOrderSummary,
  PurchaseOrderLinePoolRow,
  PurchaseOrderLinePoolSummary,
  PurchaseOrderLineUpdatePayload,
} from "@/lib/purchaseOrders";
import { normalizeBusinessImageSource } from "@/lib/businessImageSources";
import {
  businessQueryCache,
  businessQueryKey,
  createAbortableBusinessRequest,
  isBusinessRequestAbort,
} from "@/lib/businessQueryCache";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { filterBusinessRows, pendingDirectoryFilters, toggleStatusSelection, type DirectorySearch } from "@/lib/businessListFilters";
import { formatBusinessDateTime } from "@/lib/businessDateTime";

const defaultApiBaseUrl = resolvePurchaseOrderApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
const PURCHASE_POOL_PAGE_SIZE_STORAGE_KEY = "mu-contract-purchase-pool-page-size-v1";
const PURCHASE_POOL_PAGE_SIZE_OPTIONS = [50, 100, 150, 200];

function invalidatePurchasePoolQueries() {
  businessQueryCache.invalidate(["purchase", "pool"]);
}

const purchaseLinePoolColumns: BusinessTableColumn[] = [
  { key: "select", label: "选择", width: 40, minWidth: 34, maxWidth: 48 },
  { key: "orderNo", label: "客户 ORDER NO", width: 110, minWidth: 78 },
  { key: "lineCreatedAt", label: "生成时间", width: 92, minWidth: 82, maxWidth: 110 },
  { key: "englishProductName", label: "英文名称", width: 170, minWidth: 110 },
  { key: "chineseProductName", label: "中文名称", width: 150, minWidth: 100 },
  { key: "factory", label: "生产工厂", width: 110, minWidth: 70 },
  { key: "specification", label: "规格", width: 130, minWidth: 80 },
  { key: "quantity", label: "数量", width: 70, minWidth: 48, maxWidth: 110 },
  { key: "unit", label: "单位", width: 52, minWidth: 42, maxWidth: 80 },
  { key: "purchaseUnitPrice", label: "采购单价", width: 70, minWidth: 48, maxWidth: 100 },
  { key: "purchaseTotal", label: "采购总价", width: 80, minWidth: 56, maxWidth: 120 },
  { key: "colorDetail", label: "颜色明细", width: 150, minWidth: 80 },
  { key: "product_requirement", label: "产品要求", width: 150, minWidth: 80 },
  { key: "mark", label: "唛头", width: 60, minWidth: 44, maxWidth: 90 },
  { key: "status", label: "状态", width: 100, minWidth: 70 },
  { key: "actions", label: "操作", width: 220, minWidth: 168, maxWidth: 300 },
];

type BusinessPurchaseOrderConsoleProps = {
  initialExpandedOrderNo?: string | null;
  onGoToContractAttachment?: (draft: BusinessAttachmentDraft) => Promise<boolean>;
  onExpandedOrderNoChange?: (orderNo: string | null) => void;
};

type LineSaveState = {
  state: "pending" | "saving" | "saved" | "error" | "invalid";
  at?: string;
  message?: string;
};

type PurchasePoolBackendSearch = {
  query: string;
  statuses: string[];
};

export function BusinessPurchaseOrderConsole({
  initialExpandedOrderNo,
  onGoToContractAttachment,
  onExpandedOrderNoChange,
}: BusinessPurchaseOrderConsoleProps) {
  const {
    currentTabStateReady,
    listState,
    pruneIds,
    scrollContainerRef,
    setExpandedIds,
    setListState,
    setSelectedIds,
  } = useBusinessScreenState("purchase-order", "purchase-line-pool");
  const initialBackendSearch = listState.query || listState.statuses.length
    ? { query: listState.query, statuses: [...listState.statuses].sort() }
    : null;
  const [apiBaseUrl] = useState(defaultApiBaseUrl);
  const [linePoolRows, setLinePoolRows] = useState<PurchaseOrderLinePoolRow[]>([]);
  const [linePoolOrderSummaries, setLinePoolOrderSummaries] = useState<PurchaseOrderLinePoolOrderSummary[]>([]);
  const [linePoolDrafts, setLinePoolDrafts] = useState<Record<string, PurchaseOrderLineUpdatePayload>>({});
  const linePoolFilter = "all";
  const [listQuery, setListQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [loadedSearch, setLoadedSearch] = useState<DirectorySearch | null>(null);
  const [backendSearch, setBackendSearch] = useState<PurchasePoolBackendSearch | null>(initialBackendSearch);
  const [expandedPurchaseOrderNos, setExpandedPurchaseOrderNos] = useState<Set<string>>(() => new Set());
  const [showMissingOnly, setShowMissingOnly] = useState(false);
  const [poolPage, setPoolPage] = useState(Math.max(1, listState.page));
  const [poolPageSize, setPoolPageSize] = useState(50);
  const [poolPageCursors, setPoolPageCursors] = useState<Array<string | null>>([null]);
  const [poolNextCursor, setPoolNextCursor] = useState<string | null>(null);
  const [poolHasMore, setPoolHasMore] = useState(false);
  const [poolSummary, setPoolSummary] = useState<PurchaseOrderLinePoolSummary>({
    total: 0,
    order_count: 0,
    status_counts: {},
  });
  const [loadingPurchaseOrderNos, setLoadingPurchaseOrderNos] = useState<Set<string>>(() => new Set());
  const [selectedLineIds, setSelectedLineIds] = useState<Set<string>>(() => new Set());
  const selectedLineIdsRef = useRef(selectedLineIds);
  const confirmedByAccountId = "admin-1";
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [poolLoading, setPoolLoading] = useState(true);
  const [lineSaveStates, setLineSaveStates] = useState<Record<string, LineSaveState>>({});
  const [maintenanceProductId, setMaintenanceProductId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const linePoolLoadRunRef = useRef(0);
  const linePoolRowsRef = useRef<PurchaseOrderLinePoolRow[]>([]);
  const linePoolEditRevisionRef = useRef(0);
  const linePoolDraftsRef = useRef<Record<string, PurchaseOrderLineUpdatePayload>>({});
  const purchaseAutosave = useAutosaveScheduler(savePurchaseOrderLineSilent, caught => setError(userFacingErrorMessage(caught)));
  const lineEditBaselinesRef = useRef(new Map<string, PurchaseOrderLinePoolRow>());
  const lastSavedPayloadsRef = useRef(new Map<string, PurchaseOrderLineUpdatePayload>());
  const lineSaveRunsRef = useRef(new Map<string, number>());
  const lineSavePromisesRef = useRef(new Map<string, Promise<boolean>>());
  const purchaseOrderChildrenInFlightRef = useRef(new Map<string, Promise<PurchaseOrderLinePoolRow[]>>());
  const restoredOrderNoRef = useRef("");
  const restoredPoolStateRef = useRef(false);

  useBusinessLeaveParticipant({
    id: "purchase-order-pool",
    label: "采购订单",
    isDirty: () => dirtyPurchaseLineIds().length > 0,
    isSaving: () => purchaseAutosave.pendingKeys().length > 0 || lineSavePromisesRef.current.size > 0,
    save: () => flushPendingLineSaves({ rejectOnFailure: true }),
  });

  useEditorRecovery({
    id: "purchase-order-pool", ready: !poolLoading, label: "采购明细",
    dirty: () => dirtyPurchaseLineIds().length > 0,
    capture: () => dirtyPurchaseLineIds().map(lineId => ({
      lineId, orderNo: linePoolRowsRef.current.find(row => row.line_id === lineId)?.order_no ?? "",
      base: lastSavedPayloadsRef.current.get(lineId) ?? {}, value: linePoolDraftsRef.current[lineId] ?? {},
    })),
    restore: async records => {
      const restored: Array<{ lineId: string; payload: PurchaseOrderLineUpdatePayload }> = [];
      for (const orderNo of new Set(records.map(row => row.orderNo))) {
        const rows = await loadPurchaseOrderChildren(orderNo, linePoolFilter, true);
        for (const record of records.filter(row => row.orderNo === orderNo)) {
          const row = rows.find(row => row.line_id === record.lineId);
          if (!row) throw new Error("部分采购行已删除或不在当前范围");
          const current = linePoolRowToUpdatePayload(row);
          const patch = reconcileRecoveryPatch(record.base, current, record.value, (_key, a, b) => String(a ?? "") === String(b ?? ""));
          restored.push({ lineId: record.lineId, payload: { ...current, ...patch } });
        }
      }
      const next = { ...linePoolDraftsRef.current };
      for (const record of restored) { next[record.lineId] = record.payload; scheduleLinePoolAutosave(record.lineId); }
      linePoolDraftsRef.current = next; setLinePoolDrafts(next);
    },
  });

  function ensurePurchaseMutationAllowed(): boolean {
    return storageMutation.ensureWritable();
  }

  useEffect(() => {
    void restorePurchasePoolState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl]);

  useEffect(() => {
    if (!currentTabStateReady || poolLoading || restoredPoolStateRef.current) {
      return;
    }
    const restored = pruneIds({
      validExpandedIds: linePoolOrderSummaries.map((summary) => summary.order_no),
    });
    const expandedOrderNos = new Set([...restored.expandedIds, ...expandedPurchaseOrderNos]);
    restoredPoolStateRef.current = true;
    setExpandedPurchaseOrderNos(expandedOrderNos);
    setSelectedLineIds(new Set(restored.selectedIds));
    for (const orderNo of expandedOrderNos) {
      void loadPurchaseOrderChildren(orderNo, linePoolFilter, true).catch((caught) => {
        if (!isBusinessRequestAbort(caught)) {
          setError(userFacingErrorMessage(caught, { action: `恢复 ORDER NO ${orderNo} 的采购明细` }));
        }
      });
    }
    // Restore only after the first summary page has resolved.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentTabStateReady, poolLoading, linePoolOrderSummaries]);

  useEffect(() => {
    if (restoredPoolStateRef.current) {
      setExpandedIds([...expandedPurchaseOrderNos].sort());
    }
  }, [expandedPurchaseOrderNos, setExpandedIds]);

  useEffect(() => {
    if (restoredPoolStateRef.current) {
      setSelectedIds([...selectedLineIds].sort());
    }
  }, [selectedLineIds, setSelectedIds]);

  useEffect(() => { selectedLineIdsRef.current = selectedLineIds; }, [selectedLineIds]);

  useEffect(() => {
    const restoredOrderNo = initialExpandedOrderNo?.trim() ?? "";
    if (!restoredOrderNo) {
      restoredOrderNoRef.current = "";
      return;
    }
    if (poolLoading || restoredOrderNoRef.current === restoredOrderNo) {
      return;
    }
    restoredOrderNoRef.current = restoredOrderNo;
    setExpandedPurchaseOrderNos((current) => new Set(current).add(restoredOrderNo));
    void loadPurchaseOrderChildren(restoredOrderNo, linePoolFilter, true).catch((caught) => {
      if (isBusinessRequestAbort(caught)) {
        return;
      }
      setExpandedPurchaseOrderNos((current) => {
        const next = new Set(current);
        next.delete(restoredOrderNo);
        return next;
      });
      onExpandedOrderNoChange?.(null);
      setError(userFacingErrorMessage(caught, { action: `恢复 ORDER NO ${restoredOrderNo} 的采购明细` }));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialExpandedOrderNo, linePoolFilter, poolLoading]);

  useEffect(() => {
    try {
      const stored = Number(window.localStorage.getItem(PURCHASE_POOL_PAGE_SIZE_STORAGE_KEY));
      if (PURCHASE_POOL_PAGE_SIZE_OPTIONS.includes(stored)) {
        setPoolPageSize(stored);
      }
    } catch {
      // Browser storage can be unavailable in private or restricted contexts.
    }
  }, []);

  async function loadPurchaseLinePool(options?: {
    silent?: boolean;
    nextPage?: number;
    nextCursor?: string | null;
    nextPageSize?: number;
    resetCursorHistory?: boolean;
    preserveSelection?: boolean;
    backendSearch?: PurchasePoolBackendSearch | null;
    missingOnly?: boolean;
  }): Promise<PurchaseOrderLinePoolCursorPage | null> {
    if (dirtyPurchaseLineIds().length || lineSavePromisesRef.current.size) {
      try { await flushPendingLineSaves({ rejectOnFailure: true }); }
      catch (caught) { setError(userFacingErrorMessage(caught)); return null; }
    }
    const runId = linePoolLoadRunRef.current + 1;
    linePoolLoadRunRef.current = runId;
    const isStale = () => runId !== linePoolLoadRunRef.current;
    const editRevision = linePoolEditRevisionRef.current;
    const targetPage = options?.nextPage ?? poolPage;
    const targetCursor =
      options && "nextCursor" in options
        ? options.nextCursor ?? null
        : poolPageCursors[targetPage - 1] ?? null;
    const targetPageSize = options?.nextPageSize ?? poolPageSize;
    const activeBackendSearch = options && "backendSearch" in options ? options.backendSearch : backendSearch;
    const missingOnly = options?.missingOnly ?? showMissingOnly;
    const activeStatuses = [...(activeBackendSearch?.statuses ?? [])].sort();
    const cacheKey = businessQueryKey([
      "purchase",
      "pool",
      "page",
      apiBaseUrl,
      linePoolFilter,
      targetPageSize,
      targetCursor,
      activeBackendSearch?.query ?? "",
      activeStatuses.join("\n"),
      missingOnly,
    ]);
    setPoolLoading(true);
    if (!options?.silent) {
      setLoading(true);
      setStatus("正在读取采购明细池");
      setError(null);
    }
    try {
      const cached = businessQueryCache.get<PurchaseOrderLinePoolCursorPage>(cacheKey);
      const result =
        cached ??
        (await createAbortableBusinessRequest(
          businessQueryKey(["purchase", "pool", "page-request"]),
          (signal) =>
            fetchPurchaseOrderLinePoolPage({
              apiBaseUrl,
              status: linePoolFilter,
              limit: targetPageSize,
              cursor: targetCursor,
              query: activeBackendSearch?.query,
              statuses: activeStatuses,
              missingOnly,
              fetcher: (url, init) => apiRequest(url, { ...init, signal }),
            }),
        ));
      if (isStale()) {
        return null;
      }
      if (!Array.isArray(result?.items) || !result.summary?.status_counts ||
          !result.items.every(row => typeof row?.order_no === "string" && typeof row.status === "string")) {
        throw new Error("采购明细数据不完整，请重新查询");
      }
      if (editRevision !== linePoolEditRevisionRef.current) {
        // The old page remains editable while its replacement is loading.
        // Save edits made after the request began, then read fresh summaries.
        try { await flushPendingLineSaves({ rejectOnFailure: true }); }
        catch (caught) { setError(userFacingErrorMessage(caught)); return null; }
        if (isStale()) return null;
        invalidatePurchasePoolQueries();
        return loadPurchaseLinePool(options);
      }
      if (!cached) {
        businessQueryCache.set(cacheKey, result);
      }
      const retainedRows = options?.preserveSelection
        ? linePoolRowsRef.current.filter(row => selectedLineIdsRef.current.has(row.line_id) && isPurchaseLineSelectable(row))
        : [];
      const retainedIds = new Set(retainedRows.map(row => row.line_id));
      const retainedDrafts = Object.fromEntries(Object.entries(linePoolDraftsRef.current).filter(([id]) => retainedIds.has(id)));
      linePoolRowsRef.current = retainedRows;
      linePoolDraftsRef.current = retainedDrafts;
      lastSavedPayloadsRef.current = new Map([...lastSavedPayloadsRef.current].filter(([id]) => retainedIds.has(id)));
      lineEditBaselinesRef.current = new Map([...lineEditBaselinesRef.current].filter(([id]) => retainedIds.has(id)));
      setLinePoolRows(retainedRows);
      setLinePoolDrafts(retainedDrafts);
      setLineSaveStates({});
      setSelectedLineIds(retainedIds);
      setExpandedPurchaseOrderNos(new Set());
      setLinePoolOrderSummaries(result.items);
      setLoadedSearch({ query: activeBackendSearch?.query ?? "", statuses: activeStatuses });
      setShowMissingOnly(missingOnly);
      setPoolSummary(result.summary);
      setPoolPage(targetPage);
      setPoolPageSize(targetPageSize);
      setPoolNextCursor(result.nextCursor ?? null);
      setPoolHasMore(result.hasMore);
      setPoolPageCursors((current) => {
        const next = options?.resetCursorHistory ? [null] : [...current];
        next[targetPage - 1] = targetCursor;
        return next.slice(0, targetPage);
      });
      if (!options?.silent) {
        setStatus(result.items.length ? `已读取 ${result.items.length} 个 ORDER NO` : "暂无需要生成合同附页的采购明细");
      }
      return result;
    } catch (caught) {
      if (isStale()) {
        return null;
      }
      if (isBusinessRequestAbort(caught)) {
        return null;
      }
      if (!options?.silent) {
        setError(userFacingErrorMessage(caught, { action: "读取采购明细池" }));
        setStatus("采购明细池读取失败");
      }
      return null;
    } finally {
      if (!isStale()) {
        setPoolLoading(false);
      }
      if (!options?.silent && !isStale()) {
        setLoading(false);
      }
    }
  }

  async function restorePurchasePoolState() {
    const targetPage = Math.max(1, listState.page);
    let cursor: string | null = null;
    let reachedPage = 0;
    for (let page = 1; page <= targetPage; page += 1) {
      const result = await loadPurchaseLinePool({
        silent: true,
        nextPage: page,
        nextCursor: cursor,
        resetCursorHistory: page === 1,
        backendSearch: initialBackendSearch,
      });
      if (!result) {
        break;
      }
      reachedPage = page;
      if (reachedPage >= targetPage || !result.nextCursor) {
        break;
      }
      cursor = result.nextCursor;
    }
    if (reachedPage && reachedPage !== listState.page) {
      setListState({ page: reachedPage });
    }
  }

  // Completing the last missing line can remove an order from a filtered page.
  const completedGroupInMissingView = showMissingOnly && linePoolOrderSummaries.some(group => group.missing_line_count === 0);
  useEffect(() => {
    if (completedGroupInMissingView) {
      void loadPurchaseLinePool({ nextPage: 1, nextCursor: null, resetCursorHistory: true, missingOnly: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [completedGroupInMissingView]);

  function runPurchasePoolBackendSearch() {
    const nextSearch = {
      query: listQuery.trim(),
      statuses: [...selectedStatuses].sort(),
    };
    const activeSearch = nextSearch.query || nextSearch.statuses.length ? nextSearch : null;
    setBackendSearch(activeSearch);
    setListState({ query: nextSearch.query, statuses: nextSearch.statuses, page: 1 });
    void loadPurchaseLinePool({
      silent: true,
      nextPage: 1,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: activeSearch,
    });
  }

  function clearPurchasePoolSearch() {
    setListQuery("");
    setSelectedStatuses(new Set());
    setBackendSearch(null);
    setListState({ query: "", statuses: [], page: 1 });
    void loadPurchaseLinePool({
      silent: true,
      nextPage: 1,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: null,
    });
  }

  async function movePurchasePoolPage(direction: "prev" | "next") {
    if (direction === "next") {
      if (!poolNextCursor) {
        return;
      }
      const result = await loadPurchaseLinePool({
        silent: true,
        nextPage: poolPage + 1,
        nextCursor: poolNextCursor,
        preserveSelection: true,
      });
      if (result) setListState({ page: poolPage + 1 });
      return;
    }
    const previousPage = Math.max(1, poolPage - 1);
    const result = await loadPurchaseLinePool({
      silent: true,
      nextPage: previousPage,
      nextCursor: poolPageCursors[previousPage - 1] ?? null,
      preserveSelection: true,
    });
    if (result) setListState({ page: previousPage });
  }

  async function deletePurchaseOrderLine(row: PurchaseOrderLinePoolRow) {
    if (!fileMutation.ensureWritable()) {
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: "删除采购明细？",
      summary: `确认删除采购明细 ${row.order_no || row.purchase_order_no} / ${row.product_name}？删除后该 PI 会按剩余明细重新计算状态。`,
      groups: [
        { label: "ORDER NO", items: [row.order_no || row.purchase_order_no || "未填写"] },
        { label: "产品", items: [row.product_name || "未填写"] },
        { label: "删除后", items: ["对应 PI 按剩余采购明细重新计算状态"] },
      ],
      confirmLabel: "删除明细",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    clearLinePoolAutosave(row.line_id);
    setLoading(true);
    setError(null);
    setStatus("正在删除采购明细行");
    try {
      let result: PurchaseOrderLineDeleteResult;
      try {
        result = await businessNotice.run(
          {
            pending: {
              title: "正在删除采购明细行",
              operation: { action: "purchase_line.delete", objectType: "purchase_line", objectId: row.line_id, actorAccountId: confirmedByAccountId },
            },
            success: { title: "采购明细行已删除" },
            failure: (caught) => ({ title: "采购明细行删除被拦截", summary: userFacingErrorMessage(caught) }),
          },
          () => fetchPurchaseOrderLineDelete({ apiBaseUrl, lineId: row.line_id }),
        );
      } catch (caught) {
        const message = userFacingErrorMessage(caught, { action: "删除采购明细行" });
        if (!message.includes("继续删除将连带删除合同附页")) {
          throw caught;
        }
        const cascadeConfirmed = await businessNotice.confirm({
          title: "同时删除合同附页？",
          summary: "这条采购明细已经生成合同附页，继续删除会连带删除对应合同附页。确认继续？",
          groups: [
            { label: "采购明细", items: [`${row.order_no || row.purchase_order_no} / ${row.product_name}`] },
            { label: "连带删除", items: ["该采购明细对应的合同附页"] },
          ],
          confirmLabel: "继续删除",
          tone: "danger",
        });
        if (!cascadeConfirmed) {
          setStatus("已取消删除采购明细行");
          return;
        }
        setStatus("正在连带删除合同附页和采购明细行");
        result = await businessNotice.run(
          {
            pending: {
              title: "正在连带删除合同附页和采购明细行",
              operation: { action: "purchase_line.delete", objectType: "purchase_line", objectId: row.line_id, actorAccountId: confirmedByAccountId },
            },
            success: { title: "采购明细行及对应合同附页已删除" },
            failure: (caught) => ({ title: "采购明细行删除失败", summary: userFacingErrorMessage(caught) }),
          },
          () => fetchPurchaseOrderLineDelete({ apiBaseUrl, lineId: row.line_id, cascadeAttachment: true }),
        );
      }
      setSelectedLineIds((current) => {
        const next = new Set(current);
        next.delete(row.line_id);
        return next;
      });
      invalidatePurchasePoolQueries();
      await loadPurchaseLinePool({ silent: true });
      setStatus(result.purchase_order_deleted ? "采购明细行已删除，该采购订单已无明细并同步删除" : "采购明细行已删除，PI 状态已重算");
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "删除采购明细行" }));
      setStatus("采购明细行删除失败");
    } finally {
      setLoading(false);
    }
  }

  const rowsByOrderNo = new Map<string, PurchaseOrderLinePoolRow[]>();
  for (const row of linePoolRows) {
    rowsByOrderNo.set(row.order_no, [...(rowsByOrderNo.get(row.order_no) ?? []), row]);
  }
  const pendingFilters = pendingDirectoryFilters(listQuery, selectedStatuses, loadedSearch);
  const queryMatchedOrderSummaries = filterBusinessRows(linePoolOrderSummaries, {
    query: pendingFilters.query,
    selectedStatuses: [],
    getStatus: (summary) => summary.status,
    getSearchText: (summary) => [
      summary.order_no,
      summary.mark,
      summary.status,
      summary.earliest_line_created_at,
      ...(rowsByOrderNo.get(summary.order_no) ?? []).flatMap((row) => [
        row.purchase_order_no,
        row.english_product_name,
        row.chinese_product_name,
        row.product_name,
        row.factory,
        row.specification,
        row.color_detail,
        row.product_requirement,
        row.mark,
        row.status,
      ]),
    ].join("\n"),
  });
  const locallyFilteredOrderSummaries = queryMatchedOrderSummaries.filter((summary) => {
    if (!pendingFilters.selectedStatuses.size) {
      return true;
    }
    return pendingFilters.selectedStatuses.has(summary.status)
      || (rowsByOrderNo.get(summary.order_no) ?? []).some((row) => pendingFilters.selectedStatuses.has(row.status));
  });
  const locallyVisibleOrderNos = new Set(locallyFilteredOrderSummaries.map((summary) => summary.order_no));
  const locallyVisiblePoolRows = linePoolRows.filter((row) => locallyVisibleOrderNos.has(row.order_no));
  const missingCount = poolSummary.missing_line_count ?? 0;
  const visiblePoolRows = showMissingOnly
    ? locallyVisiblePoolRows.filter((row) => (row.missing_fields ?? []).length > 0)
    : locallyVisiblePoolRows;
  const selectedPoolRows = linePoolRows.filter((row) => selectedLineIds.has(row.line_id) && isPurchaseLineSelectable(row));
  const purchaseLinePoolSummaryByOrderNo = new Map(locallyFilteredOrderSummaries.map((summary) => [summary.order_no, summary]));
  const visiblePoolGroups = groupPurchaseLinePoolRows(visiblePoolRows, purchaseLinePoolSummaryByOrderNo)
    .filter(group => !showMissingOnly || (group.summary.missing_line_count ?? 0) > 0);
  const poolPageCount = Math.max(1, Math.ceil(poolSummary.order_count / poolPageSize));
  const poolPageSafe = Math.min(poolPage, poolPageCount);
  const pagedPoolGroups = visiblePoolGroups;
  const purchaseStatusOptions = Array.from(
    new Set([
      ...Object.keys(poolSummary.status_counts),
      ...linePoolOrderSummaries.map((summary) => summary.status),
      ...linePoolRows.map((row) => row.status),
      ...selectedStatuses,
    ]),
  ).map((statusText) => ({ status: statusText, count: poolSummary.status_counts[statusText] }));

  function linePoolDraft(row: PurchaseOrderLinePoolRow): PurchaseOrderLineUpdatePayload {
    const baseline = lineEditBaselinesRef.current.get(row.line_id) ?? row;
    const local = linePoolDrafts[row.line_id] ?? linePoolRowToUpdatePayload(baseline);
    return rebasePurchaseDraft(linePoolRowToUpdatePayload(baseline), local, linePoolRowToUpdatePayload(row));
  }

  function updateLinePoolDraft(lineId: string, field: keyof PurchaseOrderLineUpdatePayload, value: string) {
    if (!ensurePurchaseMutationAllowed()) {
      return;
    }
    linePoolEditRevisionRef.current += 1;
    const current = linePoolDraftsRef.current;
    const row = linePoolRowsRef.current.find((item) => item.line_id === lineId);
    const next = {
      ...current,
      [lineId]: {
        ...(current[lineId] ?? linePoolRowToUpdatePayload(row)),
        [field]: value,
      },
    };
    linePoolDraftsRef.current = next;
    setLinePoolDrafts(next);
    if (!lineSavePromisesRef.current.has(lineId)) setLineSaveState(lineId, { state: "pending" });
    scheduleLinePoolAutosave(lineId);
  }

  async function commitLinePoolDraft(lineId: string, field: keyof PurchaseOrderLineUpdatePayload, value: string) {
    updateLinePoolDraft(lineId, field, value);
    clearLinePoolAutosave(lineId);
    const saved = await savePurchaseOrderLineSilent(lineId);
    if (!saved) {
      throw new Error(lineSaveStates[lineId]?.message ?? "采购明细行保存失败");
    }
  }

  function clearLinePoolAutosave(lineId: string) {
    purchaseAutosave.cancel(lineId);
  }

  function scheduleLinePoolAutosave(lineId: string) {
    purchaseAutosave.schedule(lineId);
  }

  function setLineSaveState(lineId: string, nextState: LineSaveState) {
    setLineSaveStates((current) => {
      const previous = current[lineId];
      if (previous?.state === nextState.state && previous?.message === nextState.message && previous?.at === nextState.at) return current;
      return { ...current, [lineId]: nextState };
    });
  }

  async function savePurchaseOrderLineSilent(lineId: string): Promise<boolean> {
    if (!ensurePurchaseMutationAllowed()) {
      return false;
    }
    const active = lineSavePromisesRef.current.get(lineId);
    if (active) {
      if (!await active) return false;
      return savePurchaseOrderLineSilent(lineId);
    }
    const row = linePoolRowsRef.current.find((item) => item.line_id === lineId);
    if (!row) {
      return false;
    }
    const payload = linePoolDraftsRef.current[lineId] ?? linePoolRowToUpdatePayload(row);
    if (!purchaseLinePayloadIsSavable(payload)) {
      setLineSaveState(lineId, { state: "invalid", message: "数量无效，未保存" });
      return false;
    }
    const lastSaved = lastSavedPayloadsRef.current.get(lineId);
    if (lastSaved && purchaseLinePayloadsEqual(lastSaved, payload)) {
      setLineSaveState(lineId, { state: "saved" });
      return true;
    }

    const runId = (lineSaveRunsRef.current.get(lineId) ?? 0) + 1;
    lineSaveRunsRef.current.set(lineId, runId);
    setLineSaveState(lineId, { state: "saving" });
    const promise = (async () => {
      try {
        const updated = await businessNotice.run(
          {
            background: true,
            pending: {
              title: `正在保存 ${row.order_no || row.purchase_order_no} 的采购明细`,
              operation: { action: "purchase_line.save", objectType: "purchase_line", objectId: lineId, actorAccountId: confirmedByAccountId },
            },
            success: { title: "采购明细行已保存" },
            failure: (caught) => ({ title: "采购明细行保存失败", summary: userFacingErrorMessage(caught) }),
          },
          () => fetchPurchaseOrderLineUpdate({ apiBaseUrl, lineId, payload: purchaseSavePatch(lineEditBaselinesRef.current.get(lineId) ?? row, payload) }),
        );
        if (lineSaveRunsRef.current.get(lineId) !== runId) {
          return false;
        }
        const updatedPayload = linePoolRowToUpdatePayload(updated);
        const missingDelta = Number(Boolean(updated.missing_fields?.length)) - Number(Boolean(row.missing_fields?.length));
        if (missingDelta && linePoolOrderSummaries.some(group => group.order_no === row.order_no)) {
          setPoolSummary(current => ({ ...current, missing_line_count: Math.max(0, (current.missing_line_count ?? 0) + missingDelta) }));
          setLinePoolOrderSummaries(current => current.map(group => group.order_no === row.order_no
            ? { ...group, missing_line_count: Math.max(0, (group.missing_line_count ?? 0) + missingDelta) } : group));
        }
        invalidatePurchasePoolQueries();
        const nextRows = linePoolRowsRef.current.map((item) => (item.line_id === updated.line_id
          && item.row_version <= updated.row_version ? updated : item));
        lineEditBaselinesRef.current.set(lineId, updated);
        linePoolRowsRef.current = nextRows;
        setLinePoolRows(nextRows);
        if (!isPurchaseLineSelectable(updated)) {
          setSelectedLineIds((current) => {
            const nextSelected = new Set(current);
            nextSelected.delete(updated.line_id);
            return nextSelected;
          });
        }
        const currentDrafts = linePoolDraftsRef.current;
        const currentPayload = currentDrafts[lineId] ?? payload;
        const rebased = rebasePurchaseDraft(payload, currentPayload, updatedPayload);
        const nextDrafts = { ...currentDrafts, [updated.line_id]: rebased };
        linePoolDraftsRef.current = nextDrafts;
        setLinePoolDrafts(nextDrafts);
        lastSavedPayloadsRef.current.set(lineId, updatedPayload);
        setLineSaveState(lineId, {
          state: purchaseLinePayloadsEqual(currentPayload, payload) ? "saved" : "pending",
          at: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
        });
        if (!purchaseLinePayloadsEqual(currentPayload, payload)) {
          scheduleLinePoolAutosave(lineId);
        }
        return true;
      } catch (caught) {
        if (lineSaveRunsRef.current.get(lineId) !== runId) {
          return false;
        }
        setLineSaveState(lineId, {
          state: "error",
          message: userFacingErrorMessage(caught, { action: "保存采购明细行" }),
        });
        return false;
      }
    })();
    lineSavePromisesRef.current.set(lineId, promise);
    try {
      return await promise;
    } finally {
      if (lineSavePromisesRef.current.get(lineId) === promise) {
        lineSavePromisesRef.current.delete(lineId);
      }
    }
  }

  function dirtyPurchaseLineIds(): string[] {
    return linePoolRowsRef.current.flatMap((row) => {
      const payload = linePoolDraftsRef.current[row.line_id] ?? linePoolRowToUpdatePayload(row);
      const lastSaved = lastSavedPayloadsRef.current.get(row.line_id);
      return !lastSaved || !purchaseLinePayloadsEqual(lastSaved, payload) ? [row.line_id] : [];
    });
  }

  async function flushPendingLineSaves({ rejectOnFailure = false }: { rejectOnFailure?: boolean } = {}) {
    const pendingLineIds = Array.from(new Set([
      ...purchaseAutosave.pendingKeys(),
      ...dirtyPurchaseLineIds(),
    ]));
    for (const lineId of pendingLineIds) {
      clearLinePoolAutosave(lineId);
    }
    await Promise.all(pendingLineIds.map((lineId) => savePurchaseOrderLineSilent(lineId)));
    await Promise.all([...lineSavePromisesRef.current.values()]);
    const unresolvedLineIds = dirtyPurchaseLineIds();
    if (rejectOnFailure && unresolvedLineIds.length) {
      const unresolvedLabels = unresolvedLineIds.map((lineId) => {
        const row = linePoolRowsRef.current.find((candidate) => candidate.line_id === lineId);
        return [row?.order_no, row?.product_name].filter(Boolean).join(" / ") || lineId;
      });
      throw new Error(`采购明细仍未保存：${unresolvedLabels.join("、")}`);
    }
  }

  function renderLineSaveState(lineId: string) {
    const saveState = lineSaveStates[lineId];
    if (!saveState) {
      return null;
    }
    if (saveState.state === "error") {
      return (
        <button
          className="purchaseLineSaveStatus purchaseLineSaveStatusButton"
          type="button"
          title={saveState.message}
          onClick={() => void savePurchaseOrderLineSilent(lineId)}
        >
          保存失败（点击重试）
        </button>
      );
    }
    const text =
      saveState.state === "saving"
        ? "保存中…"
        : saveState.state === "pending"
          ? "等待自动保存"
        : saveState.state === "invalid"
          ? saveState.message ?? "数量无效，未保存"
          : `已保存 ${saveState.at ?? ""}`;
    return <span className={`purchaseLineSaveStatus purchaseLineSaveStatus-${saveState.state}`}>{text}</span>;
  }

  function toggleLinePoolRow(lineId: string, checked: boolean) {
    const row = linePoolRowsRef.current.find((item) => item.line_id === lineId);
    if (checked && row && !isPurchaseLineSelectable(row)) {
      return;
    }
    setSelectedLineIds((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(lineId);
      } else {
        next.delete(lineId);
      }
      return next;
    });
  }

  function toggleAllVisibleLinePoolRows(checked: boolean) {
    setSelectedLineIds((current) => {
      const next = new Set(current);
      for (const row of visiblePoolRows) {
        if (isPurchaseLineSelectable(row)) {
          if (checked) {
            next.add(row.line_id);
          } else {
            next.delete(row.line_id);
          }
        }
      }
      return next;
    });
  }

  async function togglePurchaseOrderGroup(orderNo: string) {
    if (expandedPurchaseOrderNos.has(orderNo)) {
      setExpandedPurchaseOrderNos((current) => {
        const next = new Set(current);
        next.delete(orderNo);
        return next;
      });
      onExpandedOrderNoChange?.(null);
      return;
    }
    setExpandedPurchaseOrderNos((current) => new Set(current).add(orderNo));
    onExpandedOrderNoChange?.(orderNo);
    try {
      await loadPurchaseOrderChildren(orderNo, linePoolFilter, true);
    } catch (caught) {
      if (isBusinessRequestAbort(caught)) {
        return;
      }
      setExpandedPurchaseOrderNos((current) => {
        const next = new Set(current);
        next.delete(orderNo);
        return next;
      });
      setError(userFacingErrorMessage(caught, { action: `读取 ORDER NO ${orderNo} 的采购明细` }));
    }
  }

  async function togglePurchaseOrderGroupRows(group: PurchaseLinePoolGroup, checked: boolean) {
    let rows = group.rows;
    if (checked && rows.filter((row) => isPurchaseLineSelectable(row)).length < (group.summary.selectable_count ?? 0)) {
      try {
        rows = await loadPurchaseOrderChildren(group.orderNo, linePoolFilter, true);
      } catch (caught) {
        if (isBusinessRequestAbort(caught)) {
          return;
        }
        setError(userFacingErrorMessage(caught, { action: `读取 ORDER NO ${group.orderNo} 的可选采购明细` }));
        return;
      }
    }
    setSelectedLineIds((current) => {
      const next = new Set(current);
      for (const row of rows) {
        if (!isPurchaseLineSelectable(row)) {
          continue;
        }
        if (checked) {
          next.add(row.line_id);
        } else {
          next.delete(row.line_id);
        }
      }
      return next;
    });
  }

  function purchaseLinePayloadSavedForAttachment(row: PurchaseOrderLinePoolRow): boolean {
    const payload = (linePoolDraftsRef.current[row.line_id] ?? linePoolRowToUpdatePayload(row)) as PurchaseOrderLineUpdatePayload;
    const lastSaved = lastSavedPayloadsRef.current.get(row.line_id);
    if (!lastSaved) {
      return false;
    }
    return purchaseLinePayloadIsSavable(payload) && purchaseLinePayloadsEqual(lastSaved, payload);
  }

  async function loadPurchaseOrderChildren(
    orderNo: string,
    statusFilter: string,
    mergeIntoVisiblePool: boolean,
  ): Promise<PurchaseOrderLinePoolRow[]> {
    const cacheKey = businessQueryKey([
      "purchase",
      "pool",
      "children",
      apiBaseUrl,
      orderNo,
      statusFilter,
    ]);
    const requestKey = businessQueryKey([
      "purchase",
      "pool",
      "children-in-flight",
      apiBaseUrl,
      orderNo,
      statusFilter,
      mergeIntoVisiblePool,
    ]);
    const existingRequest = purchaseOrderChildrenInFlightRef.current.get(requestKey);
    if (existingRequest) {
      return existingRequest;
    }
    const request = (async () => {
      setLoadingPurchaseOrderNos((current) => new Set(current).add(orderNo));
      try {
        const cached = businessQueryCache.get<PurchaseOrderLinePoolChildrenResult>(cacheKey);
        const result =
          cached ??
          (await createAbortableBusinessRequest(
            businessQueryKey(["purchase", "pool", "children-request", orderNo, statusFilter]),
            async (signal) => {
              const rows: PurchaseOrderLinePoolRow[] = [];
              let cursor: string | null = null;
              let summary: PurchaseOrderLinePoolOrderSummary | null = null;
              do {
                const page = await fetchPurchaseOrderLinePoolChildren({
                  apiBaseUrl,
                  orderNo,
                  status: statusFilter,
                  limit: 500,
                  cursor,
                  fetcher: (url, init) => apiRequest(url, { ...init, signal }),
                });
                rows.push(...page.rows);
                summary = page.summary ?? summary;
                cursor = page.hasMore ? page.nextCursor ?? null : null;
              } while (cursor);
              return {
                order_no: orderNo,
                rows,
                nextCursor: null,
                hasMore: false,
                summary,
              };
            },
          ));
        if (!cached) {
          businessQueryCache.set(cacheKey, result);
        }
        if (mergeIntoVisiblePool) {
          const otherRows = linePoolRowsRef.current.filter(
            (row) => (row.order_no || "未维护 ORDER NO") !== orderNo,
          );
          const incomingRows = result.rows.map(row => {
            const known = linePoolRowsRef.current.find(item => item.line_id === row.line_id);
            return known && known.row_version > row.row_version ? known : row;
          });
          const nextRows = [...otherRows, ...incomingRows];
          linePoolRowsRef.current = nextRows;
          setLinePoolRows(nextRows);
          const nextDrafts = { ...linePoolDraftsRef.current };
          for (const row of incomingRows) {
            const state = reconcilePurchaseReload(lineEditBaselinesRef.current.get(row.line_id),
              nextDrafts[row.line_id], row, lineSavePromisesRef.current.has(row.line_id));
            lineEditBaselinesRef.current.set(row.line_id, state.baseline);
            nextDrafts[row.line_id] = state.draft;
            lastSavedPayloadsRef.current.set(row.line_id, linePoolRowToUpdatePayload(state.baseline));
          }
          linePoolDraftsRef.current = nextDrafts;
          setLinePoolDrafts(nextDrafts);
          if (result.summary) {
            const nextSummary = result.summary;
            setLinePoolOrderSummaries((current) =>
              current.some((summary) => summary.order_no === nextSummary.order_no)
                ? current.map((summary) => (summary.order_no === nextSummary.order_no ? nextSummary : summary))
                : [...current, nextSummary],
            );
          }
        }
        return result.rows;
      } finally {
        setLoadingPurchaseOrderNos((current) => {
          const next = new Set(current);
          next.delete(orderNo);
          return next;
        });
      }
    })();
    purchaseOrderChildrenInFlightRef.current.set(requestKey, request);
    try {
      return await request;
    } finally {
      if (purchaseOrderChildrenInFlightRef.current.get(requestKey) === request) {
        purchaseOrderChildrenInFlightRef.current.delete(requestKey);
      }
    }
  }

  async function loadCompletePurchaseOrderGroup(orderNo: string): Promise<PurchaseOrderLinePoolRow[]> {
    return loadPurchaseOrderChildren(orderNo, "all", false);
  }

  async function handleGenerateContractAttachmentFromPoolRows(
    getRowsForGenerate: () => PurchaseOrderLinePoolRow[],
    emptyMessage: string,
    options: { flushPendingSaves?: boolean; validateSavedRows?: boolean } = {},
  ) {
    if (!ensurePurchaseMutationAllowed()) {
      return;
    }
    if (!onGoToContractAttachment) {
      return;
    }
    const shouldFlush = options.flushPendingSaves ?? true;
    if (shouldFlush) {
      const initialRows = getRowsForGenerate();
      if (!initialRows.length) {
        setError(emptyMessage);
        return;
      }
      await flushPendingLineSaves();
    }
    const rowsForGenerate = getRowsForGenerate();
    if (!rowsForGenerate.length) {
      setError(emptyMessage);
      return;
    }
    if (options.validateSavedRows ?? true) {
      const unsavedRows = rowsForGenerate.filter((row) => !purchaseLinePayloadSavedForAttachment(row));
      if (unsavedRows.length) {
        setError(`还有 ${unsavedRows.length} 行采购明细未保存成功，请处理后再生成合同附页`);
        return;
      }
    }
    const invalidRows = rowsForGenerate.filter((row) => row.source_pi_exists === false);
    if (invalidRows.length) {
      setError(`存在来源 PI 不存在的采购明细，不能生成合同附页：${invalidRows.map((row) => row.order_no).join("、")}`);
      return;
    }
    const deletedProductRows = rowsForGenerate.filter((row) => row.source_product_deleted);
    if (deletedProductRows.length) {
      setError(deletedProductRows[0]?.source_product_deleted_message || PURCHASE_DELETED_PRODUCT_MESSAGE);
      return;
    }
    try {
      await onGoToContractAttachment(buildContractAttachmentDraftFromPoolRows(rowsForGenerate));
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "进入合同附页目录" }));
    }
  }

  async function handleGenerateContractAttachmentFromPoolGroup(group: PurchaseLinePoolGroup) {
    if (!ensurePurchaseMutationAllowed()) {
      return;
    }
    setLoading(true);
    setError(null);
    setStatus(`正在读取 ORDER NO ${group.orderNo} 的全部采购明细`);
    try {
      await flushPendingLineSaves();
      const visibleGroupRows = linePoolRowsRef.current.filter(
        (row) => (row.order_no || "未维护 ORDER NO") === group.orderNo,
      );
      const visibleCandidateRows = visibleGroupRows.filter(
        (row) => isPurchaseLineSelectable(row),
      );
      const unsavedVisibleRows = visibleCandidateRows.filter(
        (row) => !purchaseLinePayloadSavedForAttachment(row),
      );
      if (unsavedVisibleRows.length) {
        setError(`ORDER NO ${group.orderNo} 还有 ${unsavedVisibleRows.length} 行采购明细未保存成功，请处理后再生成合同附页`);
        return;
      }
      const completeRows = await loadCompletePurchaseOrderGroup(group.orderNo);
      await handleGenerateContractAttachmentFromPoolRows(
        () => completeRows.filter((row) => isPurchaseLineSelectable(row)),
        `ORDER NO ${group.orderNo} 没有可生成合同附页的采购明细。只有待生成、来源 PI 存在、资料齐全且已保存成功的明细才会生成。`,
        { flushPendingSaves: false, validateSavedRows: false },
      );
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: `读取 ORDER NO ${group.orderNo} 的采购明细` }));
      setStatus("采购明细读取失败");
    } finally {
      setLoading(false);
    }
  }

  async function deletePurchaseOrderGroup(group: PurchaseLinePoolGroup) {
    if (!fileMutation.ensureWritable()) {
      return;
    }
    setLoading(true);
    setError(null);
    try {
      setStatus(`正在读取 ORDER NO ${group.orderNo} 的全部采购明细`);
      const rowsToDelete = await loadCompletePurchaseOrderGroup(group.orderNo);
      if (!rowsToDelete.length) {
        setError(`ORDER NO ${group.orderNo} 下没有可删除的采购明细`);
        return;
      }
      const purchaseOrderIds = uniqueText(rowsToDelete.map((row) => row.purchase_order_id));
      if (purchaseOrderIds.length !== 1) {
        setError(`ORDER NO ${group.orderNo} 对应多个采购订单，未执行删除。请先检查数据关系。`);
        return;
      }
      const confirmed = await businessNotice.confirm({
        title: `删除 ORDER NO ${group.orderNo} 全部采购明细？`,
        summary: `确认删除该组全部 ${rowsToDelete.length} 行采购明细？`,
        groups: [
          { label: "ORDER NO", items: [group.orderNo] },
          { label: "一并删除", items: ["附页草稿", "已生成附页", "未完成配货清单"] },
          { label: "安全拦截", items: ["已进入出货或发票的订单不会被删除"] },
        ],
        confirmLabel: "删除整组",
        tone: "danger",
      });
      if (!confirmed) {
        setStatus("已取消删除采购明细组");
        return;
      }
      for (const row of rowsToDelete) {
        clearLinePoolAutosave(row.line_id);
      }
      setStatus(`正在删除 ORDER NO ${group.orderNo} 下 ${rowsToDelete.length} 行采购明细`);
      const targetPurchaseOrderId = purchaseOrderIds[0];
      const result = await businessNotice.run(
        {
          pending: {
            title: `正在删除 ORDER NO ${group.orderNo} 的采购明细`,
            operation: { action: "purchase_order.delete", objectType: "purchase_order", objectId: targetPurchaseOrderId, actorAccountId: confirmedByAccountId },
          },
          success: (output) => ({
            title: `ORDER NO ${group.orderNo} 的采购明细已删除`,
            groups: [
              { label: "已删除", items: [`采购明细 ${output.deleted_lines} 行`, `合同附页 ${output.deleted_attachment_files} 份`] },
            ],
          }),
          failure: (caught) => ({ title: "采购明细组删除失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchPurchaseOrderDelete({ apiBaseUrl, purchaseOrderId: targetPurchaseOrderId }),
      );
      setSelectedLineIds((current) => {
        const next = new Set(current);
        for (const row of rowsToDelete) {
          next.delete(row.line_id);
        }
        return next;
      });
      invalidatePurchasePoolQueries();
      await loadPurchaseLinePool({ silent: true });
      setStatus(
        `已删除 ORDER NO ${group.orderNo} 的 ${result.deleted_lines} 行采购明细、${result.deleted_attachment_files} 份合同附页，PI 状态已重算`,
      );
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: `删除 ORDER NO ${group.orderNo} 的采购明细` }));
      setStatus("采购明细组删除失败");
    } finally {
      setLoading(false);
    }
  }

  function renderPurchasePoolParentCell(columnKey: string, group: PurchaseLinePoolGroup) {
    const expanded = expandedPurchaseOrderNos.has(group.orderNo);
    const groupLoading = loadingPurchaseOrderNos.has(group.orderNo);
    const selectableRows = group.rows.filter((row) => isPurchaseLineSelectable(row));
    const summarySelectableCount = group.summary.selectable_count ?? 0;
    const selectableCount = group.rows.length >= group.summary.line_count ? selectableRows.length : summarySelectableCount;
    const allGroupRowsSelected =
      selectableCount > 0
      && selectableRows.length === selectableCount
      && selectableRows.every((row) => selectedLineIds.has(row.line_id));
    switch (columnKey) {
      case "select":
        return (
          <input
            aria-label={`选择 ${group.orderNo} 全部采购明细`}
            checked={allGroupRowsSelected}
            disabled={groupLoading || showMissingOnly || selectableCount <= 0}
            type="checkbox"
            onChange={(event) => void togglePurchaseOrderGroupRows(group, event.currentTarget.checked)}
          />
        );
      case "orderNo":
        return (
          <button
            aria-expanded={expandedPurchaseOrderNos.has(group.orderNo)}
            className="tableGroupToggleButton"
            disabled={groupLoading}
            type="button"
            onClick={() => togglePurchaseOrderGroup(group.orderNo)}
          >
            <span aria-hidden>{expanded ? "▾" : "▸"}</span>
            <DenseReadonlyCell value={group.orderNo} />
          </button>
        );
      case "lineCreatedAt":
        return <DenseReadonlyCell value={formatPurchaseLineCreatedAt(group.summary.earliest_line_created_at)} />;
      case "englishProductName":
        return <DenseReadonlyCell value={`${group.summary.line_count} 行`} />;
      case "purchaseTotal":
        return <DenseReadonlyCell value={group.summary.purchase_total} />;
      case "mark":
        return renderSummaryMark(group.summary.mark, group.summary.mark_image_path, group.summary.mark_inconsistent, apiBaseUrl);
      case "status":
        return <BusinessStatusBadge status={group.summary.status} />;
      case "actions":
        return (
          <div className="tableActionCell">
            {selectableCount > 0 && !showMissingOnly ? (
              <button
                className="secondaryButton denseTableButton"
                disabled={loading || groupLoading || storageMutation.blocked || !onGoToContractAttachment}
                title={storageMutation.blocked ? storageMutation.reason : "将可用的采购明细加入合同附页目录"}
                type="button"
                onClick={() => void handleGenerateContractAttachmentFromPoolGroup(group)}
              >
                加入附页目录
              </button>
            ) : null}
            <button
              className="secondaryButton denseTableButton dangerButton"
              disabled={loading || groupLoading || fileMutation.blocked}
              title={fileMutation.blocked ? fileMutation.reason : "删除整组采购明细"}
              type="button"
              onClick={() => void deletePurchaseOrderGroup(group)}
            >
              删除
            </button>
            <button
              aria-expanded={expandedPurchaseOrderNos.has(group.orderNo)}
              className="secondaryButton denseTableButton groupExpandFallback"
              disabled={groupLoading}
              type="button"
              onClick={() => togglePurchaseOrderGroup(group.orderNo)}
            >
              {groupLoading ? "读取中" : expanded ? "收起" : "展开"}
            </button>
          </div>
        );
      default:
        return null;
    }
  }

  // This map belongs to this render only. Writes always derive from current refs.
  const renderedPoolDrafts = new Map<PurchaseOrderLinePoolRow, PurchaseOrderLineUpdatePayload>();
  function renderPurchasePoolCell(columnKey: string, row: (typeof linePoolRows)[number]) {
    let draft = renderedPoolDrafts.get(row);
    if (!draft) {
      draft = linePoolDraft(row);
      renderedPoolDrafts.set(row, draft);
    }
    const saveState = lineSaveStates[row.line_id];
    const cellError = saveState?.state === "error" || saveState?.state === "invalid" ? saveState.message ?? "保存失败" : null;
    switch (columnKey) {
      case "select": {
        const queuedInAttachmentDirectory = row.status === "已排入附页目录";
        return (
          <input
            aria-label={`选择 ${row.order_no} ${row.product_name}`}
            checked={selectedLineIds.has(row.line_id)}
            disabled={!isPurchaseLineSelectable(row)}
            title={
              queuedInAttachmentDirectory
                ? "已在附页目录中，删除对应目录行后可重新勾选"
                : row.status === "已生成合同附页"
                  ? "已生成合同附页，如需重新生成请到合同附页目录操作"
                : row.source_product_deleted
                  ? row.source_product_deleted_message || PURCHASE_DELETED_PRODUCT_MESSAGE
                : row.ready_for_attachment === false
                  ? "缺工厂或采购单价，不能生成附页"
                  : undefined
            }
            type="checkbox"
            onChange={(event) => toggleLinePoolRow(row.line_id, event.target.checked)}
          />
        );
      }
      case "orderNo":
        return <DenseReadonlyCell value={row.order_no} />;
      case "lineCreatedAt":
        return (
          <time dateTime={row.line_created_at} title={row.line_created_at}>
            {formatPurchaseLineCreatedAt(row.line_created_at)}
          </time>
        );
      case "englishProductName":
        return (
          <DenseEditableCell
            ariaLabel="产品英文名称"
            disabled={storageMutation.blocked}
            error={cellError}
            value={String(draft.product_name ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "product_name", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "product_name", value)}
          />
        );
      case "chineseProductName":
        return (
          <DenseEditableCell
            ariaLabel="产品中文名称"
            disabled={storageMutation.blocked}
            error={cellError}
            value={String(draft.chinese_product_name ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "chinese_product_name", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "chinese_product_name", value)}
          />
        );
      case "factory":
        return (
          <DenseEditableCell
            ariaLabel="生产工厂"
            disabled={storageMutation.blocked}
            className={purchaseLineDenseCellClassName(row, "工厂")}
            error={cellError}
            value={String(draft.factory ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "factory", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "factory", value)}
          />
        );
      case "specification":
        return (
          <DenseEditableCell
            ariaLabel="规格"
            disabled={storageMutation.blocked}
            error={cellError}
            multiline
            value={String(draft.specification ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "specification", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "specification", value)}
          />
        );
      case "quantity":
        return (
          <DenseEditableCell
            ariaLabel="数量"
            disabled={storageMutation.blocked}
            error={cellError}
            inputMode="decimal"
            value={String(draft.quantity ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "quantity", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "quantity", value)}
          />
        );
      case "unit":
        return <DenseReadonlyCell value={row.unit} />;
      case "purchaseUnitPrice":
        return (
          <DenseEditableCell
            ariaLabel="采购单价"
            disabled={storageMutation.blocked}
            className={purchaseLineDenseCellClassName(row, "采购单价")}
            error={cellError}
            inputMode="decimal"
            value={String(draft.purchase_unit_price ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "purchase_unit_price", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "purchase_unit_price", value)}
          />
        );
      case "purchaseTotal":
        return <DenseReadonlyCell value={formatPurchaseLineTotal(row, draft)} />;
      case "colorDetail":
        return (
          <DenseEditableCell
            ariaLabel="颜色明细"
            disabled={storageMutation.blocked}
            error={cellError}
            multiline
            value={String(draft.color_detail ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "color_detail", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "color_detail", value)}
          />
        );
      case "product_requirement":
        return (
          <DenseEditableCell
            ariaLabel="产品要求"
            disabled={storageMutation.blocked}
            error={cellError}
            multiline
            value={String(draft.product_requirement ?? "")}
            onDraftChange={(value) => updateLinePoolDraft(row.line_id, "product_requirement", value)}
            onCommit={(value) => commitLinePoolDraft(row.line_id, "product_requirement", value)}
          />
        );
      case "mark":
        return (
          <span title="唛头随客户资料更新">{String(row.mark ?? "")}</span>
        );
      case "status":
        return (
          <>
            <BusinessStatusBadge status={row.status} />
            {row.source_pi_exists === false ? <span className="inlineWarning">来源 PI 不存在</span> : null}
            {row.source_product_deleted ? (
              <span
                className="sourceDeletedWarning"
                title={row.source_product_deleted_message || PURCHASE_DELETED_PRODUCT_MESSAGE}
              >
                来源产品已删除
              </span>
            ) : null}
          </>
        );
      case "actions": {
        const saveState = lineSaveStates[row.line_id];
        return (
          <div className="tableActionCell">
            {renderLineSaveState(row.line_id)}
            {row.product_id ? (
              <button
                aria-label={`维护 ${row.english_product_name || row.chinese_product_name || row.product_id} 产品资料`}
                className="secondaryButton denseTableButton"
                disabled={loading || saveState?.state === "saving"}
                title="维护产品"
                type="button"
                onClick={() => setMaintenanceProductId(row.product_id)}
              >
                维护
              </button>
            ) : null}
            <button
              className="secondaryButton denseTableButton dangerButton"
              disabled={loading || fileMutation.blocked || saveState?.state === "saving"}
              title={fileMutation.blocked ? fileMutation.reason : "删除采购明细"}
              type="button"
              onClick={() => void deletePurchaseOrderLine(row)}
            >
              删除
            </button>
          </div>
        );
      }
      default:
        return null;
    }
  }

  const purchaseLinePoolDataColumns: Array<BusinessDataTableColumn<PurchaseLinePoolGroup>> = purchaseLinePoolColumns.map((column) => ({
    ...column,
    headerCell:
      column.key === "select"
        ? () => (
            <input
              aria-label="选择全部可用采购明细"
              checked={
                visiblePoolRows.some((row) => isPurchaseLineSelectable(row)) &&
                visiblePoolRows.filter((row) => isPurchaseLineSelectable(row)).every((row) => selectedLineIds.has(row.line_id))
              }
              type="checkbox"
              onChange={(event) => toggleAllVisibleLinePoolRows(event.target.checked)}
            />
          )
        : undefined,
    cell: (group, columnKey) => renderPurchasePoolParentCell(columnKey, group),
  }));

  async function handleGenerateContractAttachmentFromPool() {
    await handleGenerateContractAttachmentFromPoolRows(
      () => linePoolRowsRef.current.filter(row => selectedLineIdsRef.current.has(row.line_id) && isPurchaseLineSelectable(row)),
      "请先勾选资料齐全的采购明细行",
    );
  }

  return (
      <WorkspacePage
        title="采购订单"
        blurb={STEP_BLURBS["purchase-order"]}
        step={{ index: 2, total: 6, label: "采购订单" }}
      >
        {!poolLoading ? <AutosaveStatus dirty={dirtyPurchaseLineIds().length > 0}
          saving={Object.values(lineSaveStates).some(state => state.state === "saving")} failed={Object.values(lineSaveStates).some(state => state.state === "error")}
          invalid={Object.values(lineSaveStates).some(state => state.state === "invalid")}
          onRetry={() => void flushPendingLineSaves({ rejectOnFailure: true }).catch(caught => setError(userFacingErrorMessage(caught)))} /> : null}
        <section className="purchaseLinePoolSection" aria-label="采购明细池">
          <div className="businessPanelHeader compactPanelHeader">
            <div>
              <h3>采购明细池</h3>
              {(poolSummary.mark_search_incomplete || linePoolOrderSummaries.some(row => row.mark_sync && row.mark_sync.state !== "current")) && (
                <details className="markCheckHint">
                  <summary aria-label="部分唛头待核实" title="部分唛头待核实"><CircleAlert size={16} aria-hidden="true" /></summary>
                  <span>部分唛头暂时显示原快照，按最新唛头搜索可能无结果。正式生成前会重新核实。</span>
                </details>
              )}
            </div>
            <div className="actionBar compactActionBar">
              {missingCount > 0 || showMissingOnly ? (
                <div className="purchaseLineMissingSummary">
                  <span>⚠ {missingCount} 行资料待补齐，展开查看缺项</span>
                  <button
                    className="secondaryButton denseTableButton"
                    type="button"
                    disabled={poolLoading}
                    onClick={() => void loadPurchaseLinePool({ nextPage: 1, nextCursor: null, resetCursorHistory: true, missingOnly: !showMissingOnly })}
                  >
                    {showMissingOnly ? "显示全部" : "只看缺料行"}
                  </button>
                </div>
              ) : null}
              <button
                disabled={loading || storageMutation.blocked || !selectedPoolRows.length || !onGoToContractAttachment}
                title={storageMutation.blocked ? storageMutation.reason : "将可用的采购明细加入合同附页目录"}
                type="button"
                onClick={() => void handleGenerateContractAttachmentFromPool()}
              >
                加入附页目录（{selectedPoolRows.length}）
              </button>
            </div>
          </div>
          <BusinessListToolbar
            ariaLabel="采购订单状态筛选与搜索"
            backendSearchActive={backendSearch !== null}
            loading={poolLoading}
            query={listQuery}
            searchPlaceholder="搜索 ORDER NO、工厂、品名、规格或颜色"
            selectedStatuses={selectedStatuses}
            statusOptions={purchaseStatusOptions}
            onClear={clearPurchasePoolSearch}
            onQueryChange={(query) => {
              setListQuery(query);
              setListState({ query });
            }}
            onSearch={runPurchasePoolBackendSearch}
            onToggleStatus={(statusText) => {
              const next = toggleStatusSelection(selectedStatuses, statusText);
              setSelectedStatuses(next);
              setListState({ statuses: [...next].sort() });
            }}
          />
          <details className="fieldAuthorityHint">
            <summary>ⓘ 字段去向说明</summary>
            <p>工厂、采购单价、中文品名保存后自动记住到产品库，下次同产品默认带出。其余字段只属于本单。要修改产品长期资料，点行内齿轮进产品维护。</p>
          </details>
          <BusinessDataTable
            ariaLabel="采购明细池"
            columns={purchaseLinePoolDataColumns}
            emptyText={
              showMissingOnly
                ? "暂无缺工厂或采购单价的采购明细"
                : listQuery.trim() || selectedStatuses.size
                  ? "当前筛选无匹配采购订单"
                  : "暂无采购明细"
            }
            getRowKey={(group) => group.orderNo}
            loading={poolLoading && !linePoolOrderSummaries.length}
            rows={pagedPoolGroups}
            scrollContainerRef={scrollContainerRef}
            skeletonRows={8}
            tableClassName="responsiveBusinessTable purchaseLinePoolTable"
            tableKey="purchase-line-pool"
            wrapClassName="responsiveTableWrap purchaseLinePoolWrap"
            rowClassName={() => "businessParentRow purchaseLinePoolParentRow"}
            toolbar={({ resetWidths, columnSettings }) => <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />}
            renderAfterRow={(group, _rowIndex, visibleColumnCount, visibleColumns, _visibleWidths, getPinnedCellState) => (
              <>
                {expandedPurchaseOrderNos.has(group.orderNo) && loadingPurchaseOrderNos.has(group.orderNo) && !group.rows.length ? (
                  <TableSkeletonRows rows={3} columns={visibleColumnCount} />
                ) : null}
                {expandedPurchaseOrderNos.has(group.orderNo)
                  ? group.rows.map((row) => (
                      <tr
                        key={row.line_id}
                        className={[
                          "businessChildRow",
                          row.source_pi_exists === false ? "invalidBusinessRow" : "",
                          row.source_product_deleted ? "sourceDeletedRow" : "",
                        ].filter(Boolean).join(" ")}
                      >
                        <PersistentTableCells columns={visibleColumns} getPinnedCellState={getPinnedCellState}>
                          {visibleColumns.map((column) => (
                            <td key={column.key} className={purchaseLinePoolCellClassName(column.key, row)}>
                              {renderPurchasePoolCell(column.key, row)}
                            </td>
                          ))}
                        </PersistentTableCells>
                      </tr>
                    ))
                  : null}
              </>
            )}
          />
          {locallyFilteredOrderSummaries.length ? (
            <div className="businessTablePager">
              <select
                aria-label="采购明细池每页条数"
                value={poolPageSize}
                onChange={(event) => {
                  const nextPageSize = Number(event.target.value);
                  invalidatePurchasePoolQueries();
                  setListState({ page: 1 });
                  void loadPurchaseLinePool({
                    silent: true,
                    nextPage: 1,
                    nextCursor: null,
                    nextPageSize,
                    resetCursorHistory: true,
                  });
                  try {
                    window.localStorage.setItem(PURCHASE_POOL_PAGE_SIZE_STORAGE_KEY, String(nextPageSize));
                  } catch {
                    // Keep the current-session selection when browser storage is unavailable.
                  }
                }}
              >
                <option value="50">每页 50</option>
                <option value="100">每页 100</option>
                <option value="150">每页 150</option>
                <option value="200">每页 200</option>
              </select>
              <button
                className="secondaryButton denseTableButton"
                disabled={poolLoading || loadingPurchaseOrderNos.size > 0 || poolPageSafe <= 1}
                type="button"
                onClick={() => movePurchasePoolPage("prev")}
              >
                上一页
              </button>
              <span>
                第 {poolPageSafe}/{poolPageCount} 页 · 共 {poolSummary.order_count} 个 ORDER NO / {poolSummary.total} 行
              </span>
              <button
                className="secondaryButton denseTableButton"
                disabled={poolLoading || loadingPurchaseOrderNos.size > 0 || !poolHasMore}
                type="button"
                onClick={() => movePurchasePoolPage("next")}
              >
                下一页
              </button>
            </div>
          ) : null}
        </section>
        {maintenanceProductId ? (
          <ProductMaintenanceModal
            apiBaseUrl={apiBaseUrl}
            productId={maintenanceProductId}
            onClose={() => setMaintenanceProductId(null)}
            onSaved={() => {
              invalidatePurchasePoolQueries();
              void loadPurchaseLinePool({ silent: true });
            }}
          />
        ) : null}
      </WorkspacePage>
    );
}

function renderSummaryMark(mark: string, imagePath: string, inconsistent: boolean, apiBaseUrl: string) {
  const imageSource = imagePath ? normalizeBusinessImageSource(imagePath, apiBaseUrl) : "";
  return (
    <span className="summaryMarkCell">
      <DenseReadonlyCell value={inconsistent ? "多个" : mark || "—"} />
      {imageSource ? <StorageAwareImage alt={mark || "唛头"} className="summaryMarkImage" src={imageSource} /> : null}
    </span>
  );
}



function purchaseLineMissingField(row: PurchaseOrderLinePoolRow, field: string): boolean {
  return (row.missing_fields ?? []).includes(field);
}

function purchaseLinePoolCellClassName(columnKey: string, row: PurchaseOrderLinePoolRow): string | undefined {
  if (columnKey === "factory" && purchaseLineMissingField(row, "工厂")) {
    return "missingPurchaseLineCell";
  }
  if (columnKey === "purchaseUnitPrice" && purchaseLineMissingField(row, "采购单价")) {
    return "missingPurchaseLineCell";
  }
  return undefined;
}

function purchaseLineDenseCellClassName(row: PurchaseOrderLinePoolRow, missingField: string): string | undefined {
  return purchaseLineMissingField(row, missingField) ? "missingPurchaseLineInput" : undefined;
}


function formatPurchaseLineTotal(row: PurchaseOrderLinePoolRow, draft: PurchaseOrderLineUpdatePayload): string {
  const quantity = Number(draft.quantity ?? row.quantity);
  const price = Number(draft.purchase_unit_price ?? row.purchase_unit_price);
  if (!Number.isFinite(quantity) || !Number.isFinite(price)) {
    return row.purchase_total;
  }
  return money(quantity * price);
}

function formatPurchaseLineCreatedAt(value: string): string {
  const formatted = formatBusinessDateTime(value);
  return formatted === "—" ? "-" : formatted;
}

function money(value: number): string {
  return Number.isFinite(value) ? value.toFixed(2) : "0.00";
}

function buildContractAttachmentDraftFromPoolRows(rows: PurchaseOrderLinePoolRow[]): BusinessAttachmentDraft {
  const firstRow = rows[0];
  const purchaseOrderNos = uniqueText(rows.map((row) => row.purchase_order_no));
  const factories = uniqueText(rows.map((row) => row.factory));
  return {
    purchaseOrderId: firstRow?.purchase_order_id ?? "",
    purchaseOrderNo: purchaseOrderNos.join("/") || firstRow?.purchase_order_no || "",
    documentNumber: buildInitialBusinessNumber("ATT"),
    supplierName: factories.length === 1 ? factories[0] : "",
    purchaseOrderLineIds: rows.map((row) => row.line_id),
    orderNos: uniqueText(rows.map((row) => row.order_no)),
  };
}
