"use client";
import { SharedShipment } from "@/components/SharedShipment";

import { formatColumnNumber } from "@/lib/displayPreferences";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";

import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveFailures } from "@/components/page/useAutosaveFailures";
import { reconcileRecoveryPatch } from "@/lib/editorRecovery";

import { ArrowLeft, FileCheck2, FolderOpen, Image as ImageIcon, Settings, Trash2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { projectShipmentMetrics } from "@/lib/shipmentLineMetrics";
import { arrangeShipmentGroups } from "@/lib/shipmentGroupOrder";
import { ShipmentOrderSubtotals } from "@/components/ShipmentOrderSubtotals";
import type { ShipmentOrderSubtotal } from "@/components/ShipmentOrderSubtotals";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import { CartonSettingsDialog } from "@/components/CartonSettingsDialog";
import { useShipmentLineImagePreview } from "@/components/ShipmentLineImagePreview";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import {
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  WorkspacePage,
} from "@/components/page";
import { filterBusinessRows, pendingDirectoryFilters, toggleStatusSelection, type DirectorySearch } from "@/lib/businessListFilters";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import { isBusinessRequestAbort } from "@/lib/businessQueryCache";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import {
  confirmShipmentOrder,
  deleteShipmentLine,
  deleteShipmentOrder,
  fetchShipmentOrderDetail,
  fetchShipmentOrderPage,
  previewShipmentOrderDelete,
  saveShipmentHeader,
  saveShipmentGroupOrder,
  saveShipmentLine,
} from "@/lib/shipmentWorkflow";
import type {
  ShipmentHeaderPatch,
  ShipmentLine,
  ShipmentLinePatch,
  ShipmentOrderDetail,
  ShipmentOrderSummary,
} from "@/lib/shipmentWorkflow";
import { STEP_BLURBS } from "@/lib/uiGlossary";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import { applyShipmentLineResult, mergeShipmentDetail } from "@/lib/shipmentMutationState";

const defaultApiBaseUrl = process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL;
const operatorAccountId = "admin-1";
const shipmentStatuses = ["出货中", "等待发票", "已完成"];

const shipmentHomeColumns: BusinessTableColumn[] = [
  { key: "invoiceNo", label: "发票号", width: 132, minWidth: 96, maxWidth: 200 },
  { key: "containerNo", label: "集装箱号", width: 120, minWidth: 90, maxWidth: 180 },
  { key: "billOfLadingNo", label: "提单号", width: 120, minWidth: 90, maxWidth: 180 },
  { key: "salesTotal", label: "销售总金额（USD）", width: 120, minWidth: 96, maxWidth: 160 },
  { key: "grossWeight", label: "总毛重", width: 90, minWidth: 72, maxWidth: 130 },
  { key: "netWeight", label: "总净重", width: 90, minWidth: 72, maxWidth: 130 },
  { key: "cbm", label: "总体积", width: 90, minWidth: 72, maxWidth: 130 },
  { key: "createdAt", label: "创建时间", width: 142, minWidth: 124, maxWidth: 190 },
  { key: "status", label: "状态", width: 96, minWidth: 84, maxWidth: 130 },
  { key: "actions", label: "操作", width: 92, minWidth: 80, maxWidth: 120 },
];

const shipmentLineColumns: BusinessTableColumn[] = [
  { key: "orderNo", label: "ORDER NO", width: 96, minWidth: 78, maxWidth: 150 },
  { key: "productName", label: "产品英文名称", width: 150, minWidth: 110, maxWidth: 240 },
  { key: "actualQuantity", label: "本次出货数量", width: 96, minWidth: 82, maxWidth: 130 },
  { key: "unit", label: "单位", width: 58, minWidth: 48, maxWidth: 76 },
  { key: "factory", label: "工厂", width: 110, minWidth: 84, maxWidth: 180 },
  { key: "purchasePrice", label: "采购单价（RMB）", width: 104, minWidth: 88, maxWidth: 142 },
  { key: "purchaseTotal", label: "采购总价（RMB）", width: 110, minWidth: 92, maxWidth: 150 },
  { key: "salesPrice", label: "销售单价（USD）", width: 104, minWidth: 88, maxWidth: 142 },
  { key: "salesTotal", label: "销售总价（USD）", width: 110, minWidth: 92, maxWidth: 150 },
  { key: "packages", label: "外箱数", width: 80, minWidth: 68, maxWidth: 108 },
  { key: "grossWeight", label: "毛重", width: 80, minWidth: 68, maxWidth: 108 },
  { key: "netWeight", label: "净重", width: 80, minWidth: 68, maxWidth: 108 },
  { key: "cbm", label: "体积", width: 84, minWidth: 70, maxWidth: 112 },
  { key: "status", label: "状态", width: 94, minWidth: 82, maxWidth: 126 },
  { key: "actions", label: "操作", width: 116, minWidth: 108, maxWidth: 148 },
];

type BusinessShipmentOrderConsoleProps = {
  initialShipmentId?: string | null;
  onShipmentOpenChange?: (shipmentId: string | null) => void;
  onGoToInvoiceBatch?: (invoiceBatchId: string) => void;
};

type ShipmentHeaderDraft = {
  invoice_no: string;
  container_no: string;
  bill_of_lading_no: string;
  consignee: string;
  total_freight: string;
};

type ShipmentLineDraft = {
  product_name: string;
  unit: string;
  factory: string;
  purchase_unit_price: string;
  sales_unit_price: string;
  actual_quantity: string;
  packages: string;
  gross_weight: string;
  net_weight: string;
  cbm: string;
};

type ShipmentLineDraftField = keyof ShipmentLineDraft;
type ShipmentLineTableRow = {
  line: ShipmentLine;
  projected: ProjectedShipmentLine;
};

export function BusinessShipmentOrderConsole({
  initialShipmentId = null,
  onShipmentOpenChange,
  onGoToInvoiceBatch,
}: BusinessShipmentOrderConsoleProps) {
  const displayPreferences = useDisplayPreferences();
  const { listState, scrollContainerRef, setListState } = useBusinessScreenState("shipment", "shipment-orders");
  const [loadedSearch, setLoadedSearch] = useState<DirectorySearch | null>(null);
  const [shipments, setShipments] = useState<ShipmentOrderSummary[]>([]);
  const [query, setQuery] = useState(listState.query);
  const [appliedQuery, setAppliedQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [appliedStatuses, setAppliedStatuses] = useState<string[]>(() => [...listState.statuses]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadedPageCount, setLoadedPageCount] = useState(Math.max(1, listState.page));
  const [loadingPage, setLoadingPage] = useState(true);
  const [openShipmentId, setOpenShipmentId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ShipmentOrderDetail | null>(null);
  const lineImages = useShipmentLineImagePreview(defaultApiBaseUrl, detail?.shipment.status === "出货中");
  const [detailLoading, setDetailLoading] = useState(false);
  const [headerDraft, setHeaderDraft] = useState<ShipmentHeaderDraft>(emptyHeaderDraft);
  const [lineDrafts, setLineDrafts] = useState<Record<string, ShipmentLineDraft>>({});
  const [validationErrors, setValidationErrors] = useState<Record<string, string>>({});
  const [savingHeader, setSavingHeader] = useState(false);
  const [savingLineIds, setSavingLineIds] = useState<Set<string>>(() => new Set());
  const [operation, setOperation] = useState<string | null>(null);
  const [optimisticGroupOrder, setOptimisticGroupOrder] = useState<{ shipmentId: string; sequence: string[] } | null>(null);
  const [groupOrderFeedback, setGroupOrderFeedback] = useState<{ shipmentId: string; text: string; failed: boolean } | null>(null);
  const groupOrderSaveRef = useRef<Promise<void> | null>(null);
  const [cartonLine, setCartonLine] = useState<ShipmentLine | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const pageAbortRef = useRef<AbortController | null>(null);
  const detailAbortRef = useRef<AbortController | null>(null);
  const detailRef = useRef<ShipmentOrderDetail | null>(null);
  const pendingHeaderPatchRef = useRef<Partial<ShipmentHeaderDraft>>({});
  const shipmentSaveFailures = useAutosaveFailures();
  const pendingLinePatchesRef = useRef<Map<string, Partial<ShipmentLineDraft>>>(new Map());
  const activeSavePromisesRef = useRef<Set<Promise<void>>>(new Set());
  const failedHeaderRef = useRef<{ version: number; base: ShipmentHeaderDraft } | null>(null);
  const failedLineVersionsRef = useRef(new Map<string, { version: number; base: ShipmentLineDraft }>());
  const activeHeaderSaveRef = useRef<Promise<void> | null>(null);
  const activeLineSaveRefs = useRef<Map<string, Promise<void>>>(new Map());
  const validationErrorsRef = useRef<Record<string, string>>({});
  const { requestLeave } = useBusinessLeaveProtection();

  const shipmentAutosave = useAutosaveScheduler(
    key => key === "header" ? flushPendingHeaderSave() : flushPendingLineSave(key),
    caught => setError(userFacingErrorMessage(caught)),
  );
  useBusinessLeaveParticipant(openShipmentId ? {
    id: `shipment-order:${openShipmentId}`,
    label: `出货单 ${detail?.shipment.invoice_no?.trim() || "-"}`,
    isDirty: () =>
      Object.keys(pendingHeaderPatchRef.current).length > 0
      || pendingLinePatchesRef.current.size > 0
      || Object.keys(validationErrorsRef.current).length > 0,
    isSaving: () => activeSavePromisesRef.current.size > 0 || groupOrderSaveRef.current !== null,
    save: async () => { await groupOrderSaveRef.current; await flushPendingShipmentSaves(); },
  } : null);

  useEffect(() => {
    void restoreShipmentDirectoryState();
    return () => {
      pageAbortRef.current?.abort();
      detailAbortRef.current?.abort();
      detailRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const nextId = initialShipmentId?.trim() || null;
    if (!nextId || nextId === openShipmentId) {
      return;
    }
    void openShipment(nextId, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialShipmentId]);

  const visibleShipments = useMemo(
    () =>
      filterBusinessRows(shipments, {
        ...pendingDirectoryFilters(query, selectedStatuses, loadedSearch),
        getStatus: (shipment) => shipment.status ?? "",
        getSearchText: (shipment) =>
          [
            shipment.invoice_no,
            shipment.shipment_no,
            shipment.container_no,
            shipment.bill_of_lading_no,
            shipment.consignee,
          ].join(" "),
      }),
    [query, selectedStatuses, shipments, loadedSearch],
  );

  const statusOptions = useMemo(
    () =>
      shipmentStatuses.map((nextStatus) => ({
        status: nextStatus,
        count: shipments.filter((shipment) => shipment.status === nextStatus).length,
      })),
    [shipments],
  );

  const projectedLines = useMemo(
    () =>
      (detail?.lines ?? []).map((line) =>
        projectShipmentLine(line, lineDrafts[line.shipment_line_id] ?? draftFromLine(line)),
      ),
    [detail?.lines, lineDrafts],
  );
  const shipmentLineRows = useMemo(
    () => {
      const orderRanks = new Map<string, number>();
      (detail?.lines ?? []).forEach((line, index) => {
        const orderNo = shipmentLineOrder(line);
        if (!orderRanks.has(orderNo)) orderRanks.set(orderNo, index);
      });
      const existingRows = (detail?.lines ?? [])
        .map((line, rowIndex) => ({ line, projected: projectedLines[rowIndex], rowIndex }))
        .sort((left, right) => compareShipmentLines(left.line, right.line, left.rowIndex, right.rowIndex, orderRanks))
        .map(({ line, projected }) => ({ line, projected }));
      const sequence = optimisticGroupOrder?.shipmentId === detail?.shipment.id
        ? optimisticGroupOrder?.sequence : detail?.order_no_sequence;
      return arrangeShipmentGroups(existingRows, sequence, row => shipmentLineOrder(row.line));
    },
    [detail?.lines, detail?.order_no_sequence, detail?.shipment.id, projectedLines, optimisticGroupOrder],
  );

  const projectedTotals = useMemo(() => totalProjectedLines(projectedLines), [projectedLines]);
  const orderSubtotals = useMemo(
    () => summarizeShipmentOrders(shipmentLineRows),
    [shipmentLineRows],
  );
  const detailEditable = detail?.shipment.status === "出货中";
  const hasValidationErrors = Object.keys(validationErrors).length > 0;
  const detailBusy = savingHeader || savingLineIds.size > 0 || operation !== null;
  const confirmDisabled =
    !detailEditable ||
    operation !== null ||
    hasValidationErrors ||
    !detail?.lines.length;

  async function loadShipmentPage({
    query: nextQuery,
    statuses,
    cursor = null,
    append = false,
    nextLoadedPageCount = append ? loadedPageCount + 1 : 1,
  }: {
    query: string;
    statuses: string[];
    cursor?: string | null;
    append?: boolean;
    nextLoadedPageCount?: number;
  }) {
    pageAbortRef.current?.abort();
    const controller = new AbortController();
    pageAbortRef.current = controller;
    setLoadingPage(true);
    setError(null);
    try {
      const page = await fetchShipmentOrderPage({
        apiBaseUrl: defaultApiBaseUrl,
        payload: {
          query: nextQuery || null,
          statuses,
          cursor,
          page_size: 50,
        },
        signal: controller.signal,
      });
      if (pageAbortRef.current !== controller) return null;
      setLoadedSearch({ query: nextQuery, statuses });
      setShipments((current) => (append ? mergeShipments(current, page.items) : page.items));
      setNextCursor(page.nextCursor);
      setHasMore(page.hasMore);
      setLoadedPageCount(nextLoadedPageCount);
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

  async function loadShipmentDirectoryPages(targetPage: number, nextQuery: string, statuses: string[]) {
    let cursor: string | null = null;
    let reachedPage = 0;
    for (let pageNumber = 1; pageNumber <= Math.max(1, targetPage); pageNumber += 1) {
      const page = await loadShipmentPage({
        query: nextQuery,
        statuses,
        cursor,
        append: pageNumber > 1,
        nextLoadedPageCount: pageNumber,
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
    return reachedPage;
  }

  async function restoreShipmentDirectoryState() {
    const reachedPage = await loadShipmentDirectoryPages(
      Math.max(1, listState.page),
      listState.query,
      listState.statuses,
    );
    if (reachedPage > 0 && reachedPage !== listState.page) {
      setListState({ page: reachedPage });
    }
  }

  async function loadShipmentDetail(shipmentId: string, announce = false, preservePending = false) {
    detailAbortRef.current?.abort();
    const controller = new AbortController();
    detailAbortRef.current = controller;
    setDetailLoading(true);
    setError(null);
    if (announce) {
      setStatus("正在读取出货单");
    }
    try {
      const nextDetail = await fetchShipmentOrderDetail({
        apiBaseUrl: defaultApiBaseUrl,
        payload: { shipment_id: shipmentId },
        signal: controller.signal,
      });
      if (controller.signal.aborted || detailAbortRef.current !== controller) return null;
      applyDetail(nextDetail, preservePending);
      if (announce) {
        setStatus(`已打开出货单 ${shipmentDisplayNo(nextDetail.shipment)}`);
      }
      return nextDetail;
    } catch (caught) {
      if (!controller.signal.aborted && detailAbortRef.current === controller && !isBusinessRequestAbort(caught)) {
        setError(userFacingErrorMessage(caught));
      }
      return null;
    } finally {
      if (detailAbortRef.current === controller) {
        setDetailLoading(false);
      }
    }
  }

  function applyDetail(nextDetail: ShipmentOrderDetail, preservePending = false) {
    if (preservePending) nextDetail = mergeShipmentDetail(detailRef.current, nextDetail);
    detailRef.current = nextDetail;
    setDetail(nextDetail);
    const nextHeaderDraft = draftFromShipment(nextDetail.shipment);
    setHeaderDraft(preservePending
      ? { ...nextHeaderDraft, ...pendingHeaderPatchRef.current }
      : nextHeaderDraft);
    setLineDrafts(Object.fromEntries(nextDetail.lines.map((line) => [
      line.shipment_line_id,
      preservePending
        ? { ...draftFromLine(line), ...(pendingLinePatchesRef.current.get(line.shipment_line_id) ?? {}) }
        : draftFromLine(line),
    ])));
    if (!preservePending) {
      shipmentSaveFailures.reset();
      pendingHeaderPatchRef.current = {};
      pendingLinePatchesRef.current.clear();
      validationErrorsRef.current = {};
      setValidationErrors({});
    }
    setShipments((current) =>
      current.map((shipment) => (shipment.id === nextDetail.shipment.id ? nextDetail.shipment : shipment)),
    );
  }

  async function openShipment(shipmentId: string, updateLocation = true) {
    await requestLeave(() => openShipmentNow(shipmentId, updateLocation));
  }

  async function openShipmentNow(shipmentId: string, updateLocation = true) {
    shipmentSaveFailures.reset();
    setOpenShipmentId(shipmentId);
    setDetail(null);
    detailRef.current = null;
    pendingHeaderPatchRef.current = {};
    pendingLinePatchesRef.current.clear();
    failedHeaderRef.current = null;
    failedLineVersionsRef.current.clear();
    validationErrorsRef.current = {};
    setValidationErrors({});
    if (updateLocation) {
      onShipmentOpenChange?.(shipmentId);
    }
    await loadShipmentDetail(shipmentId, true);
  }

  function closeShipment() {
    void requestLeave(closeShipmentNow).catch((caught) => setError(userFacingErrorMessage(caught)));
  }

  function closeShipmentNow() {
    shipmentSaveFailures.reset();
    detailAbortRef.current?.abort();
    setOpenShipmentId(null);
    setDetail(null);
    detailRef.current = null;
    pendingHeaderPatchRef.current = {};
    pendingLinePatchesRef.current.clear();
    failedHeaderRef.current = null;
    failedLineVersionsRef.current.clear();
    validationErrorsRef.current = {};
    setValidationErrors({});
    onShipmentOpenChange?.(null);
  }

  async function reloadAppliedPage() {
    const reachedPage = await loadShipmentDirectoryPages(loadedPageCount, appliedQuery, appliedStatuses);
    if (reachedPage > 0 && reachedPage !== loadedPageCount) {
      setListState({ page: reachedPage });
    }
  }

  function handleBackendSearch() {
    const nextAppliedQuery = query.trim();
    const nextStatuses = [...selectedStatuses].sort();
    setAppliedQuery(nextAppliedQuery);
    setAppliedStatuses(nextStatuses);
    setListState({ query: nextAppliedQuery, statuses: nextStatuses, page: 1 });
    void loadShipmentPage({ query: nextAppliedQuery, statuses: nextStatuses, nextLoadedPageCount: 1 });
  }

  function handleClearSearch() {
    setQuery("");
    setAppliedQuery("");
    setSelectedStatuses(new Set());
    setAppliedStatuses([]);
    setListState({ query: "", statuses: [], page: 1 });
    void loadShipmentPage({ query: "", statuses: [], nextLoadedPageCount: 1 });
  }

  async function loadNextShipmentPage() {
    if (!nextCursor) {
      return;
    }
    const nextPage = loadedPageCount + 1;
    const page = await loadShipmentPage({
      query: appliedQuery,
      statuses: appliedStatuses,
      cursor: nextCursor,
      append: true,
      nextLoadedPageCount: nextPage,
    });
    if (page) {
      setListState({ page: nextPage });
    }
  }

  useEditorRecovery({
    id: openShipmentId ? `shipment:${openShipmentId}` : null, ready: Boolean(detail) && !detailLoading,
    label: "出货表",
    dirty: () => Object.keys(pendingHeaderPatchRef.current).length > 0 || pendingLinePatchesRef.current.size > 0,
    capture: () => ({ header: { base: failedHeaderRef.current?.base ?? (detailRef.current ? draftFromShipment(detailRef.current.shipment) : headerDraft), value: pendingHeaderPatchRef.current },
      lines: [...pendingLinePatchesRef.current].map(([id, value]) => ({ id, value,
        base: failedLineVersionsRef.current.get(id)?.base ?? draftFromLine(detailRef.current!.lines.find(line => line.shipment_line_id === id)!) })) }),
    restore: snapshot => {
      const current = detailRef.current;
      if (!current) throw new Error("出货单不可用");
      const header = reconcileRecoveryPatch(snapshot.header.base, draftFromShipment(current.shipment), snapshot.header.value, sameShipmentDraftValue);
      const rows = snapshot.lines.map(record => {
        const line = current.lines.find(line => line.shipment_line_id === record.id);
        if (!line) throw new Error("出货行已被删除");
        return { line, patch: reconcileRecoveryPatch(record.base, draftFromLine(line), record.value, sameShipmentDraftValue) };
      });
      for (const [field, value] of Object.entries(header)) updateHeaderDraft(field as keyof ShipmentHeaderDraft, String(value));
      for (const { line, patch } of rows) for (const [field, value] of Object.entries(patch)) {
        setLineDrafts(current => ({ ...current, [line.shipment_line_id]: { ...draftFromLine(line), ...current[line.shipment_line_id], [field]: String(value) } }));
        stageLinePatch(line, field as ShipmentLineDraftField, String(value));
      }
    },
  });

  function updateHeaderDraft(field: keyof ShipmentHeaderDraft, value: string) {
    setHeaderDraft((current) => ({ ...current, [field]: value }));
    const baseline = detailRef.current ? draftFromShipment(detailRef.current.shipment)[field] : "";
    const nextPending = { ...pendingHeaderPatchRef.current };
    if (!activeHeaderSaveRef.current && sameShipmentDraftValue(field, value, baseline)) {
      delete nextPending[field];
    } else {
      nextPending[field] = value;
    }
    pendingHeaderPatchRef.current = nextPending;
    if (!Object.keys(nextPending).length) shipmentSaveFailures.report("header", false);
    shipmentAutosave.schedule("header");
  }

  function runShipmentMutation<T>(
    input: { pendingTitle: string; successTitle: string; action: string; objectType: string; objectId?: string },
    request: () => Promise<T>,
  ): Promise<T> {
    if (!storageMutation.ensureWritable()) {
      return Promise.reject(new Error(storageMutation.reason || "系统当前为只读模式"));
    }
    return businessNotice.run(
      {
        background: ["shipment.header.save", "shipment.line.save"].includes(input.action),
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

  async function persistHeaderField(field: keyof ShipmentHeaderDraft, value: string) {
    try {
      updateHeaderDraft(field, value);
      if (field === "total_freight") {
        setFieldValidationError(`header:${field}`, decimalValidationMessage(value, "总运费", true));
      }
      await flushPendingHeaderSave();
    } catch {
      // The shared notice and retained pending patch provide the retry path.
    }
  }

  async function persistLineField(line: ShipmentLine, field: ShipmentLineDraftField, value: string) {
    try {
      setLineDrafts((current) => ({
        ...current,
        [line.shipment_line_id]: {
          ...(current[line.shipment_line_id] ?? draftFromLine(line)),
          [field]: value,
        },
      }));
      stageLinePatch(line, field, value);
      await flushPendingLineSave(line.shipment_line_id);
    } catch {
      // The shared notice and retained pending patch provide the retry path.
    }
  }

  function stageLinePatch(line: ShipmentLine, field: ShipmentLineDraftField, value: string) {
    const currentLine = detailRef.current?.lines.find(
      (candidate) => candidate.shipment_line_id === line.shipment_line_id,
    ) ?? line;
    const validation = isNumericShipmentLineField(field)
      ? decimalValidationMessage(value, shipmentLineFieldLabel(field))
      : null;
    setFieldValidationError(`${line.shipment_line_id}:${field}`, validation);
    const currentPending = { ...(pendingLinePatchesRef.current.get(line.shipment_line_id) ?? {}) };
    if (validation) {
      currentPending[field] = value;
    } else {
      const projected = projectShipmentLine(currentLine, {
        ...draftFromLine(currentLine),
        ...currentPending,
        [field]: value,
      });
      const normalizedValue = isNumericShipmentLineField(field) ? projected[field] : value;
      const baseline = draftFromLine(currentLine)[field];
      if (!activeLineSaveRefs.current.has(line.shipment_line_id) && sameShipmentDraftValue(field, normalizedValue, baseline)) {
        delete currentPending[field];
      } else {
        currentPending[field] = value;
      }
    }
    if (Object.keys(currentPending).length) {
      pendingLinePatchesRef.current.set(line.shipment_line_id, currentPending);
    } else {
      pendingLinePatchesRef.current.delete(line.shipment_line_id);
      shipmentSaveFailures.report(line.shipment_line_id, false);
    }
    setLineDrafts(current => ({ ...current, [line.shipment_line_id]: {
      ...(current[line.shipment_line_id] ?? draftFromLine(currentLine)), [field]: value,
    } }));
    shipmentAutosave.schedule(line.shipment_line_id);
  }

  function trackActiveSave(promise: Promise<void>): Promise<void> {
    activeSavePromisesRef.current.add(promise);
    void promise.then(
      () => activeSavePromisesRef.current.delete(promise),
      () => activeSavePromisesRef.current.delete(promise),
    );
    return promise;
  }

  function flushPendingHeaderSave(): Promise<void> {
    shipmentAutosave.cancel("header");
    if (activeHeaderSaveRef.current) {
      return activeHeaderSaveRef.current;
    }
    if (!Object.keys(pendingHeaderPatchRef.current).length) return Promise.resolve();
    const promise = trackActiveSave((async () => {
      let attemptedVersion: number | null = null;
      let attemptedBase: ShipmentHeaderDraft | null = null;
      setSavingHeader(true);
      setError(null);
      try {
        while (Object.keys(pendingHeaderPatchRef.current).length) {
          if (Object.keys(validationErrorsRef.current).some((key) => key.startsWith("header:"))) {
            throw new Error("请先修正出货抬头中的无效字段");
          }
          const current = detailRef.current;
          if (!current || current.shipment.status !== "出货中") {
            throw new Error("当前出货单不能保存");
          }
          const pending = { ...pendingHeaderPatchRef.current };
          attemptedVersion = failedHeaderRef.current?.version ?? current.shipment.row_version;
          attemptedBase = failedHeaderRef.current?.base ?? draftFromShipment(current.shipment);
          const payload: ShipmentHeaderPatch = {
            shipment_id: current.shipment.id,
            expected_version: attemptedVersion,
            actor_account_id: operatorAccountId,
            ...normalizeShipmentHeaderPatch(pending),
          };
          const saved = await runShipmentMutation(
            { pendingTitle: "正在保存出货信息", successTitle: "出货信息已保存", action: "shipment.header.save", objectType: "shipment", objectId: current.shipment.id },
            () => saveShipmentHeader({ apiBaseUrl: defaultApiBaseUrl, payload }),
          );
          failedHeaderRef.current = null;
          shipmentSaveFailures.report("header", false);
          attemptedVersion = null;
          clearMatchingObjectPatch(pendingHeaderPatchRef, pending);
          applyDetail(saved, true);

        }
      } catch (caught) {
        shipmentSaveFailures.report("header", true);
        if (attemptedVersion !== null && attemptedBase) failedHeaderRef.current = { version: attemptedVersion, base: attemptedBase };
        setError(userFacingErrorMessage(caught));
        throw caught;
      } finally {
        setSavingHeader(false);
      }
    })());
    activeHeaderSaveRef.current = promise;
    void promise.then(
      () => { activeHeaderSaveRef.current = null; },
      () => { activeHeaderSaveRef.current = null; },
    );
    return promise;
  }

  function flushPendingLineSave(lineId: string): Promise<void> {
    shipmentAutosave.cancel(lineId);
    const active = activeLineSaveRefs.current.get(lineId);
    if (active) {
      return active;
    }
    if (!pendingLinePatchesRef.current.has(lineId)) return Promise.resolve();
    const promise = trackActiveSave((async () => {
      let attemptedVersion: number | null = null;
      let attemptedBase: ShipmentLineDraft | null = null;
      setSavingLineIds((current) => new Set(current).add(lineId));
      setError(null);
      try {
        while (pendingLinePatchesRef.current.has(lineId)) {
          if (Object.keys(validationErrorsRef.current).some((key) => key.startsWith(`${lineId}:`))) {
            throw new Error("请先修正出货明细中的无效字段");
          }
          const current = detailRef.current;
          const currentLine = current?.lines.find((line) => line.shipment_line_id === lineId);
          const pending = { ...(pendingLinePatchesRef.current.get(lineId) ?? {}) };
          if (!current || !currentLine || current.shipment.status !== "出货中") {
            throw new Error("当前出货明细不能保存");
          }
          const normalizedPatch = normalizeShipmentLinePatch(currentLine, pending);
          attemptedVersion = failedLineVersionsRef.current.get(lineId)?.version ?? currentLine.row_version;
          attemptedBase = failedLineVersionsRef.current.get(lineId)?.base ?? draftFromLine(currentLine);
          const payload: ShipmentLinePatch = {
            shipment_line_id: lineId,
            expected_version: attemptedVersion,
            actor_account_id: operatorAccountId,
            ...normalizedPatch,
          };
          const saved = await runShipmentMutation(
            { pendingTitle: "正在保存出货明细", successTitle: "出货明细已保存", action: "shipment.line.save", objectType: "shipment_line", objectId: lineId },
            () => saveShipmentLine({ apiBaseUrl: defaultApiBaseUrl, payload }),
          );
          failedLineVersionsRef.current.delete(lineId);
          shipmentSaveFailures.report(lineId, false);
          attemptedVersion = null;
          clearMatchingMapPatch(pendingLinePatchesRef.current, lineId, pending);
          const latest = detailRef.current;
          if (latest?.shipment.id === saved.shipment_id) {
            applyDetail(applyShipmentLineResult(latest, saved), true);
            // Compatibility for an older API during a rolling release.
            if (!saved.shipment_update) await loadShipmentDetail(saved.shipment_id, false, true);
          }

        }
      } catch (caught) {
        shipmentSaveFailures.report(lineId, true);
        if (attemptedVersion !== null && attemptedBase) failedLineVersionsRef.current.set(lineId, { version: attemptedVersion, base: attemptedBase });
        setError(userFacingErrorMessage(caught));
        throw caught;
      } finally {
        setSavingLineIds((current) => {
          const next = new Set(current);
          next.delete(lineId);
          return next;
        });
      }
    })());
    activeLineSaveRefs.current.set(lineId, promise);
    void promise.then(
      () => activeLineSaveRefs.current.delete(lineId),
      () => activeLineSaveRefs.current.delete(lineId),
    );
    return promise;
  }

  async function flushPendingShipmentSaves() {
    await Promise.allSettled([...activeSavePromisesRef.current]);
    if (Object.keys(validationErrorsRef.current).length) {
      throw new Error("请先修正出货单中的无效字段");
    }
    const results = await Promise.allSettled([
      flushPendingHeaderSave(),
      ...[...pendingLinePatchesRef.current.keys()].map((lineId) => flushPendingLineSave(lineId)),
    ]);
    if (
      results.some((result) => result.status === "rejected")
      || Object.keys(pendingHeaderPatchRef.current).length
      || pendingLinePatchesRef.current.size
    ) {
      throw new Error("出货单仍有内容未保存");
    }
  }

  function handleGroupOrderChange(sequence: string[]) {
    if (groupOrderSaveRef.current || operation || storageMutation.blocked || !detailRef.current) return;
    const shipmentId = detailRef.current.shipment.id;
    setOperation("group-order");
    setGroupOrderFeedback(null);
    setError(null);
    const promise = (async () => {
      try {
        await flushPendingShipmentSaves();
        const current = detailRef.current;
        if (!current || current.shipment.id !== shipmentId) return;
        const currentGroups = new Set(current.lines.map(shipmentLineOrder));
        if (sequence.length !== currentGroups.size || sequence.some(key => !currentGroups.has(key))) {
          throw new Error("ORDER NO 分组已变化，请重新拖动排序");
        }
        setOptimisticGroupOrder({ shipmentId, sequence });
        const saved = await runShipmentMutation(
          { pendingTitle: "正在保存分组排序", successTitle: "分组排序已保存", action: "shipment.group_order.save", objectType: "shipment", objectId: shipmentId },
          () => saveShipmentGroupOrder({ apiBaseUrl: defaultApiBaseUrl, payload: {
            shipment_id: shipmentId, expected_version: current.shipment.row_version,
            order_no_sequence: sequence, actor_account_id: operatorAccountId,
          } }),
        );
        if (detailRef.current?.shipment.id === shipmentId) {
          applyDetail(saved, true);
          setStatus("ORDER NO 分组排序已保存");
          setGroupOrderFeedback({ shipmentId, text: "ORDER NO 分组排序已保存", failed: false });
        }
      } catch (caught) {
        if (detailRef.current?.shipment.id === shipmentId) {
          const text = `排序未保存，已恢复原顺序。${userFacingErrorMessage(caught)}`;
          setError(text);
          setGroupOrderFeedback({ shipmentId, text, failed: true });
        }
      } finally {
        setOptimisticGroupOrder(null);
        setOperation(null);
      }
    })();
    groupOrderSaveRef.current = promise;
    void promise.finally(() => { groupOrderSaveRef.current = null; });
  }

  async function openCartonSettings(line: ShipmentLine) {
    try { await flushPendingShipmentSaves(); setCartonLine(line); }
    catch (caught) { setError(userFacingErrorMessage(caught)); }
  }

  async function handleDeleteLine(line: ShipmentLine) {
    const confirmed = await businessNotice.confirm({
      title: "删除出货明细？",
      summary: `确认删除 ${line.order_no ?? ""} ${line.product_name ?? ""} 这行出货明细？`,
      groups: [
        { label: "ORDER NO", items: [line.order_no || "未填写"] },
        { label: "产品", items: [line.product_name || line.item_no || "未填写"] },
      ],
      confirmLabel: "删除明细",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setOperation(`delete-line:${line.shipment_line_id}`);
    setStatus("正在删除出货明细");
    setError(null);
    let submitted = false;
    try {
      await groupOrderSaveRef.current;
      await flushPendingShipmentSaves();
      const current = detailRef.current;
      const selected = current?.lines.find(row => row.shipment_line_id === line.shipment_line_id);
      if (!current || current.shipment.id !== line.shipment_id || !selected || current.shipment.status !== "出货中") return;
      submitted = true;
      const saved = await runShipmentMutation(
        { pendingTitle: "正在删除出货明细", successTitle: "出货明细已删除，数量已返回配货页", action: "shipment.line.delete", objectType: "shipment_line", objectId: line.shipment_line_id },
        () => deleteShipmentLine({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { shipment_line_id: line.shipment_line_id, expected_version: selected.row_version, actor_account_id: operatorAccountId },
        }),
      );
      if (detailRef.current?.shipment.id !== line.shipment_id) return;
      applyDetail(saved, true);
      setStatus("出货明细已删除，数量已返回配货页");
      await reloadAppliedPage();
    } catch (caught) {
      if (detailRef.current?.shipment.id !== line.shipment_id) return;
      if (submitted) await loadShipmentDetail(line.shipment_id, false, true);
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleConfirmShipment() {
    if (!detail || confirmDisabled) {
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: "确认出货？",
      summary: "确认出货后将建立发票副本，并锁定本页明细。是否继续？",
      groups: [
        { label: "后续动作", items: ["建立发票副本", "锁定当前出货明细"] },
        { label: "Invoice No", items: [detail.shipment.invoice_no || "-"] },
      ],
      confirmLabel: "确认出货",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setOperation("confirm");
    setStatus("正在确认出货");
    setError(null);
    let submitted = false;
    try {
      await groupOrderSaveRef.current;
      await flushPendingShipmentSaves();
      const current = detailRef.current;
      if (!current || current.shipment.id !== detail.shipment.id || current.shipment.status !== "出货中") return;
      submitted = true;
      const invoiceBatch = await runShipmentMutation(
        { pendingTitle: "正在确认出货", successTitle: "出货已确认，发票副本已建立", action: "shipment.confirm", objectType: "shipment", objectId: detail.shipment.id },
        () => confirmShipmentOrder({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { shipment_id: current.shipment.id, expected_version: current.shipment.row_version, actor_account_id: operatorAccountId },
        }),
      );
      if (detailRef.current?.shipment.id !== current.shipment.id) return;
      setStatus("出货已确认，正在打开发票");
      await reloadAppliedPage();
      if (detailRef.current?.shipment.id === current.shipment.id) onGoToInvoiceBatch?.(invoiceBatch.id);
    } catch (caught) {
      if (detailRef.current?.shipment.id !== detail.shipment.id) return;
      if (submitted) await loadShipmentDetail(detail.shipment.id, false, true);
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  async function handleDeleteShipment(target?: ShipmentOrderSummary) {
    const targetShipment = target ?? detail?.shipment;
    if (!targetShipment) {
      return;
    }
    if (!fileMutation.ensureWritable()) {
      return;
    }
    const previewConfirmed = await businessNotice.confirm({
      title: "核对出货单删除影响？",
      summary: "删除出货单会退回配货数量，并删除关联发票和生成文件。是否查看影响范围？",
      groups: [
        { label: "Invoice No", items: [targetShipment.invoice_no || "-"] },
        { label: "可能影响", items: ["配货数量", "关联发票", "已生成文件"] },
      ],
      confirmLabel: "查看影响范围",
      tone: "danger",
    });
    if (!previewConfirmed) {
      return;
    }
    const deletingOpenShipment = detail?.shipment.id === targetShipment.id;
    setOperation(`delete-preview:${targetShipment.id}`);
    setStatus("正在核对删除影响");
    setError(null);
    try {
      const preview = await previewShipmentOrderDelete({
        apiBaseUrl: defaultApiBaseUrl,
        payload: { shipment_id: targetShipment.id },
      });
      setOperation(null);
      const deleteConfirmed = await businessNotice.confirm({
        title: `确认删除出货单 ${shipmentDisplayNo(targetShipment)}？`,
        summary: "删除后相关数量将返回配货页，此操作不可撤销。",
        groups: [
          {
            label: "影响范围",
            items: [
              `出货明细 ${preview.line_count} 行`,
              `发票批次 ${preview.invoice_batch_count} 个`,
              `发票明细 ${preview.invoice_line_count} 行`,
              `生成文件 ${preview.file_count} 个`,
            ],
          },
        ],
        confirmLabel: "确认删除",
        tone: "danger",
      });
      if (!deleteConfirmed) {
        setStatus("已取消删除");
        return;
      }
      setOperation(`delete-shipment:${targetShipment.id}`);
      setStatus("正在删除出货单");
      await runShipmentMutation(
        { pendingTitle: "正在删除出货单", successTitle: "出货单已删除，相关数量已返回配货页", action: "shipment.delete", objectType: "shipment", objectId: targetShipment.id },
        () => deleteShipmentOrder({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { shipment_id: targetShipment.id, expected_version: targetShipment.row_version, actor_account_id: operatorAccountId },
        }),
      );
      if (deletingOpenShipment) {
        closeShipment();
      }
      setShipments((current) => current.filter((shipment) => shipment.id !== targetShipment.id));
      setStatus("出货单已删除，相关数量已返回配货页");
      await reloadAppliedPage();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
      if (deletingOpenShipment && detail) {
        await loadShipmentDetail(detail.shipment.id);
      }
    } finally {
      setOperation(null);
    }
  }

  function setFieldValidationError(key: string, message: string | null) {
    const next = { ...validationErrorsRef.current };
    if (message) {
      next[key] = message;
    } else {
      delete next[key];
    }
    validationErrorsRef.current = next;
    setValidationErrors(next);
  }

  function renderHomeCell(shipment: ShipmentOrderSummary, columnKey: string) {
    switch (columnKey) {
      case "invoiceNo":
        return shipmentDisplayNo(shipment);
      case "containerNo":
        return shipment.container_no || "—";
      case "billOfLadingNo":
        return shipment.bill_of_lading_no || "—";
      case "salesTotal":
        return formatColumnNumber(shipment.sales_total, displayPreferences, "shipment-orders", columnKey);
      case "grossWeight":
        return formatColumnNumber(shipment.gross_weight, displayPreferences, "shipment-orders", columnKey);
      case "netWeight":
        return formatColumnNumber(shipment.net_weight, displayPreferences, "shipment-orders", columnKey);
      case "cbm":
        return formatColumnNumber(shipment.cbm, displayPreferences, "shipment-orders", columnKey);
      case "createdAt":
        return formatBusinessDateTime(shipment.created_at);
      case "status":
        return <BusinessStatusBadge status={shipment.status ?? "出货中"} />;
      case "actions":
        return (
          <div className="shipmentLineActions">
            <button
              aria-label={`打开出货单 ${shipmentDisplayNo(shipment)}`}
              className="iconMiniButton"
              disabled={operation !== null}
              title="打开出货单"
              type="button"
              onClick={() => void openShipment(shipment.id)}
            >
              <FolderOpen aria-hidden="true" size={14} />
            </button>
            <button
              aria-label={`删除出货单 ${shipmentDisplayNo(shipment)}`}
              className="iconMiniButton dangerButton"
              disabled={fileMutation.blocked || operation !== null}
              title={fileMutation.blocked ? fileMutation.reason : "删除出货单"}
              type="button"
              onClick={() => void handleDeleteShipment(shipment)}
            >
              <Trash2 aria-hidden="true" size={14} />
            </button>
          </div>
        );
      default:
        return null;
    }
  }

  function renderLineCell(line: ShipmentLine, projected: ProjectedShipmentLine, columnKey: string) {
    const draft = lineDrafts[line.shipment_line_id] ?? draftFromLine(line);
    const rowBusy = operation === "confirm" || savingLineIds.has(line.shipment_line_id) || Boolean(operation?.endsWith(line.shipment_line_id));
    const disabled = !detailEditable || operation === "confirm" || Boolean(operation?.endsWith(line.shipment_line_id));
    const inputValue = (field: ShipmentLineDraftField) =>
      draft[field] !== draftFromLine(line)[field] ? draft[field] : projected[field];
    switch (columnKey) {
      case "orderNo":
        return line.order_no || "—";
      case "productName":
        return renderLineInput(line, "product_name", inputValue("product_name"), disabled);
      case "actualQuantity":
        return renderLineInput(line, "actual_quantity", inputValue("actual_quantity"), disabled, columnKey);
      case "unit":
        return renderLineInput(line, "unit", inputValue("unit"), disabled);
      case "factory":
        return renderLineInput(line, "factory", inputValue("factory"), disabled);
      case "purchasePrice":
        return renderLineInput(line, "purchase_unit_price", inputValue("purchase_unit_price"), disabled, columnKey);
      case "purchaseTotal":
        return formatColumnNumber(projected.purchase_total, displayPreferences, "shipment-order-lines", columnKey);
      case "salesPrice":
        return renderLineInput(line, "sales_unit_price", inputValue("sales_unit_price"), disabled, columnKey);
      case "salesTotal":
        return formatColumnNumber(projected.sales_total, displayPreferences, "shipment-order-lines", columnKey);
      case "packages":
        return renderLineInput(line, "packages", inputValue("packages"), disabled, columnKey);
      case "grossWeight":
        return renderLineInput(line, "gross_weight", inputValue("gross_weight"), disabled, columnKey);
      case "netWeight":
        return renderLineInput(line, "net_weight", inputValue("net_weight"), disabled, columnKey);
      case "cbm":
        return renderLineInput(line, "cbm", inputValue("cbm"), disabled, columnKey);
      case "status":
        return <BusinessStatusBadge status={line.status ?? detail?.shipment.status ?? "出货中"} />;
      case "actions":
        return (
          <div className="shipmentLineActions">
            <button aria-label={`查看 PI 行图片 ${line.order_no || ""} ${line.item_no || line.product_name || ""}`} className="iconMiniButton" title="查看 PI 行图片" type="button"
              onPointerEnter={(event) => { if (event.pointerType !== "touch") lineImages.open(line.shipment_line_id, `${line.order_no || ""} ${line.item_no || line.product_name || ""}`.trim(), event.currentTarget); }}
              onPointerLeave={lineImages.hideSoon}
              onFocus={(event) => lineImages.open(line.shipment_line_id, `${line.order_no || ""} ${line.item_no || line.product_name || ""}`.trim(), event.currentTarget)}
              onBlur={lineImages.hideSoon}
              onKeyDown={(event) => { if (["ArrowDown", "Enter", " "].includes(event.key)) { event.preventDefault(); lineImages.open(line.shipment_line_id, `${line.order_no || ""} ${line.item_no || line.product_name || ""}`.trim(), event.currentTarget, true); } }}
              onClick={(event) => lineImages.open(line.shipment_line_id, `${line.order_no || ""} ${line.item_no || line.product_name || ""}`.trim(), event.currentTarget, true)}>
              <ImageIcon aria-hidden="true" size={14} />
            </button>
            <button
              aria-label="删除出货明细"
              className="iconMiniButton dangerButton"
              disabled={storageMutation.blocked || operation !== null || !detailEditable}
              title="删除出货明细"
              type="button"
              onClick={() => void handleDeleteLine(line)}
            >
              <Trash2 aria-hidden="true" size={14} />
            </button>
            <button aria-label="出货行外箱设置" className="iconMiniButton" title="外箱设置"
              disabled={storageMutation.blocked || rowBusy || !detailEditable} type="button" onClick={() => void openCartonSettings(line)}>
              <Settings aria-hidden="true" size={14} />
            </button>
          </div>
        );
      default:
        return draft.actual_quantity;
    }
  }

  function renderLineInput(
    line: ShipmentLine,
    field: ShipmentLineDraftField,
    value: string,
    disabled: boolean,
    columnKey?: string,
  ) {
    const validationKey = `${line.shipment_line_id}:${field}`;
    return (
      <ShipmentLineInput
        formatIdle={columnKey ? raw => formatColumnNumber(raw, displayPreferences, "shipment-order-lines", columnKey) : undefined}
        aria-label={`${shipmentLineFieldLabel(field)} ${line.order_no ?? ""} ${line.product_name ?? ""}`}
        disabled={disabled}
        error={validationErrors[validationKey]}
        inputMode={isNumericShipmentLineField(field) ? "decimal" : undefined}
        value={value}
        onPendingChange={(nextValue) => stageLinePatch(line, field, nextValue)}
        onCommit={(nextValue) => void persistLineField(line, field, nextValue)}
      />
    );
  }

  const shipmentHomeDataColumns: Array<BusinessDataTableColumn<ShipmentOrderSummary>> = shipmentHomeColumns.map((column) => ({
    ...column,
    className: (_shipment, columnKey) =>
      [
        ["salesTotal", "grossWeight", "netWeight", "cbm"].includes(columnKey) ? "shipmentNumericCell" : "",
        columnKey === "actions" ? "tableActionCell" : "",
      ].filter(Boolean).join(" "),
    cell: (shipment, columnKey) => renderHomeCell(shipment, columnKey),
  }));
  const shipmentLineDataColumns: Array<BusinessDataTableColumn<ShipmentLineTableRow>> = shipmentLineColumns.map((column) => ({
    ...column,
    className: (_row, columnKey) =>
      [
        [
          "actualQuantity",
          "purchasePrice",
          "purchaseTotal",
          "salesPrice",
          "salesTotal",
          "packages",
          "grossWeight",
          "netWeight",
          "cbm",
        ].includes(columnKey)
          ? "shipmentNumericCell"
          : "",
        columnKey === "actions" ? "tableActionCell" : "",
      ].filter(Boolean).join(" "),
    cell: (row, columnKey) => renderLineCell(row.line, row.projected, columnKey),
  }));

  const detailTitle = detail
    ? `发票号 ${shipmentDisplayNo(detail.shipment)}`
    : openShipmentId
      ? "出货详情"
      : "出货";

  return (
    <WorkspacePage
      ariaLabel="出货"
      blurb={STEP_BLURBS.shipment}
      primaryActions={
        openShipmentId ? (
          <>
            <button className="secondaryButton" disabled={operation !== null} type="button" onClick={closeShipment}>
              <ArrowLeft aria-hidden="true" size={16} />
              返回出货目录
            </button>
            <button
              className="dangerButton"
              disabled={fileMutation.blocked || !detail || detailBusy}
              title={fileMutation.blocked ? fileMutation.reason : "删除出货单"}
              type="button"
              onClick={() => void handleDeleteShipment()}
            >
              <Trash2 aria-hidden="true" size={16} />
              删除出货单
            </button>
            {detailEditable && detail.lines.some(line => line.source_snapshot?.destination_country && !line.customer_id) ?
              <SharedShipment detail={detail} base={defaultApiBaseUrl} blocked={storageMutation.blocked || savingHeader || savingLineIds.size>0 || hasValidationErrors}
                after={id => {void reloadAppliedPage();onGoToInvoiceBatch?.(id);}} /> : detailEditable ? <button
              className="primaryButton"
              disabled={storageMutation.blocked || confirmDisabled}
              title={storageMutation.blocked ? storageMutation.reason : confirmationDisabledReason(detail, hasValidationErrors, operation !== null)}
              type="button"
              onClick={() => void handleConfirmShipment()}
            >
              <FileCheck2 aria-hidden="true" size={16} />
              确认出货
            </button> : null}
          </>
        ) : null
      }
      step={{ index: 6, total: 7, label: "出货", context: detail ? shipmentDisplayNo(detail.shipment) : undefined }}
      title={detailTitle}
    >

      {openShipmentId && detail ? <AutosaveStatus dirty={Object.keys(pendingHeaderPatchRef.current).length > 0 || pendingLinePatchesRef.current.size > 0}
        saving={savingHeader || savingLineIds.size > 0} failed={shipmentSaveFailures.failedKeys.size > 0} invalid={Object.keys(validationErrors).length > 0}
        onRetry={() => void flushPendingShipmentSaves().catch(caught => setError(userFacingErrorMessage(caught)))} /> : null}
      {!openShipmentId ? (
        <>
          <BusinessListToolbar
            ariaLabel="筛选出货单"
            backendSearchActive={Boolean(appliedQuery || appliedStatuses.length)}
            loading={loadingPage}
            query={query}
            searchPlaceholder="发票号、柜号、提单号或 Consignee"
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
            ariaLabel="出货单目录"
            columns={shipmentHomeDataColumns}
            emptyText="暂无符合条件的出货单"
            getRowKey={(shipment) => shipment.id}
            loading={loadingPage && !shipments.length}
            rows={visibleShipments}
            skeletonRows={7}
            tableClassName="shipmentOrderHomeTable"
            tableKey="shipment-orders"
            wrapClassName="shipmentOrderHomeWrap"
            scrollContainerRef={scrollContainerRef}
            toolbar={({ resetWidths, columnSettings }) => (
              <div className="tableSectionToolbar">
                <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />
              </div>
            )}
          />
          {hasMore ? (
            <div className="compactActionLine">
              <button
                className="secondaryButton denseTableButton"
                disabled={loadingPage}
                type="button"
                onClick={() => void loadNextShipmentPage()}
              >
                {loadingPage ? "读取中" : "加载更多"}
              </button>
            </div>
          ) : null}
        </>
      ) : null}

      {openShipmentId ? (
        detailLoading && !detail ? (
          <BusinessDataTable
            ariaLabel="出货明细"
            columns={shipmentLineDataColumns}
            getRowKey={(row) => row.line.shipment_line_id}
            loading
            rows={[]}
            skeletonRows={7}
            tableClassName="shipmentOrderLineTable"
            tableKey="shipment-order-lines"
            wrapClassName="shipmentOrderLineWrap"
          />
        ) : detail ? (
          <>
            <section className="shipmentHeaderFields" aria-label="出货信息">
              <label>
                <span>发票号</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked || !detailEditable || operation === "confirm"}
                  value={headerDraft.invoice_no}
                  onBlur={(event) => void persistHeaderField("invoice_no", event.currentTarget.value)}
                  onChange={(event) => updateHeaderDraft("invoice_no", event.target.value)}
                />
              </label>
              <label>
                <span>集装箱号</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked || !detailEditable || operation === "confirm"}
                  value={headerDraft.container_no}
                  onBlur={(event) => void persistHeaderField("container_no", event.currentTarget.value)}
                  onChange={(event) => updateHeaderDraft("container_no", event.target.value)}
                />
              </label>
              <label>
                <span>提单号</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked || !detailEditable || operation === "confirm"}
                  value={headerDraft.bill_of_lading_no}
                  onBlur={(event) => void persistHeaderField("bill_of_lading_no", event.currentTarget.value)}
                  onChange={(event) => updateHeaderDraft("bill_of_lading_no", event.target.value)}
                />
              </label>
              <label className="shipmentConsigneeField">
                <span>Consignee</span>
                <textarea
                  className="cellInput"
                  disabled={storageMutation.blocked || !detailEditable || operation === "confirm"}
                  rows={2}
                  value={headerDraft.consignee}
                  onBlur={(event) => void persistHeaderField("consignee", event.currentTarget.value)}
                  onChange={(event) => updateHeaderDraft("consignee", event.target.value)}
                />
              </label>
              <label className="shipmentFreightField">
                <span>总运费（美元）</span>
                <input
                  aria-invalid={Boolean(validationErrors["header:total_freight"])}
                  className={`cellInput${validationErrors["header:total_freight"] ? " shipmentFieldError" : ""}`}
                  disabled={storageMutation.blocked || !detailEditable || operation === "confirm"}
                  inputMode="decimal"
                  title={validationErrors["header:total_freight"] ?? undefined}
                  value={headerDraft.total_freight}
                  onBlur={(event) => void persistHeaderField("total_freight", event.currentTarget.value)}
                  onChange={(event) => {
                    updateHeaderDraft("total_freight", event.target.value);
                    setFieldValidationError(
                      "header:total_freight",
                      decimalValidationMessage(event.target.value, "总运费", true),
                    );
                  }}
                />
              </label>
            </section>

            <section className="shipmentTotalsBar" aria-label="出货总计">
              <span>总件数（外箱数） <strong>{displayDecimal(projectedTotals.packages)} packages</strong></span>
              <span>采购总价 <strong>RMB {displayDecimal(projectedTotals.purchase_total, 2)}</strong></span>
              <span>销售总价 <strong>USD {displayDecimal(projectedTotals.sales_total, 2)}</strong></span>
              <span>总毛重 <strong>{displayDecimal(projectedTotals.gross_weight)}</strong></span>
              <span>总净重 <strong>{displayDecimal(projectedTotals.net_weight)}</strong></span>
              <span>总体积 <strong>{displayDecimal(projectedTotals.cbm, 6)} CBM</strong></span>
            </section>
            <ShipmentOrderSubtotals items={orderSubtotals} disabled={storageMutation.blocked || operation !== null || detailLoading || hasValidationErrors}
              saving={operation === "group-order"} onReorder={handleGroupOrderChange}
              feedback={groupOrderFeedback?.shipmentId === detail.shipment.id ? groupOrderFeedback : null} />

            <div className="tableSectionToolbar">
              <BusinessStatusBadge status={detail.shipment.status ?? "出货中"} />
              {!detailEditable ? <span className="mutedCell">该出货单已锁定，后续修改请在发票页处理</span> : null}
            </div>
            <BusinessDataTable
              ariaLabel="出货明细"
              columns={shipmentLineDataColumns}
              emptyText="这张出货单还没有明细"
              getRowKey={(row) => row.line.shipment_line_id}
              rows={shipmentLineRows}
              tableClassName="shipmentOrderLineTable"
              tableKey="shipment-order-lines"
              highlightActiveCell
              wrapClassName="shipmentOrderLineWrap"
              toolbar={({ resetWidths, columnSettings }) => (
                <div className="tableSectionToolbar">
                  <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />
                </div>
              )}
            />
          </>
        ) : (
          <p className="emptyLine">出货单读取失败，请返回目录后重试。</p>
        )
      ) : null}
      {cartonLine ? <CartonSettingsDialog target="shipment" row_id={cartonLine.shipment_line_id}
        label={`${cartonLine.order_no ?? ""} · ${cartonLine.product_name ?? cartonLine.item_no ?? ""}`}
        apiBaseUrl={defaultApiBaseUrl} actorAccountId={operatorAccountId} onClose={() => setCartonLine(null)}
        onSaved={async (result) => {
          const latest = detailRef.current;
          if (result.shipment_line && latest?.shipment.id === cartonLine.shipment_id) {
            applyDetail(applyShipmentLineResult(latest, result.shipment_line), true);
          } else if (!await loadShipmentDetail(cartonLine.shipment_id, false, true)) {
            throw new Error("外箱参数已保存，出货明细刷新失败，请关闭设置后重新打开出货单");
          }
        }} /> : null}
      {lineImages.preview}
    </WorkspacePage>
  );
}

type ShipmentLineInputProps = {
  formatIdle?: (value: string) => string;
  "aria-label": string;
  disabled: boolean;
  error?: string;
  inputMode?: "decimal";
  value: string;
  onPendingChange: (value: string) => void;
  onCommit: (value: string) => void;
};

function ShipmentLineInput(props: ShipmentLineInputProps) {
  const [draft, setDraft] = useState(props.value);
  const [focused, setFocused] = useState(false);
  const skipCommitRef = useRef(false);

  useEffect(() => {
    if (!focused) {
      setDraft(props.value);
    }
  }, [props.value, focused]);

  function commit() {
    setFocused(false);
    if (skipCommitRef.current) {
      skipCommitRef.current = false;
      setDraft(props.value);
      return;
    }
    props.onCommit(draft);
  }

  return (
    <input
      aria-label={props["aria-label"]}
      aria-invalid={Boolean(props.error)}
      className={`cellInput shipmentLineInput${props.error ? " shipmentFieldError" : ""}`}
      disabled={props.disabled}
      inputMode={props.inputMode}
      title={props.error ?? undefined}
      value={focused || !props.formatIdle ? draft : props.formatIdle(draft)}
      onBlur={commit}
      onChange={(event) => {
        setDraft(event.target.value);
        props.onPendingChange(event.target.value);
      }}
      onFocus={() => {
        setFocused(true);
      }}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.currentTarget.blur();
        }
        if (event.key === "Escape") {
          skipCommitRef.current = true;
          setDraft(props.value);
          props.onPendingChange(props.value);
          event.currentTarget.blur();
        }
      }}
    />
  );
}

type ProjectedShipmentLine = ShipmentLineDraft & {
  purchase_total: string;
  sales_total: string;
};

function projectShipmentLine(line: ShipmentLine, draft: ShipmentLineDraft): ProjectedShipmentLine {
  const quantity = numericOrZero(draft.actual_quantity);
  const purchaseUnitPrice = numericOrZero(draft.purchase_unit_price);
  const salesUnitPrice = numericOrZero(draft.sales_unit_price);
  const { packages, grossWeight, netWeight, cbm } = projectShipmentMetrics(line, draft);
  return {
    product_name: draft.product_name,
    unit: draft.unit,
    factory: draft.factory,
    purchase_unit_price: decimalText(purchaseUnitPrice, 4),
    sales_unit_price: decimalText(salesUnitPrice, 4),
    actual_quantity: decimalText(quantity, 4),
    packages: decimalText(packages, 4),
    gross_weight: decimalText(grossWeight, 4),
    net_weight: decimalText(netWeight, 4),
    cbm: decimalText(cbm, 6),
    purchase_total: decimalText(quantity * purchaseUnitPrice, 2),
    sales_total: decimalText(quantity * salesUnitPrice, 2),
  };
}

function totalProjectedLines(lines: ProjectedShipmentLine[]) {
  return lines.reduce(
    (totals, line) => ({
      packages: totals.packages + numeric(line.packages),
      purchase_total: totals.purchase_total + numeric(line.purchase_total),
      sales_total: totals.sales_total + numeric(line.sales_total),
      gross_weight: totals.gross_weight + numeric(line.gross_weight),
      net_weight: totals.net_weight + numeric(line.net_weight),
      cbm: totals.cbm + numeric(line.cbm),
    }),
    { packages: 0, purchase_total: 0, sales_total: 0, gross_weight: 0, net_weight: 0, cbm: 0 },
  );
}

function shipmentLineOrder(line: ShipmentLine): string {
  return line.order_no?.trim() || "";
}

function shipmentLineSequence(line: ShipmentLine): number {
  const snapshot = line.source_snapshot ?? {};
  for (const key of ["source_pi_sequence", "sourcePiSequence", "pi_sequence", "piSequence"]) {
    const value = Number(snapshot[key]);
    if (Number.isFinite(value) && value > 0) return value;
  }
  return Number.MAX_SAFE_INTEGER;
}

function compareShipmentLines(
  left: ShipmentLine,
  right: ShipmentLine,
  leftIndex: number,
  rightIndex: number,
  orderRanks: Map<string, number>,
): number {
  const orderCompare = (orderRanks.get(shipmentLineOrder(left)) ?? leftIndex) - (orderRanks.get(shipmentLineOrder(right)) ?? rightIndex);
  if (orderCompare) return orderCompare;
  const sequenceCompare = shipmentLineSequence(left) - shipmentLineSequence(right);
  return sequenceCompare || leftIndex - rightIndex;
}

function summarizeShipmentOrders(rows: ShipmentLineTableRow[]): ShipmentOrderSubtotal[] {
  const totals = new Map<string, ShipmentOrderSubtotal>();
  for (const { line, projected } of rows) {
    const orderNo = shipmentLineOrder(line);
    const current = totals.get(orderNo) ?? { orderNo, salesTotal: 0, purchaseTotal: 0, packages: 0, grossWeight: 0, netWeight: 0, cbm: 0 };
    current.salesTotal += numeric(projected.sales_total);
    current.purchaseTotal += numeric(projected.purchase_total);
    current.packages += numeric(projected.packages);
    current.grossWeight += numeric(projected.gross_weight);
    current.netWeight += numeric(projected.net_weight);
    current.cbm += numeric(projected.cbm);
    totals.set(orderNo, current);
  }
  return [...totals.values()];
}

function normalizeShipmentHeaderPatch(
  patch: Partial<ShipmentHeaderDraft>,
): Partial<ShipmentHeaderPatch> {
  const output: Record<string, string | null> = {};
  for (const [field, value] of Object.entries(patch)) {
    output[field] = field === "total_freight" && !value.trim() ? null : value;
  }
  return output as Partial<ShipmentHeaderPatch>;
}

function normalizeShipmentLinePatch(
  line: ShipmentLine,
  patch: Partial<ShipmentLineDraft>,
): Partial<ShipmentLinePatch> {
  const projected = projectShipmentLine(line, { ...draftFromLine(line), ...patch });
  const output: Record<string, string> = {};
  for (const field of Object.keys(patch) as ShipmentLineDraftField[]) {
    output[field] = isNumericShipmentLineField(field)
      ? projected[field]
      : String(patch[field] ?? "");
  }
  return output as Partial<ShipmentLinePatch>;
}

function clearMatchingObjectPatch<T extends object>(
  ref: { current: Partial<T> },
  savedPatch: Partial<T>,
) {
  const remaining: Partial<T> = { ...ref.current };
  for (const key of Object.keys(savedPatch) as Array<keyof T>) {
    if (remaining[key] === savedPatch[key]) {
      delete remaining[key];
    }
  }
  ref.current = remaining;
}

function clearMatchingMapPatch<T extends object>(
  patches: Map<string, Partial<T>>,
  id: string,
  savedPatch: Partial<T>,
) {
  const remaining: Partial<T> = { ...(patches.get(id) ?? {}) };
  for (const key of Object.keys(savedPatch) as Array<keyof T>) {
    if (remaining[key] === savedPatch[key]) {
      delete remaining[key];
    }
  }
  if (Object.keys(remaining).length) {
    patches.set(id, remaining);
  } else {
    patches.delete(id);
  }
}

function sameShipmentDraftValue(
  field: keyof ShipmentHeaderDraft | ShipmentLineDraftField,
  left: string,
  right: string,
): boolean {
  const numericField = field === "total_freight" || isNumericShipmentLineField(field as ShipmentLineDraftField);
  if (!numericField) {
    return left === right;
  }
  const leftNumber = Number(left.trim().replace(/,/g, ""));
  const rightNumber = Number(right.trim().replace(/,/g, ""));
  return Number.isFinite(leftNumber) && Number.isFinite(rightNumber)
    ? leftNumber === rightNumber
    : left === right;
}

function draftFromShipment(shipment: ShipmentOrderSummary): ShipmentHeaderDraft {
  return {
    invoice_no: shipment.invoice_no ?? "",
    container_no: shipment.container_no ?? "",
    bill_of_lading_no: shipment.bill_of_lading_no ?? "",
    consignee: shipment.consignee ?? "",
    total_freight: shipment.total_freight ?? "",
  };
}

function emptyHeaderDraft(): ShipmentHeaderDraft {
  return {
    invoice_no: "",
    container_no: "",
    bill_of_lading_no: "",
    consignee: "",
    total_freight: "",
  };
}

function draftFromLine(line: ShipmentLine): ShipmentLineDraft {
  return {
    product_name: String(line.product_name ?? ""),
    unit: String(line.unit ?? ""),
    factory: snapshotText(line, "factory"),
    purchase_unit_price: snapshotText(line, "purchase_unit_price"),
    sales_unit_price: snapshotText(line, "sales_unit_price"),
    actual_quantity: String(line.actual_quantity ?? ""),
    packages: String(line.packages ?? ""),
    gross_weight: String(line.gross_weight ?? ""),
    net_weight: String(line.net_weight ?? ""),
    cbm: String(line.cbm ?? ""),
  };
}

function shipmentLineFieldLabel(field: ShipmentLineDraftField): string {
  return {
    product_name: "产品英文名称",
    unit: "单位",
    factory: "工厂",
    purchase_unit_price: "采购单价",
    sales_unit_price: "销售单价",
    actual_quantity: "本次出货数量",
    packages: "外箱数",
    gross_weight: "毛重",
    net_weight: "净重",
    cbm: "体积",
  }[field];
}

function isNumericShipmentLineField(field: ShipmentLineDraftField): boolean {
  return [
    "purchase_unit_price",
    "sales_unit_price",
    "actual_quantity",
    "packages",
    "gross_weight",
    "net_weight",
    "cbm",
  ].includes(field);
}

function shipmentDisplayNo(shipment: ShipmentOrderSummary | null | undefined): string {
  return shipment?.invoice_no?.trim() || "-";
}

function decimalValidationMessage(value: string, label: string, optional = false): string | null {
  const normalized = value.trim().replace(/,/g, "");
  if (!normalized) {
    return optional ? null : `${label}不能为空`;
  }
  const parsed = Number(normalized);
  if (!Number.isFinite(parsed)) {
    return `${label}必须是数字`;
  }
  if (parsed < 0) {
    return `${label}不能小于 0`;
  }
  return null;
}

function snapshotText(line: ShipmentLine, key: string): string {
  const value = line.source_snapshot?.[key];
  return value === null || value === undefined ? "" : String(value);
}

function numeric(value: string | number | null | undefined): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function numericOrZero(value: unknown, fallback = 0): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
}

function decimalText(value: number, maximumFractionDigits: number): string {
  return Number(value.toFixed(maximumFractionDigits)).toString();
}

function displayDecimal(value: string | number | null | undefined, maximumFractionDigits = 4): string {
  return numeric(value).toLocaleString("zh-CN", {
    maximumFractionDigits,
    minimumFractionDigits: 0,
    useGrouping: false,
  });
}

function mergeShipments(
  current: ShipmentOrderSummary[],
  incoming: ShipmentOrderSummary[],
): ShipmentOrderSummary[] {
  const rows = new Map(current.map((shipment) => [shipment.id, shipment]));
  for (const shipment of incoming) {
    rows.set(shipment.id, shipment);
  }
  return [...rows.values()];
}

function confirmationDisabledReason(
  detail: ShipmentOrderDetail | null,
  hasValidationErrors: boolean,
  detailBusy: boolean,
): string | undefined {
  if (!detail) {
    return "出货单尚未读取完成";
  }
  if (detail.shipment.status !== "出货中") {
    return "这张出货单已经进入发票流程";
  }
  if (!detail.lines.length) {
    return "空出货单不能确认";
  }
  if (hasValidationErrors) {
    return "请先修正无效字段";
  }
  if (detailBusy) {
    return "请等待当前保存完成";
  }
  return undefined;
}
