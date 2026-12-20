"use client";
import { staffCan, usesStaffLogin } from "@/lib/auth";
import { OrderTrace } from "@/components/OrderTrace";
import {
  type InvoiceHeaderDraft,
  type InvoiceLineDraft,
  type InvoiceHeaderField,
  type InvoiceLineField,
  numericInvoiceLineFields,
  isOrderFeeField,
  isOrderSuffixField,
  orderFeeValidationMessage,
  normalizeHeaderPatch,
  normalizeLinePatch,
  sameInvoiceDraftValue,
} from "@/lib/invoiceDraftPatch";
import { mergeInvoiceDirectoryPage } from "@/lib/invoiceDirectoryMetadata";

import { invoiceOrderLabel, invoiceOrderSuffix, invoiceSuffixValidationMessage } from "@/lib/invoiceOrderLabel";
import { invoiceFreightByOrder } from "@/lib/invoiceCustomerMoney";
import { useInvoiceOrderConflicts } from "@/components/useInvoiceOrderConflicts";

import dynamic from "next/dynamic";
const InvoiceCreditDialog = dynamic(() => import("@/components/InvoiceCreditDialog"), { ssr: false });

import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { useAutosaveFailures } from "@/components/page/useAutosaveFailures";
import { createSerialMutationQueue } from "@/lib/autosaveScheduler";
import { reconcileRecoveryPatch } from "@/lib/editorRecovery";

import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Download,
  FileCheck2,
  FileSpreadsheet,
  FileText,
  FolderOpen,
  Play,
  RefreshCw,
  Save,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { closestCenter, DndContext, KeyboardSensor, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy } from "@dnd-kit/sortable";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import { DisplayNumberInput } from "@/components/DisplayNumberInput";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";
import { formatColumnNumber } from "@/lib/displayPreferences";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import { InvoiceFreightAllocationTable } from "@/components/InvoiceFreightAllocationTable";
import type { InvoiceFreightTableRow } from "@/lib/invoiceFreightTable";
import { InvoicePrepaymentPanel } from "@/components/InvoicePrepaymentPanel";
import { ShipmentOrderSubtotals, type ShipmentOrderSubtotal } from "@/components/ShipmentOrderSubtotals";
import { SortableBusinessTableRow, SortableBusinessTableDragHandle } from "@/components/SortableBusinessTableRow";
import { moveInvoiceGroup, moveInvoiceLine } from "@/lib/invoiceOrder";
import {
  BusinessDialog,
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  useFileReadGuard,
  WorkspacePage,
} from "@/components/page";
import { filterBusinessRows, pendingDirectoryFilters, toggleStatusSelection, type DirectorySearch } from "@/lib/businessListFilters";
import { isBusinessRequestAbort } from "@/lib/businessQueryCache";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { durableFileReference, uploadDurableFile } from "@/lib/durableFileUpload";
import { triggerBase64FileDownload, triggerFileDownload } from "@/lib/fileDownload";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import {
  confirmInvoiceBatch,
  currentInvoiceFileOutputs,
  invoiceGenerationOutcome,
  trackInvoiceGenerations,
  invoiceCarrierOptions,
  deleteInvoiceBatch,
  previewInvoiceBatchDelete,
  deleteInvoiceLine,
  fetchInvoiceCancellationTask,
  previewInvoiceLineDelete,
  downloadInvoiceBatchFile,
  fetchInvoiceBatchDetail,
  readInvoiceOnOpen,
  fetchInvoiceBatchFiles,
  fetchInvoiceBatchPage,
  generateInvoiceBatch,
  generateInvoiceGeneralDocuments,
  type GeneralDocumentKind,
  invoiceBatchFileContentUrl,
  invoiceBatchFileDownloadName,
  refreshInvoiceBatchProducts,
  replaceInvoiceBatchPackingDetail,
  saveInvoiceHeader,
  saveInvoiceFreightTable,
  saveInvoiceLine,
  saveInvoiceOrder,
} from "@/lib/shipmentWorkflow";
import type {
  InvoiceBatch,
  InvoiceBatchDetail,
  InvoiceBatchFile,
  InvoiceBatchHeaderPatch,
  InvoiceCustomerFreightInput,
  InvoiceGenerationWatch,
  InvoiceLine,
  InvoiceLinePatch,
} from "@/lib/shipmentWorkflow";
import { STEP_BLURBS } from "@/lib/uiGlossary";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import { buildFreightDrafts } from "@/lib/invoiceFreight";
import { prepareInvoiceCustomerProfiles, saveInvoiceCustomerText, type CustomerProfileRead, type CustomerText } from "@/lib/customers";
import { CustomerIdentityPicker } from "@/components/CustomerIdentityPicker";
import { useInvoiceDirectoryMetadata, type InvoiceDateField } from "./useInvoiceDirectoryMetadata";

const defaultApiBaseUrl = process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL;
const operatorAccountId = "admin-1";
const invoiceStatuses = ["等待发票", "已完成", "已取消"];

const invoiceDirectoryColumns: BusinessTableColumn[] = [
  { key: "expand", label: "展开", width: 42, minWidth: 38, maxWidth: 52 },
  { key: "invoiceNo", label: "Invoice No", width: 126, minWidth: 98, maxWidth: 190 },
  { key: "containerNo", label: "集装箱号", width: 120, minWidth: 90, maxWidth: 180 },
  { key: "billOfLadingNo", label: "提单号", width: 120, minWidth: 90, maxWidth: 180 },
  { key: "departure_date", label: "开船日期", width: 138, minWidth: 126, maxWidth: 180 },
  { key: "estimated_arrival_date", label: "预计到港日期", width: 138, minWidth: 126, maxWidth: 180 },
  { key: "release_date", label: "放单日期", width: 138, minWidth: 126, maxWidth: 180 },
  { key: "creditInsurance", label: "信保抬头", width: 180, minWidth: 140, maxWidth: 300 },
  { key: "status", label: "状态", width: 96, minWidth: 84, maxWidth: 126 },
  { key: "editState", label: "版本状态", width: 102, minWidth: 88, maxWidth: 136 },
  { key: "actions", label: "操作", width: 104, minWidth: 94, maxWidth: 130 },
  { key: "billOfLadingFile", label: "B/L", width: 76, minWidth: 68, maxWidth: 100 },
];

const invoiceLineColumns: BusinessTableColumn[] = [
  { key: "orderNo", label: "ORDER NO", width: 158, minWidth: 0, maxWidth: 214, locked: true },
  { key: "itemNo", label: "货号", width: 92, minWidth: 0, maxWidth: 140 },
  { key: "productName", label: "产品英文名称", width: 150, minWidth: 0, maxWidth: 240 },
  { key: "specification", label: "规格", width: 130, minWidth: 0, maxWidth: 220 },
  { key: "packing", label: "包装", width: 150, minWidth: 0, maxWidth: 240 },
  { key: "quantity", label: "实际出货数量", width: 94, minWidth: 0, maxWidth: 128 },
  { key: "unit", label: "单位", width: 58, minWidth: 0, maxWidth: 76 },
  { key: "purchasePrice", label: "采购单价（RMB）", width: 104, minWidth: 0, maxWidth: 140 },
  { key: "purchaseTotal", label: "总采购价（RMB）", width: 112, minWidth: 0, maxWidth: 150 },
  { key: "salesPrice", label: "销售单价（USD）", width: 104, minWidth: 0, maxWidth: 140 },
  { key: "salesTotal", label: "总销售额（USD）", width: 112, minWidth: 0, maxWidth: 150 },
  { key: "packages", label: "外箱数", width: 78, minWidth: 0, maxWidth: 106 },
  { key: "grossWeight", label: "毛重", width: 78, minWidth: 0, maxWidth: 106 },
  { key: "netWeight", label: "净重", width: 78, minWidth: 0, maxWidth: 106 },
  { key: "cbm", label: "体积", width: 82, minWidth: 0, maxWidth: 112 },
  { key: "removeLine", label: "操作", width: 54, minWidth: 44, maxWidth: 72 },
];

const invoiceNumericFieldKeys = {
  quantity: "quantity", purchase_unit_price: "purchasePrice", sales_unit_price: "salesPrice",
  packages: "packages", gross_weight: "grossWeight", net_weight: "netWeight", cbm: "cbm",
} as const;

const customerFileKinds = ["ci_xlsx", "pd_xlsx", "customer_combined_pdf"] as const;
const legacyCustomerFileKinds = ["inv_xlsx", "pl_xlsx"] as const;
const generalFileKinds = ["general_pl_xlsx", "general_pl_pdf", "general_inv_xlsx", "general_pi_xlsx"] as const;

type CustomerFileKind = (typeof customerFileKinds)[number] | (typeof legacyCustomerFileKinds)[number];
type GeneralFileKind = (typeof generalFileKinds)[number];
type InvoiceOutputKind = CustomerFileKind | GeneralFileKind;

type BusinessCommercialInvoiceConsoleProps = {
  initialInvoiceBatchId?: string | null;
  onInvoiceBatchOpenChange?: (invoiceBatchId: string | null) => void;
};

type PackingDetailUploadState = {
  customerId: string;
  progress: number;
};

export function BusinessCommercialInvoiceConsole({
  initialInvoiceBatchId = null,
  onInvoiceBatchOpenChange,
}: BusinessCommercialInvoiceConsoleProps) {
  const {
    currentTabStateReady,
    listState,
    pruneIds,
    scrollContainerRef,
    setExpandedIds,
    setListState,
  } = useBusinessScreenState("commercial-invoice", "invoice-batches");
  const [loadedSearch, setLoadedSearch] = useState<DirectorySearch | null>(null);
  const [batches, setBatches] = useState<InvoiceBatch[]>([]);
  const [query, setQuery] = useState(listState.query);
  const [appliedQuery, setAppliedQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [appliedStatuses, setAppliedStatuses] = useState<string[]>(() => [...listState.statuses]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadedPageCount, setLoadedPageCount] = useState(Math.max(1, listState.page));
  const [loadingPage, setLoadingPage] = useState(true);
  const [expandedBatchIds, setExpandedBatchIds] = useState<Set<string>>(() => new Set());
  const expandedReads = useRef(new Map<string, AbortController>());
  const [expandedReadErrors, setExpandedReadErrors] = useState<Record<string, string>>({});
  const [expandedDetails, setExpandedDetails] = useState<Record<string, InvoiceBatchDetail>>({});
  const [filesByBatch, setFilesByBatch] = useState<Record<string, InvoiceBatchFile[]>>({});
  const generalDownloadRequests = useRef(new Map<string, { id: string; attempt: number }>());
  const generalPreparingRef = useRef(new Set<string>());
  const [generalPreparing, setGeneralPreparing] = useState<Set<string>>(new Set());
  const [generationWatches, setGenerationWatches] = useState<InvoiceGenerationWatch[]>([]);
  useEffect(() => {
    setGenerationWatches(previous => trackInvoiceGenerations(previous, filesByBatch));
  }, [filesByBatch]);
  const [openBatchId, setOpenBatchId] = useState<string | null>(null);
  const [detail, setDetail] = useState<InvoiceBatchDetail | null>(null);
  const [detailFiles, setDetailFiles] = useState<InvoiceBatchFile[]>([]);
  const [cancellationTasks, setCancellationTasks] = useState<Record<string, string>>({});
  const settledCancellationTasks = useRef(new Set<string>());
  const cancellationPollTargets = [...new Map([
    ...batches, ...Object.values(expandedDetails).map(value => value.batch), ...(detail ? [detail.batch] : []),
  ].filter(batch => batch.cancellation_state !== "applied" && batch.cancellation_task_id)
    .map(batch => [batch.id, batch.cancellation_task_id!] as const))
    .entries(), ...Object.entries(cancellationTasks)]
    .filter(([, taskId]) => !settledCancellationTasks.current.has(taskId))
    .map(([batchId, taskId]) => `${batchId}:${taskId}`).sort().join("\n");
  const [detailLoading, setDetailLoading] = useState(false);
  const [fileListLoading, setFileListLoading] = useState(false);
  const [fileListError, setFileListError] = useState<string | null>(null);
  const orderSavingRef = useRef(false);
  const [orderFeedback, setOrderFeedback] = useState<{text:string; failed:boolean} | null>(null);
  const lineSensors = useSensors(
    useSensor(PointerSensor, {activationConstraint:{distance:6}}),
    useSensor(KeyboardSensor, {coordinateGetter:sortableKeyboardCoordinates}),
  );
  const [headerDraft, setHeaderDraft] = useState<InvoiceHeaderDraft>(emptyHeaderDraft);
  const [creditBatchId, setCreditBatchId] = useState<string | null>(null);
  const [lineDrafts, setLineDrafts] = useState<Record<string, InvoiceLineDraft>>({});
  const displayPreferences = useDisplayPreferences();
  const [dirtyLineIds, setDirtyLineIds] = useState<Set<string>>(() => new Set());
  const [validationErrors, setValidationErrors] = useState<Record<string, string>>({});
  const [savingCount, setSavingCount] = useState(0);
  const [operation, setOperation] = useState<string | null>(null);
  const [packingDetailUpload, setPackingDetailUpload] = useState<PackingDetailUploadState | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const storageFile = useFileReadGuard();
  const [confirmModalOpen, setConfirmModalOpen] = useState(false);
  const [writebackQuantities, setWritebackQuantities] = useState(false);
  const [reallocateFreight, setReallocateFreight] = useState(false);
  const [freightDrafts, setFreightDrafts] = useState<Record<string, string>>({});
  const [volumeTarget, setVolumeTarget] = useState("");
  const [billingOrder, setBillingOrder] = useState<{
    batchId: string; version: number; customerId: string; customerName: string;
    source: string; display: string; target: string; error?: string;
  } | null>(null);
  const [customerLineId, setCustomerLineId] = useState<string | null>(null);
  const [profileTextEditor, setProfileTextEditor] = useState<{version: number;
    rows: Array<{customer_id: string; read_id: string; text: CustomerText}>} | null>(null);
  const [invoiceDirectoryRestoreComplete, setInvoiceDirectoryRestoreComplete] = useState(false);

  useEffect(() => {
    if (!generationWatches.length) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      if (controller.signal.aborted) return;
      try {
        if (document.visibilityState === "visible") {
          for (const batchId of new Set(generationWatches.map(watch => watch.batchId))) {
            const result = await fetchInvoiceBatchFiles({ apiBaseUrl: defaultApiBaseUrl,
              payload: { invoice_batch_id: batchId }, fresh: true, signal: controller.signal });
            if (controller.signal.aborted) return;
            const settled = generationWatches.filter(watch => watch.batchId === batchId)
              .map(watch => ({ watch, outcome: invoiceGenerationOutcome(watch, result.files) }))
              .filter(({ outcome }) => outcome.state !== "pending");
            if (settled.length) {
              const refreshed = await fetchInvoiceBatchDetail({ apiBaseUrl: defaultApiBaseUrl,
                payload: { invoice_batch_id: batchId }, fresh: true, signal: controller.signal });
              if (controller.signal.aborted) return;
              setExpandedDetails(current => (current[batchId]?.batch.row_version ?? 0) > refreshed.batch.row_version
                ? current : { ...current, [batchId]: refreshed });
              const latest = detailRef.current;
              if (latest?.batch.id === batchId && refreshed.batch.row_version >= latest.batch.row_version) {
                applyDetail(refreshed, true);
              }
              setBatches(current => current.map(batch => batch.id === batchId
                && batch.row_version <= refreshed.batch.row_version ? refreshed.batch : batch));
              const currentVersion = latest?.batch.id === batchId && latest.batch.row_version > refreshed.batch.row_version
                ? latest.batch.confirmed_version : refreshed.batch.confirmed_version;
              for (const { watch, outcome } of settled) {
                const relevant = outcome.state === "finished" && watch.version === currentVersion;
                const request = generalDownloadRequests.current.get(batchId);
                if (request && watch.slots.get(request.id) === request.attempt) {
                  generalDownloadRequests.current.delete(batchId);
                  const file = relevant ? outcome.files.find(item => item.file_slot_id === request.id) : undefined;
                  const edited = latest?.batch.id === batchId && (latest.batch.edit_state === "有修改"
                    || Object.keys(headerPendingRef.current).length > 0 || linePendingRef.current.size > 0
                    || savingCountRef.current > 0);
                  const noticeId = `general-files:${batchId}`;
                  if (file?.status === "生成失败") businessNotice.fail(noticeId, {
                    title: "General 文件生成失败", summary: file.error_message || "请重新点击重试",
                  });
                  else if (!file || file.stale || edited || refreshed.batch.edit_state === "有修改") {
                    businessNotice.warn(noticeId, { title: "发票内容已变化，请保存后重新点击 General 文件生成下载" });
                  } else {
                    downloadGeneralFile(file);
                    businessNotice.info({ id: noticeId, title: "文件已开始下载", summary: fileLabel(file.output_kind) });
                  }
                  continue;
                }
                if (!relevant) continue;
                const failed = outcome.files.filter(file => file.status === "生成失败").length;
                const noticeId = `invoice-files:${batchId}`;
                const content = { title: invoiceGenerationTitle(failed, outcome.files.length),
                  summary: failed ? `${failed} 个文件生成失败，可重试当前版本` : "文件列表已更新，可以下载" };
                if (failed === outcome.files.length) businessNotice.fail(noticeId, content);
                else if (failed) businessNotice.warn(noticeId, content);
                else businessNotice.succeed(noticeId, content);
              }
              setGenerationWatches(current => current.filter(watch => !settled.some(item => item.watch === watch)));
            }
            setFilesByBatch(current => ({ ...current, [batchId]: result.files }));
            if (detailRef.current?.batch.id === batchId) setDetailFiles(result.files);
          }
        }
      } catch (caught) {
        if (!isBusinessRequestAbort(caught)) setError(`文件状态读取暂未完成：${userFacingErrorMessage(caught)}。后台任务继续执行。`);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void poll(), 2000);
      }
    }
    timer = setTimeout(() => void poll(), 2000);
    return () => { controller.abort(); clearTimeout(timer); };
    // Polling owns no editor lock; page reload discovers running slots again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [generationWatches]);
  useEffect(() => {
    if (!cancellationPollTargets) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function pollCancellation() {
      try {
        for (const target of cancellationPollTargets.split("\n")) {
          const [batchId, taskId] = target.split(":");
          const task = await fetchInvoiceCancellationTask({ apiBaseUrl: defaultApiBaseUrl, taskId, signal: controller.signal });
          if (controller.signal.aborted) return;
          if (["queued", "running"].includes(task.status)) continue;
          const refreshed = await fetchInvoiceBatchDetail({ apiBaseUrl: defaultApiBaseUrl,
            payload: { invoice_batch_id: batchId }, fresh: true, signal: controller.signal });
          if (controller.signal.aborted) return;
          settledCancellationTasks.current.add(taskId);
          setCancellationTasks(current => { const next = { ...current }; delete next[batchId]; return next; });
          setExpandedDetails(current => ({ ...current, [batchId]: refreshed }));
          setBatches(current => current.map(batch => batch.id === batchId ? refreshed.batch : batch));
          if (detailRef.current?.batch.id === batchId && refreshed.batch.row_version >= detailRef.current.batch.row_version) applyDetail(refreshed, true);
          const id = `invoice-files:${batchId}`;
          if (refreshed.batch.cancellation_state === "applied") businessNotice.succeed(id, { title: "已取消入账", summary: "账务取消已确认，原文件保留。" });
          else businessNotice.fail(id, { title: "取消入账尚未完成", summary: "请重试，原文件和账务回执保留。" });
        }
      } catch (caught) {
        if (!isBusinessRequestAbort(caught)) setError(userFacingErrorMessage(caught));
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void pollCancellation(), 2000);
      }
    }
    timer = setTimeout(() => void pollCancellation(), 1000);
    return () => { controller.abort(); clearTimeout(timer); };
    // Background cancellation has no file slots; track its persisted task instead.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cancellationPollTargets]);
  const pageAbortRef = useRef<AbortController | null>(null);
  const detailAbortRef = useRef<AbortController | null>(null);
  const fileListReadRef = useRef<AbortController | null>(null);
  const detailRef = useRef<InvoiceBatchDetail | null>(null);
  const headerPendingRef = useRef<Partial<InvoiceHeaderDraft>>({});
  const invoiceSaveFailures = useAutosaveFailures();
  const linePendingRef = useRef<Map<string, Partial<InvoiceLineDraft>>>(new Map());
  const invoiceAutosave = useAutosaveScheduler(
    key => key === "header" ? flushHeaderSave() : flushLineSave(key.slice(5)),
    caught => setError(userFacingErrorMessage(caught)),
  );
  const failedHeaderRef = useRef<{ version: number; base: InvoiceHeaderDraft } | null>(null);
  const failedLineVersionsRef = useRef(new Map<string, { version: number; base: InvoiceLineDraft }>());
  const activeHeaderSaveRef = useRef<Promise<void> | null>(null);
  const activeLineSaveRefs = useRef(new Map<string, Promise<void>>());
  const saveQueueRef = useRef(createSerialMutationQueue());
  const savingCountRef = useRef(0);
  const validationErrorsRef = useRef<Record<string, string>>({});
  const restoredInvoiceDirectoryStateRef = useRef(false);
  const { requestLeave } = useBusinessLeaveProtection();
  const directoryMetadata = useInvoiceDirectoryMetadata(batches, acceptDirectoryMetadata, defaultApiBaseUrl, operatorAccountId);
  const creditBatch = batches.find(batch => batch.id === creditBatchId);

  useBusinessLeaveParticipant(openBatchId ? {
    id: `commercial-invoice:${openBatchId}`,
    label: `发票 ${detail?.batch.invoice_number?.trim() || "-"}`,
    isDirty: () =>
      Object.keys(headerPendingRef.current).length > 0
      || linePendingRef.current.size > 0
      || Object.keys(validationErrorsRef.current).length > 0,
    isSaving: () => savingCountRef.current > 0 || orderSavingRef.current,
    save: flushPendingInvoiceSaves,
  } : null);

  useEffect(() => {
    void restoreInvoiceDirectoryState();
    return () => {
      pageAbortRef.current?.abort();
      detailAbortRef.current?.abort();
      for (const read of expandedReads.current.values()) read.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const nextId = initialInvoiceBatchId?.trim() || null;
    if (!nextId || nextId === openBatchId) {
      return;
    }
    void openInvoiceBatch(nextId, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialInvoiceBatchId]);

  const visibleBatches = useMemo(
    () =>
      filterBusinessRows(batches, {
        ...pendingDirectoryFilters(query, selectedStatuses, loadedSearch),
        getStatus: (batch) => batch.status ?? "",
        getSearchText: (batch) =>
          [batch.invoice_number, batch.container_no, batch.bill_of_lading_no, batch.consignee].join(" "),
      }),
    [batches, query, selectedStatuses, loadedSearch],
  );

  const statusOptions = useMemo(
    () =>
      invoiceStatuses.map((nextStatus) => ({
        status: nextStatus,
        count: batches.filter((batch) => batch.status === nextStatus).length,
      })),
    [batches],
  );
  const visibleBatchIdSignature = visibleBatches.map((batch) => batch.id).join("\n");

  useEffect(() => {
    if (
      !currentTabStateReady ||
      !invoiceDirectoryRestoreComplete ||
      loadingPage ||
      restoredInvoiceDirectoryStateRef.current
    ) {
      return;
    }
    restoredInvoiceDirectoryStateRef.current = true;
    const restored = pruneIds({ validExpandedIds: visibleBatches.map((batch) => batch.id) });
    setExpandedBatchIds(new Set(restored.expandedIds));
    void Promise.all(restored.expandedIds.map((batchId) => loadExpandedBatch(batchId)));
    // Restore only after every requested cursor page has resolved.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentTabStateReady, invoiceDirectoryRestoreComplete, loadingPage, visibleBatchIdSignature]);

  useEffect(() => {
    if (restoredInvoiceDirectoryStateRef.current) {
      setExpandedIds([...expandedBatchIds].sort());
    }
  }, [expandedBatchIds, setExpandedIds]);

  useEffect(() => {
    if (!restoredInvoiceDirectoryStateRef.current) {
      return;
    }
    const visibleIds = new Set(visibleBatches.map((batch) => batch.id));
    setExpandedBatchIds((current) => {
      const next = new Set([...current].filter((batchId) => visibleIds.has(batchId)));
      return next.size === current.size ? current : next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleBatchIdSignature]);

  const activeVersion = detail ? visibleFileVersion(detail) : null;
  const visibleDetailFiles = detail && activeVersion !== null
    ? detailFiles.filter((file) => file.version_number === activeVersion)
    : [];
  const currentVersionFiles = detail?.batch.confirmed_version
    ? detailFiles.filter((file) => file.version_number === detail.batch.confirmed_version)
    : [];
  const currentFailures = currentInvoiceFileOutputs(currentVersionFiles).filter((file) => file.status === "生成失败" && file.scope_key !== "general_documents");
  const detailBusy = savingCount > 0 || operation !== null;
  const hasValidationErrors = Object.keys(validationErrors).length > 0;
  const detailDirty = detail?.batch.edit_state === "有修改";
  const detailConfirmed = detail?.batch.edit_state === "待生成";
  const freightByOrder = useMemo(() => invoiceFreightByOrder(detail?.lines ?? [], detail?.customer_summaries ?? []),
    [detail?.lines, detail?.customer_summaries]);
  const orderSubtotals = useMemo(() => {
    const groups = new Map<string, ShipmentOrderSubtotal>();
    for (const line of detail?.lines ?? []) {
      const draft = lineDrafts[line.line_id] ?? draftFromLine(line);
      const orderNo = line.order_no?.trim() ?? "";
      const total = groups.get(orderNo) ?? {orderNo, displayOrderNo:invoiceOrderLabel(orderNo, detail?.batch.order_display_numbers), salesTotal:0, purchaseTotal:0, packages:0, grossWeight:0, netWeight:0, cbm:0};
      total.salesTotal += numeric(draft.quantity) * numeric(draft.sales_unit_price);
      total.purchaseTotal += numeric(draft.quantity) * numeric(draft.purchase_unit_price);
      total.packages += numeric(draft.packages);
      total.grossWeight += numeric(draft.gross_weight);
      total.netWeight += numeric(draft.net_weight);
      total.cbm += numeric(draft.cbm);
      groups.set(orderNo, total);
    }
    return [...groups.values()];
  }, [detail?.lines, detail?.batch.order_display_numbers, lineDrafts]);
  const invoiceTotals = orderSubtotals.reduce((total, group) => ({
    salesTotal: total.salesTotal + group.salesTotal,
    purchaseTotal: total.purchaseTotal + group.purchaseTotal,
    packages: total.packages + group.packages,
    grossWeight: total.grossWeight + group.grossWeight,
    netWeight: total.netWeight + group.netWeight,
    cbm: total.cbm + group.cbm,
  }), { salesTotal: 0, purchaseTotal: 0, packages: 0, grossWeight: 0, netWeight: 0, cbm: 0 });
  const lineOrderGroups = useMemo(() => new Map((detail?.lines ?? []).map(line => [line.line_id,line.order_no?.trim() ?? ""])), [detail?.lines]);
  const lineGroupCounts = useMemo(() => {
    const counts = new Map<string,number>();
    for (const key of lineOrderGroups.values()) counts.set(key, (counts.get(key) ?? 0) + 1);
    return counts;
  }, [lineOrderGroups]);
  const orderDragDisabled = detailBusy || storageMutation.blocked || hasValidationErrors;
  const orderConflicts = useInvoiceOrderConflicts(detail, defaultApiBaseUrl);

  async function loadBatchPage({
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
      const page = await fetchInvoiceBatchPage({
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
      setBatches((current) => mergeInvoiceDirectoryPage(current, page.items, append));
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

  async function loadInvoiceDirectoryPages(targetPage: number, nextQuery: string, statuses: string[]) {
    let cursor: string | null = null;
    let reachedPage = 0;
    for (let pageNumber = 1; pageNumber <= Math.max(1, targetPage); pageNumber += 1) {
      const page = await loadBatchPage({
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

  async function restoreInvoiceDirectoryState() {
    try {
      const reachedPage = await loadInvoiceDirectoryPages(
        Math.max(1, listState.page),
        listState.query,
        listState.statuses,
      );
      if (reachedPage > 0 && reachedPage !== listState.page) {
        setListState({ page: reachedPage });
      }
    } finally {
      setInvoiceDirectoryRestoreComplete(true);
    }
  }

  async function loadBatchDetail(batchId: string, announce = false, preservePending = false) {
    detailAbortRef.current?.abort();
    const controller = new AbortController();
    detailAbortRef.current = controller;
    setDetailLoading(true);
    setError(null);
    if (announce) {
      setStatus("正在读取发票");
    }
    const request = { apiBaseUrl: defaultApiBaseUrl, payload: { invoice_batch_id: batchId }, signal: controller.signal };
    const isCurrent = () => !controller.signal.aborted && detailAbortRef.current === controller;
    void loadOpenFileList(batchId, controller);
    try {
      const nextDetail = await readInvoiceOnOpen(() => fetchInvoiceBatchDetail(request), controller.signal);
      if (!isCurrent()) return null;
      applyDetail(nextDetail, preservePending);
      setExpandedDetails(current => ({ ...current, [batchId]: nextDetail }));
      if (announce) setStatus(`已打开发票 ${nextDetail.batch.invoice_number || "（未填写发票号）"}`);
      return nextDetail;
    } catch (caught) {
      if (!isBusinessRequestAbort(caught)) {
        setError(userFacingErrorMessage(caught));
      }
      return null;
    } finally {
      if (detailAbortRef.current === controller) {
        setDetailLoading(false);
      }
    }
  }

  async function loadOpenFileList(batchId: string, controller: AbortController) {
    if (controller.signal.aborted) return;
    fileListReadRef.current?.abort();
    const read = new AbortController();
    fileListReadRef.current = read;
    const abort = () => read.abort();
    controller.signal.addEventListener("abort", abort, { once: true });
    const isCurrent = () => !read.signal.aborted && detailAbortRef.current === controller;
    const request = { apiBaseUrl: defaultApiBaseUrl, payload: { invoice_batch_id: batchId }, signal: read.signal };
    setFileListLoading(true);
    setFileListError(null);
    try {
      const result = await readInvoiceOnOpen(() => fetchInvoiceBatchFiles(request), read.signal);
      if (isCurrent()) {
        setDetailFiles(result.files);
        setFilesByBatch(current => ({ ...current, [batchId]: result.files }));
      }
    } catch (caught) {
      if (isCurrent()) setFileListError(userFacingErrorMessage(caught));
    } finally {
      controller.signal.removeEventListener("abort", abort);
      if (fileListReadRef.current === read) fileListReadRef.current = null;
      if (isCurrent()) setFileListLoading(false);
    }
  }

  async function loadExpandedBatch(batchId: string) {
    if (expandedReads.current.has(batchId)) return;
    const controller = new AbortController();
    expandedReads.current.set(batchId, controller);
    setExpandedReadErrors(current => ({ ...current, [batchId]: "" }));
    const request = { apiBaseUrl: defaultApiBaseUrl, payload: { invoice_batch_id: batchId }, signal: controller.signal };
    const [invoice, files] = await Promise.allSettled([
      expandedDetails[batchId] ? Promise.resolve(null) : readInvoiceOnOpen(() => fetchInvoiceBatchDetail(request), controller.signal),
      filesByBatch[batchId] ? Promise.resolve(null) : readInvoiceOnOpen(() => fetchInvoiceBatchFiles(request), controller.signal),
    ]);
    if (expandedReads.current.get(batchId) === controller) expandedReads.current.delete(batchId);
    if (controller.signal.aborted) return;
    if (invoice.status === "fulfilled" && invoice.value) {
      const result = invoice.value;
      setExpandedDetails(current => (current[batchId]?.batch.row_version ?? 0) > result.batch.row_version ? current : { ...current, [batchId]: result });
    }
    if (files.status === "fulfilled" && files.value) {
      const result = files.value.files;
      setFilesByBatch(current => ({ ...current, [batchId]: current[batchId] ?? result }));
    }
    const failure = invoice.status === "rejected" ? invoice : files.status === "rejected" ? files : null;
    if (failure) setExpandedReadErrors(current => ({ ...current, [batchId]: userFacingErrorMessage(failure.reason) }));
  }

  function applyDetail(nextDetail: InvoiceBatchDetail, preservePending = false) {
    const prior = detailRef.current;
    if (prior?.batch.id === nextDetail.batch.id && !Object.keys(nextDetail.mark_sync ?? {}).length) {
      const profiles = { ...nextDetail.customer_profiles };
      for (const [id, profile] of Object.entries(profiles)) {
        if (prior.mark_sync?.[id]?.state === "current" && prior.customer_profiles?.[id]?.read_id === profile.read_id) {
          profiles[id] = { ...profile, text: { ...profile.text, mark: prior.customer_profiles[id].text.mark } };
        }
      }
      nextDetail = { ...nextDetail, mark_sync: prior.mark_sync, customer_profiles: profiles };
    }
    setVolumeTarget(nextDetail.batch.volume_adjustment?.target ?? "");
    detailRef.current = nextDetail;
    setDetail(nextDetail);
    const nextHeader = draftFromBatch(nextDetail.batch);
    setHeaderDraft(preservePending ? { ...nextHeader,
      ...Object.fromEntries(Object.entries(headerPendingRef.current).filter(([, value]) => value !== undefined)),
    } : nextHeader);
    setLineDrafts(
      Object.fromEntries(
        nextDetail.lines.map((line) => [
          line.line_id,
          preservePending
            ? { ...draftFromLine(line), ...(linePendingRef.current.get(line.line_id) ?? {}) }
            : draftFromLine(line),
        ]),
      ),
    );
    if (!preservePending) {
      invoiceSaveFailures.reset();
      headerPendingRef.current = {};
      linePendingRef.current.clear();
      validationErrorsRef.current = {};
      setValidationErrors({});
    }
    setBatches((current) =>
      current.map((batch) => (batch.id === nextDetail.batch.id && batch.row_version <= nextDetail.batch.row_version ? nextDetail.batch : batch)),
    );
    setExpandedDetails((current) => ({ ...current, [nextDetail.batch.id]: nextDetail }));
  }

  function acceptDirectoryMetadata(next: InvoiceBatchDetail) {
    setBatches(current => current.map(batch => batch.id === next.batch.id && batch.row_version <= next.batch.row_version ? next.batch : batch));
    setExpandedDetails(current => current[next.batch.id] && current[next.batch.id].batch.row_version <= next.batch.row_version
      ? { ...current, [next.batch.id]: next } : current);
    if (detailRef.current?.batch.id === next.batch.id && detailRef.current.batch.row_version <= next.batch.row_version) applyDetail(next, true);
  }

  async function openInvoiceBatch(batchId: string, updateLocation = true) {
    await requestLeave(() => openInvoiceBatchNow(batchId, updateLocation));
  }

  async function openInvoiceBatchNow(batchId: string, updateLocation = true) {
    clearInvoiceSaveTimers();
    setOpenBatchId(batchId);
    detailRef.current = null;
    setDetail(null);
    setDetailFiles([]);
    setDirtyLineIds(new Set());
    headerPendingRef.current = {};
    linePendingRef.current.clear();
    failedHeaderRef.current = null;
    failedLineVersionsRef.current.clear();
    validationErrorsRef.current = {};
    setValidationErrors({});
    if (updateLocation) {
      onInvoiceBatchOpenChange?.(batchId);
    }
    await loadBatchDetail(batchId, true);
  }

  function closeInvoiceBatch() {
    void requestLeave(closeInvoiceBatchNow).catch((caught) => setError(userFacingErrorMessage(caught)));
  }

  function closeInvoiceBatchNow() {
    detailAbortRef.current?.abort();
    clearInvoiceSaveTimers();
    setOpenBatchId(null);
    setDetail(null);
    detailRef.current = null;
    setDetailFiles([]);
    headerPendingRef.current = {};
    linePendingRef.current.clear();
    failedHeaderRef.current = null;
    failedLineVersionsRef.current.clear();
    validationErrorsRef.current = {};
    setValidationErrors({});
    onInvoiceBatchOpenChange?.(null);
  }

  function clearInvoiceSaveTimers() {
    invoiceAutosave.clear();
    invoiceSaveFailures.reset();
  }

  async function toggleExpanded(batch: InvoiceBatch) {
    if (expandedBatchIds.has(batch.id)) {
      setExpandedBatchIds((current) => {
        const next = new Set(current);
        next.delete(batch.id);
        return next;
      });
      return;
    }
    setExpandedBatchIds((current) => new Set(current).add(batch.id));
    if (!expandedDetails[batch.id] || !filesByBatch[batch.id]) {
      await loadExpandedBatch(batch.id);
    }
  }

  function handleBackendSearch() {
    const nextAppliedQuery = query.trim();
    const nextStatuses = [...selectedStatuses].sort();
    setAppliedQuery(nextAppliedQuery);
    setAppliedStatuses(nextStatuses);
    setListState({ query: nextAppliedQuery, statuses: nextStatuses, page: 1 });
    void loadBatchPage({ query: nextAppliedQuery, statuses: nextStatuses, nextLoadedPageCount: 1 });
  }

  function handleClearSearch() {
    setQuery("");
    setAppliedQuery("");
    setSelectedStatuses(new Set());
    setAppliedStatuses([]);
    setListState({ query: "", statuses: [], page: 1 });
    void loadBatchPage({ query: "", statuses: [], nextLoadedPageCount: 1 });
  }

  async function reloadAppliedPage() {
    const reachedPage = await loadInvoiceDirectoryPages(loadedPageCount, appliedQuery, appliedStatuses);
    if (reachedPage > 0 && reachedPage !== loadedPageCount) {
      setListState({ page: reachedPage });
    }
  }

  async function loadNextInvoicePage() {
    if (!nextCursor) {
      return;
    }
    const nextPage = loadedPageCount + 1;
    const page = await loadBatchPage({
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
    id: openBatchId ? `invoice:${openBatchId}` : null, ready: Boolean(detail) && !detailLoading,
    label: "发票",
    dirty: () => Object.keys(headerPendingRef.current).length > 0 || linePendingRef.current.size > 0,
    capture: () => ({ header: { base: failedHeaderRef.current?.base ?? (detailRef.current ? draftFromBatch(detailRef.current.batch) : headerDraft), value: headerPendingRef.current },
      lines: [...linePendingRef.current].map(([id, value]) => ({ id, value,
        base: failedLineVersionsRef.current.get(id)?.base ?? draftFromLine(detailRef.current!.lines.find(line => line.line_id === id)!) })) }),
    restore: snapshot => {
      const current = detailRef.current;
      if (!current) throw new Error("发票不可用");
      const header = reconcileRecoveryPatch(snapshot.header.base, draftFromBatch(current.batch), snapshot.header.value, sameInvoiceDraftValue);
      const rows = snapshot.lines.map(record => {
        const line = current.lines.find(line => line.line_id === record.id);
        if (!line) throw new Error("发票行已被删除");
        return { line, patch: reconcileRecoveryPatch(record.base, draftFromLine(line), record.value, sameInvoiceDraftValue) };
      });
      for (const [field, value] of Object.entries(header)) queueHeaderSave(field as InvoiceHeaderField, String(value));
      for (const { line, patch } of rows) for (const [field, value] of Object.entries(patch)) queueLineSave(line, field as InvoiceLineField, String(value));
    },
  });

  function queueHeaderSave(field: InvoiceHeaderField, value: string) {
    setHeaderDraft((current) => ({ ...current, [field]: value }));
    const validation = isOrderSuffixField(field) ? invoiceSuffixValidationMessage(value)
      : isOrderFeeField(field) ? orderFeeValidationMessage(value)
      : field === "total_freight" ? decimalValidationMessage(value, "总运费", true) : null;
    setFieldValidationError(`header:${field}`, validation);
    if (validation) {
      const nextPending = { ...headerPendingRef.current };
      nextPending[field] = value;
      headerPendingRef.current = nextPending;
      invoiceAutosave.cancel("header");
      return;
    }
    const baseline = detailRef.current ? draftFromBatch(detailRef.current.batch)[field] : "";
    const nextPending = { ...headerPendingRef.current };
    if (!activeHeaderSaveRef.current && sameInvoiceDraftValue(field, value, baseline)) {
      delete nextPending[field];
    } else {
      nextPending[field] = value;
    }
    headerPendingRef.current = nextPending;
    if (!Object.keys(nextPending).length) {
      invoiceSaveFailures.report("header", false);
      invoiceAutosave.cancel("header");
      return;
    }
    invoiceAutosave.schedule("header", 500);
  }

  function runInvoiceMutation<T>(
    input: { pendingTitle: string; successTitle: string; action: string; objectType: string; objectId?: string; requiresFiles?: boolean },
    request: () => Promise<T>,
  ): Promise<T> {
    const guard = input.requiresFiles ? fileMutation : storageMutation;
    if (!guard.ensureWritable()) {
      return Promise.reject(new Error(guard.reason || "系统当前为只读模式"));
    }
    return businessNotice.run(
      {
        background: ["invoice.header.save", "invoice.line.save"].includes(input.action),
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

  function flushHeaderSave(): Promise<void> {
    invoiceAutosave.cancel("header");
    if (activeHeaderSaveRef.current) return activeHeaderSaveRef.current;
    if (!Object.keys(headerPendingRef.current).length) return Promise.resolve();
    const promise = enqueueSave(async () => {
      setError(null);
      let attemptedVersion: number | null = null;
      let attemptedBase: InvoiceHeaderDraft | null = null;
      try {
        while (Object.keys(headerPendingRef.current).length) {
          if (Object.keys(validationErrorsRef.current).some(key => key.startsWith("header:"))) return;
          const current = detailRef.current;
          if (!current) throw new Error("当前发票不可用");
          const pending = { ...headerPendingRef.current };
          attemptedVersion = failedHeaderRef.current?.version ?? current.batch.row_version;
          attemptedBase = failedHeaderRef.current?.base ?? draftFromBatch(current.batch);
          const payload: InvoiceBatchHeaderPatch = { invoice_batch_id: current.batch.id,
            expected_version: attemptedVersion, actor_account_id: operatorAccountId, ...normalizeHeaderPatch(pending) };
          const saved = await runInvoiceMutation(
            { pendingTitle: "正在自动保存发票抬头", successTitle: "发票抬头已自动保存", action: "invoice.header.save", objectType: "invoice_batch", objectId: current.batch.id },
            () => saveInvoiceHeader({ apiBaseUrl: defaultApiBaseUrl, payload }),
          );
          failedHeaderRef.current = null;
          invoiceSaveFailures.report("header", false);
          attemptedVersion = null;
          const remaining = { ...headerPendingRef.current };
          for (const key of Object.keys(pending) as InvoiceHeaderField[]) {
            if (remaining[key] === pending[key]) delete remaining[key];
          }
          headerPendingRef.current = remaining;
          applyDetail(saved, true);
        }
      } catch (caught) {
        invoiceSaveFailures.report("header", true);
        setError(userFacingErrorMessage(caught));
        if (attemptedVersion !== null && attemptedBase) failedHeaderRef.current = { version: attemptedVersion, base: attemptedBase };
        // Retain both values and expected versions. Re-reading here would hide a conflict.
      }
    });
    activeHeaderSaveRef.current = promise;
    void promise.then(() => { activeHeaderSaveRef.current = null; }, () => { activeHeaderSaveRef.current = null; });
    return promise;
  }

  function queueLineSave(line: InvoiceLine, field: InvoiceLineField, value: string) {
    const currentLine = detailRef.current?.lines.find((candidate) => candidate.line_id === line.line_id) ?? line;
    setLineDrafts((current) => ({
      ...current,
      [line.line_id]: {
        ...(current[line.line_id] ?? draftFromLine(currentLine)),
        [field]: value,
      },
    }));
    const validation = numericInvoiceLineFields.has(field)
      ? decimalValidationMessage(value, invoiceLineFieldLabel(field))
      : null;
    setFieldValidationError(`${line.line_id}:${field}`, validation);
    if (validation) {
      const nextPending = { ...(linePendingRef.current.get(line.line_id) ?? {}) };
      nextPending[field] = value;
      if (Object.keys(nextPending).length) {
        linePendingRef.current.set(line.line_id, nextPending);
      } else {
        linePendingRef.current.delete(line.line_id);
      }
      invoiceAutosave.cancel(`line:${line.line_id}`);
      return;
    }
    const currentPending = { ...(linePendingRef.current.get(line.line_id) ?? {}) };
    const baseline = draftFromLine(currentLine)[field];
    if (!activeLineSaveRefs.current.has(line.line_id) && sameInvoiceDraftValue(field, value, baseline)) {
      delete currentPending[field];
    } else {
      currentPending[field] = value;
    }
    if (Object.keys(currentPending).length) {
      linePendingRef.current.set(line.line_id, currentPending);
    } else {
      linePendingRef.current.delete(line.line_id);
      invoiceSaveFailures.report(line.line_id, false);
      invoiceAutosave.cancel(`line:${line.line_id}`);
      return;
    }
    invoiceAutosave.schedule(`line:${line.line_id}`, 500);
  }

  async function openBillingOrder(order: string) {
    try {
      await flushPendingInvoiceSaves();
      const current = detailRef.current;
      const line = current?.lines.find(item => item.order_no === order);
      if (!current || !line?.customer_id || !current.editable_billing_orders?.includes(order.trim().toUpperCase())) return;
      const labels = current.batch.order_display_numbers;
      const display = invoiceOrderLabel(order, labels);
      setBillingOrder({batchId: current.batch.id, version: current.batch.row_version, customerId: line.customer_id,
        customerName: line.customer_name ?? "", source: order, display, target: display});
    } catch (caught) { setError(userFacingErrorMessage(caught)); }
  }

  async function saveBillingOrder() {
    const edit = billingOrder;
    if (!edit || operation || !storageMutation.ensureWritable()) return;
    setOperation("billing-order");
    try {
      const saved = await runInvoiceMutation({
        pendingTitle: "正在修改开票订单号", successTitle: "开票订单号已更新",
        action: "invoice.header.save", objectType: "invoice_batch", objectId: edit.batchId,
      }, () => saveInvoiceHeader({apiBaseUrl: defaultApiBaseUrl, payload: {
        invoice_batch_id: edit.batchId, expected_version: edit.version, actor_account_id: operatorAccountId,
        billing_order: {source_order_no: edit.source, customer_id: edit.customerId, order_no: edit.target.trim()},
      }}));
      if (detailRef.current?.batch.id === edit.batchId) applyDetail(saved, true);
      setBillingOrder(null);
    } catch (caught) { setBillingOrder({...edit, error: userFacingErrorMessage(caught)}); }
    finally { setOperation(null); }
  }

  async function chooseInvoiceCustomer(customer: CustomerProfileRead) {
    try {
      await flushPendingInvoiceSaves();
      const current = detailRef.current;
      const line = current?.lines.find(row => row.line_id === customerLineId);
      if (!current || !line || !storageMutation.ensureWritable()) {
        throw new Error("当前发票或写入状态已改变，请重新打开后选择客户");
      }
      setOperation("customer-match");
      const saved = await runInvoiceMutation(
        {pendingTitle:"正在匹配同订单客户",successTitle:customer.customer_id === line.customer_id ? "客户资料已更新，请保存发票" : "客户已更新，请重新分配运费并保存发票",action:"invoice.customer.match",objectType:"invoice_batch",objectId:current.batch.id},
        () => saveInvoiceLine({apiBaseUrl:defaultApiBaseUrl,payload:{invoice_batch_id:current.batch.id,line_id:line.line_id,expected_version:line.row_version,expected_batch_version:current.batch.row_version,customer_id:customer.customer_id,customer_profile_read_id:customer.read_id,apply_customer_to_order:true,actor_account_id:operatorAccountId}}),
      );
      applyDetail(saved);
      setCustomerLineId(null);
    } catch(caught) { setError(userFacingErrorMessage(caught)); throw caught; }
    finally { setOperation(null); }
  }

  async function prepareCustomerProfiles() {
    await flushPendingInvoiceSaves();
    const current = detailRef.current;
    if (!current || !storageMutation.ensureWritable()) return;
    setOperation("customer-profiles"); setError(null);
    const requestId = crypto.randomUUID();
    try {
      const result = await prepareInvoiceCustomerProfiles<InvoiceBatchDetail>({apiBaseUrl: defaultApiBaseUrl,
        invoice_batch_id: current.batch.id, expected_version: current.batch.row_version, request_id: requestId,
        actor_account_id: operatorAccountId});
      if (result.detail) applyDetail(result.detail);
      return result.detail;
    } catch (caught) { setError(userFacingErrorMessage(caught)); throw caught; }
    finally { setOperation(null); }
  }

  async function openCustomerTextEditor() {
    try {
      await flushPendingInvoiceSaves();
      let current = detailRef.current;
      if (!current) return;
      if (current.customer_profiles_required) current = await prepareCustomerProfiles() ?? current;
      setProfileTextEditor({version: current.batch.row_version,
        rows: Object.entries(current.customer_profiles ?? {}).map(([id, profile]) => ({
          customer_id: id, read_id: profile.read_id, text: {...profile.text},
        })).filter(row => current.customer_summaries.some(customer => customer.customer_id === row.customer_id))});
    } catch (caught) { setError(userFacingErrorMessage(caught)); }
  }

  async function saveCustomerText() {
    const current = detailRef.current;
    const editor = profileTextEditor;
    if (!current || !editor || !storageMutation.ensureWritable()) return;
    setOperation("customer-profiles"); setError(null);
    try {
      const saved = await saveInvoiceCustomerText<InvoiceBatchDetail>({apiBaseUrl: defaultApiBaseUrl,
        invoice_batch_id: current.batch.id, expected_version: editor.version,
        customers: editor.rows, actor_account_id: operatorAccountId});
      applyDetail(saved); setProfileTextEditor(null);
      setStatus("本次发票客户文字已保存，等待重新确认");
    } catch (caught) { setError(userFacingErrorMessage(caught)); }
    finally { setOperation(null); }
  }

  function flushLineSave(lineId: string): Promise<void> {
    invoiceAutosave.cancel(`line:${lineId}`);
    const active = activeLineSaveRefs.current.get(lineId);
    if (active) return active;
    if (!linePendingRef.current.has(lineId)) return Promise.resolve();
    const promise = enqueueSave(async () => {
      setError(null);
      let attemptedVersion: number | null = null;
      let attemptedBase: InvoiceLineDraft | null = null;
      try {
        while (linePendingRef.current.has(lineId)) {
          if (Object.keys(validationErrorsRef.current).some(key => key.startsWith(`${lineId}:`))) return;
          const current = detailRef.current;
          const line = current?.lines.find(candidate => candidate.line_id === lineId);
          if (!current || !line) throw new Error("当前发票明细不可用");
          const pending = { ...linePendingRef.current.get(lineId) };
          attemptedVersion = failedLineVersionsRef.current.get(lineId)?.version ?? line.row_version;
          attemptedBase = failedLineVersionsRef.current.get(lineId)?.base ?? draftFromLine(line);
          const payload: InvoiceLinePatch = { invoice_batch_id: current.batch.id, line_id: line.line_id,
            expected_version: attemptedVersion, actor_account_id: operatorAccountId, ...normalizeLinePatch(pending) };
          const saved = await runInvoiceMutation(
            { pendingTitle: "正在自动保存发票明细", successTitle: "发票明细已自动保存", action: "invoice.line.save", objectType: "invoice_line", objectId: lineId },
            () => saveInvoiceLine({ apiBaseUrl: defaultApiBaseUrl, payload }),
          );
          failedLineVersionsRef.current.delete(lineId);
          invoiceSaveFailures.report(lineId, false);
          attemptedVersion = null;
          const remaining = { ...linePendingRef.current.get(lineId) };
          for (const key of Object.keys(pending) as InvoiceLineField[]) {
            if (remaining[key] === pending[key]) delete remaining[key];
          }
          if (Object.keys(remaining).length) linePendingRef.current.set(lineId, remaining);
          else linePendingRef.current.delete(lineId);
          setDirtyLineIds(ids => new Set(ids).add(lineId));
          applyDetail(saved, true);
        }
      } catch (caught) {
        invoiceSaveFailures.report(lineId, true);
        if (attemptedVersion !== null && attemptedBase) failedLineVersionsRef.current.set(lineId, { version: attemptedVersion, base: attemptedBase });
        setError(userFacingErrorMessage(caught));
      }
    });
    activeLineSaveRefs.current.set(lineId, promise);
    void promise.then(() => activeLineSaveRefs.current.delete(lineId), () => activeLineSaveRefs.current.delete(lineId));
    return promise;
  }

  async function enqueueSave(job: () => Promise<void>) {
    savingCountRef.current += 1;
    setSavingCount((count) => count + 1);
    const next = saveQueueRef.current.run(job);
    try {
      await next;
    } finally {
      savingCountRef.current = Math.max(0, savingCountRef.current - 1);
      setSavingCount((count) => Math.max(0, count - 1));
    }
  }

  async function flushAllPending() {
    const lineIds = [...linePendingRef.current.keys()];
    await flushHeaderSave();
    for (const lineId of lineIds) {
      await flushLineSave(lineId);
    }
    await saveQueueRef.current.flush();
  }

  async function flushPendingInvoiceSaves() {
    if (Object.keys(validationErrorsRef.current).length) {
      throw new Error("请先修正发票中的红色校验项");
    }
    await flushAllPending();
    if (
      Object.keys(validationErrorsRef.current).length
      || Object.keys(headerPendingRef.current).length
      || linePendingRef.current.size
    ) {
      throw new Error("发票仍有内容未保存");
    }
  }

  async function reorderInvoice(scope: "group" | "line", move: string[] | {active:string; over:string}) {
    if (orderSavingRef.current || !storageMutation.ensureWritable()) return;
    orderSavingRef.current = true;
    setOperation("order");
    setOrderFeedback(null);
    setError(null);
    try {
      await flushPendingInvoiceSaves();
      await enqueueSave(async () => {
        const current = detailRef.current;
        if (!current) return;
        const lines = Array.isArray(move) ? moveInvoiceGroup(current.lines, move) : moveInvoiceLine(current.lines, move.active, move.over);
        const ids = lines.map(line => line.line_id);
        if (ids.every((id,index) => id === current.lines[index].line_id)) return;
        const saved = await runInvoiceMutation(
          {pendingTitle:"正在保存发票排序",successTitle:"发票排序已保存",action:"invoice.order.save",objectType:"invoice_batch",objectId:current.batch.id},
          () => saveInvoiceOrder({apiBaseUrl:defaultApiBaseUrl,payload:{invoice_batch_id:current.batch.id,
            expected_version:current.batch.row_version,scope,line_ids:ids,actor_account_id:operatorAccountId}}),
        );
        applyDetail(saved, true);
        setOrderFeedback({text:"排序已保存；新生成文件将使用当前顺序",failed:false});
      });
    } catch (caught) {
      const text = userFacingErrorMessage(caught);
      setOrderFeedback({text,failed:true});
      setError(text);
      const current = detailRef.current;
      if (current) await loadBatchDetail(current.batch.id, false, true);
    } finally {
      orderSavingRef.current = false;
      setOperation(null);
    }
  }

  async function handleRefreshProducts() {
    if (!storageMutation.ensureWritable()) {
      return;
    }
    try {
      await flushPendingInvoiceSaves();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
      return;
    }
    const current = detailRef.current;
    if (!current) {
      return;
    }
    if (Object.keys(validationErrors).length > 0) {
      setError("请先修正发票明细中的红色校验项，再刷新产品资料");
      return;
    }
    setOperation("refresh-products");
    setStatus("正在刷新产品资料");
    setError(null);
    try {
      const result = await businessNotice.run(
        {
          pending: {
            title: "正在刷新发票产品资料",
            operation: { action: "invoice.product.refresh", objectType: "invoice_batch", objectId: current.batch.id, actorAccountId: operatorAccountId },
          },
          success: (output) => ({
            title: "发票产品资料已刷新",
            groups: [
              { label: "已更新", items: [`${output.refreshed_count} 行`] },
              ...(output.skipped_count ? [{ label: "保持现有", items: output.skipped_messages.length ? output.skipped_messages : [`${output.skipped_count} 行`] }] : []),
            ],
          }),
          failure: (caught) => ({ title: "发票产品资料刷新失败", summary: userFacingErrorMessage(caught) }),
        },
        () => refreshInvoiceBatchProducts({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { invoice_batch_id: current.batch.id, expected_version: current.batch.row_version, actor_account_id: operatorAccountId },
        }),
      );
      applyDetail(result.detail);
      if (result.refreshed_count > 0) {
        setDirtyLineIds(new Set(result.detail.lines.map((line) => line.line_id)));
      }
      setStatus(refreshProductsStatusMessage(result.refreshed_count, result.skipped_count, result.skipped_messages));
      if (detailAbortRef.current && detailRef.current?.batch.id === result.detail.batch.id) {
        void loadOpenFileList(result.detail.batch.id, detailAbortRef.current);
      }
      await reloadAppliedPage();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
      await loadBatchDetail(current.batch.id);
    } finally {
      setOperation(null);
    }
  }

  async function handleVolumeAdjustment(enabled: boolean, target?: string) {
    if (!storageMutation.ensureWritable()) return;
    try { await flushPendingInvoiceSaves(); } catch (caught) { setError(userFacingErrorMessage(caught)); return; }
    const current = detailRef.current;
    if (!current || hasValidationErrors) return;
    setOperation(`volume:${current.batch.id}`);
    try {
      const saved = await runInvoiceMutation(
        { pendingTitle: "正在调整发票体积", successTitle: enabled ? "已应用调整体积" : "已恢复原始体积", action: "invoice.volume.adjust", objectType: "invoice_batch", objectId: current.batch.id },
        () => saveInvoiceHeader({ apiBaseUrl: defaultApiBaseUrl, payload: {
          invoice_batch_id: current.batch.id, expected_version: current.batch.row_version,
          actor_account_id: operatorAccountId, volume_adjustment_enabled: enabled,
          ...(target?.trim() ? { volume_adjustment_target: target } : {}),
        } }),
      );
      applyDetail(saved);
    } catch (caught) { setError(userFacingErrorMessage(caught)); }
    finally { setOperation(null); }
  }

  async function handleFreightTableSave(rows: InvoiceFreightTableRow[]) {
    if (!storageMutation.ensureWritable()) throw new Error(storageMutation.reason || "暂时无法保存");
    await flushPendingInvoiceSaves();
    const current = detailRef.current;
    if (!current) throw new Error("请重新打开发票后保存");
    setOperation("freight-table");
    try {
      const saved = await saveQueueRef.current.run(() => saveInvoiceFreightTable({ apiBaseUrl: defaultApiBaseUrl, payload: {
        invoice_batch_id: current.batch.id, expected_version: current.batch.row_version,
        actor_account_id: operatorAccountId, rows,
      }}));
      applyDetail(saved); setStatus("运费分配已保存");
    } finally { setOperation(null); }
  }

  async function handleFreightAllocation() {
    if (!storageMutation.ensureWritable()) return;
    try { await flushPendingInvoiceSaves(); } catch (caught) { setError(userFacingErrorMessage(caught)); return; }
    const current = detailRef.current;
    if (!current || hasValidationErrors) return;
    setWritebackQuantities(false);
    setReallocateFreight(true);
    setFreightDrafts(buildFreightDrafts(current, true));
    setConfirmModalOpen(true);
  }

  async function handleSaveInvoice() {
    if (!storageMutation.ensureWritable()) {
      return;
    }
    try { await flushPendingInvoiceSaves(); } catch (caught) { setError(userFacingErrorMessage(caught)); return; }
    const current = detailRef.current;
    if (!current || (current.batch.edit_state !== "有修改" && current.batch.confirmed_version != null)) {
      setStatus("当前没有待确认修改");
      return;
    }
    const needsFreight = current.customer_summaries.some(customer => customer.freight_allocation == null);
    if (current.shipment_writeback_available || current.freight_reallocation_required || needsFreight || current.batch.confirmed_version == null) {
      setWritebackQuantities(false);
      setReallocateFreight(Boolean(current.freight_reallocation_required || needsFreight || current.batch.confirmed_version == null));
      setFreightDrafts(buildFreightDrafts(current, true));
      setConfirmModalOpen(true);
      return;
    }
    await confirmCurrentInvoice({
      writeback_quantities: false,
      reallocate_freight: false,
      freight_rows: [],
    });
  }

  async function handleConfirmModal() {
    if (!storageMutation.ensureWritable()) {
      return;
    }
    const current = detailRef.current;
    if (!current) {
      return;
    }
    const freightRows = reallocateFreight
      ? current.customer_summaries.map<InvoiceCustomerFreightInput>((customer) => ({
          customer_id: customer.customer_id,
          cbm: customer.cbm,
          freight_allocation: freightDrafts[customer.customer_id] ?? "0",
          manually_adjusted: true,
        }))
      : [];
    await confirmCurrentInvoice({
      writeback_quantities: writebackQuantities,
      reallocate_freight: reallocateFreight,
      freight_rows: freightRows,
    });
  }

  async function confirmCurrentInvoice(options: {
    writeback_quantities: boolean;
    reallocate_freight: boolean;
    freight_rows: InvoiceCustomerFreightInput[];
  }) {
    let current = detailRef.current;
    if (current?.customer_profiles_required) {
      try { current = await prepareCustomerProfiles() ?? current; } catch { return; }
    }
    if (!current) {
      return;
    }
    setOperation("confirm");
    setStatus("正在保存发票版本");
    setError(null);
    try {
      let saved: InvoiceBatchDetail;
      try {
        saved = await runInvoiceMutation(
          { pendingTitle: "正在保存发票版本", successTitle: "发票已保存，等待生成文件", action: "invoice.confirm", objectType: "invoice_batch", objectId: current.batch.id },
          () => confirmInvoiceBatch({
            apiBaseUrl: defaultApiBaseUrl,
            payload: {
              invoice_batch_id: current.batch.id,
              expected_version: current.batch.row_version,
              writeback_quantities: options.writeback_quantities,
              reallocate_freight: options.reallocate_freight,
              expand_worklist_actual: false,
              freight_rows: options.freight_rows,
              actor_account_id: operatorAccountId,
            },
          }),
        );
      } catch (caught) {
        const message = userFacingErrorMessage(caught);
        const canExpandAllocation = options.writeback_quantities && message.includes("超出配货池实际数量");
        if (!canExpandAllocation) {
          throw caught;
        }
        const expandConfirmed = await businessNotice.confirm({
          title: "同步增加配货数量？",
          summary: message,
          groups: [{ label: "继续后", items: ["同步增加配货页实际数量", "保存当前发票版本"] }],
          confirmLabel: "增加并保存",
          tone: "danger",
        });
        if (!expandConfirmed) {
          throw caught;
        }
        saved = await runInvoiceMutation(
          { pendingTitle: "正在增加配货数量并保存发票版本", successTitle: "配货数量和发票版本已保存", action: "invoice.confirm.expand_allocation", objectType: "invoice_batch", objectId: current.batch.id },
          () => confirmInvoiceBatch({
            apiBaseUrl: defaultApiBaseUrl,
            payload: {
              invoice_batch_id: current.batch.id,
              expected_version: current.batch.row_version,
              writeback_quantities: options.writeback_quantities,
              reallocate_freight: options.reallocate_freight,
              expand_worklist_actual: true,
              freight_rows: options.freight_rows,
              actor_account_id: operatorAccountId,
            },
          }),
        );
      }
      applyDetail(saved);
      setDirtyLineIds(new Set());
      setConfirmModalOpen(false);
      setStatus("发票已保存，等待生成文件");
      if (detailAbortRef.current && detailRef.current?.batch.id === saved.batch.id) {
        void loadOpenFileList(saved.batch.id, detailAbortRef.current);
      }
      await reloadAppliedPage();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
      await loadBatchDetail(current.batch.id);
    } finally {
      setOperation(null);
    }
  }

  async function refreshFiles(batchId: string) {
    const files = await fetchInvoiceBatchFiles({
      apiBaseUrl: defaultApiBaseUrl,
      payload: { invoice_batch_id: batchId },
    });
    if (detailRef.current?.batch.id === batchId) {
      setDetailFiles(files.files);
      setFileListError(null);
    }
    setFilesByBatch((current) => ({ ...current, [batchId]: files.files }));
    return files.files;
  }

  async function handleReplacePackingDetail(customerId: string, file: File) {
    const current = detailRef.current;
    if (!current) {
      return;
    }
    if (current.batch.edit_state === "有修改") {
      setError("存在未确认修改，请先保存发票后再替换 Packing Details");
      return;
    }
    if (current.batch.confirmed_version === null || current.batch.confirmed_version === undefined) {
      setError("发票尚未保存，不能替换 Packing Details");
      return;
    }
    if (!file.name.toLowerCase().endsWith(".xlsx")) {
      setError("Packing Details 仅支持 XLSX 文件");
      return;
    }

    const confirmedVersion = current.batch.confirmed_version;
    const clientUploadId = `packing-detail-${crypto.randomUUID()}`;
    setOperation(`packing-detail:${customerId}`);
    setPackingDetailUpload({ customerId, progress: 0 });
    setError(null);
    try {
      await runInvoiceMutation(
        {
          pendingTitle: "正在上传并替换 Packing Details",
          successTitle: "Packing Details 已替换",
          action: "invoice.packing_detail.replace",
          objectType: "invoice_batch_customer",
          objectId: `${current.batch.id}:${customerId}`,
          requiresFiles: true,
        },
        async () => {
          const uploaded = await uploadDurableFile({
            apiBaseUrl: resolveApiBaseUrl(defaultApiBaseUrl),
            actorId: "authenticated-operator",
            uploadKind: "packing_detail",
            owner: {
              objectType: "invoice_batch_customer",
              objectId: `${current.batch.id}:${customerId}`,
              role: "packing_detail",
              linkKey: "current",
            },
            file,
            clientUploadId,
            onProgress: (progress) => {
              setPackingDetailUpload({ customerId, progress: Math.round(progress * 100) });
            },
          });
          return replaceInvoiceBatchPackingDetail({
            apiBaseUrl: defaultApiBaseUrl,
            payload: {
              invoice_batch_id: current.batch.id,
              customer_id: customerId,
              confirmed_version: confirmedVersion,
              durable_file_ref: durableFileReference(uploaded),
            },
          });
        },
      );
      if (detailAbortRef.current && detailRef.current?.batch.id === current.batch.id) {
        void loadOpenFileList(current.batch.id, detailAbortRef.current);
      }
    } catch {
      // runInvoiceMutation owns the single failure notice for this upload.
    } finally {
      setPackingDetailUpload(null);
      setOperation(null);
    }
  }

  async function handleGenerate(batch: InvoiceBatch, scopeKey?: string) {
    if (!fileMutation.ensureWritable()) {
      return;
    }
    setOperation(`generate:${batch.id}`);
    setError(null);
    try {
      await directoryMetadata.flush(batch.id);
      if (detailRef.current?.batch.id === batch.id) await flushPendingInvoiceSaves();
      const current = detailRef.current?.batch.id === batch.id
        ? detailRef.current
        : expandedDetails[batch.id] ?? await fetchInvoiceBatchDetail({
            apiBaseUrl: defaultApiBaseUrl,
            payload: { invoice_batch_id: batch.id },
          });
      if (current.batch.edit_state === "有修改") {
        throw new Error("存在未确认修改，请先打开并点击“保存发票”");
      }
      if (!current.batch.invoice_number?.trim()) {
        throw new Error("请先填写发票号并保存发票，再生成文件");
      }
      if (current.batch.confirmed_version === null || current.batch.confirmed_version === undefined) {
        throw new Error("发票尚未保存，不能生成文件");
      }
      const cancelling = current.batch.cancellation_state === "pending";
      const confirmedVersion = current.batch.confirmed_version;
      const generation = await businessNotice.run(
        {
          id: `invoice-files:${batch.id}`,
          queued: output => Boolean(output.task && ["queued", "running"].includes(output.task.status)),
          pending: {
            title: cancelling ? "正在取消入账" : "正在生成发票文件",
            operation: { action: "invoice.files.generate", objectType: "invoice_batch", objectId: batch.id, actorAccountId: operatorAccountId },
          },
          success: (output) => {
            if (cancelling) return { title: output.batch_status === "已取消" ? "已取消入账" : "取消入账已提交后台",
              summary: "原文件保留，取消结果将自动更新。" };
            if (output.task && ["queued", "running"].includes(output.task.status)) return {
              title: "发票生成已提交后台", summary: "可以继续操作；生成完成后文件列表自动更新。",
            };
            const generatedFiles = output.files.filter((file) => file.status === "已生成");
            const failedFiles = output.files.filter((file) => file.status === "生成失败");
            return {
              title: invoiceGenerationTitle(failedFiles.length, output.files.length),
              summary: failedFiles.length
                ? `成功 ${generatedFiles.length} 个，失败 ${failedFiles.length} 个，可重试当前版本`
                : `共 ${generatedFiles.length} 个文件`,
              groups: failedFiles.length
                ? [{ label: "生成失败", items: failedFiles.map((file) => file.file_name || "未命名文件") }]
                : undefined,
            };
          },
          successResult: (output) => output.files.some((file) => file.status === "生成失败") ? "partial" : "success",
          failure: (caught) => ({ title: cancelling ? "取消入账失败" : "发票文件生成失败", summary: userFacingErrorMessage(caught) }),
        },
        () => generateInvoiceBatch({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { invoice_batch_id: batch.id, actor_account_id: operatorAccountId,
            ...(scopeKey ? { scope_key: scopeKey, confirmed_version: confirmedVersion } : {}) },
        }),
      );
      if (generation.task && ["queued", "running"].includes(generation.task.status)) {
        if (cancelling) {
          const taskId = generation.task.task_id;
          setCancellationTasks(current => ({ ...current, [batch.id]: taskId }));
          return;
        }
        // A scoped task returns only that row's slots. Keep other rows and
        // their immutable download references visible while it runs.
        const merge = (previous: InvoiceBatchFile[]) => [...new Map([
          ...previous.map(file => [file.file_slot_id, file] as const),
          ...generation.files.map(file => [file.file_slot_id, file] as const),
        ]).values()];
        if (generation.files.length) {
          setFilesByBatch(current => ({ ...current, [batch.id]: merge(current[batch.id] ?? []) }));
          if (detailRef.current?.batch.id === batch.id) setDetailFiles(merge);
        } else await refreshFiles(batch.id);
        return;
      }
      const refreshed = await fetchInvoiceBatchDetail({
        apiBaseUrl: defaultApiBaseUrl,
        payload: { invoice_batch_id: batch.id },
        fresh: true,
      });
      const files = await refreshFiles(batch.id);
      setExpandedDetails((items) => ({ ...items, [batch.id]: refreshed }));
      if (detailRef.current?.batch.id === batch.id) {
        if (refreshed.batch.row_version >= detailRef.current.batch.row_version) applyDetail(refreshed, true);
        setDetailFiles(files);
      }
      await reloadAppliedPage();
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
    } finally {
      setOperation(null);
    }
  }

  function downloadGeneralFile(file: InvoiceBatchFile) {
    if (!storageFile.ensureReadable()) return;
    const url = invoiceBatchFileContentUrl(file, defaultApiBaseUrl);
    if (!url) throw new Error("General 文件尚无可用下载版本，请重新生成");
    triggerFileDownload(url, invoiceBatchFileDownloadName(file) ?? fileLabel(file.output_kind));
  }

  async function handleGeneralDocument(batch: InvoiceBatch, kind: GeneralDocumentKind) {
    if (!fileMutation.ensureWritable() || generalPreparingRef.current.has(batch.id)) return;
    generalPreparingRef.current.add(batch.id);
    setGeneralPreparing(new Set(generalPreparingRef.current));
    setError(null);
    try {
      await directoryMetadata.flush(batch.id);
      if (detailRef.current?.batch.id === batch.id) await flushPendingInvoiceSaves();
      const current = detailRef.current?.batch.id === batch.id ? detailRef.current : await fetchInvoiceBatchDetail({
        apiBaseUrl: defaultApiBaseUrl, payload: { invoice_batch_id: batch.id }, fresh: true });
      const result = await businessNotice.run({
        id: `general-files:${batch.id}`,
        queued: output => Boolean(output.task && ["queued", "running"].includes(output.task.status)),
        pending: { title: `正在准备 ${fileLabel(kind)}` },
        success: output => ({ title: output.task ? "General 文件已提交后台" : "文件已开始下载",
          summary: output.task ? "可以继续编辑；生成完成后自动下载本次点击的文件。" : undefined }),
        failure: caught => ({ title: "General 文件无法生成", summary: userFacingErrorMessage(caught) }),
      }, () => generateInvoiceGeneralDocuments({ apiBaseUrl: defaultApiBaseUrl,
        payload: { invoice_batch_id: batch.id, expected_version: current.batch.row_version } }));
      const merge = (previous: InvoiceBatchFile[]) => [...new Map([
        ...previous.map(file => [file.file_slot_id, file] as const),
        ...result.files.map(file => [file.file_slot_id, file] as const),
      ]).values()];
      if (result.task && ["queued", "running"].includes(result.task.status)) {
        const file = result.files.find(item => item.output_kind === kind);
        if (!file) throw new Error("General 文件尚无可跟踪的生成结果，请重新点击重试");
        generalDownloadRequests.current.set(batch.id, { id: file.file_slot_id, attempt: file.attempt_count });
      } else {
        const file = result.files.find(file => file.output_kind === kind && file.status === "已生成" && !file.stale);
        if (!file) throw new Error("General 文件尚未生成完成，请重试");
        downloadGeneralFile(file);
      }
      setFilesByBatch(previous => ({ ...previous, [batch.id]: merge(previous[batch.id] ?? []) }));
      if (detailRef.current?.batch.id === batch.id) setDetailFiles(merge);
    } catch (caught) {
      businessNotice.fail(`general-files:${batch.id}`, {
        title: "General 文件无法生成", summary: userFacingErrorMessage(caught),
      });
    } finally {
      generalPreparingRef.current.delete(batch.id);
      setGeneralPreparing(new Set(generalPreparingRef.current));
    }
  }

  async function handleDeleteInvoiceLine(line: InvoiceLine) {
    if (!storageMutation.ensureWritable()) return;
    try {
      await flushPendingInvoiceSaves();
      const current = detailRef.current;
      const selected = current?.lines.find(row => row.line_id === line.line_id);
      if (!current || !selected) return;
      setOperation("delete-line");
      const payload = { invoice_batch_id: current.batch.id, line_id: selected.line_id,
        expected_version: current.batch.row_version, expected_line_version: selected.row_version,
        actor_account_id: operatorAccountId };
      const impact = await previewInvoiceLineDelete({ apiBaseUrl: defaultApiBaseUrl, payload });
      const accepted = await businessNotice.confirm({ title: "删除发票明细？",
        summary: impact.cancel_invoice
          ? "这是最后一行。删除后释放对应配货占用；保存后点击取消入账，提交整票取消。"
          : "删除本行及对应出货明细，释放配货占用。总运费不变，按剩余体积重新分配；下次生成同步账务。",
        groups: [{ label: "当前明细", items: [selected.order_no || "", selected.product_name || ""] },
          { label: "释放数量", items: [impact.released_quantity] }],
        confirmLabel: "删除此行", tone: "danger" });
      if (!accepted) return;
      const saved = await saveQueueRef.current.run(() => deleteInvoiceLine({ apiBaseUrl: defaultApiBaseUrl, payload }));
      applyDetail(saved, true);
      setStatus("明细已删除，配货占用已释放；请保存后同步账务");
    } catch (caught) { setError(userFacingErrorMessage(caught)); }
    finally { setOperation(null); }
  }

  async function handleDeleteBatch(batch: InvoiceBatch) {
    setOperation(`delete:${batch.id}`);
    setError(null);
    const payload = { invoice_batch_id: batch.id, expected_version: batch.row_version };
    try {
      const preview = await previewInvoiceBatchDelete({ apiBaseUrl: defaultApiBaseUrl, payload });
      const posted = preview.state !== "LOCAL";
      const lookup = preview.state === "RECEIPT";
      const returns = [preview.deposit_return_amount, preview.unassociated_return_amount];
      if (posted && !returns.every(value => value === undefined) &&
          !returns.every(value => typeof value === "string" && /^(0|[1-9]\d{0,15})\.\d{2}$/.test(value))) {
        throw new Error("退回金额不完整，请刷新重新核对。");
      }
      const confirmed = await businessNotice.confirm({
        title: lookup ? "核实原撤账回执并完成删除？" : posted ? "撤销账单并删除整票？" : "删除发票？",
        summary: lookup ? "仅查原回执。已确认撤账才删除本地发票，不代替原操作员发起撤账。"
          : posted ? "仅解除本票抵扣，保留原收据和附件，不新增收入或退现金。删除后原出货单恢复为“出货中”。"
          : "删除发票及生成文件，原出货单恢复为“出货中”。",
        groups: [
          { label: "本地发票号", items: [preview.invoice_number || "未填写"] },
          ...(posted ? [
            { label: "账务发票号", items: [preview.ledger_invoice_no || ""] },
            { label: "账单总额（抵扣前）", items: [`USD ${preview.receivable_amount}`] },
            { label: "退回定金/预付款池", items: [`USD ${preview.deposit_return_amount ?? "0.00"}`] },
            { label: "退回待匹配池", items: [`USD ${preview.unassociated_return_amount ?? "0.00"}`] },
          ] : []),
          { label: "删除内容", items: ["当前发票", "该发票的生成文件"] },
        ],
        confirmLabel: lookup ? "核实并收尾" : posted ? "确认撤账并删除" : "删除发票",
        tone: "danger",
      });
      if (!confirmed) return;
      setStatus("正在删除发票");
      await runInvoiceMutation(
        { pendingTitle: "正在删除发票", successTitle: "发票已删除，原出货单已恢复为出货中", action: "invoice.delete", objectType: "invoice_batch", objectId: batch.id, requiresFiles: true },
        () => deleteInvoiceBatch({
          apiBaseUrl: defaultApiBaseUrl,
          payload: { ...payload, confirmation: preview.confirmation, actor_account_id: operatorAccountId },
        }),
      );
      if (openBatchId === batch.id) {
        closeInvoiceBatch();
      }
      setExpandedBatchIds((current) => {
        const next = new Set(current);
        next.delete(batch.id);
        return next;
      });
      setStatus("发票已删除，原出货单已恢复为出货中");
      await reloadAppliedPage();
    } catch (caught) {
      setStatus("");
      setError(userFacingErrorMessage(caught));
      await reloadAppliedPage().catch(() => undefined);
    } finally {
      setOperation(null);
    }
  }

  async function handleDownload(file: InvoiceBatchFile) {
    if (file.output_kind === "pd_xlsx" && file.is_placeholder !== false) {
      setError("PD 仍为预留内容，暂未开放下载");
      return;
    }
    if (!storageFile.ensureReadable()) {
      return;
    }
    if (file.status !== "已生成") {
      setError("这个文件尚未生成成功，当前不可下载");
      return;
    }
    setOperation(`download:${file.file_slot_id}`);
    setStatus("正在下载发票文件");
    setError(null);
    try {
      const stableUrl = invoiceBatchFileContentUrl(file, defaultApiBaseUrl);
      const downloadName = invoiceBatchFileDownloadName(file) ?? fileLabel(file.output_kind);
      if (stableUrl) {
        triggerFileDownload(stableUrl, downloadName);
        setStatus(`${downloadName} 已开始下载`);
        return;
      }
      const downloaded = await downloadInvoiceBatchFile({
        apiBaseUrl: defaultApiBaseUrl,
        payload: { file_slot_id: file.file_slot_id },
      });
      const downloadedFile = { ...downloaded, output_kind: file.output_kind };
      const downloadedName = invoiceBatchFileDownloadName(downloadedFile) ?? downloaded.file_name;
      const downloadedUrl = invoiceBatchFileContentUrl(downloadedFile, defaultApiBaseUrl);
      if (downloadedUrl) {
        triggerFileDownload(downloadedUrl, downloadedName);
      } else if (downloaded.content) {
        triggerBase64FileDownload(downloadedName, downloaded.mime_type, downloaded.content);
      } else {
        throw new Error("发票正式文件没有可用的下载版本");
      }
      setStatus(`${downloadedName} 已开始下载`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught));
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

  function handleBillOfLadingDownload(batch: InvoiceBatch) {
    const file = batch.bill_of_lading_copy;
    if (!file?.versionId || !storageFile.ensureReadable()) return;
    triggerFileDownload(
      `${resolveApiBaseUrl(defaultApiBaseUrl)}/platform/collaboration/invoices/${encodeURIComponent(batch.id)}/bill-of-lading/versions/${encodeURIComponent(file.versionId)}/content`,
      file.fileName,
    );
  }

  function renderDirectoryCell(batch: InvoiceBatch, columnKey: string) {
    const expanded = expandedBatchIds.has(batch.id);
    const batchBusy = Boolean(operation?.endsWith(batch.id));
    switch (columnKey) {
      case "expand":
        return (
          <button
            aria-label={`${expanded ? "收起" : "展开"}发票客户`}
            className="iconMiniButton"
            type="button"
            onClick={() => void toggleExpanded(batch)}
          >
            {expanded ? <ChevronDown aria-hidden="true" size={14} /> : <ChevronRight aria-hidden="true" size={14} />}
          </button>
        );
      case "invoiceNo":
        return <div>{batch.invoice_number || "未填写"}
          {batch.deletion_pending ? <span className="fieldError">删除待核实</span> : batch.ledger_delivery ? <div className={["blocked", "cancelled"].includes(batch.ledger_delivery.state) ? "fieldError" : "mutedCell"}>
            {batch.ledger_delivery.message ? <details>
              <summary>{["blocked", "cancelled"].includes(batch.ledger_delivery.state) ? "账务待核查" : "账务待重试"}</summary>
              {batch.ledger_delivery.message}
            </details> : batch.ledger_delivery.state === "delivered" ? "账务已交付" : "账务待交付"}
          </div> : null}</div>;
      case "containerNo":
        return batch.container_no || "—";
      case "billOfLadingNo":
        return batch.bill_of_lading_no || "—";
      case "departure_date":
      case "estimated_arrival_date":
      case "release_date": {
        const field = columnKey as InvoiceDateField;
        const labels = { departure_date: "开船日期", estimated_arrival_date: "预计到港日期", release_date: "放单日期" };
        return <input type="date" className="cellInput" aria-label={`${batch.invoice_number || batch.id} ${labels[field]}`}
          disabled={storageMutation.blocked} value={directoryMetadata.drafts[batch.id]?.[field] ?? batch[field] ?? ""}
          onChange={event => directoryMetadata.edit(batch, field, event.target.value)}
          onBlur={() => void directoryMetadata.flush(batch.id).catch(() => undefined)} />;
      }
      case "creditInsurance": {
        if (process.env.NEXT_PUBLIC_EXTERNAL_CREDIT !== "true") return batch.credit_insurance?.companyName || "—";
        const feedback = directoryMetadata.feedback[batch.id];
        return <div>
          <button type="button" className="secondaryButton denseTableButton invoiceDirectoryCreditButton" disabled={storageMutation.blocked || (usesStaffLogin() && !(staffCan("finance.read") && staffCan("customer.read") && staffCan("invoice.write")))}
            title={batch.credit_insurance?.companyName || "选择信保抬头"}
            aria-label={`${batch.invoice_number || batch.id} 信保抬头`}
            onClick={() => void directoryMetadata.flush(batch.id).then(() => setCreditBatchId(batch.id))
              .catch(caught => setError(userFacingErrorMessage(caught)))}>
            <span>{batch.credit_insurance?.companyName || "选择信保抬头"}</span>
          </button>
          {feedback ? <span role="status" className={feedback.failed ? "fieldError" : "mutedCell"}>{feedback.text}
            {feedback.failed ? <button type="button" onClick={() => void directoryMetadata.flush(batch.id).catch(() => undefined)}>重试</button> : null}
            {feedback.conflict ? <button type="button" onClick={() => void directoryMetadata.reload(batch.id)
              .catch(caught => setError(userFacingErrorMessage(caught)))}>放弃本次日期修改并读取最新</button> : null}
          </span> : null}
        </div>;
      }
      case "status":
        return <BusinessStatusBadge status={batch.status ?? "等待发票"} />;
      case "editState":
        return <InvoiceEditStateBadge editState={batch.edit_state ?? "正常"} />;
      case "billOfLadingFile": {
        const file = batch.bill_of_lading_copy;
        return (
          <button
            aria-label={`下载 B/L ${batch.invoice_number || batch.id}`}
            className="invoiceFileButton"
            disabled={!file?.versionId || storageFile.blocked}
            title={!file?.versionId ? "尚未关联提单文件" : storageFile.blocked ? storageFile.reason : `下载 ${file.fileName}`}
            type="button"
            onClick={() => handleBillOfLadingDownload(batch)}
          >
            <Download aria-hidden="true" size={14} />
            <span>B/L</span>
          </button>
        );
      }
      case "actions":
        return (
          <div className="invoiceDirectoryActions">
            <button
              aria-label="打开发票"
              className="iconMiniButton"
              disabled={batchBusy}
              title="打开发票"
              type="button"
              onClick={() => void openInvoiceBatch(batch.id)}
            >
              <FolderOpen aria-hidden="true" size={14} />
            </button>
            <button
              aria-label="生成发票文件"
              className="iconMiniButton"
              disabled={fileMutation.blocked || batch.cancellation_state === "applied" || Boolean(cancellationTasks[batch.id]) || batchBusy || batch.edit_state === "有修改" || !batch.confirmed_version}
              title={fileMutation.blocked ? fileMutation.reason : batch.edit_state === "有修改" ? "请先保存发票" : "生成发票文件或重试当前版本"}
              type="button"
              onClick={() => void handleGenerate(batch)}
            >
              <Play aria-hidden="true" size={14} />
            </button>
            <button
              aria-label={batch.deletion_pending ? "继续核实删除" : "删除发票"}
              className="iconMiniButton dangerButton"
              disabled={fileMutation.blocked || batchBusy}
              title={fileMutation.blocked ? fileMutation.reason : batch.deletion_pending ? "继续核实删除" : "删除发票"}
              type="button"
              onClick={() => void handleDeleteBatch(batch)}
            >
              <Trash2 aria-hidden="true" size={14} />
            </button>
          </div>
        );
      default:
        return null;
    }
  }

  function renderLineCell(line: InvoiceLine, columnKey: string) {
    const orderNo = line.order_no ?? "";
    const draft = lineDrafts[line.line_id] ?? draftFromLine(line);
    switch (columnKey) {
      case "orderNo":
        return (
          <div className="invoiceOrderCell">
            <SortableBusinessTableDragHandle label={`拖动明细 ${line.order_no} ${line.item_no}`} disabled={orderDragDisabled || (lineGroupCounts.get(lineOrderGroups.get(line.line_id) ?? "") ?? 0) < 2} />
            <div className="invoiceOrderInputWrap">
            {detail?.editable_billing_orders?.includes(orderNo.trim().toUpperCase())
              ? <button type="button" className="tableActionButton" aria-label={`修改明细 ${line.order_no} 的开票单号`}
                  disabled={storageMutation.blocked || Boolean(operation)} onClick={() => void openBillingOrder(orderNo)}>
                  {line.order_no}</button>
              : renderLineTextInput(line, "order_no", draft.order_no)}
            <button className="iconMiniButton" type="button" aria-label={`匹配客户 ${line.order_no ?? ""}`}
              title={`当前客户：${line.customer_name || "未匹配"}；搜索并匹配同订单客户`}
              disabled={storageMutation.blocked || detailBusy}
              onClick={() => {
                setCustomerLineId(line.line_id);
              }}><Search size={14} aria-hidden="true" /></button>
            </div>
          </div>
        );
      case "itemNo":
        return line.item_no || "—";
      case "productName":
        return renderLineTextInput(line, "product_name", draft.product_name);
      case "specification":
        return renderLineTextInput(line, "specification", draft.specification);
      case "packing":
        return renderLineTextInput(line, "packing", draft.packing);
      case "quantity":
        return renderLineNumberInput(line, "quantity", draft.quantity);
      case "unit":
        return renderLineTextInput(line, "unit", draft.unit);
      case "purchasePrice":
        return renderLineNumberInput(line, "purchase_unit_price", draft.purchase_unit_price);
      case "purchaseTotal":
        return formatColumnNumber(numeric(draft.quantity) * numeric(draft.purchase_unit_price), displayPreferences, "invoice-lines", "purchaseTotal");
      case "salesTotal":
        return formatColumnNumber(numeric(draft.quantity) * numeric(draft.sales_unit_price), displayPreferences, "invoice-lines", "salesTotal");
      case "salesPrice":
        return renderLineNumberInput(line, "sales_unit_price", draft.sales_unit_price);
      case "packages":
        return renderLineNumberInput(line, "packages", draft.packages);
      case "grossWeight":
        return renderLineNumberInput(line, "gross_weight", draft.gross_weight);
      case "netWeight":
        return renderLineNumberInput(line, "net_weight", draft.net_weight);
      case "removeLine":
        return <button type="button" className="iconMiniButton" aria-label={`删除发票明细 ${line.item_no || line.line_id}`}
          title="删除本行并释放配货占用" disabled={storageMutation.blocked || detailBusy}
          onClick={() => void handleDeleteInvoiceLine(line)}><Trash2 aria-hidden="true" size={14} /></button>;
      case "cbm":
        if (detail?.batch.volume_adjustment?.enabled) return formatColumnNumber(line.cbm, displayPreferences, "invoice-lines", "cbm");
        return renderLineNumberInput(line, "cbm", draft.cbm);
      default:
        return null;
    }
  }

  function renderLineTextInput(line: InvoiceLine, field: InvoiceLineField, value: string) {
    return (
      <input
        aria-label={`${invoiceLineFieldLabel(field)} ${line.order_no ?? ""}`}
        className="cellInput invoiceLineInput"
        disabled={storageMutation.blocked}
        title={storageMutation.blocked ? storageMutation.reason : value}
        value={value}
        onBlur={() => void flushLineSave(line.line_id)}
        onChange={(event) => queueLineSave(line, field, event.target.value)}
      />
    );
  }

  function renderLineNumberInput(line: InvoiceLine, field: keyof typeof invoiceNumericFieldKeys, value: string) {
    const key = `${line.line_id}:${field}`;
    return (
      <DisplayNumberInput
        tableKey="invoice-lines"
        fieldKey={invoiceNumericFieldKeys[field]}
        aria-label={`${invoiceLineFieldLabel(field)} ${line.order_no ?? ""}`}
        aria-invalid={Boolean(validationErrors[key])}
        className={`cellInput invoiceLineInput invoiceNumericInput${validationErrors[key] ? " invoiceFieldError" : ""}`}
        disabled={storageMutation.blocked}
        inputMode="decimal"
        title={storageMutation.blocked ? storageMutation.reason : validationErrors[key] ?? value}
        value={value}
        onBlur={() => void flushLineSave(line.line_id)}
        onValueChange={(nextValue) => queueLineSave(line, field, nextValue)}
      />
    );
  }

  const invoiceDirectoryDataColumns: Array<BusinessDataTableColumn<InvoiceBatch>> = invoiceDirectoryColumns.map((column) => ({
    ...column,
    className: (_batch, columnKey) => (columnKey === "actions" ? "tableActionCell" : ""),
    cell: (batch, columnKey) => renderDirectoryCell(batch, columnKey),
  }));
  const invoiceLineDataColumns: Array<BusinessDataTableColumn<InvoiceLine>> = invoiceLineColumns.map((column) => ({
    ...column,
    className: (_line, columnKey) =>
      ["quantity", "purchasePrice", "salesPrice", "packages", "grossWeight", "netWeight", "cbm"].includes(columnKey)
        ? "invoiceNumericCell"
        : "",
    cell: (line, columnKey) => renderLineCell(line, columnKey),
  }));

  const detailTitle = detail?.batch.invoice_number
    ? `发票 ${detail.batch.invoice_number}`
    : openBatchId
      ? "发票维护"
      : "发票";

  return (
    <WorkspacePage
      ariaLabel="发票"
      blurb={STEP_BLURBS.invoice}
      primaryActions={
        openBatchId ? (
          <>
            <button className="secondaryButton" disabled={operation !== null} type="button" onClick={closeInvoiceBatch}>
              <ArrowLeft aria-hidden="true" size={16} />
              返回发票目录
            </button>
            {detail && <OrderTrace kind="invoice" id={detail.batch.id} />}
            <button
              className="primaryButton"
              disabled={storageMutation.blocked || !detail || (!detailDirty && detail.batch.confirmed_version != null) || detailBusy || hasValidationErrors}
              title={storageMutation.blocked ? storageMutation.reason : undefined}
              type="button"
              onClick={() => void handleSaveInvoice()}
            >
              <Save aria-hidden="true" size={16} />
              保存发票
            </button>
            <button className="secondaryButton" disabled={storageMutation.blocked || !detail || detailBusy || hasValidationErrors} type="button" onClick={() => void handleFreightAllocation()}>运费分配</button>
            <button
              className="secondaryButton"
              disabled={fileMutation.blocked || !detail || detail.batch.cancellation_state === "applied" || Boolean(cancellationTasks[detail.batch.id]) || detailDirty || !detail?.batch.confirmed_version || detailBusy}
              title={fileMutation.blocked ? fileMutation.reason : detailDirty ? "存在未确认修改，请先保存发票" : "生成发票文件或重试当前版本"}
              type="button"
              onClick={() => detail && void handleGenerate(detail.batch)}
            >
              <Play aria-hidden="true" size={16} />
              {detail?.batch.cancellation_state === "applied" ? "已取消入账" : detail?.batch.cancellation_state ? "取消入账" : currentFailures.length ? "重试当前版本" : "生成发票文件"}
            </button>
            {detail && (detail.customer_profiles_required || Object.keys(detail.customer_profiles ?? {}).length > 0) ? (
              <button type="button" className="secondaryButton" disabled={storageMutation.blocked || detailBusy}
                onClick={() => void openCustomerTextEditor()}>修改客户信息</button>
            ) : null}
          </>
        ) : null
      }
      step={{ index: 7, total: 7, label: "发票", context: detail?.batch.invoice_number || undefined }}
      title={detailTitle}
    >
      {openBatchId && detail ? <AutosaveStatus dirty={Object.keys(headerPendingRef.current).length > 0 || linePendingRef.current.size > 0}
        saving={savingCount > 0} failed={invoiceSaveFailures.failedKeys.size > 0} invalid={Object.keys(validationErrors).length > 0}
        onRetry={() => void flushPendingInvoiceSaves().catch(caught => setError(userFacingErrorMessage(caught)))} /> : null}
      {creditBatch ? <InvoiceCreditDialog apiBaseUrl={resolveApiBaseUrl(defaultApiBaseUrl)}
        batchId={creditBatch.id} version={creditBatch.row_version} currentName={creditBatch.credit_insurance?.companyName}
        onClose={() => setCreditBatchId(null)} onSaved={async () => {
          // The collaboration save advances the batch version outside the
          // workflow cache. Refresh it before allowing the next invoice edit.
          const next = await fetchInvoiceBatchDetail({ apiBaseUrl: defaultApiBaseUrl, payload: { invoice_batch_id: creditBatch.id }, fresh: true });
          acceptDirectoryMetadata(next);
        }} /> : null}
      {customerLineId ? <CustomerIdentityPicker apiBaseUrl={defaultApiBaseUrl}
        boundCustomerId={detail?.lines.find(row => row.line_id === customerLineId)?.muledger_customer_id ?? undefined}
        onCancel={() => setCustomerLineId(null)} onSelect={chooseInvoiceCustomer}
        prepareTarget={async () => {
          await flushPendingInvoiceSaves();
          const line = detailRef.current?.lines.find(row => row.line_id === customerLineId);
          if (!line) throw new Error("发票行已变化，请重新打开");
          return {target_kind: "invoice_line", target_id: line.line_id, expected_version: line.row_version};
        }} /> : null}
      {billingOrder && detail?.batch.id === billingOrder.batchId ? <BusinessDialog title="修改开票 ORDER NO"
        description={`收款客户 ${billingOrder.customerName}，当前开票编号 ${billingOrder.display}`}
        onCancel={operation === "billing-order" ? undefined : () => setBillingOrder(null)}
        footer={<>
          <button type="button" className="secondaryButton" disabled={Boolean(operation)} onClick={() => setBillingOrder(null)}>取消</button>
          <button type="button" className="primaryButton" disabled={Boolean(operation) || !billingOrder.target.trim()
            || billingOrder.target.trim().toUpperCase() === billingOrder.display} onClick={() => void saveBillingOrder()}>确认修改</button>
        </>}>
        <label>开票 ORDER NO<input aria-label="开票 ORDER NO" className="cellInput"
          value={billingOrder.target} maxLength={64} disabled={Boolean(operation)} onChange={event =>
            setBillingOrder({...billingOrder, target: event.target.value.toUpperCase(), error: undefined})} /></label>
        <p>为这组货物填写独立的开票单号。该单号以前出过货时，系统会加上本批后缀。</p>
        {billingOrder.error ? <p className="fieldError" role="alert">{billingOrder.error}</p> : null}
      </BusinessDialog> : null}
      {profileTextEditor ? <BusinessDialog title="修改客户信息" size="large" onCancel={detailBusy ? undefined : () => setProfileTextEditor(null)}>
        <p>以下文字用于本次发票。客户编码、货值、运费分组和上游单据保持原值。</p>
        <div className="denseBusinessTableWrap"><table className="denseBusinessTable customerProfileTextTable"><thead><tr><th>客户编码</th><th>名称</th><th>地址</th><th>电话</th><th>唛头</th><th>收货人</th></tr></thead><tbody>
          {profileTextEditor.rows.map((row, index) => <tr key={row.customer_id}>
            <td>{detail?.customer_profiles?.[row.customer_id]?.muledger_customer_id}</td>
            {(["name", "address", "phone", "mark", "consignee"] as const).map(field => <td key={field}>
              <textarea aria-label={`${row.customer_id} ${{name:"名称",address:"地址",phone:"电话",mark:"唛头",consignee:"收货人"}[field]}`}
                value={row.text[field]} rows={3} readOnly={field === "mark"} title={field === "mark" ? "唛头随客户资料更新" : undefined} disabled={detailBusy} onChange={event => {
                  const value = event.target.value;
                  setProfileTextEditor(current => current ? {...current, rows: current.rows.map((item, position) =>
                    position === index ? {...item, text: {...item.text, [field]: value}} : item)} : current);
                }}/>
            </td>)}
          </tr>)}
        </tbody></table></div>
        <div className="compactActionLine"><button type="button" className="primaryButton" disabled={detailBusy || storageMutation.blocked}
          onClick={() => void saveCustomerText()}>保存本次文字</button>
          <button type="button" className="secondaryButton" disabled={detailBusy} onClick={() => setProfileTextEditor(null)}>取消</button></div>
      </BusinessDialog> : null}
      {!openBatchId ? (
        <>
          <BusinessListToolbar
            ariaLabel="筛选发票目录"
            backendSearchActive={Boolean(appliedQuery || appliedStatuses.length)}
            loading={loadingPage}
            query={query}
            searchPlaceholder="Invoice No、ORDER NO（含后缀）、集装箱号、提单号或 Consignee"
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
            ariaLabel="发票目录"
            columns={invoiceDirectoryDataColumns}
            emptyText="暂无符合条件的发票"
            getRowKey={(batch) => batch.id}
            loading={loadingPage && !batches.length}
            rows={visibleBatches}
            skeletonRows={7}
            tableClassName="invoiceDirectoryTable"
            tableKey="invoice-batches"
            wrapClassName="invoiceDirectoryWrap"
            scrollContainerRef={scrollContainerRef}
            rowClassName={(batch) => invoiceRowClass(batch.edit_state)}
            toolbar={({ resetWidths, columnSettings }) => (
              <div className="tableSectionToolbar">
                <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />
              </div>
            )}
            renderAfterRow={(batch, _rowIndex, visibleColumnCount) => {
              const expanded = expandedBatchIds.has(batch.id);
              if (!expanded) {
                return null;
              }
              const expandedDetail = expandedDetails[batch.id];
              const expandedFiles = filesByBatch[batch.id] ?? [];
              const expandedVersion = expandedDetail ? visibleFileVersion(expandedDetail) : null;
              const expandedVisibleFiles =
                expandedVersion === null
                  ? []
                  : expandedFiles.filter((file) => file.version_number === expandedVersion);
              return (
                <tr className="invoiceCustomerChildContainer" key={`${batch.id}:customers`}>
                  <td colSpan={visibleColumnCount}>
                    {expandedReadErrors[batch.id] ? (
                      <div className="compactActionLine" role="alert">
                        <span>读取本行发票文件信息失败。{expandedReadErrors[batch.id]}</span>
                        <button type="button" className="secondaryButton" onClick={() => void loadExpandedBatch(batch.id)}>重试读取本行</button>
                      </div>
                    ) : expandedDetail && filesByBatch[batch.id] ? (
                      <InvoiceCustomerRows
                        detail={expandedDetail}
                        files={expandedVisibleFiles}
                        fileBlocked={storageFile.blocked}
                        fileReason={storageFile.reason}
                        mutationBlocked={fileMutation.blocked}
                        mutationReason={fileMutation.reason}
                        onDownload={handleDownload}
                        onGeneralDocument={(kind) => void handleGeneralDocument(batch, kind)}
                        generalPreparing={generalPreparing.has(batch.id)}
                        onRetry={() => void handleGenerate(batch)}
                        onRegenerate={(scopeKey) => void handleGenerate(batch, scopeKey)}
                        generationBusy={Boolean(operation) || expandedVisibleFiles.some(file => file.status === "生成中")}
                      />
                    ) : (
                      <span className="mutedCell">正在读取客户发票摘要</span>
                    )}
                  </td>
                </tr>
              );
            }}
          />
          {hasMore ? (
            <div className="compactActionLine">
              <button
                className="secondaryButton denseTableButton"
                disabled={loadingPage}
                type="button"
                onClick={() => void loadNextInvoicePage()}
              >
                {loadingPage ? "读取中" : "加载更多"}
              </button>
            </div>
          ) : null}
        </>
      ) : null}

      {openBatchId ? (
        detailLoading && !detail ? (
          <BusinessDataTable
            ariaLabel="发票明细"
            columns={invoiceLineDataColumns}
            getRowKey={(line) => line.line_id}
            loading
            rows={[]}
            skeletonRows={7}
            tableClassName="invoiceLineTable"
            tableKey="invoice-lines"
            wrapClassName="invoiceLineWrap"
          />
        ) : detail ? (
          <>
            {detailDirty ? (
              <p className="invoiceVersionNotice invoiceVersionNoticeDirty">
                存在未确认修改。上一次已完成版本的旧文件仍可下载；保存发票前不能生成新文件。
              </p>
            ) : null}
            {detailConfirmed ? (
              <p className="invoiceVersionNotice invoiceVersionNoticeConfirmed">
                当前修改已保存，等待生成。旧文件已停用，当前版本全部成功后恢复下载。
              </p>
            ) : null}
            <section className={`invoiceHeaderFields ${invoiceRowClass(detail.batch.edit_state)}`} aria-label="发票抬头">
              <label>
                <span>Invoice No</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  value={headerDraft.invoice_number}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("invoice_number", event.target.value)}
                />
              </label>
              <label>
                <span>发票日期</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  type="date"
                  value={headerDraft.invoice_date}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("invoice_date", event.target.value)}
                />
              </label>
              <label>
                <span>集装箱号</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  value={headerDraft.container_no}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("container_no", event.target.value)}
                />
              </label>
              <label>
                <span>船公司</span>
                <select className="cellInput" aria-label="船公司" required
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  value={headerDraft.carrier}
                  onChange={(event) => queueHeaderSave("carrier", event.target.value)}
                  onBlur={() => void flushHeaderSave()}>
                  <option value="">请选择船公司</option>
                  {invoiceCarrierOptions.map(carrier => <option key={carrier} value={carrier}>{carrier}</option>)}
                </select>
              </label>
              <label>
                <span>提单号</span>
                <input
                  className="cellInput"
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  value={headerDraft.bill_of_lading_no}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("bill_of_lading_no", event.target.value)}
                />
              </label>
              <label className="invoiceConsigneeField">
                <span>Consignee</span>
                <textarea
                  className="cellInput"
                  disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : undefined}
                  rows={2}
                  value={headerDraft.consignee}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("consignee", event.target.value)}
                />
              </label>
              <label>
                <span>总运费（美元）</span>
                <input
                  aria-invalid={Boolean(validationErrors["header:total_freight"])}
                  className={`cellInput invoiceNumericInput${validationErrors["header:total_freight"] ? " invoiceFieldError" : ""}`}
                  disabled={storageMutation.blocked}
                  inputMode="decimal"
                  title={storageMutation.blocked ? storageMutation.reason : validationErrors["header:total_freight"] ?? undefined}
                  value={headerDraft.total_freight}
                  onBlur={() => void flushHeaderSave()}
                  onChange={(event) => queueHeaderSave("total_freight", event.target.value)}
                />
              </label>
            </section>

            <div className="compactActionLine invoiceVolumeControls" aria-label="发票体积调整">
              <label><input type="checkbox" checked={Boolean(detail.batch.volume_adjustment?.enabled)} disabled={storageMutation.blocked || detailBusy || hasValidationErrors} onChange={(event) => void handleVolumeAdjustment(event.target.checked, volumeTarget)} />按目标总体积调整</label>
              <label>目标 CBM <input aria-label="目标总体积" inputMode="decimal" value={volumeTarget} disabled={detailBusy} onChange={(event) => setVolumeTarget(event.target.value)} /></label>
              <button type="button" className="secondaryButton denseTableButton" disabled={detailBusy || storageMutation.blocked || hasValidationErrors || !(Number(volumeTarget) > 0)} onClick={() => void handleVolumeAdjustment(true, volumeTarget)}>应用目标体积</button>
              {detail.batch.volume_adjustment?.target ? <button type="button" className="secondaryButton denseTableButton" disabled={detailBusy || storageMutation.blocked || hasValidationErrors} onClick={() => void handleVolumeAdjustment(!detail.batch.volume_adjustment?.enabled)}>{detail.batch.volume_adjustment.enabled ? "恢复原始体积" : "恢复调整体积"}</button> : null}
              <span>原始 {displayDecimal(detail.batch.volume_adjustment?.original_total ?? detail.lines.reduce((sum, line) => sum + numeric(line.cbm), 0), 6)} CBM；当前 {displayDecimal(detail.lines.reduce((sum, line) => sum + numeric(line.cbm), 0), 6)} CBM</span>
            </div>
            {Object.values(detail.mark_sync ?? {}).some(value => value.state !== "current") ? <p role="status" className="fieldError">最新客户唛头暂未核实，当前显示原快照；生成前会再次读取，失败时不会生成旧唛头文件。</p> : null}
            {detail.batch.removal_pending ? <p role="status" className="mutedCell">当前草稿已删除明细，账务将在下一次{detail.lines.length ? "生成" : "取消入账"}后同步；原文件保留。</p> : null}
            <div className="invoiceSortRule">
              <InvoiceEditStateBadge editState={detail.batch.edit_state ?? "正常"} />
              {orderConflicts?.state === "unavailable" ? <span role="status">{orderConflicts.message}</span> : null}
            </div>
            <InvoicePrepaymentPanel detail={detail} apiBaseUrl={defaultApiBaseUrl} draft={headerDraft}
              disabled={storageMutation.blocked}
              onChange={(customerId, enabled) => queueHeaderSave(`prepayment_display:${customerId}`, String(enabled))}>
            {columns => <ShipmentOrderSubtotals trailingColumns={columns} items={orderSubtotals} disabled={orderDragDisabled} saving={operation === "order"}
              feedback={orderFeedback} onReorder={groups => void reorderInvoice("group", groups)}
              freightColumn={{ label: <>客户运费<br />USD（仅计一次）</>, renderCell: subtotal =>
                freightByOrder.get(subtotal.orderNo)?.map(cell => <div key={cell.customerId} title={`${cell.customerName} 的运费合计`}>
                  {cell.firstOrder !== subtotal.orderNo
                    ? "—"
                    : cell.amount === null ? "待分配" : displayDecimal(cell.amount, 2)}
                </div>) ?? "—" }}
              renderOrderNo={subtotal => {
                if (!subtotal.orderNo) return "未填写 ORDER NO";
                const field = `order_suffix:${subtotal.orderNo.trim().toUpperCase()}` as const;
                const validation = validationErrors[`header:${field}`];
                const displayMatchesSaved = `${subtotal.orderNo.trim().toUpperCase()}${headerDraft[field] ?? ""}` === invoiceOrderLabel(subtotal.orderNo, detail.batch.order_display_numbers).toUpperCase();
                const conflicts = displayMatchesSaved ? orderConflicts?.items.find(item => item.key === subtotal.orderNo)?.matches.filter(match => match.kind === "DISPLAY") ?? [] : [];
                const conflictText = conflicts.map(match => `与 ${match.invNo} 下的 ${match.orderNo} 重复（${match.matchedOrderNo}）`).join("\n");
                return <span className={`invoiceOrderSuffixEditor${conflicts.length ? " invoiceOrderConflict" : ""}`} title={conflictText || undefined}>
                  {detail.editable_billing_orders?.includes(subtotal.orderNo.trim().toUpperCase())
                    ? <button type="button" className="tableActionButton" disabled={storageMutation.blocked || Boolean(operation)}
                        aria-label={`修改 ${subtotal.orderNo} 开票 ORDER NO`} onClick={() => void openBillingOrder(subtotal.orderNo)}>
                        {subtotal.displayOrderNo} · 修改</button>
                    : <span className="invoiceDisplayOrderNo">{`${subtotal.orderNo.trim()}${headerDraft[field] ?? ""}`}</span>}
                  <label className="invoiceOrderSuffixLabel">后缀
                  <input aria-label={`${subtotal.orderNo} 出运后缀`} className={`cellInput invoiceOrderSuffixInput${validation ? " invoiceFieldError" : ""}`}
                    aria-invalid={Boolean(validation)} disabled={storageMutation.blocked} maxLength={7}
                    title={conflictText || (storageMutation.blocked ? storageMutation.reason : validation ?? "仅修改本次出运后缀（B、C…），首批留空；停止输入后自动保存")}
                    placeholder="—" value={headerDraft[field] ?? ""}
                    onChange={event => queueHeaderSave(field, event.target.value.toUpperCase())}
                    onBlur={() => void flushHeaderSave()} /></label>
                </span>;
              }}
              extraColumn={{ label: <>费用<br />USD</>, renderCell: subtotal => {
                const field = `order_fee:${subtotal.orderNo}` as const;
                const validation = validationErrors[`header:${field}`];
                return <input aria-label={`${subtotal.displayOrderNo || subtotal.orderNo} 费用 USD`} inputMode="decimal"
                  className={`cellInput invoiceOrderFeeInput${validation ? " invoiceFieldError" : ""}`}
                  aria-invalid={Boolean(validation)} disabled={storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : validation ?? "正数为费用，负数为折扣；货值不含此项"}
                  value={headerDraft[field] ?? "0"}
                  onChange={event => queueHeaderSave(field, event.target.value)}
                  onBlur={() => void flushHeaderSave()} />;
              } }} />}
            </InvoicePrepaymentPanel>
            {detail.batch.ledger_delivery?.message ? <p className="fieldError" role="alert">
              账务交付未完成：{detail.batch.ledger_delivery.message}
            </p> : null}
            <DndContext sensors={lineSensors}
              collisionDetection={args => closestCenter({...args,droppableContainers:args.droppableContainers.filter(container => {
                return lineOrderGroups.has(String(args.active.id)) && lineOrderGroups.has(String(container.id))
                  && lineOrderGroups.get(String(args.active.id)) === lineOrderGroups.get(String(container.id));
              })})}
              accessibility={{screenReaderInstructions:{draggable:"按空格开始移动明细，使用上下方向键在同一 ORDER NO 内调整，按空格保存，按 Escape 取消。"}}}
              onDragEnd={({active,over}) => {
                if (!orderDragDisabled && over && active.id !== over.id) void reorderInvoice("line", {active:String(active.id),over:String(over.id)});
              }}>
            <SortableContext items={detail.lines.map(line => line.line_id)} strategy={verticalListSortingStrategy}>
            <BusinessDataTable
              ariaLabel="发票明细"
              columns={invoiceLineDataColumns}
              emptyText="暂无发票明细"
              getRowKey={(line) => line.line_id}
              rows={detail.lines}
              tableClassName="invoiceLineTable"
              tableKey="invoice-lines"
              highlightActiveCell
              wrapClassName="invoiceLineWrap"
              renderRow={(line,_index,element) => <SortableBusinessTableRow {...element.props} id={line.line_id} disabled={orderDragDisabled} />}
              rowClassName={(line) =>
                detailConfirmed
                  ? "invoiceConfirmedRow"
                  : detailDirty && (dirtyLineIds.has(line.line_id) || !dirtyLineIds.size)
                    ? "invoiceDirtyRow"
                    : ""
              }
              toolbar={({ resetWidths, columnSettings }) => (
                <div className="tableSectionToolbar">
                  <button
                    aria-label="刷新产品"
                    className="iconMiniButton"
                    disabled={storageMutation.blocked || !detail || detailBusy || hasValidationErrors}
                    title={storageMutation.blocked ? storageMutation.reason : "刷新产品"}
                    type="button"
                    onClick={() => void handleRefreshProducts()}
                  >
                    <RefreshCw aria-hidden="true" size={14} />
                  </button>
                  <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />
                </div>
              )}
            />
            </SortableContext>
            </DndContext>

            <section className="shipmentTotalsBar" aria-label="发票总计">
              <span>总件数（外箱数） <strong>{displayDecimal(invoiceTotals.packages)} packages</strong></span>
              <span>采购总价 <strong>RMB {invoiceTotals.purchaseTotal.toFixed(2)}</strong></span>
              <span>销售总价 <strong>USD {invoiceTotals.salesTotal.toFixed(2)}</strong></span>
              <span>总毛重 <strong>{displayDecimal(invoiceTotals.grossWeight)}</strong></span>
              <span>总净重 <strong>{displayDecimal(invoiceTotals.netWeight)}</strong></span>
              <span>总体积 <strong>{displayDecimal(invoiceTotals.cbm, 6)} CBM</strong></span>
            </section>
            <InvoiceFreightAllocationTable key={detail.batch.id} detail={detail} disabled={storageMutation.blocked || detailBusy} onSave={handleFreightTableSave} />

            <section className="invoiceFilesSection" aria-label="当前发票文件">
              <div className="invoiceFilesHeader">
                <strong>发票文件</strong>
                <span>
                  {detailDirty && detail.files.legacy_downloads_allowed
                    ? "显示上一次已完成版本"
                    : `当前版本 ${activeVersion ?? "未确认"}`}
                </span>
              </div>
              {fileListLoading ? <p role="status">正在读取发票文件</p> : fileListError ? <div role="alert" className="compactActionLine">
                <span>文件清单读取失败。{fileListError}</span>
                <button type="button" className="secondaryButton" onClick={() => {
                  if (detailAbortRef.current) void loadOpenFileList(detail.batch.id, detailAbortRef.current);
                }}>重试文件清单</button>
              </div> : <InvoiceCustomerRows
                detail={detail}
                files={visibleDetailFiles}
                fileBlocked={storageFile.blocked}
                fileReason={storageFile.reason}
                mutationBlocked={fileMutation.blocked}
                mutationReason={fileMutation.reason}
                onDownload={handleDownload}
                onGeneralDocument={(kind) => void handleGeneralDocument(detail.batch, kind)}
                generalPreparing={generalPreparing.has(detail.batch.id)}
                onReplacePackingDetail={(customerId, file) => void handleReplacePackingDetail(customerId, file)}
                onRetry={() => void handleGenerate(detail.batch)}
                packingDetailReplaceBlocked={
                  fileMutation.blocked
                  || detailBusy
                  || detailDirty
                  || detail.batch.confirmed_version === null
                  || detail.batch.confirmed_version === undefined
                }
                packingDetailReplaceReason={
                  fileMutation.blocked
                    ? fileMutation.reason
                    : detailDirty
                      ? "请先保存当前发票版本"
                      : detailBusy
                        ? "当前操作完成后可替换"
                        : "请先保存发票"
                }
                packingDetailUpload={packingDetailUpload}
              />}
            </section>
          </>
        ) : (
          <div className="emptyLine" role="alert">发票读取失败。 <button className="secondaryButton" type="button" onClick={() => void loadBatchDetail(openBatchId, true)}>重试读取发票</button></div>
        )
      ) : null}

      {confirmModalOpen && detail ? (
        <BusinessDialog
          bodyClassName="invoiceConfirmModal"
          closeOnBackdrop={false}
          headerAction={(
            <button
              aria-label="关闭保存发票"
              className="iconButton"
              type="button"
              onClick={() => setConfirmModalOpen(false)}
            >
              <X aria-hidden="true" size={16} />
            </button>
          )}
          footer={(
            <div className="invoiceConfirmActions">
              <button className="secondaryButton" type="button" onClick={() => setConfirmModalOpen(false)}>
                取消
              </button>
              <button
                className="primaryButton"
                disabled={storageMutation.blocked || operation === "confirm"}
                title={storageMutation.blocked ? storageMutation.reason : undefined}
                type="button"
                onClick={() => void handleConfirmModal()}
              >
                <FileCheck2 aria-hidden="true" size={16} />
                确认保存
              </button>
            </div>
          )}
          size="medium"
          title="保存发票"
          onCancel={() => setConfirmModalOpen(false)}
        >
            <label className="invoiceConfirmOption">
              <input
                checked={writebackQuantities}
                type="checkbox"
                onChange={(event) => setWritebackQuantities(event.target.checked)}
              />
              <span>
                <strong>回写出货数量和物流指标</strong>
                <small>默认只保存发票。勾选后同步出货数量、外箱、毛重、净重和未启用体积调整时的体积，并处理配货余量。</small>
              </span>
            </label>
            <label className="invoiceConfirmOption">
              <input
                checked={reallocateFreight}
                type="checkbox"
                onChange={(event) => { setReallocateFreight(event.target.checked); if (event.target.checked) setFreightDrafts(buildFreightDrafts(detail, true)); }}
              />
              <span>
                <strong>按当前客户体积重新分配运费</strong>
                <small>可在下方逐个客户调整，合计必须等于总运费。</small>
              </span>
            </label>
            {reallocateFreight ? (
              <div className="invoiceFreightSection">
                <div className="invoiceFreightRows" role="region" aria-label="客户运费分配" tabIndex={0}>
                  {detail.customer_summaries.map((customer) => (
                    <label key={customer.customer_id}>
                      <span>{customer.customer_name} · {displayDecimal(customer.cbm, 6)} CBM</span>
                      <input
                        className="cellInput invoiceNumericInput"
                        inputMode="decimal"
                        value={freightDrafts[customer.customer_id] ?? "0"}
                        onChange={(event) =>
                          setFreightDrafts((current) => ({
                            ...current,
                            [customer.customer_id]: event.target.value,
                          }))
                        }
                      />
                    </label>
                  ))}
                </div>
                <p>
                  运费合计 USD {displayDecimal(Object.values(freightDrafts).reduce((sum, value) => sum + numeric(value), 0), 2)}
                  {" / "}总运费 USD {displayDecimal(detail.batch.total_freight, 2)}
                </p>
              </div>
            ) : null}
        </BusinessDialog>
      ) : null}
    </WorkspacePage>
  );
}

function InvoiceCustomerRows({
  detail,
  fileBlocked,
  fileReason,
  files,
  mutationBlocked,
  mutationReason,
  onDownload,
  onReplacePackingDetail,
  onRetry,
  packingDetailReplaceBlocked = false,
  packingDetailReplaceReason,
  packingDetailUpload = null,
  onRegenerate,
  generationBusy = false,
  onGeneralDocument,
  generalPreparing = false,
}: {
  detail: InvoiceBatchDetail;
  fileBlocked: boolean;
  fileReason?: string;
  files: InvoiceBatchFile[];
  mutationBlocked: boolean;
  mutationReason?: string;
  onDownload: (file: InvoiceBatchFile) => Promise<void>;
  onReplacePackingDetail?: (customerId: string, file: File) => void;
  onRetry: () => void;
  packingDetailReplaceBlocked?: boolean;
  packingDetailReplaceReason?: string;
  packingDetailUpload?: PackingDetailUploadState | null;
  onRegenerate?: (scopeKey: string) => void;
  generationBusy?: boolean;
  onGeneralDocument: (kind: GeneralDocumentKind) => void;
  generalPreparing?: boolean;
}) {
  const fileMap = new Map(files.map((file) => [`${file.scope_key}:${file.output_kind}`, file]));
  const failedFiles = currentInvoiceFileOutputs(files).filter(file => file.status === "生成失败" && file.scope_key !== "general_documents");
  const currentCustomerIds = new Set(detail.customer_summaries.map((customer) => customer.customer_id));
  const previousCustomerIds = [
    ...new Set(
      files
        .map((file) => file.customer_id)
        .filter(
          (customerId): customerId is string =>
            typeof customerId === "string" && customerId.length > 0 && !currentCustomerIds.has(customerId),
        ),
    ),
  ];
  return (
    <div className="invoiceCustomerRows">
      {detail.customer_summaries.map((customer) => (
        <div className="invoiceCustomerRow" key={customer.customer_id}>
          <div>
            <strong>{[...new Set(detail.lines.filter(line => line.customer_id === customer.customer_id).map(line => invoiceOrderLabel(line.order_no, detail.batch.order_display_numbers)).filter(Boolean))].join(" / ") || "—"}</strong>
            <span>{customer.customer_name}</span>
            <span>{displayDecimal(customer.cbm, 6)} CBM</span>
            <span>
              运费 {customer.freight_allocation === null || customer.freight_allocation === undefined
                ? "未分配"
                : `USD ${displayDecimal(customer.freight_allocation, 2)}`}
            </span>
          </div>
          <div className="invoiceFileButtons">
            {customerFileKinds.map((kind) => (
              <InvoiceFileButton
                file={fileMap.get(`${customer.customer_id}:${kind}`)}
                fileBlocked={fileBlocked}
                fileReason={fileReason}
                key={kind}
                kind={kind}
                onDownload={onDownload}
              />
            ))}
            <LegacyInvoiceExcelFiles customerId={customer.customer_id} fileMap={fileMap}
              fileBlocked={fileBlocked} fileReason={fileReason} onDownload={onDownload} />
            {onReplacePackingDetail ? (
              <PackingDetailReplaceButton
                blocked={packingDetailReplaceBlocked}
                blockedReason={packingDetailReplaceReason}
                customerId={customer.customer_id}
                hasFile={Boolean(fileMap.get(`${customer.customer_id}:pd_xlsx`))}
                progress={
                  packingDetailUpload?.customerId === customer.customer_id
                    ? packingDetailUpload.progress
                    : null
                }
                onSelect={onReplacePackingDetail}
              />
            ) : null}
            {onRegenerate ? <InvoiceRegenerateButton scopeKey={customer.customer_id} label={customer.customer_name}
              detail={detail} blocked={mutationBlocked || generationBusy} reason={mutationReason} onRegenerate={onRegenerate} /> : null}
          </div>
        </div>
      ))}
      {previousCustomerIds.map((customerId, index) => (
        <div className="invoiceCustomerRow invoicePreviousCustomerFiles" key={`previous:${customerId}`}>
          <div>
            <strong>上一次版本客户 {index + 1}</strong>
            <span>仅保留旧文件下载</span>
          </div>
          <div className="invoiceFileButtons">
            {customerFileKinds.map((kind) => (
              <InvoiceFileButton
                file={fileMap.get(`${customerId}:${kind}`)}
                fileBlocked={fileBlocked}
                fileReason={fileReason}
                key={kind}
                kind={kind}
                onDownload={onDownload}
              />
            ))}
            <LegacyInvoiceExcelFiles customerId={customerId} fileMap={fileMap}
              fileBlocked={fileBlocked} fileReason={fileReason} onDownload={onDownload} />
          </div>
        </div>
      ))}
      {detail.customer_summaries.length > 0 ? (
        <div className="invoiceCustomerRow invoiceGeneralFiles">
          <div>
            <strong>General 文件</strong>
            <span>整票汇总</span>
          </div>
          <div className="invoiceFileButtons">
            {generalFileKinds.filter(kind => detail.customer_summaries.length > 1 || kind === "general_inv_xlsx" || kind === "general_pi_xlsx").map((kind) => (
              <InvoiceFileButton
                file={fileMap.get(`${kind === "general_inv_xlsx" || kind === "general_pi_xlsx" ? "general_documents" : "general"}:${kind}`)}
                fileBlocked={fileBlocked || ((kind === "general_inv_xlsx" || kind === "general_pi_xlsx") && (mutationBlocked || generalPreparing))}
                fileReason={fileReason || mutationReason}
                key={kind}
                kind={kind}
                onDownload={onDownload}
                onGenerate={kind === "general_inv_xlsx" || kind === "general_pi_xlsx" ? () => onGeneralDocument(kind) : undefined}
              />
            ))}
            {onRegenerate && detail.customer_summaries.length > 1 ? <InvoiceRegenerateButton scopeKey="general" label="General PL"
              detail={detail} blocked={mutationBlocked || generationBusy} reason={mutationReason} onRegenerate={onRegenerate} /> : null}
          </div>
        </div>
      ) : null}
      {failedFiles.length > 0 ? (
        <div className="invoiceFileFailureSummary">
          <span>生成失败：{failedFiles.map((file) => fileLabel(file.output_kind)).join("、")}
            {[...new Set(failedFiles.map(file => file.error_message).filter(Boolean))].map(reason =>
              <span key={reason} className="fieldError"> {reason}</span>)}
          </span>
          <button className="secondaryButton denseTableButton" disabled={mutationBlocked} title={mutationBlocked ? mutationReason : undefined} type="button" onClick={onRetry}>
            重试当前版本
          </button>
        </div>
      ) : null}
    </div>
  );
}

function InvoiceRegenerateButton({ scopeKey, label, detail, blocked, reason, onRegenerate }: {
  scopeKey: string; label: string; detail: InvoiceBatchDetail; blocked: boolean; reason?: string;
  onRegenerate: (scopeKey: string) => void;
}) {
  const unavailable = blocked || Boolean(detail.batch.cancellation_state) || detail.batch.edit_state === "有修改" || !detail.batch.confirmed_version;
  return <button type="button" className="secondaryButton denseTableButton"
    aria-label={`重新生成 ${label}`} disabled={unavailable}
    title={blocked ? reason : detail.batch.edit_state === "有修改" ? "请先打开并保存确认发票" : "仅重新生成本行文件"}
    onClick={() => onRegenerate(scopeKey)}><RefreshCw aria-hidden="true" size={13} />重新生成</button>;
}

function LegacyInvoiceExcelFiles({ customerId, fileMap, fileBlocked, fileReason, onDownload }: {
  customerId: string;
  fileMap: ReadonlyMap<string, InvoiceBatchFile>;
  fileBlocked: boolean;
  fileReason?: string;
  onDownload: (file: InvoiceBatchFile) => Promise<void>;
}) {
  if (fileMap.has(`${customerId}:ci_xlsx`)) return null;
  const legacy = legacyCustomerFileKinds.filter(kind => fileMap.get(`${customerId}:${kind}`)?.status === "已生成");
  if (!legacy.length) return null;
  return (
    <details>
      <summary>旧版 Excel（重新生成可下载 CI）</summary>
      <div className="invoiceFileButtons">
        {legacy.map(kind => <InvoiceFileButton key={kind} kind={kind}
          file={fileMap.get(`${customerId}:${kind}`)} fileBlocked={fileBlocked}
          fileReason={fileReason} onDownload={onDownload} />)}
      </div>
    </details>
  );
}

function PackingDetailReplaceButton({
  blocked,
  blockedReason,
  customerId,
  hasFile,
  onSelect,
  progress,
}: {
  blocked: boolean;
  blockedReason?: string;
  customerId: string;
  hasFile: boolean;
  onSelect: (customerId: string, file: File) => void;
  progress: number | null;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const uploading = progress !== null;
  const label = uploading ? `上传 ${progress}%` : hasFile ? "替换 PD" : "上传 PD";
  return (
    <>
      <button
        aria-label={hasFile ? "替换 Packing Details" : "上传 Packing Details"}
        className="invoiceFileButton"
        disabled={blocked}
        title={blocked ? blockedReason : label}
        type="button"
        onClick={() => inputRef.current?.click()}
      >
        <Upload aria-hidden="true" size={15} />
        <span>{label}</span>
      </button>
      <input
        ref={inputRef}
        accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        disabled={blocked}
        hidden
        type="file"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) {
            onSelect(customerId, file);
          }
        }}
      />
    </>
  );
}

function InvoiceFileButton({
  file,
  fileBlocked,
  fileReason,
  kind,
  onDownload,
  onGenerate,
}: {
  file?: InvoiceBatchFile;
  fileBlocked: boolean;
  fileReason?: string;
  kind: InvoiceOutputKind;
  onDownload: (file: InvoiceBatchFile) => Promise<void>;
  onGenerate?: () => void;
}) {
  const label = fileLabel(kind);
  const isPdf = kind.endsWith("_pdf");
  const placeholder = kind === "pd_xlsx" && file?.is_placeholder !== false;
  const ready = file?.status === "已生成" && !placeholder && !file.stale;
  const iconState = ready && !fileBlocked ? (isPdf ? "pdf" : "xlsx") : "unavailable";
  let title = ready ? `下载 ${label}` : `${label} · ${file?.status || "尚未生成"}`;
  if (file?.status === "生成失败") {
    title = `${label} 生成失败：${file.error_message || "未知原因"}。${onGenerate ? "点击重试" : "请使用「重试当前版本」或目录中的行重新生成"}`;
  } else if (file?.stale) {
    title = onGenerate ? "内容已变化，点击重新生成" : "内容已变化，请重新生成本行文件";
  } else if (onGenerate && !file) {
    title = "点击生成并下载";
  }
  if (placeholder) title = "PD 为预留内容，上传正式文件后可下载";
  return (
    <button
      aria-label={`下载 ${label}`}
      className={`invoiceFileButton${file?.status === "生成失败" ? " invoiceFileButtonFailed" : ""}`}
      disabled={fileBlocked || (onGenerate ? file?.status === "生成中" : !ready)}
      title={fileBlocked ? fileReason : title}
      type="button"
      onClick={() => onGenerate ? onGenerate() : file && void onDownload(file)}
    >
      <span aria-hidden="true" className={`invoiceFileIcon invoiceFileIcon-${iconState}`}>
        {isPdf ? <FileText size={17} /> : <FileSpreadsheet size={17} />}
        {isPdf ? <small>PDF</small> : null}
      </span>
      <span>{label}</span>
      {ready ? <Download aria-hidden="true" size={12} /> : null}
    </button>
  );
}

function InvoiceEditStateBadge({ editState }: { editState: string }) {
  const label = editState === "有修改" ? "有修改，请重新生成" : editState;
  return <span className={`invoiceEditStateBadge ${invoiceRowClass(editState)}`}>{label}</span>;
}

function invoiceRowClass(editState: string | null | undefined): string {
  if (editState === "有修改") {
    return "invoiceDirtyRow";
  }
  if (editState === "待生成") {
    return "invoiceConfirmedRow";
  }
  return "";
}

function refreshProductsStatusMessage(
  refreshedCount: number,
  skippedCount: number,
  skippedMessages: string[],
): string {
  const skippedText = skippedMessages.length ? `：${skippedMessages.join("；")}` : "";
  if (refreshedCount > 0 && skippedCount > 0) {
    return `已刷新 ${refreshedCount} 行，${skippedCount} 行无法刷新${skippedText}`;
  }
  if (refreshedCount > 0) {
    return `已刷新 ${refreshedCount} 行产品资料`;
  }
  if (skippedCount > 0) {
    return `没有可刷新的产品关联${skippedText}`;
  }
  return "产品资料已经是最新";
}

function invoiceGenerationTitle(failed: number, total: number) {
  if (!failed) return "发票文件已生成";
  return failed === total ? "发票文件生成失败" : "发票文件部分生成";
}

function visibleFileVersion(detail: InvoiceBatchDetail): number | null {
  if (detail.batch.edit_state === "有修改" && detail.files.legacy_downloads_allowed) {
    return detail.batch.published_version ?? null;
  }
  if (detail.batch.edit_state === "待生成") {
    return detail.batch.confirmed_version ?? null;
  }
  return detail.batch.published_version ?? detail.batch.confirmed_version ?? null;
}

function draftFromBatch(batch: InvoiceBatch): InvoiceHeaderDraft {
  return {
    departure_date: batch.departure_date ?? "",
    estimated_arrival_date: batch.estimated_arrival_date ?? "",
    release_date: batch.release_date ?? "",
    ...Object.fromEntries(Object.entries(batch.order_fees ?? {}).map(([order, amount]) => [`order_fee:${order}`, amount])),
    ...Object.fromEntries(Object.entries(batch.prepayment_display ?? {}).map(([customer, enabled]) => [`prepayment_display:${customer}`, String(enabled)])),
    ...Object.fromEntries(Object.keys(batch.order_display_numbers ?? {}).map(order => [
      `order_suffix:${order}`, invoiceOrderSuffix(order, batch.order_display_numbers),
    ])),
    invoice_number: batch.invoice_number ?? "",
    invoice_date: batch.invoice_date ?? "",
    carrier: batch.carrier ?? "",
    container_no: batch.container_no ?? "",
    bill_of_lading_no: batch.bill_of_lading_no ?? "",
    consignee: batch.consignee ?? "",
    total_freight: batch.total_freight ?? "",
  };
}

function emptyHeaderDraft(): InvoiceHeaderDraft {
  return {
    departure_date: "",
    estimated_arrival_date: "",
    release_date: "",
    invoice_number: "",
    invoice_date: "",
    carrier: "",
    container_no: "",
    bill_of_lading_no: "",
    consignee: "",
    total_freight: "",
  };
}

function draftFromLine(line: InvoiceLine): InvoiceLineDraft {
  return {
    customer_id: line.customer_id ?? "",
    customer_name: line.customer_name ?? "",
    order_no: line.order_no ?? "",
    product_name: line.product_name ?? "",
    specification: line.specification ?? "",
    packing: line.packing ?? "",
    quantity: line.quantity ?? "",
    unit: line.unit ?? "",
    purchase_unit_price: line.purchase_unit_price ?? "",
    sales_unit_price: line.sales_unit_price ?? "",
    packages: line.packages ?? "",
    gross_weight: line.gross_weight ?? "",
    net_weight: line.net_weight ?? "",
    cbm: line.cbm ?? "",
  };
}

function invoiceLineFieldLabel(field: InvoiceLineField): string {
  return {
    customer_id: "客户",
    customer_name: "客户",
    order_no: "ORDER NO",
    product_name: "产品英文名称",
    specification: "规格",
    packing: "包装",
    quantity: "实际出货数量",
    unit: "单位",
    purchase_unit_price: "采购单价",
    sales_unit_price: "销售单价",
    packages: "外箱数",
    gross_weight: "毛重",
    net_weight: "净重",
    cbm: "体积",
  }[field];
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

function fileLabel(kind: string): string {
  return {
    ci_xlsx: "CI.xlsx",
    inv_xlsx: "INV.xlsx",
    pl_xlsx: "PL.xlsx",
    pd_xlsx: "PD.xlsx",
    customer_combined_pdf: "CI.pdf",
    general_pl_xlsx: "General PL.xlsx",
    general_pl_pdf: "General PL.pdf",
    general_inv_xlsx: "General INV.xlsx",
    general_pi_xlsx: "General PI.xlsx",
  }[kind] ?? kind;
}

function numeric(value: string | number | null | undefined): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function displayDecimal(value: string | number | null | undefined, maximumFractionDigits = 4): string {
  return numeric(value).toLocaleString("zh-CN", {
    maximumFractionDigits,
    minimumFractionDigits: 0,
    useGrouping: false,
  });
}
