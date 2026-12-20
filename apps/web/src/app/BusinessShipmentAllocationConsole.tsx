"use client";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { ShipmentConfirmation } from "@/components/SharedShipment";

import {
  worklistGroupKeyForRow,
  inboundOrderTargetsForRows,
  inboundOrderTargetsForSelectionEntries,
  mergeInboundOrderTargets,
} from "@/lib/worklistInboundTargets";
import { formatColumnNumber } from "@/lib/displayPreferences";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";

import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveFailures } from "@/components/page/useAutosaveFailures";

import { ChevronDown, ChevronRight, Copy, FileDown, ListChecks, PackagePlus, Pin, RotateCcw, Settings, SquareCheckBig, Trash2, Truck, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { ClipboardEvent } from "react";

import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { BusinessDataTable } from "@/components/BusinessDataTable";
import { CartonSettingsDialog } from "@/components/CartonSettingsDialog";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { TableSkeletonRows } from "@/components/BusinessSkeleton";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { DenseReadonlyCell } from "@/components/DenseEditableCell";
import { ProductCatalogPickerTable } from "@/components/ProductCatalogPickerTable";
import { TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import { useInboundOrderStates } from "@/hooks/useInboundOrderStates";
import {
  BusinessDialog,
  useBusinessLeaveParticipant,
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  WorkspacePage,
} from "@/components/page";
import { toggleStatusSelection } from "@/lib/businessListFilters";
import { isBusinessRequestAbort } from "@/lib/businessQueryCache";
import { businessDataTableSelectionState } from "@/lib/businessDataTable";
import {
  downloadInboundOrder,
  generateWorklistInboundOrder,
} from "@/lib/inboundOrders";
import type { InboundOrderTarget, InboundOrderTriggerKind } from "@/lib/inboundOrders";
import { inboundOrderStateKey } from "@/lib/inboundOrderState";
import {
  buildProductCatalogPickerRequest,
  productToManualAllocationDraftPatch,
} from "@/lib/productCatalogPicker";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { findSameColumnCellInput } from "@/lib/gridNavigation";
import { applyGridPaste, parseGridClipboardText } from "@/lib/gridClipboard";
import {
  addWorklistRowsToShipment,
  createManualWorklistRow,
  deleteWorklistGroup,
  deleteWorklistRow,
  duplicateWorklistRow,
  fetchWorklistGroupChildren,
  fetchWorklistGroupPage,
  fetchWorklistImportCandidates,
  fetchWorklistSearch,
  importWorklistRows,
  resolveShipmentWorklistSelection,
  saveWorklistRow,
  toggleWorklistForceCompletedBatch,
  toggleWorklistGroupPin,
} from "@/lib/shipmentWorkflow";
import type {
  CursorPage,
  WorklistGroupSummary,
  WorklistImportCandidate,
  WorklistRow,
  WorklistRowPatch,
  WorklistSearchGroupItem,
  WorklistSearchItem,
} from "@/lib/shipmentWorkflow";
import { CustomerIdentityPicker } from "@/components/CustomerIdentityPicker";
import { fetchProductCatalogPage } from "@/lib/products";
import type { ProductCatalogListItem } from "@/lib/products";
import { STEP_BLURBS } from "@/lib/uiGlossary";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import {
  createWorklistGroupCache,
  type WorklistGroupCache,
  type WorklistGroupCacheRequest,
} from "@/lib/worklistGroupCache";
import {
  applyResolvedWorklistSelection,
  mergeSelectionFacts,
  pruneDeletedSelectionEntries,
  selectedShipmentSummary,
  worklistSelectionEntryFromRow,
} from "@/lib/worklistSelection";
import type { WorklistSelectionEntry } from "@/lib/worklistSelection";
import { WorklistChildRow } from "./shipment-worklist/WorklistChildRow";
import { ShipmentTargetDialog } from "./shipment-worklist/ShipmentTargetDialog";
import {
  commitInboundDraft,
  filterWorklistRowsByStatusScope,
  worklistGroupManagementCount,
  worklistGroupProductionCompleted,
  worklistRowMatchesStatusScope,
} from "./shipment-worklist/worklistInteractions";

const defaultApiBaseUrl = process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL;
const operatorAccountId = "admin-1";
const WORKLIST_PAGE_SIZE_STORAGE_KEY = "mu-contract.shipment-allocation.page-size";
const WORKLIST_PAGE_SIZE_OPTIONS = [20, 50, 100] as const;
const WORKLIST_ALL_PAGE_SIZE = 100;

const shipmentWorklistColumns: BusinessTableColumn[] = [
  { key: "select", label: "选择", width: 42, minWidth: 38, maxWidth: 52 },
  { key: "orderNo", label: "ORDER NO", width: 96, minWidth: 24, maxWidth: 150 },
  { key: "purchaseContractNo", label: "采购合同号", width: 126, minWidth: 24, maxWidth: 190 },
  { key: "productName", label: "品名", width: 142, minWidth: 24, maxWidth: 240 },
  { key: "itemNo", label: "货号", width: 92, minWidth: 24, maxWidth: 140 },
  { key: "piQuantity", label: "PI 数量", width: 76, minWidth: 24, maxWidth: 110 },
  { key: "actualQuantity", label: "实际数量", width: 92, minWidth: 24, maxWidth: 126 },
  { key: "remainingQuantity", label: "剩余数量", width: 82, minWidth: 24, maxWidth: 116 },
  { key: "unit", label: "单位", width: 54, minWidth: 24, maxWidth: 76 },
  { key: "factory", label: "工厂名称", width: 110, minWidth: 24, maxWidth: 190 },
  { key: "packages", label: "外箱数", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "unitGrossWeight", label: "单件毛重", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "grossWeight", label: "毛重", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "unitNetWeight", label: "单件净重", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "netWeight", label: "净重", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "production", label: "生产", width: 54, minWidth: 24, maxWidth: 80 },
  { key: "inboundOperationNo", label: "进仓", width: 126, minWidth: 24, maxWidth: 240 },
  { key: "unitCbm", label: "单件体积", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "cbm", label: "体积", width: 82, minWidth: 24, maxWidth: 110 },
  { key: "purchasePrice", label: "采购单价（RMB）", width: 104, minWidth: 24, maxWidth: 140 },
  { key: "purchaseTotal", label: "采购总价（RMB）", width: 112, minWidth: 24, maxWidth: 150 },
  { key: "salesPrice", label: "销售单价（USD）", width: 104, minWidth: 24, maxWidth: 140 },
  { key: "salesTotal", label: "销售总价（USD）", width: 112, minWidth: 24, maxWidth: 150 },
  { key: "status", label: "状态", width: 104, minWidth: 24, maxWidth: 138 },
  { key: "actions", label: "操作", width: 138, minWidth: 132, maxWidth: 166 },
];

const worklistStatusOrder = ["待出货", "部分出货", "已出货", "部分生成发票", "全部生成发票"];
const numericColumnKeys = new Set([
  "piQuantity",
  "actualQuantity",
  "remainingQuantity",
  "purchasePrice",
  "purchaseTotal",
  "salesPrice",
  "salesTotal",
  "packages",
  "unitGrossWeight",
  "grossWeight",
  "unitNetWeight",
  "netWeight",
  "unitCbm",
  "cbm",
]);

type WorklistEditableField =
  | "actual_quantity"
  | "actual_packages"
  | "actual_gross_weight"
  | "actual_net_weight"
  | "actual_cbm";

type WorklistRowDraft = Record<WorklistEditableField, string>;
type EditableWorklistPatch = Omit<WorklistRowPatch, "row_id" | "expected_version">;
type PendingWorklistRowSave = {
  row: WorklistRow;
  patch: EditableWorklistPatch;
};
type WorklistPageSize = (typeof WORKLIST_PAGE_SIZE_OPTIONS)[number] | "all";
type ManualWorklistDraft = {
  customer_profile_read_id: string;
  customer_profile_target_id: string;
  customer_address: string;
  customer_phone: string;
  consignee: string;
  mark: string;
  order_no: string;
  customer_id: string;
  customer_name: string;
  muledger_customer_id: string;
  product_id: string;
  item_no: string;
  product_name: string;
  product_category: string;
  factory: string;
  quantity: string;
  unit: string;
  purchase_unit_price: string;
  sales_unit_price: string;
  outer_capacity: string;
  outer_gross_weight: string;
  outer_net_weight: string;
  outer_volume: string;
};

const worklistPasteColumnFieldMap: Partial<Record<string, WorklistEditableField>> = {
  actualQuantity: "actual_quantity",
  packages: "actual_packages",
  grossWeight: "actual_gross_weight",
  netWeight: "actual_net_weight",
  cbm: "actual_cbm",
};
const editablePasteFields = new Set(Object.values(worklistPasteColumnFieldMap).filter(field => field !== undefined));

type BusinessShipmentAllocationConsoleProps = {
  onGoToShipment?: (shipmentId: string) => void;
};

export function BusinessShipmentAllocationConsole({
  onGoToShipment,
}: BusinessShipmentAllocationConsoleProps) {
  const displayPreferences = useDisplayPreferences();
  const {
    currentTabStateReady,
    listState,
    pruneIds,
    scrollContainerRef,
    setExpandedIds,
    setListState,
    setSelectedIds,
  } = useBusinessScreenState("allocation", "shipment-worklist");
  const [worklistRows, setWorklistRows] = useState<WorklistRow[]>([]);
  const [groups, setGroups] = useState<WorklistGroupSummary[]>([]);
  const [childrenByGroup, setChildrenByGroup] = useState<Record<string, WorklistRow[]>>({});
  const [expandedGroupIds, setExpandedGroupIds] = useState<Set<string>>(() => new Set());
  const [loadingGroupIds, setLoadingGroupIds] = useState<Set<string>>(() => new Set());
  const [rowDrafts, setRowDrafts] = useState<Record<string, WorklistRowDraft>>({});
  const [selectedEntries, setSelectedEntries] = useState<Map<string, WorklistSelectionEntry>>(() => new Map());
  const [searchItems, setSearchItems] = useState<WorklistSearchItem[]>([]);
  const shareScope = useRef("all");
  const [query, setQuery] = useState(listState.query);
  const [appliedQuery, setAppliedQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [appliedStatuses, setAppliedStatuses] = useState<string[]>(() => [...listState.statuses]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [worklistPage, setWorklistPage] = useState(Math.max(1, listState.page));
  const [worklistPageSize, setWorklistPageSize] = useState<WorklistPageSize>(() => initialWorklistPageSize());
  const [worklistPageCursors, setWorklistPageCursors] = useState<Array<string | null>>([null]);
  const [loadingPage, setLoadingPage] = useState(true);
  const [savingRowIds, setSavingRowIds] = useState<Set<string>>(() => new Set());
  const [operation, setOperation] = useState<string | null>(null);
  const [cartonRow, setCartonRow] = useState<WorklistRow | null>(null);
  const [inboundOperations, setInboundOperations] = useState<Set<string>>(() => new Set());
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const [importOpen, setImportOpen] = useState(false);
  const [importCandidates, setImportCandidates] = useState<WorklistImportCandidate[]>([]);
  const [selectedImportLineIds, setSelectedImportLineIds] = useState<string[]>([]);
  const [importNextCursor, setImportNextCursor] = useState<string | null>(null);
  const [importHasMore, setImportHasMore] = useState(false);
  const [importLoading, setImportLoading] = useState(false);
  const [manualOpen, setManualOpen] = useState(false);
  const [manualCustomerPickerOpen, setManualCustomerPickerOpen] = useState(false);
  const [manualDraft, setManualDraft] = useState<ManualWorklistDraft>(() => emptyManualWorklistDraft());
  const [manualProductQuery, setManualProductQuery] = useState("");
  const [manualProducts, setManualProducts] = useState<ProductCatalogListItem[]>([]);
  const [manualProductLoading, setManualProductLoading] = useState(false);
  const [countryRow, setCountryRow] = useState<WorklistRow | null>(null);
  const [targetOpen, setTargetOpen] = useState(false);
  const [worklistDirectoryRestoreComplete, setWorklistDirectoryRestoreComplete] = useState(false);
  const pageAbortRef = useRef<AbortController | null>(null);
  const restoringWorklistStateRef = useRef(false);
  const restoredWorklistStateRef = useRef(false);
  const selectionClearGenerationRef = useRef(0);
  const pendingRowPatchesRef = useRef<Map<string, PendingWorklistRowSave>>(new Map());
  const activeRowSavePromisesRef = useRef<Map<string, Promise<void>>>(new Map());
  const worklistViewGenerationRef = useRef(0);
  const worklistGroupCacheRef = useRef<WorklistGroupCache<WorklistRow[]> | null>(null);
  if (!worklistGroupCacheRef.current) {
    worklistGroupCacheRef.current = createWorklistGroupCache<WorklistRow[]>({
      maxConcurrentPrefetch: 2,
      loader: async (request, signal) => {
        const page = await fetchWorklistGroupChildren({
          apiBaseUrl: defaultApiBaseUrl,
          payload: {
            group_id: request.groupId,
            share_scope: shareScope.current,
            query: request.query,
            statuses: [...request.statuses],
          },
          signal,
        });
        return page.items;
      },
    });
  }

  const allocationAutosave = useAutosaveScheduler(flushPendingRowSave, caught => setError(userFacingErrorMessage(caught)));
  const allocationSaveFailures = useAutosaveFailures();
  useBusinessLeaveParticipant({
    id: "shipment-allocation",
    label: "配货表",
    isDirty: () => pendingRowPatchesRef.current.size > 0,
    isSaving: () => activeRowSavePromisesRef.current.size > 0,
    save: flushPendingRowPatches,
  });

  useEditorRecovery({
    id: "allocation", ready: !loadingPage, label: "配货表",
    dirty: () => pendingRowPatchesRef.current.size > 0,
    capture: () => [...pendingRowPatchesRef.current.values()],
    restore: records => {
      for (const record of records) {
        // The saved row version travels with the recovery patch; the API rejects stale writes.
        stagePendingRowPatch(record.row, record.patch);
        setRowDrafts(current => ({ ...current, [record.row.row_id]: applyWorklistPatchToDraft(draftFromRow(record.row), record.patch) }));
        allocationAutosave.schedule(record.row.row_id);
      }
    },
  });

  useEffect(() => {
    void restoreWorklistState();
    return () => {
      pageAbortRef.current?.abort();
      worklistGroupCacheRef.current?.clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const visibleRows = useMemo(
    () => appliedQuery
      ? searchItems.flatMap((item) => item.kind === "row"
          ? [item.row]
          : expandedGroupIds.has(worklistGroupKey(item.group))
            ? searchGroupChildren(item, childrenByGroup[worklistGroupKey(item.group)] ?? [], appliedStatuses)
            : [])
      : groups.flatMap(group => {
          const groupId = worklistGroupKey(group);
          return expandedGroupIds.has(groupId) ? childrenByGroup[groupId] ?? [] : [];
        }),
    [appliedQuery, appliedStatuses, childrenByGroup, expandedGroupIds, groups, searchItems],
  );
  const displayItems = useMemo<WorklistSearchItem[]>(
    () => appliedQuery
      ? searchItems
      : groups.map((group) => ({
          kind: "group" as const,
          group,
          child_mode: "all" as const,
          matched_child_ids: [],
        })),
    [appliedQuery, groups, searchItems],
  );
  const selectedWorklistRowIds = useMemo(() => [...selectedEntries.keys()], [selectedEntries]);
  const selectedRowGroupIds = useMemo(
    () => Object.fromEntries([...selectedEntries.values()].map((entry) => [entry.rowId, entry.groupId])),
    [selectedEntries],
  );
  const selectionSummary = useMemo(() => selectedShipmentSummary(selectedEntries), [selectedEntries]);
  const selectedShippableEntries = useMemo(
    () => [...selectedEntries.values()].filter((entry) => entry.shipmentEligible),
    [selectedEntries],
  );
  const statusOptions = useMemo(() => {
    const counts = groupStatusCounts(groups);
    return worklistStatusOrder
      .filter((item) => item === "已出货" || (counts[item] ?? 0) > 0 || selectedStatuses.has(item))
      .map((item) => ({ status: item, count: counts[item] ?? 0 }));
  }, [groups, selectedStatuses]);
  const currentGroupIds = useMemo(
    () => appliedQuery
      ? [...new Set(searchItems.map((item) => item.kind === "group" ? worklistGroupKey(item.group) : item.group_id))]
      : groups.map((group) => worklistGroupKey(group)),
    [appliedQuery, groups, searchItems],
  );
  const currentGroupIdSignature = currentGroupIds.join("\n");
  const inboundOrderTargets = useMemo(
    () => mergeInboundOrderTargets(
      displayItems
        .filter((item): item is WorklistSearchGroupItem => item.kind === "group")
        .map((item) => ({ trigger_kind: "parent", trigger_id: worklistGroupKey(item.group) })),
      displayItems
        .filter((item) => item.kind === "row")
        .map((item) => ({ trigger_kind: "child", trigger_id: item.row.row_id })),
      worklistRows.map((row) => ({ trigger_kind: "child", trigger_id: row.row_id })),
    ),
    [displayItems, worklistRows],
  );
  const {
    states: inboundOrderStates,
    invalidate: invalidateInboundOrderStates,
    refreshTargets: refreshInboundOrderTargets,
    refreshAll: refreshAllInboundOrderStates,
  } = useInboundOrderStates({
    apiBaseUrl: defaultApiBaseUrl,
    targets: inboundOrderTargets,
    onError: (caught) => setError(userFacingErrorMessage(caught)),
  });

  useEffect(() => {
    if (loadingPage || !displayItems.length) {
      return;
    }
    const timer = window.setTimeout(() => {
      displayItems
        .filter((item): item is WorklistSearchGroupItem => item.kind === "group")
        .slice(0, 6)
        .forEach((item) => prefetchGroupChildren(item));
    }, 0);
    return () => window.clearTimeout(timer);
    // Prefetch helpers read the current query/status values embedded in displayItems.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appliedQuery, appliedStatuses, displayItems, loadingPage]);

  useEffect(() => {
    if (
      !currentTabStateReady ||
      !worklistDirectoryRestoreComplete ||
      loadingPage ||
      restoringWorklistStateRef.current ||
      restoredWorklistStateRef.current
    ) {
      return;
    }
    restoringWorklistStateRef.current = true;
    void restoreWorklistInteractionState();
    // Restore only after the requested parent cursor page has resolved.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentGroupIdSignature, currentTabStateReady, loadingPage, worklistDirectoryRestoreComplete]);

  useEffect(() => {
    if (restoredWorklistStateRef.current) {
      setExpandedIds([...expandedGroupIds].sort());
    }
  }, [expandedGroupIds, setExpandedIds]);

  useEffect(() => {
    if (restoredWorklistStateRef.current) {
      setSelectedIds([...selectedWorklistRowIds].sort());
    }
  }, [selectedWorklistRowIds, setSelectedIds]);

  const selectedStatusSignature = [...selectedStatuses].sort().join("\n");
  const appliedStatusSignature = [...appliedStatuses].sort().join("\n");

  useEffect(() => {
    if (!worklistDirectoryRestoreComplete) {
      return;
    }
    const nextQuery = query.trim();
    const nextStatuses = selectedStatusSignature ? selectedStatusSignature.split("\n") : [];
    if (nextQuery === appliedQuery && selectedStatusSignature === appliedStatusSignature) {
      return;
    }
    const timer = window.setTimeout(() => {
      setListState({ query: nextQuery, statuses: nextStatuses, page: 1 });
      void loadWorklist({
        query: nextQuery,
        statuses: nextStatuses,
        cursor: null,
        nextPage: 1,
        resetCursorHistory: true,
      });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      pageAbortRef.current?.abort();
    };
    // loadWorklist intentionally remains latest-wins through pageAbortRef.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [appliedQuery, appliedStatusSignature, query, selectedStatusSignature, worklistDirectoryRestoreComplete]);

  const selectedCurrentGroupCount = useMemo(() => {
    const counted = new Set<string>();
    if (appliedQuery) {
      for (const item of searchItems) {
        if (item.kind === "row") {
          if (selectedEntries.has(item.row.row_id)) {
            counted.add(item.row.row_id);
          }
          continue;
        }
        const groupId = worklistGroupKey(item.group);
        if (item.child_mode === "matched") {
          for (const rowId of item.matched_child_ids) {
            if (selectedEntries.has(rowId)) {
              counted.add(rowId);
            }
          }
          continue;
        }
        for (const entry of selectedEntries.values()) {
          if (
            entry.groupId === groupId
            && worklistRowMatchesStatusScope(item.group, entry.status, appliedStatuses)
          ) {
            counted.add(entry.rowId);
          }
        }
      }
      return counted.size;
    }
    const groupsById = new Map(groups.map((group) => [worklistGroupKey(group), group]));
    for (const entry of selectedEntries.values()) {
      const group = groupsById.get(entry.groupId);
      if (group && worklistRowMatchesStatusScope(group, entry.status, appliedStatuses)) {
        counted.add(entry.rowId);
      }
    }
    return counted.size;
  }, [appliedQuery, appliedStatuses, groups, searchItems, selectedEntries]);
  const currentSelectableCount = useMemo(
    () => appliedQuery
      ? searchItems.reduce(
          (total, item) => total + (item.kind === "row"
            ? 1
            : item.child_mode === "matched"
              ? item.matched_child_ids.length
              : worklistGroupManagementCount(item.group, appliedStatuses)),
          0,
        )
      : groups.reduce(
          (total, group) => total + worklistGroupManagementCount(group, appliedStatuses),
          0,
        ),
    [appliedQuery, appliedStatuses, groups, searchItems],
  );
  const currentSelectionState = businessDataTableSelectionState(currentSelectableCount, selectedCurrentGroupCount);
  const allVisibleSelected = currentSelectionState === "checked";
  const manualQuantityNumber = Number(manualDraft.quantity.trim().replace(/,/g, ""));
  const manualCreateReady = useMemo(
    () =>
      Boolean(
        manualDraft.order_no.trim() &&
          manualDraft.customer_id &&
          manualDraft.muledger_customer_id &&
          manualDraft.product_id &&
          manualDraft.factory.trim() &&
          Number.isFinite(manualQuantityNumber) &&
          manualQuantityNumber > 0,
      ),
    [
      manualDraft.customer_id,
      manualDraft.factory,
      manualDraft.muledger_customer_id,
      manualDraft.order_no,
      manualDraft.product_id,
      manualQuantityNumber,
    ],
  );

  async function loadWorklist({
    query: nextQuery,
    statuses,
    cursor = null,
    nextPage = 1,
    nextPageSize = worklistPageSize,
    resetCursorHistory = false,
    preserveView = false,
  }: {
    query: string;
    statuses: string[];
    cursor?: string | null;
    nextPage?: number;
    nextPageSize?: WorklistPageSize;
    resetCursorHistory?: boolean;
    preserveView?: boolean;
  }): Promise<CursorPage<WorklistGroupSummary> | CursorPage<WorklistSearchItem> | null> {
    if (pendingRowPatchesRef.current.size || activeRowSavePromisesRef.current.size) {
      try { await flushPendingRowPatches(); }
      catch (caught) { setError(userFacingErrorMessage(caught)); return null; }
    }
    pageAbortRef.current?.abort();
    const controller = new AbortController();
    pageAbortRef.current = controller;
    setLoadingPage(true);
    setError(null);
    try {
      const normalizedQuery = nextQuery.trim();
      const searching = Boolean(normalizedQuery);
      const page = searching
        ? nextPageSize === "all"
          ? await fetchAllWorklistSearch(normalizedQuery, statuses, controller.signal)
          : await fetchWorklistSearch({
              apiBaseUrl: defaultApiBaseUrl,
              payload: {
                query: normalizedQuery,
                statuses,
                include_completed_groups: statuses.includes("已出货"), share_scope: shareScope.current,
                cursor,
                page_size: nextPageSize,
              },
              signal: controller.signal,
            })
        : nextPageSize === "all"
          ? await fetchAllWorklistGroups(statuses, controller.signal)
          : await fetchWorklistGroupPage({
              apiBaseUrl: defaultApiBaseUrl,
              payload: {
                query: null,
                statuses,
                include_completed_groups: statuses.includes("已出货"), share_scope: shareScope.current,
                cursor,
                page_size: nextPageSize,
              },
              signal: controller.signal,
            });
      if (pageAbortRef.current !== controller) {
        return null;
      }
      const nextGroups = searching
        ? (page.items as WorklistSearchItem[]).flatMap(item => item.kind === "group" ? [item.group] : [])
        : page.items as WorklistGroupSummary[];
      const retainedExpanded = preserveView
        ? nextGroups.map(worklistGroupKey).filter(id => expandedGroupIds.has(id)) : [];
      const refreshedChildren: Record<string, WorklistRow[]> = {};
      if (preserveView) {
        await Promise.all(retainedExpanded.map(async groupId => {
          const item = searching ? (page.items as WorklistSearchItem[]).find(
            (candidate): candidate is WorklistSearchGroupItem => candidate.kind === "group" && worklistGroupKey(candidate.group) === groupId,
          ) : undefined;
          const cache = worklistGroupCacheRef.current;
          cache?.invalidate(groupId);
          if (cache) refreshedChildren[groupId] = await cache.promote(groupCacheRequest(groupId, item));
        }));
        if (pageAbortRef.current !== controller) return null;
      }
      const summary = page.summary as Record<string, unknown> | undefined;
      const calculationWarningsValue = summary?.calculation_alerts ?? summary?.calculation_warnings;
      const calculationWarnings = Array.isArray(calculationWarningsValue)
        ? calculationWarningsValue.filter((item): item is string => typeof item === "string" && Boolean(item.trim()))
        : [];
      if (calculationWarnings.length) {
        businessNotice.warn("worklist-calculation", {
          title: "配货数据需要检查",
          summary: calculationWarnings.join("\n"),
          persist: true,
        });
      } else {
        businessNotice.clear("worklist-calculation");
      }
      worklistViewGenerationRef.current += 1;
      if (searching) {
        const items = page.items as WorklistSearchItem[];
        setSearchItems(items);
        setGroups(items.flatMap((item) => item.kind === "group" ? [item.group] : []));
      } else {
        setSearchItems([]);
        setGroups(page.items as WorklistGroupSummary[]);
      }
      setChildrenByGroup(refreshedChildren);
      setExpandedGroupIds(new Set(retainedExpanded));
      setLoadingGroupIds(new Set());
      const nextRows = flattenChildren(nextGroups, refreshedChildren);
      setWorklistRows(nextRows);
      setRowDrafts(current => preserveView ? reconcileRowDrafts(current, nextRows) : {});
      if (preserveView) setSelectedEntries(current => mergeSelectionFacts(current,
        nextRows.map(row => worklistSelectionEntryFromRow(row, worklistGroupKeyForRow(row)))));
      setAppliedQuery(normalizedQuery);
      setAppliedStatuses([...statuses]);
      setWorklistPage(nextPageSize === "all" ? 1 : nextPage);
      setWorklistPageSize(nextPageSize);
      setWorklistPageCursors((current) => {
        const next = resetCursorHistory || nextPageSize === "all" ? [null] : [...current];
        next[nextPage - 1] = cursor;
        return next.slice(0, nextPage);
      });
      setNextCursor(page.nextCursor);
      setHasMore(page.hasMore);
      return page;
    } catch (caught) {
      if (!isBusinessRequestAbort(caught)) {
        setError(userFacingErrorMessage(caught));
      }
      return null;
    } finally {
      if (pageAbortRef.current === controller) {
        setLoadingPage(false);
      }
    }
  }

  async function restoreWorklistState() {
    const targetPage = worklistPageSize === "all" ? 1 : Math.max(1, listState.page);
    let cursor: string | null = null;
    let reachedPage = 0;
    try {
      for (let pageNumber = 1; pageNumber <= targetPage; pageNumber += 1) {
        const page = await loadWorklist({
          query: listState.query,
          statuses: listState.statuses,
          cursor,
          nextPage: pageNumber,
          resetCursorHistory: pageNumber === 1,
        });
        if (!page) {
          break;
        }
        reachedPage = pageNumber;
        if (pageNumber >= targetPage || !page.nextCursor) {
          break;
        }
        cursor = page.nextCursor;
      }
      if (reachedPage > 0 && reachedPage !== listState.page) {
        setListState({ page: reachedPage });
      }
    } finally {
      setWorklistDirectoryRestoreComplete(true);
    }
  }

  async function fetchAllWorklistGroups(statuses: string[], signal: AbortSignal) {
    const items: WorklistGroupSummary[] = [];
    let cursor: string | null = null;
    let hasMorePages = true;
    while (hasMorePages) {
      const page = await fetchWorklistGroupPage({
        apiBaseUrl: defaultApiBaseUrl,
        payload: {
          query: null,
          statuses,
          include_completed_groups: statuses.includes("已出货"), share_scope: shareScope.current,
          cursor,
          page_size: WORKLIST_ALL_PAGE_SIZE,
        },
        signal,
      });
      items.push(...page.items);
      cursor = page.nextCursor;
      hasMorePages = Boolean(page.hasMore && cursor);
    }
    return { items, nextCursor: null, hasMore: false, summary: { group_count: items.length } };
  }

  async function fetchAllWorklistSearch(
    nextQuery: string,
    statuses: string[],
    signal: AbortSignal,
  ) {
    const items: WorklistSearchItem[] = [];
    let cursor: string | null = null;
    let hasMorePages = true;
    while (hasMorePages) {
      const page = await fetchWorklistSearch({
        apiBaseUrl: defaultApiBaseUrl,
        payload: {
          query: nextQuery,
          statuses,
          include_completed_groups: statuses.includes("已出货"), share_scope: shareScope.current,
          cursor,
          page_size: WORKLIST_ALL_PAGE_SIZE,
        },
        signal,
      });
      items.push(...page.items);
      cursor = page.nextCursor;
      hasMorePages = Boolean(page.hasMore && cursor);
    }
    return { items, nextCursor: null, hasMore: false, summary: { result_count: items.length } };
  }

  async function reloadAppliedWorklist() {
    await loadWorklist({
      query: appliedQuery,
      statuses: appliedStatuses,
      nextPage: worklistPage,
      cursor: worklistPageCursors[worklistPage - 1] ?? null,
      preserveView: true,
    });
    window.setTimeout(() => void refreshAllInboundOrderStates(), 0);
  }

  function moveWorklistPage(direction: "prev" | "next") {
    if (worklistPageSize === "all") {
      return;
    }
    if (direction === "next") {
      if (!nextCursor) {
        return;
      }
      const nextPage = worklistPage + 1;
      void loadWorklist({
        query: appliedQuery,
        statuses: appliedStatuses,
        cursor: nextCursor,
        nextPage,
      }).then((page) => {
        if (page) {
          setListState({ page: nextPage });
        }
      });
      return;
    }
    const previousPage = Math.max(1, worklistPage - 1);
    void loadWorklist({
      query: appliedQuery,
      statuses: appliedStatuses,
      cursor: worklistPageCursors[previousPage - 1] ?? null,
      nextPage: previousPage,
    }).then((page) => {
      if (page) {
        setListState({ page: previousPage });
      }
    });
  }

  function updateWorklistPageSize(value: string) {
    const nextPageSize: WorklistPageSize = value === "all" ? "all" : Number(value) as WorklistPageSize;
    if (nextPageSize !== "all" && !WORKLIST_PAGE_SIZE_OPTIONS.includes(nextPageSize)) {
      return;
    }
    try {
      window.localStorage.setItem(WORKLIST_PAGE_SIZE_STORAGE_KEY, String(nextPageSize));
    } catch {
      // Keep the current-session selection when browser storage is unavailable.
    }
    setListState({ page: 1 });
    void loadWorklist({
      query: appliedQuery,
      statuses: appliedStatuses,
      cursor: null,
      nextPage: 1,
      nextPageSize,
      resetCursorHistory: true,
    });
  }

  function groupCacheRequest(
    groupId: string,
    searchItem?: WorklistSearchGroupItem,
  ): WorklistGroupCacheRequest {
    const item = searchItem ?? searchItems.find(
      (candidate): candidate is WorklistSearchGroupItem =>
        candidate.kind === "group" && worklistGroupKey(candidate.group) === groupId,
    );
    return {
      groupId,
      childMode: appliedQuery && item ? item.child_mode : "all",
      matchedChildIds: appliedQuery && item ? item.matched_child_ids : [],
      query: appliedQuery || null,
      statuses: appliedStatuses,
    };
  }

  function prefetchGroupChildren(item: WorklistSearchItem) {
    if (item.kind !== "group") {
      return;
    }
    const groupId = worklistGroupKey(item.group);
    if (Object.prototype.hasOwnProperty.call(childrenByGroup, groupId)) {
      return;
    }
    worklistGroupCacheRef.current?.prefetch(groupCacheRequest(groupId, item));
  }

  async function loadGroupChildren(groupId: string, force = false): Promise<WorklistRow[]> {
    const viewGeneration = worklistViewGenerationRef.current;
    const request = groupCacheRequest(groupId);
    const cache = worklistGroupCacheRef.current;
    if (!cache) {
      return [];
    }
    if (force) {
      cache.invalidate(groupId);
    } else {
      const loaded = childrenByGroup[groupId] ?? cache.get(request);
      if (loaded) {
        replaceGroupChildren(groupId, loaded);
        return loaded;
      }
    }
    setLoadingGroupIds((current) => new Set(current).add(groupId));
    setError(null);
    try {
      const rows = await cache.promote(request);
      if (worklistViewGenerationRef.current === viewGeneration) {
        replaceGroupChildren(groupId, rows);
        return rows;
      }
      return [];
    } catch (caught) {
      if (!isBusinessRequestAbort(caught)) {
        setError(userFacingErrorMessage(caught));
      }
      return [];
    } finally {
      if (worklistViewGenerationRef.current === viewGeneration) {
        setLoadingGroupIds((current) => {
          const next = new Set(current);
          next.delete(groupId);
          return next;
        });
      }
    }
  }

  async function restoreWorklistInteractionState() {
    const selectionGeneration = selectionClearGenerationRef.current;
    const groupIds = currentGroupIds;
    let resolvedRows: Array<{ row_id: string; group_id: string }> = [];
    try {
      const resolved = await resolveSelectableRowsForGroups(groupIds);
      resolvedRows = resolved.rows;
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    }
    const restored = pruneIds({
      validExpandedIds: groupIds,
      validSelectedIds: resolvedRows.map((row) => row.row_id),
    });
    const restoredExpandedIds = new Set(restored.expandedIds);
    const restoredSelectedIds = new Set(restored.selectedIds);
    setExpandedGroupIds(restoredExpandedIds);
    const selectedGroupIds = resolvedRows
      .filter((row) => restoredSelectedIds.has(row.row_id))
      .map((row) => row.group_id);
    const loadedGroups = await Promise.all(
      [...new Set([...restoredExpandedIds, ...selectedGroupIds])].map((groupId) => loadGroupChildren(groupId)),
    );
    const groupByRowId = new Map(resolvedRows.map((row) => [row.row_id, row.group_id]));
    const restoredEntries = loadedGroups
      .flat()
      .filter((row) => restoredSelectedIds.has(row.row_id))
      .map((row) => worklistSelectionEntryFromRow(row, groupByRowId.get(row.row_id) ?? worklistGroupKeyForRow(row)));
    if (selectionGeneration === selectionClearGenerationRef.current) {
      setSelectedEntries(new Map(restoredEntries.map((entry) => [entry.rowId, entry])));
    }
    restoredWorklistStateRef.current = true;
    restoringWorklistStateRef.current = false;
  }

  function replaceGroupChildren(groupId: string, rows: WorklistRow[]) {
    setSelectedEntries((current) => mergeSelectionFacts(
      current,
      rows.map((row) => worklistSelectionEntryFromRow(row, groupId)),
    ));
    setChildrenByGroup((current) => {
      const next = { ...current, [groupId]: rows };
      const loadedRows = flattenChildren(groups, next);
      setWorklistRows(loadedRows);
      setRowDrafts((currentDrafts) => reconcileRowDrafts(currentDrafts, loadedRows));
      return next;
    });
  }

  async function toggleGroupExpanded(groupId: string) {
    if (expandedGroupIds.has(groupId)) {
      setExpandedGroupIds((current) => {
        const next = new Set(current);
        next.delete(groupId);
        return next;
      });
      return;
    }
    setExpandedGroupIds((current) => new Set(current).add(groupId));
    await loadGroupChildren(groupId);
  }

  function replaceRow(saved: WorklistRow) {
    worklistGroupCacheRef.current?.invalidate(worklistGroupKeyForRow(saved));
    const pending = pendingRowPatchesRef.current.get(saved.row_id);
    if (pending) {
      pendingRowPatchesRef.current.set(saved.row_id, { ...pending, row: saved });
    }
    setWorklistRows((current) => current.map((row) => (row.row_id === saved.row_id ? saved : row)));
    setSearchItems((current) => current.map((item) =>
      item.kind === "row" && item.row.row_id === saved.row_id
        ? { ...item, row: saved }
        : item,
    ));
    setChildrenByGroup((current) => {
      const changedGroupIds = new Set<string>();
      const next = Object.fromEntries(
        Object.entries(current).map(([groupId, rows]) => {
          let changed = false;
          const nextRows = rows.map((row) => {
            if (row.row_id !== saved.row_id) {
              return row;
            }
            changed = true;
            return saved;
          });
          if (changed) {
            changedGroupIds.add(groupId);
          }
          return [groupId, nextRows];
        }),
      );
      if (changedGroupIds.size) {
        setGroups((currentGroups) =>
          currentGroups.map((group) => {
            const groupId = worklistGroupKey(group);
            return changedGroupIds.has(groupId)
              ? summarizeLoadedWorklistGroup(group, next[groupId] ?? [])
              : group;
          }),
        );
      }
      return next;
    });
    setRowDrafts((current) => ({ ...current, [saved.row_id]: applyWorklistPatchToDraft(draftFromRow(saved), pendingRowPatchesRef.current.get(saved.row_id)?.patch ?? {}) }));
    setSelectedEntries((current) => {
      const selected = current.get(saved.row_id);
      return selected
        ? mergeSelectionFacts(current, [worklistSelectionEntryFromRow(saved, selected.groupId)])
        : current;
    });
  }

  function updateRowDraft(rowId: string, field: WorklistEditableField, value: string) {
    setRowDrafts((current) => ({
      ...current,
      [rowId]: {
        ...(current[rowId] ?? emptyRowDraft()),
        [field]: value,
      },
    }));
  }

  function stagePendingRowField(
    row: WorklistRow,
    field: WorklistEditableField,
    value: string,
    extraPatch: EditableWorklistPatch = {},
  ) {
    const baseline = draftFromRow(row)[field];
    const existing = pendingRowPatchesRef.current.get(row.row_id);
    const nextPatch = { ...(existing?.patch ?? {}), ...extraPatch };
    if (!activeRowSavePromisesRef.current.has(row.row_id) && sameWorklistFieldValue(value, baseline)) {
      delete nextPatch[field];
      if (field === "actual_quantity") {
        delete nextPatch.mark_actual_quantity_overridden;
      }
    } else {
      nextPatch[field] = value;
    }
    if (hasMeaningfulPatch(nextPatch)) {
      pendingRowPatchesRef.current.set(row.row_id, { row: existing?.row ?? row, patch: nextPatch });
    } else {
      pendingRowPatchesRef.current.delete(row.row_id);
    }
    updateRowDraft(row.row_id, field, value);
    allocationAutosave.schedule(row.row_id);
  }

  function stagePendingRowPatch(row: WorklistRow, patch: EditableWorklistPatch) {
    if (!hasMeaningfulPatch(patch)) {
      return;
    }
    const existing = pendingRowPatchesRef.current.get(row.row_id);
    pendingRowPatchesRef.current.set(row.row_id, {
      row: existing?.row ?? row,
      patch: { ...(existing?.patch ?? {}), ...patch },
    });
  }

  function clearSavedRowPatch(rowId: string, savedPatch: EditableWorklistPatch) {
    const pending = pendingRowPatchesRef.current.get(rowId);
    if (!pending) {
      return;
    }
    const remaining = { ...pending.patch };
    for (const [key, value] of Object.entries(savedPatch)) {
      const pendingValue = remaining[key as keyof EditableWorklistPatch];
      if (samePatchValue(pendingValue, value)) {
        delete remaining[key as keyof EditableWorklistPatch];
      }
    }
    if (hasMeaningfulPatch(remaining)) {
      pendingRowPatchesRef.current.set(rowId, { ...pending, patch: remaining });
    } else {
      pendingRowPatchesRef.current.delete(rowId);
    }
  }

  function runAllocationMutation<T>(
    input: { pendingTitle: string; successTitle: string; action: string; objectType: string; objectId?: string },
    request: () => Promise<T>,
  ): Promise<T> {
    if (!storageMutation.ensureWritable()) {
      return Promise.reject(new Error(storageMutation.reason || "系统当前为只读模式"));
    }
    return businessNotice.run(
      {
        background: input.action === "allocation.row.save",
        pending: {
          title: input.pendingTitle,
          operation: {
            action: input.action,
            objectType: input.objectType,
            objectId: input.objectId,
            actorAccountId: operatorAccountId,
          },
        },
        success: { title: input.successTitle },
        failure: (caught) => ({
          title: `${input.pendingTitle.replace(/^正在/, "")}失败`,
          summary: userFacingErrorMessage(caught),
        }),
      },
      request,
    );
  }

  async function handleGenerateInboundOrder(
    triggerKind: InboundOrderTriggerKind,
    triggerId: string,
    label: string,
  ) {
    if (!fileMutation.ensureWritable()) {
      return;
    }
    const operationKey = `inbound:${triggerKind}:${triggerId}`;
    setInboundOperations((current) => new Set(current).add(operationKey));
    setError(null);
    try {
      const generated = await businessNotice.run(
        {
          pending: { title: `正在生成${label}进仓单` },
          success: { title: `${label}进仓单已生成` },
          failure: (caught) => ({
            title: `${label}进仓单生成失败`,
            summary: userFacingErrorMessage(caught),
          }),
        },
        () => generateWorklistInboundOrder({
          apiBaseUrl: defaultApiBaseUrl,
          triggerKind,
          triggerId,
          actorAccountId: operatorAccountId,
        }),
      );
      downloadInboundOrder(generated);
      await refreshAllInboundOrderStates();
      setStatus(`${label}进仓单已下载`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setInboundOperations((current) => {
        const next = new Set(current);
        next.delete(operationKey);
        return next;
      });
    }
  }

  function persistRowPatch(row: WorklistRow, patch: EditableWorklistPatch): Promise<void> {
    if (!hasMeaningfulPatch(patch)) {
      return Promise.resolve();
    }
    stagePendingRowPatch(row, patch);
    return flushPendingRowSave(row.row_id);
  }

  function flushPendingRowSave(rowId: string): Promise<void> {
    allocationAutosave.cancel(rowId);
    const active = activeRowSavePromisesRef.current.get(rowId);
    if (active) {
      return active;
    }
    const pending = pendingRowPatchesRef.current.get(rowId);
    if (!pending || !hasMeaningfulPatch(pending.patch)) return Promise.resolve();
    const savePromise = (async () => {
      setSavingRowIds((current) => new Set(current).add(rowId));
      setError(null);
      try {
        while (true) {
          const pending = pendingRowPatchesRef.current.get(rowId);
          if (!pending || !hasMeaningfulPatch(pending.patch)) {
            return;
          }
          const normalizedPatch = normalizePendingWorklistPatch(pending.patch);
          const affectedTargets = inboundOrderTargetsForRows([pending.row]);
          invalidateInboundOrderStates(affectedTargets);
          const saved = await runAllocationMutation(
            {
              pendingTitle: "正在保存配货行",
              successTitle: "配货行已保存",
              action: "allocation.row.save",
              objectType: "allocation_row",
              objectId: rowId,
            },
            () => saveWorklistRow({
              apiBaseUrl: defaultApiBaseUrl,
              payload: {
                ...normalizedPatch,
                row_id: rowId,
                expected_version: pending.row.row_version,
                actor_account_id: operatorAccountId,
              },
            }),
          );
          clearSavedRowPatch(rowId, pending.patch);
          allocationSaveFailures.report(rowId, false);
          replaceRow(saved);
          const remaining = pendingRowPatchesRef.current.get(rowId)?.patch;
          if (remaining) {
            setRowDrafts((current) => ({
              ...current,
              [rowId]: applyWorklistPatchToDraft(current[rowId] ?? draftFromRow(saved), remaining),
            }));
          }
          const refreshedTargets = mergeInboundOrderTargets(
            affectedTargets,
            inboundOrderTargetsForRows([saved]),
          );
          invalidateInboundOrderStates(refreshedTargets);
          void refreshInboundOrderTargets(refreshedTargets);
        }
      } catch (caught) {
        allocationSaveFailures.report(rowId, true);
        const message = userFacingErrorMessage(caught);
        setError(message);
        throw new Error(message);
      } finally {
        setSavingRowIds((current) => {
          const next = new Set(current);
          next.delete(rowId);
          return next;
        });
      }
    })();
    activeRowSavePromisesRef.current.set(rowId, savePromise);
    void savePromise.then(
      () => activeRowSavePromisesRef.current.delete(rowId),
      () => activeRowSavePromisesRef.current.delete(rowId),
    );
    return savePromise;
  }

  async function flushPendingRowPatches() {
    await Promise.allSettled([...activeRowSavePromisesRef.current.values()]);
    const results = await Promise.allSettled(
      [...pendingRowPatchesRef.current.keys()].map((rowId) => flushPendingRowSave(rowId)),
    );
    const failed = results.filter((result) => result.status === "rejected");
    if (failed.length || pendingRowPatchesRef.current.size) {
      const labels = [...pendingRowPatchesRef.current.values()].map(
        ({ row }) => `${row.order_no} ${row.product_name ?? ""}`.trim(),
      );
      throw new Error(`以下配货行仍未保存：${labels.join("、") || `${failed.length} 行`}`);
    }
  }

  async function openCartonSettings(row: WorklistRow) {
    try { await flushPendingRowPatches(); setCartonRow(row); }
    catch (caught) { setError(userFacingErrorMessage(caught)); }
  }

  async function commitDecimalField(
    row: WorklistRow,
    field: WorklistEditableField,
    value: string,
    label: string,
  ) {
    updateRowDraft(row.row_id, field, value);
    const normalized = nonNegativeDecimalText(value, label);
    await persistRowPatch(row, { [field]: normalized });
  }

  async function restoreRowField(
    row: WorklistRow,
    field: "actual_quantity" | "packages" | "gross_weight" | "net_weight" | "cbm",
  ) {
    const pending = pendingRowPatchesRef.current.get(row.row_id);
    if (pending) {
      const editableField = restoreFieldToEditableField(field);
      const nextPatch = { ...pending.patch };
      delete nextPatch[editableField];
      if (editableField === "actual_quantity") {
        delete nextPatch.mark_actual_quantity_overridden;
      }
      if (hasMeaningfulPatch(nextPatch)) {
        pendingRowPatchesRef.current.set(row.row_id, { ...pending, patch: nextPatch });
      } else {
        pendingRowPatchesRef.current.delete(row.row_id);
      }
    }
    await persistRowPatch(row, { restore_fields: [field] });
  }

  function handleWorklistTablePaste(event: ClipboardEvent<HTMLTableElement>, visibleColumns: BusinessTableColumn[]) {
    const target = event.target instanceof HTMLElement ? event.target.closest<HTMLElement>("[data-grid-field]") : null;
    const fieldKey = target?.dataset.gridField as WorklistEditableField | undefined;
    const rowKey = target?.closest<HTMLTableRowElement>("tr[data-row-key]")?.dataset.rowKey;
    if (!rowKey?.startsWith("row:") || !fieldKey || !editablePasteFields.has(fieldKey)) return;

    const grid = parseGridClipboardText(event.clipboardData.getData("text/plain"));
    if (!grid) return;
    event.preventDefault();

    const startRowIndex = visibleRows.findIndex(row => row.row_id === rowKey.slice(4));
    if (startRowIndex < 0 || !storageMutation.ensureWritable()) return;
    const updates = new Map<WorklistRow, Partial<Record<WorklistEditableField, string>>>();
    try {
      applyGridPaste({
        grid,
        startFieldKey: fieldKey,
        fieldOrder: visibleColumns.map(column => worklistPasteColumnFieldMap[column.key]),
        apply: (rowOffset, field, value) => {
          const row = visibleRows[startRowIndex + rowOffset];
          if (!row || row.force_completed || operation?.endsWith(row.row_id)) return;
          const rowUpdates = updates.get(row) ?? {};
          rowUpdates[field] = nonNegativeDecimalText(value, worklistEditableFieldLabel(field));
          updates.set(row, rowUpdates);
        },
      });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "粘贴内容包含无效数字");
      return;
    }
    if (updates.size) {
      setRowDrafts(current => {
        const next = { ...current };
        for (const [row, rowUpdates] of updates) {
          next[row.row_id] = { ...(next[row.row_id] ?? draftFromRow(row)), ...rowUpdates };
        }
        return next;
      });
      void persistPastedRows(updates);
    }
    const ignoredRows = Math.max(0, startRowIndex + grid.length - visibleRows.length);
    if (ignoredRows > 0) {
      setStatus(`粘贴超出现有行数，多余 ${ignoredRows} 行已忽略`);
    }
  }

  async function persistPastedRows(updates: Map<WorklistRow, Partial<Record<WorklistEditableField, string>>>) {
    setStatus(`正在保存粘贴的 ${updates.size} 行`);
    try {
      for (const [row, rowUpdates] of updates) {
        const patch: EditableWorklistPatch = { ...rowUpdates };
        if (rowUpdates.actual_quantity !== undefined) {
          patch.mark_actual_quantity_overridden = true;
        }
        await persistRowPatch(row, patch);
      }
      setStatus(`已保存粘贴的 ${updates.size} 行`);
    } catch {
      // persistRowPatch already exposes the row-level error.
    }
  }

  async function handleCopySelectedRow() {
    const entries = [...selectedEntries.values()];
    if (entries.length !== 1) {
      setError(entries.length ? "复制配货行一次只能选择 1 行" : "请先选择要复制的配货行");
      return;
    }
    const [entry] = entries;
    worklistGroupCacheRef.current?.invalidate(entry.groupId);
    setOperation("copy-selected");
    setError(null);
    try {
      await runAllocationMutation(
        {
          pendingTitle: "正在复制配货行",
          successTitle: "配货行已复制",
          action: "allocation.row.copy",
          objectType: "allocation_row",
          objectId: entry.rowId,
        },
        () => duplicateWorklistRow({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { row_id: entry.rowId, actor_account_id: operatorAccountId },
        }),
      );
      await reloadAppliedWorklist();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleDeleteRow(row: WorklistRow) {
    const confirmed = await businessNotice.confirm({
      title: "删除配货行？",
      summary: `确认删除 ${row.order_no || "这条"} ${row.product_name || "配货行"}？`,
      groups: [
        { label: "ORDER NO", items: [row.order_no || "未填写"] },
        { label: "产品", items: [row.product_name || row.item_no || "未填写"] },
      ],
      confirmLabel: "删除",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setOperation(`delete:${row.row_id}`);
    setStatus("正在删除配货行");
    setError(null);
    const affectedTargets = inboundOrderTargetsForRows([row]);
    worklistGroupCacheRef.current?.invalidate(worklistGroupKeyForRow(row));
    invalidateInboundOrderStates(affectedTargets);
    try {
      await runAllocationMutation(
        { pendingTitle: "正在删除配货行", successTitle: "配货行已删除", action: "allocation.row.delete", objectType: "allocation_row", objectId: row.row_id },
        () => deleteWorklistRow({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { row_id: row.row_id, expected_version: row.row_version, actor_account_id: operatorAccountId },
        }),
      );
      setWorklistRows((current) => current.filter((item) => item.row_id !== row.row_id));
      setChildrenByGroup((current) =>
        Object.fromEntries(
          Object.entries(current).map(([groupId, rows]) => [
            groupId,
            rows.filter((item) => item.row_id !== row.row_id),
          ]),
        ),
      );
      setSelectedEntries((current) => pruneDeletedSelectionEntries(current, [row.row_id]));
      await refreshInboundOrderTargets(
        affectedTargets.filter((target) => target.trigger_kind === "parent"),
      );
      setStatus("配货行已删除");
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleBatchForceToggle() {
    const entries = [...selectedEntries.values()];
    if (!entries.length) {
      setError("请先选择要强制完成或撤销的配货行");
      return;
    }
    setOperation("force-toggle-batch");
    setStatus("正在批量切换强制完成状态");
    setError(null);
    try {
      const result = await runAllocationMutation(
        {
          pendingTitle: "正在批量切换强制完成状态",
          successTitle: `已切换 ${entries.length} 行强制完成状态`,
          action: "allocation.row.force_toggle_batch",
          objectType: "allocation_row",
        },
        () => toggleWorklistForceCompletedBatch({
          apiBaseUrl: defaultApiBaseUrl,
          payload: {
            items: entries.map((entry) => ({
              row_id: entry.rowId,
              expected_version: entry.rowVersion,
              expected_force_completed: entry.forceCompleted,
            })),
            actor_account_id: operatorAccountId,
          },
        }),
      );
      const groupByRowId = new Map(entries.map((entry) => [entry.rowId, entry.groupId]));
      for (const saved of result.rows) {
        replaceRow(saved);
      }
      setSelectedEntries((current) => mergeSelectionFacts(
        current,
        result.rows.map((row) => worklistSelectionEntryFromRow(
          row,
          groupByRowId.get(row.row_id) ?? worklistGroupKeyForRow(row),
        )),
      ));
      setStatus(`已切换 ${result.rows.length} 行强制完成状态`);
      await reloadAppliedWorklist();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleProductionChange(row: WorklistRow, productionCompleted: boolean) {
    const optimistic = { ...row, production_completed: productionCompleted };
    replaceRow(optimistic);
    setError(null);
    try {
      await persistRowPatch(row, {
        production_completed: productionCompleted,
        actor_account_id: operatorAccountId,
      });
    } catch (caught) {
      // Keep the desired switch and pending patch for a truthful retry.
      setError(`生产保存失败：${userFacingErrorMessage(caught)}`);
    }
  }

  async function handleInboundOperationCommit(row: WorklistRow, draft: string) {
    const patch = commitInboundDraft(row.inbound_operation_no, draft);
    if (!patch) {
      return;
    }
    await persistRowPatch(row, patch);
  }

  function handleBackendSearch() {
    const nextQuery = query.trim();
    const nextStatuses = [...selectedStatuses].sort();
    setListState({ query: nextQuery, statuses: nextStatuses, page: 1 });
    void loadWorklist({
      query: nextQuery,
      statuses: nextStatuses,
      cursor: null,
      nextPage: 1,
      resetCursorHistory: true,
    });
  }

  function handleClearSearch() {
    if (shareScope.current !== "all") {
      shareScope.current = "all";
      worklistGroupCacheRef.current?.clear();
      clearAllWorklistSelection();
    }
    setQuery("");
    setSelectedStatuses(new Set());
    setListState({ query: "", statuses: [], page: 1 });
    void loadWorklist({
      query: "",
      statuses: [],
      cursor: null,
      nextPage: 1,
      resetCursorHistory: true,
    });
  }

  async function resolveSelectableRowsForGroups(groupIds: string[]) {
    return resolveShipmentWorklistSelection({
      apiBaseUrl: defaultApiBaseUrl,
      payload: {
        group_ids: groupIds, share_scope: shareScope.current,
        query: appliedQuery || null,
        statuses: appliedStatuses,
        mode: "manage",
      },
    });
  }

  async function preloadSelectionGroups(rows: Array<{ row_id: string; group_id: string }>) {
    const directRows = new Map(
      searchItems.flatMap((item) => item.kind === "row" ? [[item.row.row_id, item.row] as const] : []),
    );
    const missingGroupIds = [...new Set(
      rows.filter((row) => !directRows.has(row.row_id)).map((row) => row.group_id),
    )];
    const loadedGroups = await Promise.all(missingGroupIds.map(async (groupId) => ({
      groupId,
      rows: await loadGroupChildren(groupId),
    })));
    const loadedById = new Map(directRows);
    for (const group of loadedGroups) {
      for (const row of group.rows) {
        loadedById.set(row.row_id, row);
      }
    }
    return rows.flatMap((resolved) => {
      const row = loadedById.get(resolved.row_id);
      return row ? [worklistSelectionEntryFromRow(row, resolved.group_id)] : [];
    });
  }

  function applyResolvedSelection(
    entries: WorklistSelectionEntry[],
    resolvedRowIds: string[],
    checked: boolean,
  ) {
    setSelectedEntries((current) => applyResolvedWorklistSelection(
      current,
      entries,
      resolvedRowIds,
      checked,
    ));
  }

  async function toggleVisibleSelection(checked: boolean) {
    const selectionGeneration = selectionClearGenerationRef.current;
    const groupIds = currentGroupIds;
    if (!groupIds.length) {
      return;
    }
    setError(null);
    try {
      const result = await resolveSelectableRowsForGroups(groupIds);
      if (selectionGeneration !== selectionClearGenerationRef.current) return;
      const entries = await preloadSelectionGroups(result.rows);
      if (selectionGeneration !== selectionClearGenerationRef.current) return;
      applyResolvedSelection(entries, result.row_ids, checked);
    } catch (caught) {
      if (selectionGeneration === selectionClearGenerationRef.current) setError(userFacingErrorMessage(caught));
    }
  }

  async function toggleGroupSelection(group: WorklistGroupSummary, checked: boolean) {
    const selectionGeneration = selectionClearGenerationRef.current;
    const groupId = worklistGroupKey(group);
    setError(null);
    try {
      const result = await resolveSelectableRowsForGroups([groupId]);
      if (selectionGeneration !== selectionClearGenerationRef.current) return;
      const entries = await preloadSelectionGroups(result.rows);
      if (selectionGeneration !== selectionClearGenerationRef.current) return;
      applyResolvedSelection(entries, result.row_ids, checked);
    } catch (caught) {
      if (selectionGeneration === selectionClearGenerationRef.current) setError(userFacingErrorMessage(caught));
    }
  }

  function clearAllWorklistSelection() {
    // Cancel pending group/header selections and restoration without changing rows.
    selectionClearGenerationRef.current += 1;
    setSelectedEntries(new Map());
    setSelectedIds([]);
  }

  function toggleSingleRowSelection(row: WorklistRow, checked: boolean) {
    const groupId = worklistGroupKeyForRow(row);
    setSelectedEntries((current) => {
      const next = new Map(current);
      if (checked) {
        const entry = worklistSelectionEntryFromRow(row, groupId);
        next.set(entry.rowId, entry);
      } else {
        next.delete(row.row_id);
      }
      return next;
    });
  }

  async function handleDeleteGroup(group: WorklistGroupSummary) {
    const groupId = worklistGroupKey(group);
    const confirmed = await businessNotice.confirm({
      title: "删除整组配货行？",
      summary: `确认删除整组 ${group.order_no || groupId}？`,
      groups: [
        { label: "ORDER NO", items: [group.order_no || groupId] },
        { label: "影响范围", items: [`整组 ${group.child_count} 行配货明细`] },
      ],
      confirmLabel: "删除整组",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setOperation(`delete-group:${groupId}`);
    setStatus("正在删除整组配货行");
    setError(null);
    const loadedGroupRows = childrenByGroup[groupId] ?? [];
    worklistGroupCacheRef.current?.invalidate(groupId);
    const affectedTargets = mergeInboundOrderTargets(
      [{ trigger_kind: "parent", trigger_id: groupId }],
      inboundOrderTargetsForRows(loadedGroupRows),
    );
    invalidateInboundOrderStates(affectedTargets);
    try {
      await runAllocationMutation(
        { pendingTitle: "正在删除整组配货行", successTitle: "整组配货行已删除", action: "allocation.group.delete", objectType: "allocation_group", objectId: groupId },
        () => deleteWorklistGroup({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { group_id: groupId, purchase_order_id: group.purchase_order_id ?? null, actor_account_id: operatorAccountId },
        }),
      );
      setGroups((current) => current.filter((item) => worklistGroupKey(item) !== groupId));
      setExpandedGroupIds((current) => {
        const next = new Set(current);
        next.delete(groupId);
        return next;
      });
      setChildrenByGroup((current) => {
        const next = { ...current };
        delete next[groupId];
        const loadedRows = flattenChildren(groups, next);
        setWorklistRows(loadedRows);
        return next;
      });
      const deletedRowIds = loadedGroupRows.map((row) => row.row_id);
      setSelectedEntries((current) => {
        const pruned = pruneDeletedSelectionEntries(current, deletedRowIds);
        return new Map([...pruned].filter(([, entry]) => entry.groupId !== groupId));
      });
      setStatus("整组配货行已删除");
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleToggleGroupPin(group: WorklistGroupSummary) {
    const groupId = worklistGroupKey(group);
    const nextPinned = !group.is_pinned;
    setOperation(`pin-group:${groupId}`);
    setStatus(nextPinned ? `正在置顶 ${group.order_no}` : `正在取消置顶 ${group.order_no}`);
    setError(null);
    try {
      await runAllocationMutation(
        {
          pendingTitle: nextPinned ? `正在置顶 ${group.order_no}` : `正在取消置顶 ${group.order_no}`,
          successTitle: nextPinned ? `${group.order_no} 已置顶` : `${group.order_no} 已取消置顶`,
          action: "allocation.group.pin",
          objectType: "allocation_group",
          objectId: groupId,
        },
        () => toggleWorklistGroupPin({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { group_id: groupId, purchase_order_id: group.purchase_order_id ?? null, pinned: nextPinned, actor_account_id: operatorAccountId },
        }),
      );
      setStatus(nextPinned ? `${group.order_no} 已置顶` : `${group.order_no} 已取消置顶`);
      await reloadAppliedWorklist();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function openImportModal() {
    setImportOpen(true);
    setSelectedImportLineIds([]);
    await loadImportCandidates({ cursor: null, append: false });
  }

  async function loadImportCandidates({
    cursor,
    append,
  }: {
    cursor: string | null;
    append: boolean;
  }) {
    setImportLoading(true);
    setError(null);
    try {
      const page = await fetchWorklistImportCandidates({
        apiBaseUrl: defaultApiBaseUrl,
        payload: {
          query: query.trim() || null,
          cursor,
          page_size: 50,
        },
      });
      setImportCandidates((current) => (append ? mergeCandidates(current, page.items) : page.items));
      setImportNextCursor(page.nextCursor);
      setImportHasMore(page.hasMore);
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setImportLoading(false);
    }
  }

  async function handleImportRows() {
    if (!storageMutation.ensureWritable()) {
      return;
    }
    if (!selectedImportLineIds.length) {
      setError("请选择要导入的采购明细");
      return;
    }
    setOperation("import");
    setStatus("正在导入采购明细");
    setError(null);
    invalidateInboundOrderStates(inboundOrderTargets);
    for (const candidate of importCandidates) {
      if (selectedImportLineIds.includes(candidate.purchase_order_line_id)) {
        worklistGroupCacheRef.current?.invalidate(`order:${candidate.order_no}`);
      }
    }
    try {
      const result = await businessNotice.run(
        {
          pending: {
            title: "正在导入采购明细",
            operation: { action: "allocation.import", objectType: "purchase_line", actorAccountId: operatorAccountId },
          },
          success: (output) => ({
            title: "采购明细已导入配货清单",
            groups: [
              { label: "已导入", items: [`${output.created_count} 行`] },
              ...(output.skipped_count ? [{ label: "已跳过", items: [`${output.skipped_count} 行`] }] : []),
            ],
          }),
          successResult: (output) => output.skipped_count ? "partial" : "success",
          failure: (caught) => ({ title: "采购明细导入失败", summary: userFacingErrorMessage(caught) }),
        },
        () => importWorklistRows({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { purchase_order_line_ids: selectedImportLineIds, actor_account_id: operatorAccountId },
        }),
      );
      setImportOpen(false);
      setStatus(`已导入 ${result.created_count} 行，跳过 ${result.skipped_count} 行`);
      await reloadAppliedWorklist();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function openManualRowModal() {
    setManualOpen(true);
    setManualDraft(emptyManualWorklistDraft());
    setManualProductQuery("");
    setManualProducts([]);
  }

  async function loadManualProducts(nextQuery: string) {
    const request = buildProductCatalogPickerRequest({
      query: nextQuery,
      pageSize: 10,
      sort: "pi_usage",
      searchScope: "picker_visible",
    });
    if (!request) {
      setManualProducts([]);
      return;
    }
    setManualProductLoading(true);
    setError(null);
    try {
      const page = await fetchProductCatalogPage({
        apiBaseUrl: defaultApiBaseUrl,
        ...request,
      });
      setManualProducts(page.items.filter((item) => item.is_active));
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setManualProductLoading(false);
    }
  }

  function updateManualDraft(field: keyof ManualWorklistDraft, value: string) {
    setManualDraft((current) => ({ ...current, [field]: value }));
  }

  function selectManualProduct(product: ProductCatalogListItem) {
    setManualDraft((current) => ({
      ...current,
      ...productToManualAllocationDraftPatch(product),
    }));
  }

  async function handleCreateManualRow() {
    if (!manualDraft.order_no.trim()) {
      setError("请先填写 ORDER NO");
      return;
    }
    if (!manualDraft.customer_id || !manualDraft.muledger_customer_id) {
      setError("请先选择客户后再新增配货行");
      return;
    }
    if (!manualDraft.product_id) {
      setError("请选择产品后再新增配货行");
      return;
    }
    if (!manualDraft.factory.trim()) {
      setError("请填写工厂名称后再新增配货行");
      return;
    }
    if (!Number.isFinite(manualQuantityNumber) || manualQuantityNumber <= 0) {
      setError("配货数量必须大于 0");
      return;
    }
    setOperation("manual-create");
    setStatus("正在新增配货行");
    setError(null);
    invalidateInboundOrderStates(inboundOrderTargets);
    worklistGroupCacheRef.current?.invalidate(`order:${manualDraft.order_no.trim()}`);
    try {
      await runAllocationMutation(
        { pendingTitle: "正在新增配货行", successTitle: "配货行新增成功", action: "allocation.row.create", objectType: "allocation_row" },
        () => createManualWorklistRow({
          apiBaseUrl: defaultApiBaseUrl,
          payload: {
          order_no: manualDraft.order_no,
          customer_id: manualDraft.customer_id || null,
          customer_profile_read_id: manualDraft.customer_profile_read_id || undefined,
          customer_profile_target_id: manualDraft.customer_profile_target_id,
          customer_name: manualDraft.customer_name,
          customer_address: manualDraft.customer_address, customer_phone: manualDraft.customer_phone,
          mark: manualDraft.mark, consignee: manualDraft.consignee,
          muledger_customer_id: manualDraft.muledger_customer_id || null,
          product_id: manualDraft.product_id,
          quantity: nonNegativeDecimalText(manualDraft.quantity, "配货数量"),
          factory: manualDraft.factory,
          purchase_unit_price: manualDraft.purchase_unit_price || null,
          sales_unit_price: manualDraft.sales_unit_price || null,
          product_category: manualDraft.product_category || null,
          product_name: manualDraft.product_name || null,
          item_no: manualDraft.item_no || null,
          unit: manualDraft.unit || null,
          outer_capacity: manualDraft.outer_capacity || null,
          outer_gross_weight: manualDraft.outer_gross_weight || null,
          outer_net_weight: manualDraft.outer_net_weight || null,
          outer_volume: manualDraft.outer_volume || null,
            actor_account_id: operatorAccountId,
          },
        }),
      );
      setManualDraft((current) => resetManualWorklistDraftForSameOrder(current));
      setManualProductQuery("");
      setManualProducts([]);
      setStatus("新增成功");
      await reloadAppliedWorklist();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  function openShipmentTargetSelector() {
    if (!selectedShippableEntries.length) {
      const reasons = [...selectedEntries.values()]
        .filter((entry) => !entry.shipmentEligible)
        .map((entry) => `${entry.label}：${entry.shipmentIneligibleReason ?? "当前不可出货"}`);
      setError(reasons.length ? `所选配货行均不可加入出货单：\n${reasons.join("\n")}` : "请选择要加入出货单的配货行");
      return;
    }
    const shared = selectedShippableEntries.find(entry => entry.shipmentRow?.source_kind === "shared");
    if (shared?.shipmentRow) {
      if (selectedEntries.size !== 1) {
        setError("共享配货需单独勾选一行，核对取用数量和目的国。");
        return;
      }
      if (!staffCan("shipment.write")) {
        setError("当前账号没有加入出货的权限。");
        return;
      }
      setCountryRow(shared.shipmentRow);
    } else {
      setTargetOpen(true);
    }
    setError(null);
  }

  async function handleAddToShipment(shipmentId: string | null, invoiceNo: string) {
    const selectedForShipment = [...selectedEntries.values()].filter((entry) => entry.shipmentEligible);
    const skippedEntries = [...selectedEntries.values()].filter((entry) => !entry.shipmentEligible);
    if (!selectedForShipment.length) {
      setError("所选配货行当前均不可加入出货单");
      return;
    }
    setOperation("add-to-shipment");
    setStatus("正在加入出货单");
    setError(null);
    const affectedTargets = inboundOrderTargetsForSelectionEntries(selectedForShipment);
    for (const entry of selectedForShipment) {
      worklistGroupCacheRef.current?.invalidate(entry.groupId);
    }
    invalidateInboundOrderStates(affectedTargets);
    try {
      if (!storageMutation.ensureWritable()) {
        return;
      }
      const result = await businessNotice.run(
        {
          pending: {
            title: "正在加入出货单",
            operation: {
              action: "allocation.shipment.add",
              objectType: "shipment",
              actorAccountId: operatorAccountId,
            },
          },
          success: {
            title: "已加入出货单",
            groups: [
              { label: "已加入", items: [`${selectedForShipment.length} 行`] },
              ...(skippedEntries.length
                ? [{
                    label: "未加入",
                    items: skippedEntries.map((entry) => `${entry.label}：${entry.shipmentIneligibleReason ?? "当前不可出货"}`),
                  }]
                : []),
            ],
          },
          successResult: skippedEntries.length ? "partial" : "success",
          failure: (caught) => ({ title: "加入出货单失败", summary: userFacingErrorMessage(caught) }),
        },
        () => addWorklistRowsToShipment({
          apiBaseUrl: defaultApiBaseUrl,
          payload: {
            shipment_id: shipmentId,
            invoice_no: shipmentId === null ? (invoiceNo.trim() || null) : null,
            worklist_row_ids: selectedForShipment.map((entry) => entry.rowId),
            preserve_manual_metrics: true,
            actor_account_id: operatorAccountId,
          },
        }),
      );
      setTargetOpen(false);
      setSelectedEntries((current) => pruneDeletedSelectionEntries(
        current,
        selectedForShipment.map((entry) => entry.rowId),
      ));
      setStatus(skippedEntries.length
        ? `已加入 ${selectedForShipment.length} 行，另有 ${skippedEntries.length} 行不可出货`
        : `已加入 ${selectedForShipment.length} 行出货明细`);
      await reloadAppliedWorklist();
      await refreshInboundOrderTargets(affectedTargets);
      onGoToShipment?.(result.shipment.id);
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  function shipmentCellClass(columnKey: string): string {
    return [
      numericColumnKeys.has(columnKey) ? "allocationNumericCell" : "",
      columnKey === "actions" ? "tableActionCell" : "",
    ].filter(Boolean).join(" ");
  }

  function renderWorklistGroupCell(item: WorklistSearchGroupItem, columnKey: string) {
    const group = item.group;
    const groupId = worklistGroupKey(group);
    const rows = childrenByGroup[groupId] ?? [];
    const rowsLoaded = Object.prototype.hasOwnProperty.call(childrenByGroup, groupId);
    const selected = new Set(selectedWorklistRowIds);
    const scopedRowIds = appliedQuery && item.child_mode === "matched"
      ? new Set(item.matched_child_ids)
      : null;
    const managementRows = scopedRowIds
      ? rows.filter((row) => scopedRowIds.has(row.row_id))
      : filterWorklistRowsByStatusScope(group, rows, appliedStatuses);
    const selectedCount = rowsLoaded
      ? managementRows.filter((row) => selected.has(row.row_id)).length
      : scopedRowIds
        ? [...scopedRowIds].filter((rowId) => selected.has(rowId)).length
      : Object.entries(selectedRowGroupIds).filter(
          ([rowId, selectedGroupId]) => (
            selected.has(rowId)
            && selectedGroupId === groupId
            && worklistRowMatchesStatusScope(
              group,
              selectedEntries.get(rowId)?.status,
              appliedStatuses,
            )
          ),
        ).length;
    const selectableCount = scopedRowIds?.size ?? (
      rowsLoaded
        ? managementRows.length
        : worklistGroupManagementCount(group, appliedStatuses)
    );
    const groupChecked = selectableCount > 0 && selectedCount >= selectableCount;
    const groupIndeterminate = selectedCount > 0 && selectedCount < selectableCount;
    const expanded = expandedGroupIds.has(groupId);
    const inboundBusy = inboundOperations.has(`inbound:parent:${groupId}`);
    const inboundGenerated = Boolean(inboundOrderStates[inboundOrderStateKey("parent", groupId)]?.green);
    const groupBusy = operation === `delete-group:${groupId}` || operation === `pin-group:${groupId}` || inboundBusy;
    const groupMutationBusy = groupBusy || storageMutation.blocked;
    switch (columnKey) {
      case "select":
        return (
          <GroupSelectionCheckbox
            ariaLabel={`选择整组 ${group.order_no}`}
            checked={groupChecked}
            disabled={selectableCount <= 0 || groupBusy}
            indeterminate={groupIndeterminate}
            onChange={(checked) => void toggleGroupSelection(group, checked)}
          />
        );
      case "orderNo":
        return (
          <button
            aria-label={`${expanded ? "收起" : "展开"} ${group.order_no}`}
            className="shipmentParentToggle"
            type="button"
            onClick={() => void toggleGroupExpanded(groupId)}
          >
            {expanded ? <ChevronDown aria-hidden="true" size={14} /> : <ChevronRight aria-hidden="true" size={14} />}
            <strong>{group.order_no}</strong>
          </button>
        );
      case "purchaseContractNo":
        return <DenseReadonlyCell value={group.purchase_contract_no || "-"} />;
      case "productName":
        return <span className="mutedCell">共 {group.child_count} 行 · 待出货 {group.selectable_count} 行</span>;
      case "packages":
        return <DenseReadonlyCell value={formatColumnNumber(group.remaining_packages, displayPreferences, "shipment-worklist", columnKey)} />;
      case "unitGrossWeight":
      case "unitNetWeight":
      case "unitCbm":
        return <span className="mutedCell">—</span>;
      case "purchaseTotal":
        return <DenseReadonlyCell value={formatColumnNumber(group.purchase_total, displayPreferences, "shipment-worklist", columnKey)} />;
      case "salesTotal":
        return <DenseReadonlyCell value={formatColumnNumber(group.sales_total, displayPreferences, "shipment-worklist", columnKey)} />;
      case "grossWeight":
        return <DenseReadonlyCell value={formatColumnNumber(group.remaining_gross_weight, displayPreferences, "shipment-worklist", columnKey)} />;
      case "netWeight":
        return <DenseReadonlyCell value={formatColumnNumber(group.remaining_net_weight, displayPreferences, "shipment-worklist", columnKey)} />;
      case "production":
        return (
          <input
            aria-label={`${group.order_no} 整组生产状态`}
            checked={Boolean(group.production_completed)}
            disabled
            title="仅在整组子行均勾选生产后显示选中"
            type="checkbox"
          />
        );
      case "inboundOperationNo":
        return null;
      case "cbm":
        return <DenseReadonlyCell value={formatColumnNumber(group.remaining_cbm, displayPreferences, "shipment-worklist", columnKey)} />;
      case "status":
        return (
          <span
            className="shipmentGroupStatus"
            title={group.calculation_warnings?.length ? group.calculation_warnings.join("\n") : undefined}
          >
            {group.calculation_warnings?.length ? "⚠ " : ""}{formatStatusCounts(group.status_counts)}
          </span>
        );
      case "actions":
        return (
          <div className="allocationRowActions">
            <button
              aria-label={`生成整组进仓单 ${group.order_no}`}
              className={`iconMiniButton ${inboundGenerated ? "inboundOrderGeneratedButton" : ""}`}
              disabled={groupBusy || fileMutation.blocked}
              title={fileMutation.blocked ? fileMutation.reason : inboundGenerated ? "重新生成并覆盖下载" : "生成整组进仓单"}
              type="button"
              onClick={() => void handleGenerateInboundOrder("parent", groupId, `${group.order_no} 整组`)}
            >
              <FileDown aria-hidden="true" size={14} />
            </button>
            <button
              aria-label={`${group.is_pinned ? "取消置顶" : "置顶"}整组 ${group.order_no}`}
              className={`iconMiniButton ${group.is_pinned ? "pinnedIconButton" : ""}`}
              disabled={groupMutationBusy}
              title={storageMutation.blocked ? storageMutation.reason : group.is_pinned ? "取消置顶整组" : "置顶整组"}
              type="button"
              onClick={() => void handleToggleGroupPin(group)}
            >
              <Pin aria-hidden="true" size={14} />
            </button>
            <button
              aria-label={`删除整组 ${group.order_no}`}
              className="iconMiniButton dangerIconButton"
              disabled={groupMutationBusy}
              title={storageMutation.blocked ? storageMutation.reason : "删除整组配货行"}
              type="button"
              onClick={() => void handleDeleteGroup(group)}
            >
              <Trash2 aria-hidden="true" size={14} />
            </button>
          </div>
        );
      default:
        return null;
    }
  }

  function renderWorklistCell(row: WorklistRow, columnKey: string) {
    const draft = rowDrafts[row.row_id] ?? draftFromRow(row);
    const rowEditingBlocked = storageMutation.blocked || Boolean(operation?.endsWith(row.row_id));
    const rowBusy = storageMutation.blocked
      || savingRowIds.has(row.row_id)
      || operation?.endsWith(row.row_id)
      || inboundOperations.has(`inbound:child:${row.row_id}`);
    const inboundGenerated = Boolean(inboundOrderStates[inboundOrderStateKey("child", row.row_id)]?.green);
    switch (columnKey) {
      case "select":
        return (
          <input
            aria-label={`选择 ${row.order_no} ${row.product_name ?? ""}`}
            checked={selectedWorklistRowIds.includes(row.row_id)}
            disabled={rowBusy}
            type="checkbox"
            onChange={(event) => toggleSingleRowSelection(row, event.target.checked)}
          />
        );
      case "orderNo":
        return <DenseReadonlyCell value={row.order_no} />;
      case "purchaseContractNo":
        return <DenseReadonlyCell value={row.purchase_contract_no || "-"} />;
      case "productName":
        return <DenseReadonlyCell value={row.chinese_product_name || "-"} />;
      case "itemNo":
        return <DenseReadonlyCell value={row.item_no} />;
      case "piQuantity":
        return <DenseReadonlyCell value={formatColumnNumber(row.pi_quantity, displayPreferences, "shipment-worklist", columnKey)} />;
      case "actualQuantity":
        return (
          <AllocationEditableCell
            formatIdle={raw => formatColumnNumber(raw, displayPreferences, "shipment-worklist", columnKey)}
            ariaLabel={`维护 ${row.order_no} ${row.product_name ?? ""} 实际数量`}
            canRestore={!row.copied_from_row_id && row.source_kind !== "manual"}
            disabled={rowEditingBlocked || Boolean(row.force_completed)}
            label="实际数量"
            inputAttributes={{ "data-grid-field": "actual_quantity" }}
            overridden={Boolean(row.actual_quantity_overridden)}
            value={draft.actual_quantity}
            onDraftChange={(value) => updateRowDraft(row.row_id, "actual_quantity", value)}
            onPendingChange={(value) => stagePendingRowField(row, "actual_quantity", value, {
              mark_actual_quantity_overridden: true,
            })}
            onCommit={async (value) => {
              const normalized = nonNegativeDecimalText(value, "实际数量");
              await persistRowPatch(row, {
                actual_quantity: normalized,
                mark_actual_quantity_overridden: true,
              });
            }}
            onRestore={() => restoreRowField(row, "actual_quantity")}
          />
        );
      case "remainingQuantity":
        return <DenseReadonlyCell value={formatColumnNumber(row.remaining_quantity, displayPreferences, "shipment-worklist", columnKey)} />;
      case "unit":
        return <DenseReadonlyCell value={row.unit} />;
      case "factory":
        return <DenseReadonlyCell value={row.factory} />;
      case "purchasePrice":
        return <DenseReadonlyCell value={formatColumnNumber(row.purchase_unit_price, displayPreferences, "shipment-worklist", columnKey)} />;
      case "purchaseTotal":
        return <DenseReadonlyCell value={formatColumnNumber(row.purchase_total, displayPreferences, "shipment-worklist", columnKey)} />;
      case "salesPrice":
        return <DenseReadonlyCell value={formatColumnNumber(row.sales_unit_price, displayPreferences, "shipment-worklist", columnKey)} />;
      case "salesTotal":
        return <DenseReadonlyCell value={formatColumnNumber(row.sales_total, displayPreferences, "shipment-worklist", columnKey)} />;
      case "packages":
        return (
          <EditableMetricCell
            formatIdle={raw => formatColumnNumber(raw, displayPreferences, "shipment-worklist", columnKey)}
            ariaLabel={`维护 ${row.order_no} 外箱数`}
            canRestore={!row.copied_from_row_id && row.source_kind !== "manual"}
            disabled={rowEditingBlocked || Boolean(row.force_completed)}
            label="外箱数"
            inputAttributes={{ "data-grid-field": "actual_packages" }}
            overridden={Boolean(row.actual_packages_overridden)}
            value={draft.actual_packages}
            onDraftChange={(value) => updateRowDraft(row.row_id, "actual_packages", value)}
            onPendingChange={(value) => stagePendingRowField(row, "actual_packages", value)}
            onCommit={(value) => commitDecimalField(row, "actual_packages", value, "外箱数")}
            onRestore={() => restoreRowField(row, "packages")}
          />
        );
      case "unitGrossWeight":
        return <DenseReadonlyCell value={formatColumnNumber(row.unit_gross_weight, displayPreferences, "shipment-worklist", columnKey)} />;
      case "grossWeight":
        return (
          <EditableMetricCell
            formatIdle={raw => formatColumnNumber(raw, displayPreferences, "shipment-worklist", columnKey)}
            ariaLabel={`维护 ${row.order_no} 毛重`}
            canRestore={!row.copied_from_row_id && row.source_kind !== "manual"}
            disabled={rowEditingBlocked || Boolean(row.force_completed)}
            label="毛重"
            inputAttributes={{ "data-grid-field": "actual_gross_weight" }}
            overridden={Boolean(row.actual_gross_weight_overridden)}
            value={draft.actual_gross_weight}
            onDraftChange={(value) => updateRowDraft(row.row_id, "actual_gross_weight", value)}
            onPendingChange={(value) => stagePendingRowField(row, "actual_gross_weight", value)}
            onCommit={(value) => commitDecimalField(row, "actual_gross_weight", value, "毛重")}
            onRestore={() => restoreRowField(row, "gross_weight")}
          />
        );
      case "unitNetWeight":
        return <DenseReadonlyCell value={formatColumnNumber(row.unit_net_weight, displayPreferences, "shipment-worklist", columnKey)} />;
      case "netWeight":
        return (
          <EditableMetricCell
            formatIdle={raw => formatColumnNumber(raw, displayPreferences, "shipment-worklist", columnKey)}
            ariaLabel={`维护 ${row.order_no} 净重`}
            canRestore={!row.copied_from_row_id && row.source_kind !== "manual"}
            disabled={rowEditingBlocked || Boolean(row.force_completed)}
            label="净重"
            inputAttributes={{ "data-grid-field": "actual_net_weight" }}
            overridden={Boolean(row.actual_net_weight_overridden)}
            value={draft.actual_net_weight}
            onDraftChange={(value) => updateRowDraft(row.row_id, "actual_net_weight", value)}
            onPendingChange={(value) => stagePendingRowField(row, "actual_net_weight", value)}
            onCommit={(value) => commitDecimalField(row, "actual_net_weight", value, "净重")}
            onRestore={() => restoreRowField(row, "net_weight")}
          />
        );
      case "production":
        return (
          <input
            aria-label={`记录 ${row.order_no} ${row.chinese_product_name ?? row.item_no ?? ""} 已生产完成`}
            checked={Boolean(pendingRowPatchesRef.current.get(row.row_id)?.patch.production_completed ?? row.production_completed)}
            disabled={rowEditingBlocked}
            title="仅作生产完成记录，不参与流程校验"
            type="checkbox"
            onChange={(event) => void handleProductionChange(row, event.target.checked)}
          />
        );
      case "inboundOperationNo":
        return (
          <InboundOperationCell
            ariaLabel={`维护 ${row.order_no} 进仓作业号`}
            disabled={rowEditingBlocked}
            value={pendingRowPatchesRef.current.get(row.row_id)?.patch.inbound_operation_no ?? row.inbound_operation_no ?? ""}
            onPendingChange={(value) => {
              stagePendingRowPatch(row, { inbound_operation_no: value });
              setRowDrafts(current => ({ ...current }));
              allocationAutosave.schedule(row.row_id);
            }}
            onCommit={(draft) => handleInboundOperationCommit(row, draft)}
          />
        );
      case "unitCbm":
        return <DenseReadonlyCell value={formatColumnNumber(row.unit_cbm, displayPreferences, "shipment-worklist", columnKey)} />;
      case "cbm":
        return (
          <EditableMetricCell
            formatIdle={raw => formatColumnNumber(raw, displayPreferences, "shipment-worklist", columnKey)}
            ariaLabel={`维护 ${row.order_no} 体积`}
            canRestore={!row.copied_from_row_id && row.source_kind !== "manual"}
            disabled={rowEditingBlocked || Boolean(row.force_completed)}
            label="体积"
            inputAttributes={{ "data-grid-field": "actual_cbm" }}
            overridden={Boolean(row.actual_cbm_overridden)}
            value={draft.actual_cbm}
            onDraftChange={(value) => updateRowDraft(row.row_id, "actual_cbm", value)}
            onPendingChange={(value) => stagePendingRowField(row, "actual_cbm", value)}
            onCommit={(value) => commitDecimalField(row, "actual_cbm", value, "体积")}
            onRestore={() => restoreRowField(row, "cbm")}
          />
        );
      case "status":
        return (
          <span title={row.calculation_warnings?.length ? row.calculation_warnings.join("\n") : undefined}>
            {row.calculation_warnings?.length ? "⚠ " : null}
            <BusinessStatusBadge status={row.status ?? "待出货"} />
            {row.source_kind === "shared" && row.share_origin && (
              <small className="allocationShareOrigin" title={`共享自${row.share_origin}`}>共享自{row.share_origin}</small>
            )}
          </span>
        );
      case "actions":
        if (row.source_kind === "shared") return null;
        return (
          <div className="allocationRowActions">
            <button
              aria-label="生成此行进仓单"
              className={`iconMiniButton ${inboundGenerated ? "inboundOrderGeneratedButton" : ""}`}
              disabled={rowBusy || fileMutation.blocked}
              title={fileMutation.blocked ? fileMutation.reason : inboundGenerated ? "重新生成同工厂同品类合计进仓单" : "生成此 ORDER NO 下同工厂同品类合计进仓单"}
              type="button"
              onClick={() => void handleGenerateInboundOrder("child", row.row_id, `${row.order_no} 同工厂同品类合计`)}
            >
              <FileDown aria-hidden="true" size={14} />
            </button>
            <button
              aria-label="删除配货行"
              className="iconMiniButton dangerIconButton"
              disabled={rowBusy || pendingRowPatchesRef.current.has(row.row_id) || Boolean(row.force_completed)}
              title="删除配货行"
              type="button"
              onClick={() => void handleDeleteRow(row)}
            >
              <Trash2 aria-hidden="true" size={14} />
            </button>
            <button aria-label="配货行外箱设置" className="iconMiniButton" title="外箱设置" type="button"
              disabled={rowBusy || storageMutation.blocked || Boolean(row.force_completed)} onClick={() => void openCartonSettings(row)}>
              <Settings aria-hidden="true" size={14} />
            </button>
          </div>
        );
      default:
        return null;
    }
  }

  const shipmentWorklistDataColumns = useMemo<Array<BusinessDataTableColumn<WorklistSearchItem>>>(
    () =>
      shipmentWorklistColumns.map((column) => ({
        ...column,
        headerCell:
          column.key === "select"
            ? () => (
                <GroupSelectionCheckbox
                  ariaLabel="选择当前筛选范围配货行"
                  checked={allVisibleSelected}
                  disabled={currentSelectableCount <= 0 || loadingPage}
                  indeterminate={currentSelectionState === "indeterminate"}
                  onChange={(checked) => void toggleVisibleSelection(checked)}
                />
              )
            : undefined,
        className: (_item, columnKey) => shipmentCellClass(columnKey),
        cell: (item, columnKey) => item.kind === "group"
          ? renderWorklistGroupCell(item, columnKey)
          : renderWorklistCell(item.row, columnKey),
      })),
    [
      allVisibleSelected,
      childrenByGroup,
      currentSelectableCount,
      currentSelectionState,
      expandedGroupIds,
      inboundOrderStates,
      loadingPage,
      operation,
      rowDrafts,
      savingRowIds,
      selectedRowGroupIds,
      selectedEntries,
      selectedWorklistRowIds,
    ],
  );

  return (
    <WorkspacePage
      ariaLabel="配货"
      blurb={STEP_BLURBS.allocation}
      primaryActions={
        <>
          <button className="secondaryButton" disabled={storageMutation.blocked || operation !== null} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={() => void openManualRowModal()}>
            <PackagePlus aria-hidden="true" size={16} />
            新增配货行
          </button>
          <button className="secondaryButton" disabled={storageMutation.blocked || operation !== null} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={() => void openImportModal()}>
            <PackagePlus aria-hidden="true" size={16} />
            从采购合同导入
          </button>
          <button
            className="secondaryButton denseTableButton"
            disabled={storageMutation.blocked || selectedEntries.size === 0 || operation !== null}
            title={storageMutation.blocked ? storageMutation.reason : "结清所选行剩余配货，保留已出货的实数；已结清的行会恢复余量"}
            type="button"
            onClick={() => void handleBatchForceToggle()}
          >
            <ListChecks aria-hidden="true" size={15} />
            强制完成/撤销
          </button>
          <button
            className="secondaryButton denseTableButton"
            disabled={storageMutation.blocked || selectedEntries.size === 0 || operation !== null}
            title={storageMutation.blocked ? storageMutation.reason : "一次只能复制一条所选配货行"}
            type="button"
            onClick={() => void handleCopySelectedRow()}
          >
            <Copy aria-hidden="true" size={15} />
            复制
          </button>
          <button
            className="primaryButton"
            disabled={storageMutation.blocked || !selectedShippableEntries.length || operation !== null}
            title={storageMutation.blocked ? storageMutation.reason : undefined}
            type="button"
            onClick={() => void openShipmentTargetSelector()}
          >
            <Truck aria-hidden="true" size={16} />
            加入出货
          </button>
        </>
      }
      step={{ index: 5, total: 7, label: "配货" }}
      title="配货"
    >
      <AutosaveStatus dirty={pendingRowPatchesRef.current.size > 0} saving={savingRowIds.size > 0} failed={allocationSaveFailures.failedKeys.size > 0}
        onRetry={() => void flushPendingRowPatches().catch(caught => setError(userFacingErrorMessage(caught)))} />
      <BusinessListToolbar
        extraFilter={usesStaffLogin() && <select className="allocationSource" aria-label="配货来源" value={shareScope.current} disabled={loadingPage}
          onChange={event => {
            shareScope.current = event.target.value;
            worklistGroupCacheRef.current?.clear();
            clearAllWorklistSelection();
            void loadWorklist({query: appliedQuery, statuses: appliedStatuses, resetCursorHistory:true});
          }}>
          <option value="all">全部来源</option><option value="mine">我的</option>
          <option value="received">共享给我的</option><option value="sent">我共享的</option>
        </select>}
        ariaLabel="筛选配货清单"
        backendSearchActive={Boolean(appliedQuery || appliedStatuses.length || shareScope.current !== "all")}
        loading={loadingPage}
        query={query}
        searchMode="live"
        searchPlaceholder="ORDER NO、采购合同号、中文品名、货号、工厂或进仓作业号"
        selectedStatuses={selectedStatuses}
        statusOptions={statusOptions}
        onClear={handleClearSearch}
        onQueryChange={(nextQuery) => {
          setQuery(nextQuery);
          setListState({ query: nextQuery });
        }}
        onSearch={handleBackendSearch}
        onToggleStatus={(nextStatus) => {
          const next = toggleStatusSelection(selectedStatuses, nextStatus);
          setSelectedStatuses(next);
          setListState({ statuses: [...next].sort() });
        }}
      />

      <BusinessDataTable
        ariaLabel="配货清单"
        columns={shipmentWorklistDataColumns}
        defaultDensity="ultraCompact"
        emptyText="暂无符合条件的配货行"
        getRowKey={(item) => item.kind === "group" ? worklistGroupKey(item.group) : `row:${item.row.row_id}`}
        loading={loadingPage && !displayItems.length}
        rows={displayItems}
        skeletonRows={8}
        tableClassName="shipmentWorklistTable"
        tableKey="shipment-worklist"
        wrapClassName="shipmentWorklistWrap"
        scrollContainerRef={scrollContainerRef}
        onPaste={handleWorklistTablePaste}
        rowClassName={(item) => item.kind === "group" ? "shipmentWorklistParentRow" : "shipmentWorklistChildRow shipmentWorklistSearchResultRow"}
        onRowMouseEnter={(item) => prefetchGroupChildren(item)}
        onRowFocus={(item) => prefetchGroupChildren(item)}
        toolbar={({ resetWidths, columnSettings }) => (
          <div className="tableSectionToolbar">
            <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />
          </div>
        )}
        renderAfterRow={(item, _rowIndex, visibleColumnCount, visibleColumns, visibleWidths, getPinnedCellState) => {
          if (item.kind === "row") {
            return null;
          }
          const group = item.group;
          const groupId = worklistGroupKey(group);
          const childRows = appliedQuery
            ? searchGroupChildren(item, childrenByGroup[groupId] ?? [], appliedStatuses)
            : childrenByGroup[groupId] ?? [];
          const childLayoutKey = visibleColumns.map((column, index) => {
            const pinState = getPinnedCellState(column.key);
            return `${column.key}:${visibleWidths[index] ?? column.width}:${pinState.pin ?? ""}:${pinState.pinEdge ?? ""}`;
          }).join("|");
          return (
            <>
              {expandedGroupIds.has(groupId) && loadingGroupIds.has(groupId) ? (
                <TableSkeletonRows columns={visibleColumnCount} rows={3} />
              ) : null}
              {expandedGroupIds.has(groupId)
                ? childRows.map((row) => {
                    const draft = rowDrafts[row.row_id] ?? draftFromRow(row);
                    const renderStateKey = [
                      selectedWorklistRowIds.includes(row.row_id),
                      draft.actual_quantity,
                      draft.actual_packages,
                      draft.actual_gross_weight,
                      draft.actual_net_weight,
                      draft.actual_cbm,
                      savingRowIds.has(row.row_id),
                      operation?.endsWith(row.row_id) ?? false,
                      inboundOperations.has(`inbound:child:${row.row_id}`),
                      Boolean(inboundOrderStates[inboundOrderStateKey("child", row.row_id)]?.green),
                      storageMutation.blocked,
                      storageMutation.reason,
                      fileMutation.blocked,
                      fileMutation.reason,
                    ].join("\u0000");
                    return (
                      <WorklistChildRow
                        cellClassName={shipmentCellClass}
                        className={[
                        "shipmentWorklistChildRow",
                        row.force_completed ? "allocationForceCompletedRow" : "",
                        savingRowIds.has(row.row_id) ? "allocationSavingRow" : "",
                      ].filter(Boolean).join(" ")}
                        getPinnedCellState={getPinnedCellState}
                        key={row.row_id}
                        layoutKey={childLayoutKey}
                        renderCell={renderWorklistCell}
                        renderStateKey={renderStateKey}
                        row={row}
                        visibleColumns={visibleColumns}
                      />
                    );
                  })
                : null}
            </>
          );
        }}
      />
      {displayItems.length || loadingPage ? (
        <div className="businessTablePager">
          <select
            aria-label="配货表每页条数"
            value={String(worklistPageSize)}
            onChange={(event) => updateWorklistPageSize(event.target.value)}
          >
            <option value="20">每页 20</option>
            <option value="50">每页 50</option>
            <option value="100">每页 100</option>
            <option value="all">显示全部</option>
          </select>
          <button
            className="secondaryButton denseTableButton"
            disabled={loadingPage || worklistPageSize === "all" || worklistPage <= 1}
            type="button"
            onClick={() => moveWorklistPage("prev")}
          >
            上一页
          </button>
          <span>
            {worklistPageSize === "all"
              ? `显示全部 · 共 ${displayItems.length} 条结果`
              : `第 ${worklistPage} 页 · 本页 ${displayItems.length} 条结果`}
          </span>
          <button
            className="secondaryButton denseTableButton"
            disabled={loadingPage || worklistPageSize === "all" || !hasMore}
            type="button"
            onClick={() => moveWorklistPage("next")}
          >
            下一页
          </button>
        </div>
      ) : null}

      <div className="allocationSelectionDock" role="status">
        <strong>已选 {selectionSummary.selectedCount} 行</strong>
        <span>外箱数 {displayDecimal(selectionSummary.packages)}</span>
        <span>毛重 {displayDecimal(selectionSummary.grossWeight)}</span>
        <span>净重 {displayDecimal(selectionSummary.netWeight)}</span>
        <span>体积 {displayDecimal(selectionSummary.cbm, 6)}</span>
        <button
          aria-label="取消所有勾选"
          className="iconButton allocationClearSelectionButton"
          title="取消所有勾选"
          type="button"
          onClick={clearAllWorklistSelection}
        >
          <SquareCheckBig aria-hidden="true" size={16} />
        </button>
      </div>

      {manualOpen ? (
        <BusinessDialog
          bodyClassName="allocationWorkflowModal allocationManualModal wideBusinessModal"
          closeOnBackdrop={false}
          headerAction={(
            <button
              aria-label="关闭新增配货行"
              className="iconButton"
              type="button"
              onClick={() => setManualOpen(false)}
            >
              <X aria-hidden="true" size={16} />
            </button>
          )}
          size="wide"
          title="新增配货行"
          onCancel={() => setManualOpen(false)}
        >
            {manualCustomerPickerOpen ? <CustomerIdentityPicker apiBaseUrl={defaultApiBaseUrl}
              boundCustomerId={manualDraft.muledger_customer_id} onCancel={() => setManualCustomerPickerOpen(false)}
              prepareTarget={() => ({target_kind: "manual_worklist", target_id: manualDraft.customer_profile_target_id, expected_version: "new"})}
              onSelect={read => setManualDraft(current => ({...current, customer_id: read.customer_id,
                muledger_customer_id: read.muledger_customer_id, customer_profile_read_id: read.read_id,
                customer_name: read.customer_text.name, customer_address: read.customer_text.address,
                customer_phone: read.customer_text.phone, mark: read.customer_text.mark, consignee: read.customer_text.consignee}))} /> : null}
            <div className="allocationManualGrid">
              <label>
                <span>ORDER NO</span>
                <input
                  className="cellInput"
                  value={manualDraft.order_no}
                  onChange={(event) => updateManualDraft("order_no", event.target.value)}
                />
              </label>
              <label>
                <span>客户</span>
                <input
                  className="cellInput"
                  onChange={(event) => updateManualDraft("customer_name", event.target.value)}
                  value={manualDraft.customer_name}
                  placeholder="先选择客户"
                />
              </label>
              <label>
                <span>匹配客户</span>
                <button
                  className="secondaryButton denseTableButton"
                  disabled={operation === "manual-customer-match"}
                  type="button"
                  onClick={() => setManualCustomerPickerOpen(true)}
                >
                  选择客户
                </button>
              </label>
              <label>
                <span>搜索产品</span>
                <div className="allocationManualSearchLine">
                  <input
                    className="cellInput"
                    value={manualProductQuery}
                    onChange={(event) => setManualProductQuery(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        void loadManualProducts(manualProductQuery);
                      }
                    }}
                  />
                  <button
                    className="secondaryButton denseTableButton"
                    disabled={manualProductLoading}
                    type="button"
                    onClick={() => void loadManualProducts(manualProductQuery)}
                  >
                    搜索
                  </button>
                </div>
              </label>
            </div>
            <ProductCatalogPickerTable
              loading={manualProductLoading}
              products={manualProducts}
              selectedProductId={manualDraft.product_id}
              tableKey="shipment-manual-product-picker"
              onSelectProduct={selectManualProduct}
            />
            <div className="allocationManualGrid allocationManualDetailGrid">
              <label>
                <span>货号</span>
                <input className="cellInput" value={manualDraft.item_no} onChange={(event) => updateManualDraft("item_no", event.target.value)} />
              </label>
              <label>
                <span>产品英文名</span>
                <input className="cellInput" value={manualDraft.product_name} onChange={(event) => updateManualDraft("product_name", event.target.value)} />
              </label>
              <label>
                <span>品类</span>
                <input className="cellInput" value={manualDraft.product_category} onChange={(event) => updateManualDraft("product_category", event.target.value)} />
              </label>
              <label>
                <span>工厂名称</span>
                <input className="cellInput" value={manualDraft.factory} onChange={(event) => updateManualDraft("factory", event.target.value)} />
              </label>
              <label>
                <span>数量</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.quantity} onChange={(event) => updateManualDraft("quantity", event.target.value)} />
              </label>
              <label>
                <span>单位</span>
                <input className="cellInput" value={manualDraft.unit} onChange={(event) => updateManualDraft("unit", event.target.value)} />
              </label>
              <label>
                <span>采购单价</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.purchase_unit_price} onChange={(event) => updateManualDraft("purchase_unit_price", event.target.value)} />
              </label>
              <label>
                <span>销售单价</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.sales_unit_price} onChange={(event) => updateManualDraft("sales_unit_price", event.target.value)} />
              </label>
              <label>
                <span>装箱数</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.outer_capacity} onChange={(event) => updateManualDraft("outer_capacity", event.target.value)} />
              </label>
              <label>
                <span>单件毛重</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.outer_gross_weight} onChange={(event) => updateManualDraft("outer_gross_weight", event.target.value)} />
              </label>
              <label>
                <span>单件净重</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.outer_net_weight} onChange={(event) => updateManualDraft("outer_net_weight", event.target.value)} />
              </label>
              <label>
                <span>单件体积</span>
                <input className="cellInput" inputMode="decimal" value={manualDraft.outer_volume} onChange={(event) => updateManualDraft("outer_volume", event.target.value)} />
              </label>
            </div>
            <div className="allocationModalActions">
              <span className="allocationModalSpacer" />
              <button className="secondaryButton" type="button" onClick={() => setManualOpen(false)}>取消</button>
              <button
                className="primaryButton"
                disabled={storageMutation.blocked || operation === "manual-create" || !manualCreateReady}
                title={storageMutation.blocked ? storageMutation.reason : undefined}
                type="button"
                onClick={() => void handleCreateManualRow()}
              >
                新增配货行
              </button>
            </div>
        </BusinessDialog>
      ) : null}

      {importOpen ? (
        <BusinessDialog
          bodyClassName="allocationWorkflowModal allocationImportModal"
          closeOnBackdrop={false}
          headerAction={(
            <button aria-label="关闭导入" className="iconButton" type="button" onClick={() => setImportOpen(false)}>
              <X aria-hidden="true" size={16} />
            </button>
          )}
          size="large"
          title="从采购合同导入"
          onCancel={() => setImportOpen(false)}
        >
            <div className="denseBusinessTableWrap allocationModalTableWrap">
              <table className="denseBusinessTable">
                <thead>
                  <tr>
                    <th>选择</th>
                    <th>ORDER NO</th>
                    <th>工厂</th>
                    <th>品类</th>
                    <th>品名</th>
                    <th>货号</th>
                    <th>数量</th>
                  </tr>
                </thead>
                <tbody>
                  {importLoading && !importCandidates.length ? <TableSkeletonRows columns={7} rows={6} /> : null}
                  {importCandidates.map((candidate) => (
                    <tr key={candidate.purchase_order_line_id}>
                      <td>
                        <input
                          aria-label={`选择导入 ${candidate.order_no} ${candidate.item_no}`}
                          checked={selectedImportLineIds.includes(candidate.purchase_order_line_id)}
                          type="checkbox"
                          onChange={(event) =>
                            setSelectedImportLineIds((current) =>
                              event.target.checked
                                ? [...new Set([...current, candidate.purchase_order_line_id])]
                                : current.filter((lineId) => lineId !== candidate.purchase_order_line_id),
                            )
                          }
                        />
                      </td>
                      <td>{candidate.order_no}</td>
                      <td>{candidate.factory}</td>
                      <td>{candidate.product_category}</td>
                      <td>{candidate.product_name || "—"}</td>
                      <td>{candidate.item_no}</td>
                      <td>{displayDecimal(candidate.quantity)} {candidate.unit}</td>
                    </tr>
                  ))}
                  {!importLoading && !importCandidates.length ? (
                    <tr>
                      <td className="emptyLine" colSpan={7}>暂无可导入的采购明细</td>
                    </tr>
                  ) : null}
                </tbody>
              </table>
            </div>
            <div className="allocationModalActions">
              {importHasMore ? (
                <button
                  className="secondaryButton"
                  disabled={importLoading}
                  type="button"
                  onClick={() => void loadImportCandidates({ cursor: importNextCursor, append: true })}
                >
                  加载更多
                </button>
              ) : null}
              <span className="allocationModalSpacer" />
              <button className="secondaryButton" type="button" onClick={() => setImportOpen(false)}>取消</button>
              <button
                className="primaryButton"
                disabled={storageMutation.blocked || !selectedImportLineIds.length || operation === "import"}
                title={storageMutation.blocked ? storageMutation.reason : undefined}
                type="button"
                onClick={() => void handleImportRows()}
              >
                导入所选 {selectedImportLineIds.length} 行
              </button>
            </div>
        </BusinessDialog>
      ) : null}

      {countryRow && <ShipmentConfirmation key={countryRow.row_id} row={countryRow} base={defaultApiBaseUrl}
        blocked={storageMutation.blocked || savingRowIds.has(countryRow.row_id)}
        close={() => setCountryRow(null)}
        after={id => {
          setCountryRow(null);
          setSelectedEntries(new Map());
          worklistGroupCacheRef.current?.clear();
          void reloadAppliedWorklist();
          onGoToShipment?.(id);
        }} />}
      {targetOpen ? (
        <ShipmentTargetDialog
          apiBaseUrl={defaultApiBaseUrl}
          onChooseCountry={usesStaffLogin() && staffCan("shipment.write") && selectedEntries.size === 1 && selectedShippableEntries[0]?.shipmentRow
            ? () => { setTargetOpen(false); setCountryRow(selectedShippableEntries[0].shipmentRow ?? null); } : undefined}
          selectedCount={selectedShippableEntries.length}
          selectedIds={selectedShippableEntries.map(entry => entry.rowId)}
          busy={operation === "add-to-shipment"}
          blockedReason={storageMutation.blocked ? storageMutation.reason : undefined}
          onCancel={() => setTargetOpen(false)}
          onConfirm={(shipmentId, invoiceNo) => void handleAddToShipment(shipmentId, invoiceNo)}
        />
      ) : null}
      {cartonRow ? <CartonSettingsDialog target="worklist" row_id={cartonRow.row_id}
        label={`${cartonRow.order_no} · ${cartonRow.chinese_product_name ?? cartonRow.product_name ?? cartonRow.item_no ?? ""}`}
        apiBaseUrl={defaultApiBaseUrl} actorAccountId={operatorAccountId} onClose={() => setCartonRow(null)}
        onSaved={async (result) => {
          worklistGroupCacheRef.current?.invalidate(worklistGroupKeyForRow(cartonRow));
          const saved = result.worklist_row ?? (await loadGroupChildren(worklistGroupKeyForRow(cartonRow), true)).find((row) => row.row_id === cartonRow.row_id);
          if (!saved) throw new Error("外箱参数已保存，配货行刷新失败，请关闭设置后重新打开配货页");
          replaceRow(saved);
          void refreshInboundOrderTargets(inboundOrderTargetsForRows([cartonRow]));
        }} /> : null}
    </WorkspacePage>
  );
}

function AllocationEditableCell({
  formatIdle,
  ariaLabel,
  value,
  label,
  overridden,
  disabled,
  canRestore = true,
  commitUnchanged = false,
  inputAttributes,
  onDraftChange,
  onPendingChange,
  onCommit,
  onRestore,
}: {
  formatIdle: (raw: string) => string;
  ariaLabel: string;
  value: string;
  label: string;
  overridden: boolean;
  disabled: boolean;
  canRestore?: boolean;
  commitUnchanged?: boolean;
  inputAttributes?: Record<string, string | number>;
  onDraftChange: (value: string) => void;
  onPendingChange: (value: string) => void;
  onCommit: (value: string) => Promise<void>;
  onRestore: () => Promise<void>;
}) {
  const [draft, setDraft] = useState(value);
  const [localError, setLocalError] = useState<string | null>(null);
  const [focused, setFocused] = useState(false);
  const focusedRef = useRef(false);
  const originalRef = useRef(value);
  const skipBlurCommitRef = useRef(false);

  useEffect(() => {
    if (!focusedRef.current) {
      setDraft(value);
      originalRef.current = value;
    }
  }, [value]);

  return (
    <div className={`allocationValueCell ${overridden ? "allocationOverriddenCell" : "allocationFollowingCell"}`}>
      <input
        aria-label={ariaLabel}
        aria-invalid={Boolean(localError)}
        className={`cellInput allocationMetricInput${localError ? " allocationMetricInputError" : ""}`}
        disabled={disabled}
        inputMode="decimal"
        title={localError ?? undefined}
        data-raw-value={draft}
        value={focused ? draft : formatIdle(draft)}
        onBlur={() => {
          setFocused(false);
          if (skipBlurCommitRef.current) {
            skipBlurCommitRef.current = false;
            focusedRef.current = false;
            return;
          }
          if (!focusedRef.current) {
            return;
          }
          focusedRef.current = false;
          if (!commitUnchanged && draft === originalRef.current) {
            return;
          }
          setLocalError(null);
          void onCommit(draft).catch((caught) => {
            setLocalError(caught instanceof Error ? caught.message : "保存失败");
          });
        }}
        onChange={(event) => {
          setLocalError(null);
          setDraft(event.target.value);
          onPendingChange(event.target.value);
        }}
        onFocus={() => {
          setFocused(true);
          setLocalError(null);
          skipBlurCommitRef.current = false;
          focusedRef.current = true;
          originalRef.current = value;
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing && event.keyCode !== 229) {
            event.preventDefault();
            const next = findSameColumnCellInput(event.currentTarget, event.shiftKey ? "up" : "down");
            if (next) next.focus();
            else event.currentTarget.blur();
          }
          if (event.key === "Escape") {
            skipBlurCommitRef.current = true;
            setDraft(value);
            onDraftChange(value);
            onPendingChange(value);
            event.currentTarget.blur();
          }
        }}
        {...inputAttributes}
      />
      {overridden && canRestore ? (
        <button
          aria-label="恢复跟随来源"
          className="allocationInlineIconButton"
          disabled={disabled}
          title={`恢复${label}跟随来源`}
          type="button"
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => {
            skipBlurCommitRef.current = true;
            focusedRef.current = false;
            setLocalError(null);
            setDraft(value);
            onDraftChange(value);
            void onRestore();
          }}
        >
          <RotateCcw aria-hidden="true" size={13} />
        </button>
      ) : null}
    </div>
  );
}

function EditableMetricCell({
  formatIdle,
  ariaLabel,
  value,
  label,
  overridden,
  disabled,
  canRestore,
  inputAttributes,
  onDraftChange,
  onPendingChange,
  onCommit,
  onRestore,
}: {
  formatIdle: (raw: string) => string;
  ariaLabel: string;
  value: string;
  label: string;
  overridden: boolean;
  disabled: boolean;
  canRestore: boolean;
  inputAttributes: Record<string, string | number>;
  onDraftChange: (value: string) => void;
  onPendingChange: (value: string) => void;
  onCommit: (value: string) => Promise<void>;
  onRestore: () => Promise<void>;
}) {
  return (
    <AllocationEditableCell
      formatIdle={formatIdle}
      ariaLabel={ariaLabel}
      canRestore={canRestore}
      disabled={disabled}
      inputAttributes={inputAttributes}
      label={label}
      overridden={overridden}
      value={value}
      onCommit={onCommit}
      onDraftChange={onDraftChange}
      onPendingChange={onPendingChange}
      onRestore={onRestore}
    />
  );
}

function InboundOperationCell({
  ariaLabel,
  disabled,
  value,
  onCommit,
  onPendingChange,
}: {
  ariaLabel: string;
  disabled: boolean;
  value: string;
  onPendingChange: (value: string) => void;
  onCommit: (draft: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState(value);
  const [localError, setLocalError] = useState<string | null>(null);
  const focusedRef = useRef(false);
  const skipBlurRef = useRef(false);

  useEffect(() => {
    if (!focusedRef.current) {
      setDraft(value);
    }
  }, [value]);

  return (
    <input
      aria-label={ariaLabel}
      aria-invalid={Boolean(localError)}
      className={`cellInput allocationInboundOperationInput${localError ? " allocationMetricInputError" : ""}`}
      disabled={disabled}
      title={localError ?? (draft || "停顿后自动保存；仅作进仓作业号记录")}
      value={draft}
      onBlur={() => {
        focusedRef.current = false;
        if (skipBlurRef.current) {
          skipBlurRef.current = false;
          return;
        }
        setLocalError(null);
        void onCommit(draft).catch((caught) => {
          setLocalError(caught instanceof Error ? caught.message : "进仓作业号保存失败");
        });
      }}
      onChange={(event) => {
        setLocalError(null);
        setDraft(event.target.value);
        onPendingChange(event.target.value);
      }}
      onFocus={() => {
        focusedRef.current = true;
        skipBlurRef.current = false;
        setLocalError(null);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.currentTarget.blur();
        }
        if (event.key === "Escape") {
          skipBlurRef.current = true;
          setDraft(value);
          onPendingChange(value);
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function GroupSelectionCheckbox({
  ariaLabel,
  checked,
  disabled,
  indeterminate,
  onChange,
}: {
  ariaLabel: string;
  checked: boolean;
  disabled: boolean;
  indeterminate: boolean;
  onChange: (checked: boolean) => void;
}) {
  const checkboxRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (checkboxRef.current) {
      checkboxRef.current.indeterminate = indeterminate;
    }
  }, [indeterminate]);

  return (
    <input
      aria-label={ariaLabel}
      checked={checked}
      disabled={disabled}
      ref={checkboxRef}
      type="checkbox"
      onChange={(event) => onChange(event.target.checked)}
    />
  );
}

function draftFromRow(row: WorklistRow): WorklistRowDraft {
  return {
    actual_quantity: displayDecimal(row.remaining_quantity ?? row.actual_quantity, 6),
    actual_packages: displayDecimal(row.remaining_packages ?? row.actual_packages, 6),
    actual_gross_weight: displayDecimal(row.remaining_gross_weight ?? row.actual_gross_weight, 6),
    actual_net_weight: displayDecimal(row.remaining_net_weight ?? row.actual_net_weight, 6),
    actual_cbm: displayDecimal(row.remaining_cbm ?? row.actual_cbm, 6),
  };
}

function emptyRowDraft(): WorklistRowDraft {
  return {
    actual_quantity: "",
    actual_packages: "",
    actual_gross_weight: "",
    actual_net_weight: "",
    actual_cbm: "",
  };
}

function emptyManualWorklistDraft(): ManualWorklistDraft {
  return {customer_profile_target_id: crypto.randomUUID(), customer_profile_read_id: "",
    customer_address: "", customer_phone: "", mark: "", consignee: "",
    order_no: "",
    customer_id: "",
    customer_name: "",
    muledger_customer_id: "",
    product_id: "",
    item_no: "",
    product_name: "",
    product_category: "",
    factory: "",
    quantity: "",
    unit: "",
    purchase_unit_price: "",
    sales_unit_price: "",
    outer_capacity: "",
    outer_gross_weight: "",
    outer_net_weight: "",
    outer_volume: "",
  };
}

function resetManualWorklistDraftForSameOrder(current: ManualWorklistDraft): ManualWorklistDraft {
  return {
    ...emptyManualWorklistDraft(),
    customer_profile_target_id: current.customer_profile_target_id,
    customer_profile_read_id: current.customer_profile_read_id,
    customer_address: current.customer_address, customer_phone: current.customer_phone,
    mark: current.mark, consignee: current.consignee,
    order_no: current.order_no,
    customer_id: current.customer_id,
    customer_name: current.customer_name,
    muledger_customer_id: current.muledger_customer_id,
  };
}

function worklistGroupKey(group: WorklistGroupSummary): string {
  return group.group_id || (group.purchase_order_id ? `po:${group.purchase_order_id}` : `order:${group.order_no}`);
}

function reconcileRowDrafts(
  _current: Record<string, WorklistRowDraft>,
  rows: WorklistRow[],
): Record<string, WorklistRowDraft> {
  return Object.fromEntries(rows.map((row) => [row.row_id, draftFromRow(row)]));
}

function flattenChildren(
  groups: WorklistGroupSummary[],
  childrenByGroup: Record<string, WorklistRow[]>,
): WorklistRow[] {
  return groups.flatMap((group) => childrenByGroup[worklistGroupKey(group)] ?? []);
}

function searchGroupChildren(
  item: WorklistSearchGroupItem,
  rows: WorklistRow[],
  statuses: string[],
): WorklistRow[] {
  const statusRows = filterWorklistRowsByStatusScope(item.group, rows, statuses);
  if (item.child_mode === "all") {
    return statusRows;
  }
  const matchedIds = new Set(item.matched_child_ids);
  return statusRows.filter((row) => matchedIds.has(row.row_id));
}

function summarizeLoadedWorklistGroup(group: WorklistGroupSummary, rows: WorklistRow[]): WorklistGroupSummary {
  const purchaseContractNos = [...new Set(
    rows.map((row) => row.purchase_contract_no?.trim()).filter((value): value is string => Boolean(value)),
  )];
  const totals = rows.reduce(
    (summary, row) => {
      const status = row.status ?? "待出货";
      summary.statusCounts[status] = (summary.statusCounts[status] ?? 0) + 1;
      return {
        packages: summary.packages + numeric(row.remaining_packages),
        grossWeight: summary.grossWeight + numeric(row.remaining_gross_weight),
        netWeight: summary.netWeight + numeric(row.remaining_net_weight),
        cbm: summary.cbm + numeric(row.remaining_cbm),
        purchaseTotal: summary.purchaseTotal + numeric(row.purchase_total),
        salesTotal: summary.salesTotal + numeric(row.sales_total),
        selectableCount: summary.selectableCount + (isSelectableWorklistRow(row) ? 1 : 0),
        statusCounts: summary.statusCounts,
      };
    },
    {
      packages: 0,
      grossWeight: 0,
      netWeight: 0,
      cbm: 0,
      purchaseTotal: 0,
      salesTotal: 0,
      selectableCount: 0,
      statusCounts: {} as Record<string, number>,
    },
  );
  return {
    ...group,
    child_count: rows.length,
    selectable_count: totals.selectableCount,
    completed: totals.selectableCount === 0,
    production_completed: worklistGroupProductionCompleted(rows),
    purchase_contract_no: purchaseContractNos.join(" / "),
    remaining_packages: decimalText(totals.packages, 4),
    remaining_gross_weight: decimalText(totals.grossWeight, 4),
    remaining_net_weight: decimalText(totals.netWeight, 4),
    remaining_cbm: decimalText(totals.cbm, 6),
    purchase_total: decimalText(totals.purchaseTotal, 2),
    sales_total: decimalText(totals.salesTotal, 2),
    status_counts: totals.statusCounts,
  };
}

function mergeCandidates(
  current: WorklistImportCandidate[],
  incoming: WorklistImportCandidate[],
): WorklistImportCandidate[] {
  const rows = new Map(current.map((row) => [row.purchase_order_line_id, row]));
  for (const row of incoming) {
    rows.set(row.purchase_order_line_id, row);
  }
  return [...rows.values()];
}

function groupStatusCounts(groups: WorklistGroupSummary[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const group of groups) {
    for (const [status, count] of Object.entries(group.status_counts ?? {})) {
      counts[status] = (counts[status] ?? 0) + count;
    }
  }
  return counts;
}

function formatStatusCounts(counts: Record<string, number>): string {
  return worklistStatusOrder
    .filter((status) => (counts[status] ?? 0) > 0)
    .map((status) => `${status} ${counts[status]}`)
    .join(" · ");
}

function isSelectableWorklistRow(row: WorklistRow): boolean {
  return (
    !row.force_completed &&
    numeric(row.remaining_quantity) > 0 &&
    numeric(row.remaining_packages) > 0 &&
    !["已出货", "全部生成发票"].includes(row.status ?? "")
  );
}

function hasMeaningfulPatch(patch: EditableWorklistPatch): boolean {
  return Object.entries(patch).some(([key, value]) => {
    if (key === "restore_fields") {
      return Array.isArray(value) && value.length > 0;
    }
    if (key === "mark_actual_quantity_overridden") {
      return value === true;
    }
    return value !== undefined;
  });
}

function normalizePendingWorklistPatch(patch: EditableWorklistPatch): EditableWorklistPatch {
  const normalized = { ...patch };
  for (const field of editablePasteFields) {
    const value = normalized[field];
    if (value !== undefined) {
      normalized[field] = nonNegativeDecimalText(String(value), worklistEditableFieldLabel(field));
    }
  }
  return normalized;
}

function applyWorklistPatchToDraft(
  draft: WorklistRowDraft,
  patch: EditableWorklistPatch,
): WorklistRowDraft {
  const next = { ...draft };
  for (const field of editablePasteFields) {
    const value = patch[field];
    if (value !== undefined) {
      next[field] = String(value);
    }
  }
  return next;
}

function sameWorklistFieldValue(left: string, right: string): boolean {
  const leftNumber = Number(left.trim().replace(/,/g, ""));
  const rightNumber = Number(right.trim().replace(/,/g, ""));
  return Number.isFinite(leftNumber) && Number.isFinite(rightNumber)
    ? leftNumber === rightNumber
    : left === right;
}

function samePatchValue(left: unknown, right: unknown): boolean {
  return Array.isArray(left) && Array.isArray(right)
    ? left.length === right.length && left.every((value, index) => value === right[index])
    : left === right;
}

function restoreFieldToEditableField(
  field: "actual_quantity" | "packages" | "gross_weight" | "net_weight" | "cbm",
): WorklistEditableField {
  return {
    actual_quantity: "actual_quantity",
    packages: "actual_packages",
    gross_weight: "actual_gross_weight",
    net_weight: "actual_net_weight",
    cbm: "actual_cbm",
  }[field] as WorklistEditableField;
}

function nonNegativeDecimalText(value: string, label: string): string {
  const normalized = value.trim().replace(/,/g, "");
  if (!normalized) {
    throw new Error(`${label}不能为空`);
  }
  const parsed = Number(normalized);
  if (!Number.isFinite(parsed)) {
    throw new Error(`${label}必须是数字`);
  }
  if (parsed < 0) {
    throw new Error(`${label}不能小于 0`);
  }
  return normalized;
}

function worklistEditableFieldLabel(field: WorklistEditableField): string {
  const labels: Record<WorklistEditableField, string> = {
    actual_quantity: "实际数量",
    actual_packages: "外箱数",
    actual_gross_weight: "毛重",
    actual_net_weight: "净重",
    actual_cbm: "体积",
  };
  return labels[field];
}

function numeric(value: string | number | null | undefined): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function decimalText(value: number, fractionDigits: number): string {
  return Number.isFinite(value) ? value.toFixed(fractionDigits) : "0";
}

function displayDecimal(value: string | number | null | undefined, maximumFractionDigits = 4): string {
  const parsed = numeric(value);
  return parsed.toLocaleString("zh-CN", {
    maximumFractionDigits,
    minimumFractionDigits: 0,
    useGrouping: false,
  });
}

function initialWorklistPageSize(): WorklistPageSize {
  if (typeof window === "undefined") {
    return 20;
  }
  try {
    const stored = window.localStorage.getItem(WORKLIST_PAGE_SIZE_STORAGE_KEY);
    if (stored === "all") {
      return "all";
    }
    const parsed = Number(stored);
    const pageSize = parsed as (typeof WORKLIST_PAGE_SIZE_OPTIONS)[number];
    return WORKLIST_PAGE_SIZE_OPTIONS.includes(pageSize) ? pageSize : 20;
  } catch {
    return 20;
  }
}
