"use client";

import { OrderTrace } from "@/components/OrderTrace";
import {
  type PiPriceField,
  piRecordHasModifiedPrices,
  piLinePriceKey,
  normalizedPriceText,
  piLinePriceSuccessNotice,
} from "@/lib/piPriceFeedback";
import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveFailures } from "@/components/page/useAutosaveFailures";

import {
  closestCenter,
  DndContext,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { type ClipboardEvent, type CSSProperties, type FocusEvent, type FormEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { GripVertical, Images, LockKeyhole, Maximize2, RefreshCw, Settings, Trash2, X } from "lucide-react";

import {
  BusinessDialog,
  StorageAwareImage,
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  useFileReadGuard,
  WorkspacePage,
} from "@/components/page";
import { BusinessDataTable } from "@/components/BusinessDataTable";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { SortableBusinessTableRow } from "@/components/SortableBusinessTableRow";
import { createPiSaveTiming } from "@/lib/piSaveTiming";
import { STEP_BLURBS } from "@/lib/uiGlossary";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import { BusinessImageInput, type BusinessImageInputImage } from "./BusinessImageInput";
import {
  PersistentTableColGroup,
  PersistentTableCells,
  ResizableHeaderCell,
  TableColumnWidthToolbar,
  usePersistentBusinessTableColumns,
} from "@/components/PersistentBusinessTable";
import { ProductCatalogGallery } from "@/components/ProductCatalogGallery";
import { ProductMaintenanceModal } from "@/components/ProductMaintenanceModal";
import { DisplayNumberInput } from "@/components/DisplayNumberInput";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";
import { useTableCellHighlight } from "@/components/useTableCellHighlight";
import { formatColumnNumber, tableDensityCssVariables } from "@/lib/displayPreferences";
import {
  businessQueryCache,
  businessQueryKey,
  createAbortableBusinessRequest,
} from "@/lib/businessQueryCache";
import {
  grossMarginPercent,
  numberText,
  recalculatePiLine,
  recalculatePiPastedLine,
} from "@/lib/businessPiCalculations";
import { savePurchaseFromPi } from "@/lib/piPurchase";
import { piLineImageDisplayItems, removePiLineImageSource } from "@/lib/businessPiImages";
import { normalizeBusinessDisplayImageSource, normalizeBusinessImageSource } from "@/lib/businessImageSources";
import {
  applyMuLedgerOrderProfileToPiDraft,
  buildPiDraftFromProduct,
  buildPiLineDraftFromProduct,
  buildPurchaseOrderDraftFromPi,
  enabledPiLines,
  ensurePiLineDraftIds,
  hasGeneratedPiPurchaseLines,
  pendingPiPurchaseLines,
} from "@/lib/businessHandoff";
import type { BusinessPiDraft, BusinessPiLineDraft } from "@/lib/businessHandoff";
import { CustomerIdentityPicker } from "@/components/CustomerIdentityPicker";
import { buyerFields, buyerLabels, mergePiBuyer, type BuyerField } from "@/lib/piBuyer";
import { captureCustomerProfile, type CustomerProfileRead } from "@/lib/customers";
import { fetchMuLedgerOrderProfilePreview, type MuLedgerOrderProfile } from "@/lib/muLedger";
import {
  refreshUsdCnyExchangeRate,
  saveUsdCnyExchangeRate,
  type UsdCnyExchangeRate,
} from "@/lib/exchangeRates";
import type { ProductCatalogEntry } from "@/lib/products";
import {
  fetchProductBusinessDefaultsUpdate,
  fetchProductMaintenanceDetail,
} from "@/lib/products";
import { selectedPiProductDefaults } from "@/lib/piProductDefaults";
import { uploadDurableFile } from "@/lib/durableFileUpload";
import { translateUnitToEnglishSeed } from "@/lib/businessUnits";
import { writebackHint } from "@/lib/businessFieldAuthority";
import { changedFactKeys } from "@/lib/piLineFactDiff";
import { applyGridPaste, parseGridClipboardText } from "@/lib/gridClipboard";
import { formatMissingPiItemNoMessage, resolvePiLinesItemNos } from "@/lib/piItemNoValidation";
import type {
  BusinessPiProductImage,
  BusinessPiProductImageGroup,
  PiRecordCursorPage,
  PiRecordDetail,
  PiRecordSaveResult,
  PiRecordSummary,
  RealFlowFile,
  PiGenerationTask,
} from "@/lib/realFlow";
import {
  currentPiFile,
  downloadGeneratedFile,
  fetchPiLinePriceUpdate,
  fetchPiLineProductSourceRefresh,
  fetchPiRecordDirectoryFieldsUpdate,
  fetchPiRecordDelete,
  fetchPiRecordDetail,
  fetchPiRecordPage,
  fetchPiRecordFile,
  fetchPiRecordSave,
  fetchPiRecordPatch,
  fetchRecentPiProductImages,
  fetchRealFlowPiGenerate,
  fetchLatestPiGenerationTask,
  fetchPiGenerationTask,
  generatedFileDataUrl,
  hasDurableFileIdentity,
  PI_DELETED_PRODUCT_MESSAGE,
  resolveRealFlowApiBaseUrl,
} from "@/lib/realFlow";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { filterBusinessRows, toggleStatusSelection } from "@/lib/businessListFilters";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { createSerialMutationQueue } from "@/lib/autosaveScheduler";
import { reconcileRecoveryPatch } from "@/lib/editorRecovery";
import { createPiImageEditLog, createPiPriceEditLog } from "@/lib/piImageEdits";
import { createPiSaveSession } from "@/lib/piDeltaSave";
import { createLatestSaveQueue } from "@/lib/latestSaveQueue";
import {
  piImageUploadNoticeId,
  piImageUploadNoticeView,
  type PiImageUploadNoticePhase,
} from "@/lib/piImageUploadNotice";
import { togglePiLargeImageMode } from "@/lib/piLargeImageLayout";
import {
  piLineSortableIds,
  reorderPiLinesWithinLockBoundaries,
  restorePiLineOrderById,
  updatePiLineById,
} from "@/lib/piLineOrdering";
import {
  activePiLineSequence,
  formatPiDiscountAmount,
  formatPiStickySummary,
  piDiscountValidationError,
  summarizePiLines,
} from "@/lib/piEditorPresentation";

const defaultApiBaseUrl = resolveRealFlowApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
const PI_DIRECTORY_PAGE_SIZE = 50;

const piDirectoryColumns: BusinessTableColumn[] = [
  { key: "orderNo", label: "ORDER NO", width: 130, minWidth: 90, maxWidth: 220 },
  { key: "purchaseContractNo", label: "采购合同号", width: 150, minWidth: 110, maxWidth: 240 },
  { key: "totalAmount", label: "总金额", width: 90, minWidth: 70, maxWidth: 140 },
  { key: "totalVolume", label: "总体积", width: 90, minWidth: 70, maxWidth: 140 },
  { key: "createdAt", label: "创建时间", width: 150, minWidth: 120, maxWidth: 200 },
  { key: "status", label: "当前状态", width: 150, minWidth: 110, maxWidth: 220 },
  { key: "actions", label: "操作", width: 130, minWidth: 110, maxWidth: 180 },
  { key: "remark", label: "备注", width: 180, minWidth: 120, maxWidth: 320 },
];

const piLineColumns: BusinessTableColumn[] = [
  { key: "syncToProduct", label: "选择", width: 34, minWidth: 30, maxWidth: 42 },
  { key: "seq", label: "序号", width: 38, minWidth: 34, maxWidth: 54 },
  { key: "englishName", label: "英文品名", width: 96, minWidth: 70 },
  { key: "specification", label: "规格", width: 84, minWidth: 58 },
  { key: "englishPacking", label: "英文包装", width: 92, minWidth: 62 },
  { key: "images", label: "产品图片", width: 86, minWidth: 72, maxWidth: 150 },
  { key: "colorDetail", label: "颜色明细", width: 124, minWidth: 72 },
  { key: "quantity", label: "下单数量", width: 64, minWidth: 48, maxWidth: 90 },
  { key: "unit", label: "单位", width: 42, minWidth: 34, maxWidth: 64 },
  { key: "unitPrice", label: "单价", width: 58, minWidth: 42, maxWidth: 88 },
  { key: "purchaseUnitPrice", label: "采购单价", width: 58, minWidth: 42, maxWidth: 88 },
  { key: "margin", label: "毛利率", width: 54, minWidth: 44, maxWidth: 76 },
  { key: "amount", label: "总价", width: 72, minWidth: 54, maxWidth: 100 },
  { key: "packages", label: "外箱数", width: 44, minWidth: 38, maxWidth: 70 },
  { key: "outerCapacity", label: "外箱装量", width: 48, minWidth: 40, maxWidth: 76 },
  { key: "dimensions", label: "箱规", width: 82, minWidth: 62, maxWidth: 130 },
  { key: "outerVolume", label: "单箱体积", width: 50, minWidth: 40, maxWidth: 76 },
  { key: "outerGrossWeight", label: "单箱毛重", width: 50, minWidth: 40, maxWidth: 76 },
  { key: "outerNetWeight", label: "单箱净重", width: 50, minWidth: 40, maxWidth: 76 },
  { key: "volume", label: "体积", width: 48, minWidth: 38, maxWidth: 74 },
  { key: "grossWeight", label: "毛重", width: 48, minWidth: 38, maxWidth: 74 },
  { key: "netWeight", label: "净重", width: 48, minWidth: 38, maxWidth: 74 },
  { key: "moqRemark", label: "MOQ/备注", width: 70, minWidth: 50 },
  { key: "itemNo", label: "货号", width: 86, minWidth: 64, maxWidth: 150 },
  { key: "actions", label: "操作", width: 108, minWidth: 98, maxWidth: 126 },
];

const piPasteColumnFieldMap: Partial<Record<string, keyof BusinessPiLineDraft>> = {
  englishName: "productName",
  specification: "specification",
  englishPacking: "englishPacking",
  colorDetail: "colorDetail",
  quantity: "quantity",
  unit: "unit",
  unitPrice: "unitPrice",
  purchaseUnitPrice: "purchaseUnitPrice",
  packages: "packages",
  outerCapacity: "outerCapacity",
  dimensions: "cartonDimensions",
  outerVolume: "outerVolume",
  outerGrossWeight: "outerGrossWeight",
  outerNetWeight: "outerNetWeight",
  volume: "volume",
  grossWeight: "grossWeight",
  netWeight: "netWeight",
  moqRemark: "moqRemark",
};

// The field map is declared in the existing calculation order.
const piPasteRecalculationOrder = Object.values(piPasteColumnFieldMap).filter(field => field !== undefined);
const piPasteFieldSet = new Set<keyof BusinessPiLineDraft>(piPasteRecalculationOrder);
const piPriceFieldSet = new Set<keyof BusinessPiLineDraft>(["unitPrice", "purchaseUnitPrice"]);

function isPiPasteFieldKey(fieldKey: string): fieldKey is keyof BusinessPiLineDraft {
  return piPasteFieldSet.has(fieldKey as keyof BusinessPiLineDraft);
}

function isPiPriceField(fieldKey: keyof BusinessPiLineDraft): fieldKey is PiPriceField {
  return piPriceFieldSet.has(fieldKey);
}

function piGridInputAttrs(rowIndex: number, fieldKey: keyof BusinessPiLineDraft) {
  return {
    "data-pi-draft-input": "true",
    "data-grid-field": fieldKey,
    "data-grid-row": rowIndex,
  };
}

function mergeResolvedPurchaseLines(
  allLines: BusinessPiLineDraft[],
  resolvedLines: BusinessPiLineDraft[],
): BusinessPiLineDraft[] {
  const resolvedByLineId = new Map(
    resolvedLines
      .map((line) => [line.lineId?.trim() ?? "", line] as const)
      .filter(([lineId]) => Boolean(lineId)),
  );
  return allLines.map((line) => resolvedByLineId.get(line.lineId?.trim() ?? "") ?? line);
}

type BusinessPiConsoleProps = {
  initialDraft?: BusinessPiDraft | null;
  initialPiId?: string | null;
  onPiDraftReady?: (draft: BusinessPiDraft) => void;
  onGoToPurchaseOrder?: (piId: string) => void | Promise<boolean>;
  onPiOpenChange?: (piId: string | null) => void;
};

type RecentImagePickerState = {
  lineId: string;
  productId: string;
  itemNo: string;
  productName: string;
  customerId: string;
  ledgerCustomerId: string;
  sameCustomer: boolean;
  groups: BusinessPiProductImageGroup[];
  page: number;
  pageSize: number;
  hasMore: boolean;
  totalPiCount: number;
  loading: boolean;
  loaded: boolean;
  error: string | null;
};

type RecentImageSelection = {
  path: string;
  url: string;
};

type PendingPiImageUpload = {
  error: string | null;
  file: File;
  lineId: string;
  localUrl: string;
  productId: string;
  progress: number;
  state: "queued" | "saving" | "preparing" | "uploading" | "processing" | "recovering" | "failed" | "uploaded";
  storagePath: string | null;
  uploadId: string;
};

type PiImageUploadFailure = {
  fileName: string;
  reason: string;
  uploadId: string;
};

type PiDirectoryFieldDraft = {
  purchaseContractNo: string;
  remark: string;
};

type PiDirectoryBackendSearch = {
  query: string;
  statuses: string[];
};

type PiSaveRequest = {
  keepStatusIfUnchanged?: boolean;
  imageRevision: number;
  priceRevision: number;
  queuedAt: number;
  draft: BusinessPiDraft;
  editorEpoch: number;
  revision: number;
  silent: boolean;
  status: string;
};

function pendingPiImageTasks(tasksByLine: Map<string, PendingPiImageUpload[]>): PendingPiImageUpload[] {
  return Array.from(tasksByLine.values()).flat();
}

function failedPiImageTasks(tasksByLine: Map<string, PendingPiImageUpload[]>): PendingPiImageUpload[] {
  return pendingPiImageTasks(tasksByLine).filter((task) => task.state === "failed");
}

function hasBlockingPiImageTasks(tasksByLine: Map<string, PendingPiImageUpload[]>): boolean {
  return pendingPiImageTasks(tasksByLine).some((task) => task.state !== "uploaded");
}

function piDirectoryDraftMap(records: PiRecordSummary[]): Record<string, PiDirectoryFieldDraft> {
  return Object.fromEntries(
    records.map((record) => [
      record.pi_id,
      {
        purchaseContractNo: record.purchase_contract_no ?? "",
        remark: record.remark ?? "",
      },
    ]),
  );
}

function invalidatePiQueries(piId: string) {
  businessQueryCache.invalidate(["pi", "records"]);
  businessQueryCache.invalidate(["pi", "summary"]);
  businessQueryCache.invalidate(["pi", "identity"]);
  businessQueryCache.invalidate(["pi", "detail", piId]);
}

export function BusinessPiConsole({
  initialDraft,
  initialPiId,
  onPiDraftReady,
  onGoToPurchaseOrder,
  onPiOpenChange,
}: BusinessPiConsoleProps) {
  const { listState, scrollContainerRef, setListState } = useBusinessScreenState("pi", "pi-record-directory");
  const initialBackendSearch = listState.query || listState.statuses.length
    ? { query: listState.query, statuses: [...listState.statuses].sort() }
    : null;
  const fallbackDraft = useMemo(
    () =>
      initialDraft ??
      buildPiDraftFromProduct({
        productId: "",
        itemNo: "",
        productName: "",
        chineseName: "",
        productType: "",
      }),
    [initialDraft],
  );
  const editorDraftRef = useRef(fallbackDraft);
  const displayPreferences = useDisplayPreferences();
  const piLinePresentationStyle = tableDensityCssVariables(displayPreferences, undefined, "pi-lines") as CSSProperties;
  const money = (value: number) =>
    formatColumnNumber(Number.isFinite(value) ? value : 0, displayPreferences, "pi-line", "amount");
  const formatPiNumber = (fieldKey: string, value: number) =>
    formatColumnNumber(Number.isFinite(value) ? value : 0, displayPreferences, "pi-line", fieldKey);
  const [apiBaseUrl] = useState(defaultApiBaseUrl);
  const [piRecords, setPiRecords] = useState<PiRecordSummary[]>([]);
  const [piRecordPageIndex, setPiRecordPageIndex] = useState(Math.max(0, listState.page - 1));
  const [piRecordPageCursors, setPiRecordPageCursors] = useState<Array<string | null>>([null]);
  const [piRecordNextCursor, setPiRecordNextCursor] = useState<string | null>(null);
  const [piRecordHasMore, setPiRecordHasMore] = useState(false);
  const [piRecordTotal, setPiRecordTotal] = useState(0);
  const [piRecordStatusCounts, setPiRecordStatusCounts] = useState<Record<string, number>>({});
  const [listQuery, setListQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [backendSearch, setBackendSearch] = useState<PiDirectoryBackendSearch | null>(initialBackendSearch);
  const [piDirectoryDrafts, setPiDirectoryDrafts] = useState<Record<string, PiDirectoryFieldDraft>>({});
  const [selectedPiId, setSelectedPiId] = useState("");
  const [autoSaveStatus, setAutoSaveStatus] = useState("有修改，等待自动保存");
  const [recordListLoading, setRecordListLoading] = useState(false);
  const [recordListError, setRecordListError] = useState("");
  const [markSyncMessage, setMarkSyncMessage] = useState(fallbackDraft.markSyncMessage);
  const [recordDetailLoading, setRecordDetailLoading] = useState(false);
  const [selectedCatalogProducts, setSelectedCatalogProducts] = useState<ProductCatalogEntry[]>([]);
  const [piId, setPiId] = useState(fallbackDraft.piId);
  const [orderNo, setOrderNo] = useState(fallbackDraft.orderNo);
  const [customerId, setCustomerId] = useState(fallbackDraft.customerId);
  const [customerMergeKey, setCustomerMergeKey] = useState(fallbackDraft.customerMergeKey ?? "");
  const [muledgerCustomerId, setMuLedgerCustomerId] = useState(
    fallbackDraft.muledgerCustomerId ?? "",
  );
  const [customerPickerOpen, setCustomerPickerOpen] = useState(false);
  const [customerMatchFallback, setCustomerMatchFallback] = useState(false);
  const [customerOrderRebind, setCustomerOrderRebind] = useState<{
    profile: MuLedgerOrderProfile; piId: string; orderNo: string; epoch: number;
  } | null>(null);
  const [reviewBuyer, setReviewBuyer] = useState(false);
  const [customerRead, setCustomerRead] = useState<CustomerProfileRead | undefined>(fallbackDraft.customerRead);
  const [customerName, setCustomerName] = useState(fallbackDraft.customerName);
  const [customerAddress, setCustomerAddress] = useState(fallbackDraft.customerAddress);
  const [customerPhone, setCustomerPhone] = useState(fallbackDraft.customerPhone);
  const [consignee, setConsignee] = useState(fallbackDraft.consignee);
  const [mark, setMark] = useState(fallbackDraft.mark);
  const [tradeTerms, setTradeTerms] = useState(fallbackDraft.tradeTerms);
  const [paymentTerms, setPaymentTerms] = useState(fallbackDraft.paymentTerms);
  const [deliveryDate, setDeliveryDate] = useState(fallbackDraft.deliveryDate);
  const [discountAmount, setDiscountAmount] = useState(fallbackDraft.discountAmount ?? "0");
  const [detailRemark, setDetailRemark] = useState(fallbackDraft.detailRemark ?? "");
  const [discountError, setDiscountError] = useState<string | null>(() =>
    piDiscountValidationError(fallbackDraft.items ?? [], fallbackDraft.discountAmount ?? "0"),
  );
  const [priceModifiedAfterHandoff, setPriceModifiedAfterHandoff] = useState(false);
  const [savingPiLinePriceKey, setSavingPiLinePriceKey] = useState("");
  const [lines, setLines] = useState<BusinessPiLineDraft[]>(() => ensurePiLineDraftIds(fallbackDraft.items ?? []));
  const [recentImagePicker, setRecentImagePicker] = useState<RecentImagePickerState | null>(null);
  const [selectedRecentImages, setSelectedRecentImages] = useState<Map<string, RecentImageSelection>>(
    () => new Map<string, RecentImageSelection>(),
  );
  const [recentImageCollapsedPiIds, setRecentImageCollapsedPiIds] = useState<Set<string>>(() => new Set<string>());
  const [recentImagePreview, setRecentImagePreview] = useState<RecentImageSelection | null>(null);
  const [pendingPiImageUploads, setPendingPiImageUploads] = useState<Map<string, PendingPiImageUpload[]>>(
    () => new Map<string, PendingPiImageUpload[]>(),
  );
  const [refreshingProductLineId, setRefreshingProductLineId] = useState("");
  const [maintenanceProductId, setMaintenanceProductId] = useState("");
  const [activePiLineId, setActivePiLineId] = useState("");
  const [lineOrderSaving, setLineOrderSaving] = useState(false);
  const [piPdfMeta, setPiPdfMeta] = useState<RealFlowFile | null>(null);
  const [piXlsxMeta, setPiXlsxMeta] = useState<RealFlowFile | null>(null);
  const [generatedFilesStale, setGeneratedFilesStale] = useState(false);
  const [piPdfPreviewOpen, setPiPdfPreviewOpen] = useState(false);
  const [piPdfPreviewFile, setPiPdfPreviewFile] = useState<RealFlowFile | null>(null);
  const [piPdfPreviewLoading, setPiPdfPreviewLoading] = useState(false);
  const [piPdfPreviewError, setPiPdfPreviewError] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const { requestLeave } = useBusinessLeaveProtection();
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const storageFile = useFileReadGuard();
  const [loading, setLoading] = useState(false);
  const [piGeneration, setPiGeneration] = useState<{ piId: string; task: PiGenerationTask } | null>(null);
  const [generationProblem, setGenerationProblem] = useState("");
  const [generationRetrying, setGenerationRetrying] = useState(false);
  const generationNoticeId = `pi-generation:${piId}`;
  const [generationRefresh, setGenerationRefresh] = useState(0);
  const piGenerationPending = piGeneration?.piId === piId && ["queued", "running"].includes(piGeneration.task.status);
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [ledgerMessage, setLedgerMessage] = useState("");
  const [exchangeRate, setExchangeRate] = useState("");
  const [exchangeStatus, setExchangeStatus] = useState("正在读取今日美元/人民币结汇汇率");
  const [savingExchangeRate, setSavingExchangeRate] = useState(false);

  const piLineTable = usePersistentBusinessTableColumns("pi-lines", piLineColumns);
  const piHighlightRef = useTableCellHighlight(true);
  const piLineSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const sortablePiLineIds = useMemo(() => piLineSortableIds(lines), [lines]);
  const lineOrderConflictLocked = Boolean(activePiLineId) || lineOrderSaving;
  const hasGeneratedPurchaseLines = hasGeneratedPiPurchaseLines(lines);
  const pendingPurchaseLines = pendingPiPurchaseLines(lines);
  const piImageUploadsBlocking = Array.from(pendingPiImageUploads.values()).some((tasks) =>
    tasks.some((task) => task.state !== "uploaded"),
  );
  // Completed local previews own only Blob URLs, independently of upload jobs.
  const [piImagePreviews, setPiImagePreviews] = useState<Map<string, { lineId: string; localUrl: string }>>(() => new Map());
  const piImagePreviewsRef = useRef(piImagePreviews);
  function updatePiImagePreviews(next: typeof piImagePreviews) {
    piImagePreviewsRef.current = next;
    setPiImagePreviews(next);
  }
  function releasePiImagePreviews(lineId?: string, storagePath?: string) {
    const next = new Map(piImagePreviewsRef.current);
    for (const [key, preview] of next) {
      if ((lineId === undefined || preview.lineId === lineId) && (storagePath === undefined || key === `${lineId}:${storagePath}`)) {
        URL.revokeObjectURL(preview.localUrl);
        next.delete(key);
      }
    }
    updatePiImagePreviews(next);
  }
  const [saveRequestVersion, setSaveRequestVersion] = useState(0);
  const editRevisionRef = useRef(0);
  const persistedRevisionRef = useRef(0);
  const enqueuedRevisionRef = useRef(0);
  const editorEpochRef = useRef(0);
  const purchaseTransferRef = useRef(false);
  const [syncingProducts, setSyncingProducts] = useState(false);
  const [transferringPurchase, setTransferringPurchase] = useState(false);
  const latestCustomerDraftRef = useRef<BusinessPiDraft>(fallbackDraft);
  const customerMatchRunningRef = useRef(false);
  const customerMatchRequestIdsRef = useRef(new Map<string, string>());
  const piPdfStoragePathRef = useRef("");
  const piPdfPrefetchRef = useRef<{ path: string; promise: Promise<RealFlowFile> } | null>(null);
  const piSaveSessionRef = useRef(createPiSaveSession());
  const piWriteQueueRef = useRef(createSerialMutationQueue());
  const piImageEditsRef = useRef(createPiImageEditLog());
  const piPriceEditsRef = useRef(createPiPriceEditLog());
  const persistedPiLineIdsRef = useRef(new Set<string>());
  const saveQueueRef = useRef<ReturnType<typeof createLatestSaveQueue<PiSaveRequest, PiRecordSaveResult>> | null>(null);
  const pendingPiImageUploadsRef = useRef(pendingPiImageUploads);
  const piImageUploadControllersRef = useRef<Map<string, AbortController>>(new Map());
  const piImageUploadPromisesRef = useRef<Map<string, Promise<void>>>(new Map());
  const cancelledPiImageUploadIdsRef = useRef<Set<string>>(new Set());
  const initialPiImageSaveRef = useRef<{ editorEpoch: number; promise: Promise<string> } | null>(null);
  const persistedPiIdRef = useRef("");
  const persistedPiUpdatedAtRef = useRef("");
  const linesRef = useRef(lines);
  const piRecordLoadRunRef = useRef(0);
  const restoredPiIdRef = useRef("");
  const lineOrderOperationRef = useRef(0);
  const recentImageRequestRef = useRef(0);
  const deferredSaveAfterLineOrderRef = useRef(false);
  const [piDraftSaving, setPiDraftSaving] = useState(false);
  const piSaveFailures = useAutosaveFailures();
  const piDirectorySaveFailures = useAutosaveFailures();
  const [piDirectorySaving, setPiDirectorySaving] = useState(0);
  const piDirectoryPendingRef = useRef(new Map<string, { base: PiDirectoryFieldDraft; patch: Partial<PiDirectoryFieldDraft> }>());
  const piDirectoryActiveRef = useRef(new Map<string, Promise<void>>());
  const piLinePriceActiveRef = useRef(new Map<string, Promise<void>>());
  const piLinePriceBaselineRef = useRef<Map<string, string>>(new Map());
  const piLinePriceSavePromisesRef = useRef<Set<Promise<void>>>(new Set());
  pendingPiImageUploadsRef.current = pendingPiImageUploads;
  linesRef.current = lines;
  const piAutosave = useAutosaveScheduler(async key => {
    if (key.startsWith("directory:")) { await flushPiDirectorySave(key.slice(10)); return; }
    if (key.startsWith("price:")) {
      const [lineId, field] = JSON.parse(key.slice(6)) as [string, PiPriceField];
      await handlePiLinePriceBlur(lineId, field); return;
    }
    if (!selectedPiId || lineOrderSaving) return;
    if (editRevisionRef.current > enqueuedRevisionRef.current) await saveCurrentPiDraft("编辑中", { silent: true });
  }, caught => setError(userFacingErrorMessage(caught, { action: "自动保存 PI" })));
  if (!saveQueueRef.current) {
    saveQueueRef.current = createLatestSaveQueue(async (request: PiSaveRequest) => piWriteQueueRef.current.run(async () => {
      if (request.editorEpoch !== editorEpochRef.current) throw new Error("PI 已切换，已取消旧草稿保存");
      request = { ...request, draft: { ...request.draft, items: piPriceEditsRef.current.apply(piImageEditsRef.current.apply(request.draft.items ?? [], request.imageRevision), request.priceRevision) } };
      setPiDraftSaving(true);
      setAutoSaveStatus("正在保存");
      const timing = createPiSaveTiming({ apiBaseUrl, queuedAt: request.queuedAt,
        lineCount: request.draft.items?.length ?? 0,
        imageCount: (request.draft.items ?? []).reduce((count, row) => count + (row.photos?.length ?? 0), 0) });
      try {
        const saveRequest = () => piSaveSessionRef.current.save({
          keepStatusIfUnchanged: request.keepStatusIfUnchanged,
          draft: request.draft, status: request.status, expectedVersion: persistedPiUpdatedAtRef.current || "new",
          read: () => fetchPiRecordDetail({ apiBaseUrl, piId: request.draft.piId! }),
          full: version => fetchPiRecordSave({ apiBaseUrl, draft: request.draft, status: request.status, timing, expectedSourceUpdatedAt: version }),
          patch: (delta, version) => fetchPiRecordPatch({ apiBaseUrl, piId: request.draft.piId!, delta, status: request.status, timing, expectedSourceUpdatedAt: version }),
        });
        const saved = request.silent
          ? await saveRequest()
          : await businessNotice.run(
              {
                pending: {
                  title: `正在保存 PI ${request.draft.orderNo || ""}`.trim(),
                  operation: {
                    action: "pi.save",
                    objectType: "pi",
                    objectId: request.draft.piId,
                    actorAccountId: "admin-1",
                  },
                },
                success: { title: `PI ${request.draft.orderNo || ""} 已保存`.trim() },
                failure: (caught) => ({
                  title: "PI 保存失败",
                  summary: userFacingErrorMessage(caught, { action: "保存 PI" }),
                }),
              },
              saveRequest,
            );
        invalidatePiQueries(saved.pi_id);
        if (request.editorEpoch === editorEpochRef.current) {
          piSaveFailures.report("draft", false);
          persistedPiIdRef.current = saved.pi_id;
          persistedPiUpdatedAtRef.current = saved.updated_at;
          persistedPiLineIdsRef.current = new Set(("pi" in saved ? apiPiToDraft(saved.pi, saved.pi_id).items ?? [] : request.draft.items ?? []).flatMap(line => line.lineId ? [line.lineId] : []));
          persistedRevisionRef.current = Math.max(persistedRevisionRef.current, request.revision);
          setSelectedPiId(saved.pi_id);
          onPiOpenChange?.(saved.pi_id);
          setPiId(saved.pi_id);
          setGeneratedFilesStale(saved.generated_files_stale);
          setPriceModifiedAfterHandoff(piRecordHasModifiedPrices(saved));
          if (persistedRevisionRef.current >= editRevisionRef.current) {
            setAutoSaveStatus(`已保存 ${formatBusinessDateTime(saved.updated_at)}`);
          } else {
            setAutoSaveStatus("有修改，等待自动保存");
          }
        }
        timing.finish("success");
        return saved;
      } catch (caught) {
        timing.finish("failure");
        if (request.editorEpoch === editorEpochRef.current) {
          piSaveFailures.report("draft", true);
          if (enqueuedRevisionRef.current <= request.revision) {
            enqueuedRevisionRef.current = persistedRevisionRef.current;
          }
          setAutoSaveStatus("保存失败，修改或点击保存重试");
          setError(userFacingErrorMessage(caught, { action: "保存 PI" }));
        }
        throw caught;
      } finally { setPiDraftSaving(false); }
    }));
  }

  useBusinessLeaveParticipant({
    id: "pi-directory", label: "PI 目录",
    isDirty: () => piDirectoryPendingRef.current.size > 0,
    isSaving: () => piDirectoryActiveRef.current.size > 0,
    save: async () => {
      await Promise.all([...piDirectoryPendingRef.current.keys()].map(flushPiDirectorySave));
      if (piDirectoryPendingRef.current.size) throw new Error("PI 目录仍有修改未保存");
    },
  });
  useBusinessLeaveParticipant(selectedPiId ? {
    id: "pi-editor",
    label: orderNo.trim() ? `PI ${orderNo.trim()}` : "当前 PI",
    isDirty: () =>
      editRevisionRef.current > persistedRevisionRef.current
      || piLinePriceBaselineRef.current.size > 0
      || hasBlockingPiImageTasks(pendingPiImageUploadsRef.current),
    isSaving: () =>
      (saveQueueRef.current?.hasPending() ?? false)
      || piLinePriceSavePromisesRef.current.size > 0
      || piImageUploadPromisesRef.current.size > 0,
    save: flushPiBeforeLeave,
  } : null);

  useEditorRecovery({
    id: selectedPiId ? `pi:${selectedPiId}` : null,
    ready: Boolean(selectedPiId) && !recordDetailLoading,
    label: `PI ${orderNo}`,
    dirty: () => editRevisionRef.current > persistedRevisionRef.current || piLinePriceBaselineRef.current.size > 0,
    capture: () => ({ draft: currentDraft(), updatedAt: persistedPiUpdatedAtRef.current, prices: [...piLinePriceBaselineRef.current] }),
    restore: value => {
      if (value.updatedAt !== persistedPiUpdatedAtRef.current) throw new Error("PI 已在服务器更新，整单恢复需要核对");
      applyDraftToForm(value.draft);
      for (const [key, baseline] of value.prices ?? []) piLinePriceBaselineRef.current.set(key, baseline);
      for (const line of linesRef.current) for (const field of ["unitPrice", "purchaseUnitPrice"] as const) {
        if (line.lineId && piLinePriceBaselineRef.current.has(piLinePriceKey(line.lineId, field))) {
          piAutosave.schedule(`price:${JSON.stringify([line.lineId, field])}`);
        }
      }
      markPiDraftDirty({ saveImmediately: true });
    },
  });

  function ensurePiMutationAllowed(): boolean {
    return storageMutation.ensureWritable();
  }

  function ensurePiFileMutationAllowed(): boolean {
    return fileMutation.ensureWritable();
  }
  const selectedRecentImageList = useMemo(() => Array.from(selectedRecentImages.values()), [selectedRecentImages]);
  const recentImagePageCount = useMemo(() => {
    const pageSize = recentImagePicker?.pageSize || 10;
    return Math.max(1, Math.ceil((recentImagePicker?.totalPiCount ?? 0) / pageSize));
  }, [recentImagePicker?.pageSize, recentImagePicker?.totalPiCount]);
  const recentImageAlreadyAddedSources = useMemo(() => {
    const sources = new Set<string>();
    const line = recentImagePicker
      ? lines.find((candidate) => candidate.lineId === recentImagePicker.lineId)
      : undefined;
    for (const source of uniqueTextList(line?.photos ?? [])) {
      sources.add(source);
      const normalizedSource = normalizeBusinessImageSource(source, apiBaseUrl);
      if (normalizedSource) {
        sources.add(normalizedSource);
      }
      const displaySource = normalizeBusinessDisplayImageSource(source, apiBaseUrl);
      if (displaySource) {
        sources.add(displaySource);
      }
    }
    return sources;
  }, [apiBaseUrl, lines, recentImagePicker]);

  useEffect(() => {
    void restorePiDirectoryState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl]);

  useEffect(() => {
    return () => {
      for (const tasks of pendingPiImageUploadsRef.current.values()) {
        for (const task of tasks) {
          cancelledPiImageUploadIdsRef.current.add(task.uploadId);
          URL.revokeObjectURL(task.localUrl);
        }
      }
      for (const controller of piImageUploadControllersRef.current.values()) {
        controller.abort();
      }
      piImageUploadControllersRef.current.clear();
      piImageUploadPromisesRef.current.clear();
      pendingPiImageUploadsRef.current = new Map();
      for (const preview of piImagePreviewsRef.current.values()) URL.revokeObjectURL(preview.localUrl);
      piImagePreviewsRef.current.clear();
    };
  }, []);

  useEffect(() => {
    const restoredPiId = initialPiId?.trim() ?? "";
    if (!restoredPiId) {
      restoredPiIdRef.current = "";
      return;
    }
    if (restoredPiIdRef.current === restoredPiId || selectedPiId === restoredPiId) {
      return;
    }
    if (piImageUploadsBlocking) {
      setStatus("图片上传或 PI 关联尚未完成，完成后再切换 PI");
      return;
    }
    restoredPiIdRef.current = restoredPiId;
    void openPiRecord(restoredPiId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPiId, piImageUploadsBlocking]);

  async function loadPiRecords(options?: {
    nextPageIndex?: number;
    nextCursor?: string | null;
    resetCursorHistory?: boolean;
    backendSearch?: PiDirectoryBackendSearch | null;
  }): Promise<PiRecordCursorPage | null> {
    const runId = piRecordLoadRunRef.current + 1;
    piRecordLoadRunRef.current = runId;
    const isStale = () => runId !== piRecordLoadRunRef.current;
    const targetPageIndex = options?.nextPageIndex ?? piRecordPageIndex;
    const targetCursor =
      options && "nextCursor" in options
        ? options.nextCursor ?? null
        : piRecordPageCursors[targetPageIndex] ?? null;
    const activeBackendSearch = options && "backendSearch" in options ? options.backendSearch : backendSearch;
    const activeStatuses = [...(activeBackendSearch?.statuses ?? [])].sort();
    const pageCacheKey = businessQueryKey([
      "pi",
      "records",
      apiBaseUrl,
      PI_DIRECTORY_PAGE_SIZE,
      targetCursor,
      activeBackendSearch?.query ?? "",
      activeStatuses.join("\n"),
    ]);
    setRecordListLoading(true);
    try {
      const cachedPage = businessQueryCache.get<PiRecordCursorPage>(pageCacheKey);
      const output =
        cachedPage ??
        (await createAbortableBusinessRequest(
          businessQueryKey(["pi", "record-page-request"]),
          (signal) =>
            fetchPiRecordPage({
              apiBaseUrl,
              limit: PI_DIRECTORY_PAGE_SIZE,
              cursor: targetCursor,
              query: activeBackendSearch?.query,
              statuses: activeStatuses,
              signal,
            }),
        ));
      if (isStale()) {
        return null;
      }
      if (!cachedPage) {
        businessQueryCache.set(pageCacheKey, output);
      }
      setRecordListError("");
      setPiRecords(output.items);
      setPiDirectoryDrafts(current => ({ ...current, ...Object.fromEntries(output.items.map(record => [record.pi_id, {
        ...piDirectoryDraftMap([record])[record.pi_id], ...piDirectoryPendingRef.current.get(record.pi_id)?.patch,
      }])) }));
      setPiRecordPageIndex(targetPageIndex);
      setPiRecordNextCursor(output.nextCursor);
      setPiRecordHasMore(output.hasMore);
      setPiRecordTotal(output.summary.total);
      if (!activeBackendSearch) {
        setPiRecordStatusCounts(output.summary.status_counts);
      }
      setPiRecordPageCursors((current) => {
        const next = options?.resetCursorHistory ? [null] : [...current];
        next[targetPageIndex] = targetCursor;
        return next.slice(0, targetPageIndex + 1);
      });
      return output;
    } catch (caught) {
      if (isStale()) return null;
      setRecordListError(userFacingErrorMessage(caught, { action: "读取 PI 目录" }));
      return null;
    } finally {
      if (!isStale()) {
        setRecordListLoading(false);
      }
    }
  }

  async function restorePiDirectoryState() {
    const targetPage = Math.max(1, listState.page);
    let nextCursor: string | null = null;
    let reachedPage = 0;
    for (let pageIndex = 0; pageIndex < targetPage; pageIndex += 1) {
      const output = await loadPiRecords({
        nextPageIndex: pageIndex,
        nextCursor,
        resetCursorHistory: pageIndex === 0,
        backendSearch: initialBackendSearch,
      });
      if (!output) {
        break;
      }
      reachedPage = pageIndex + 1;
      if (reachedPage >= targetPage || !output.nextCursor) {
        break;
      }
      nextCursor = output.nextCursor;
    }
    if (reachedPage && reachedPage !== listState.page) {
      setListState({ page: reachedPage });
    }
  }

  function runPiDirectoryBackendSearch() {
    const nextSearch = {
      query: listQuery.trim(),
      statuses: [...selectedStatuses].sort(),
    };
    const activeSearch = nextSearch.query || nextSearch.statuses.length ? nextSearch : null;
    setBackendSearch(activeSearch);
    setListState({ query: nextSearch.query, statuses: nextSearch.statuses, page: 1 });
    void loadPiRecords({
      nextPageIndex: 0,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: activeSearch,
    });
  }

  function clearPiDirectorySearch() {
    setListQuery("");
    setSelectedStatuses(new Set());
    setBackendSearch(null);
    setListState({ query: "", statuses: [], page: 1 });
    void loadPiRecords({
      nextPageIndex: 0,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: null,
    });
  }

  function movePiRecordPage(direction: "prev" | "next") {
    if (direction === "next") {
      if (!piRecordNextCursor) {
        return;
      }
      void loadPiRecords({
        nextPageIndex: piRecordPageIndex + 1,
        nextCursor: piRecordNextCursor,
      });
      setListState({ page: piRecordPageIndex + 2 });
      return;
    }
    const previousPageIndex = Math.max(0, piRecordPageIndex - 1);
    void loadPiRecords({
      nextPageIndex: previousPageIndex,
      nextCursor: piRecordPageCursors[previousPageIndex] ?? null,
    });
    setListState({ page: previousPageIndex + 1 });
  }

  function piDirectoryDraft(record: PiRecordSummary): PiDirectoryFieldDraft {
    return piDirectoryDrafts[record.pi_id] ?? {
      purchaseContractNo: record.purchase_contract_no ?? "",
      remark: record.remark ?? "",
    };
  }

  function updatePiDirectoryDraft(piId: string, field: keyof PiDirectoryFieldDraft, value: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    const record = piRecords.find(record => record.pi_id === piId);
    if (!record) return;
    const pending = piDirectoryPendingRef.current.get(piId) ?? { base: {
      purchaseContractNo: record.purchase_contract_no ?? "", remark: record.remark ?? "",
    }, patch: {} };
    const patch = { ...pending.patch, [field]: value };
    piDirectoryPendingRef.current.set(piId, { ...pending, patch });
    setPiDirectoryDrafts(current => ({ ...current, [piId]: { ...pending.base, ...current[piId], ...patch } }));
    piAutosave.schedule(`directory:${piId}`);
  }

  async function savePiDirectoryField(record: PiRecordSummary, _field: keyof PiDirectoryFieldDraft) {
    if (!ensurePiMutationAllowed()) return;
    await flushPiDirectorySave(record.pi_id);
  }

  function flushPiDirectorySave(piId: string): Promise<void> {
    piAutosave.cancel(`directory:${piId}`);
    const active = piDirectoryActiveRef.current.get(piId);
    if (active) return active;
    if (!piDirectoryPendingRef.current.has(piId)) return Promise.resolve();
    setError(null);
    setPiDirectorySaving(count => count + 1);
    const promise = (async () => {
      try {
        if (!ensurePiMutationAllowed()) throw new Error(storageMutation.reason || "当前只读");
        while (piDirectoryPendingRef.current.has(piId)) {
          const pending = piDirectoryPendingRef.current.get(piId)!;
          const patch = { ...pending.patch };
          const saved = await businessNotice.run({ background: true,
            pending: { title: "正在保存 PI 目录", operation: { action: "pi.directory.save", objectType: "pi", objectId: piId, actorAccountId: "admin-1" } },
            success: { title: "PI 目录已保存" }, failure: caught => ({ title: "PI 目录保存失败", summary: userFacingErrorMessage(caught) }),
          }, () => fetchPiRecordDirectoryFieldsUpdate({ apiBaseUrl, piId, ...patch }));
          piDirectorySaveFailures.report(piId, false);
          const latest = piDirectoryPendingRef.current.get(piId)!;
          const remaining = { ...latest.patch };
          for (const field of Object.keys(patch) as (keyof PiDirectoryFieldDraft)[]) {
            if (remaining[field] === patch[field]) delete remaining[field];
          }
          const base = { purchaseContractNo: saved.purchase_contract_no ?? "", remark: saved.remark ?? "" };
          if (Object.keys(remaining).length) piDirectoryPendingRef.current.set(piId, { base, patch: remaining });
          else piDirectoryPendingRef.current.delete(piId);
          setPiRecords(rows => rows.map(row => row.pi_id === piId ? { ...row, status: saved.status, total_amount: saved.total_amount, purchase_contract_no: saved.purchase_contract_no, remark: saved.remark, updated_at: saved.updated_at } : row));
          setPiDirectoryDrafts(current => ({ ...current, [piId]: { ...base, ...remaining } }));
          invalidatePiQueries(piId);
        }
      } catch (caught) { piDirectorySaveFailures.report(piId, true); setError(userFacingErrorMessage(caught, { action: "保存 PI 目录" })); }
      finally { setPiDirectorySaving(count => count - 1); }
    })();
    piDirectoryActiveRef.current.set(piId, promise);
    void promise.then(() => piDirectoryActiveRef.current.delete(piId), () => piDirectoryActiveRef.current.delete(piId));
    return promise;
  }

  useEditorRecovery({
    id: "pi-directory", ready: !recordListLoading && piRecords.length > 0, label: "PI 目录",
    dirty: () => piDirectoryPendingRef.current.size > 0,
    capture: () => [...piDirectoryPendingRef.current].map(([id, value]) => ({ id, ...value })),
    restore: async rows => {
      const restored = await Promise.all(rows.map(async row => {
        const record = await fetchPiRecordDetail({ apiBaseUrl, piId: row.id });
        const base = { purchaseContractNo: record.purchase_contract_no ?? "", remark: record.remark ?? "" };
        return { id: row.id, base, patch: reconcileRecoveryPatch(row.base, base, row.patch) };
      }));
      for (const row of restored) {
        if (!Object.keys(row.patch).length) continue;
        piDirectoryPendingRef.current.set(row.id, row);
        setPiDirectoryDrafts(current => ({ ...current, [row.id]: { ...row.base, ...row.patch } }));
        piAutosave.schedule(`directory:${row.id}`);
      }
    },
  });

  function updatePiHeaderField(setter: (value: string) => void, value: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    markPiDraftDirty();
    setter(value);
  }

  function updateLine(index: number, field: keyof BusinessPiLineDraft, value: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    markPiDraftDirty();
    setLines((rows) =>
      rows.map((row, currentIndex) => {
        const editable = row.locked !== true || (isPiPriceField(field) && row.priceEditable === true);
        return currentIndex === index && editable
          ? recalculatePiLine({ ...row, [field]: value }, field)
          : row;
      }),
    );
  }

  function updateLinePrice(index: number, field: PiPriceField, value: string) {
    const line = linesRef.current[index];
    if (!line || !ensurePiMutationAllowed()) {
      return;
    }
    if (!line.locked) {
      updateLine(index, field, value);
      return;
    }
    if (line.priceEditable !== true) {
      setStatus(line.priceLockedReason || "这条 PI 明细已生成正式发票，不能修改价格");
      return;
    }
    beginPiLinePriceEdit(line, field);
    setLines((rows) => rows.map((row, currentIndex) => currentIndex === index ? { ...row, [field]: value } : row));
    piAutosave.schedule(`price:${JSON.stringify([line.lineId, field])}`);
    setAutoSaveStatus("有修改，等待自动保存");
  }

  function beginPiLinePriceEdit(line: BusinessPiLineDraft, field: PiPriceField) {
    if (!line.locked || line.priceEditable !== true || !line.lineId) {
      return;
    }
    const key = piLinePriceKey(line.lineId, field);
    if (!piLinePriceBaselineRef.current.has(key)) {
      piLinePriceBaselineRef.current.set(key, String(line[field] ?? ""));
    }
  }

  function handlePiLinePriceBlur(lineId: string, field: PiPriceField): Promise<void> {
    piAutosave.cancel(`price:${JSON.stringify([lineId, field])}`);
    const key = piLinePriceKey(lineId, field);
    const active = piLinePriceActiveRef.current.get(key);
    if (active) return active;
    const epoch = editorEpochRef.current;
    const requestPiId = piId;
    const promise = piWriteQueueRef.current.run(async () => {
      try {
        while (piLinePriceBaselineRef.current.has(key) && editorEpochRef.current === epoch) {
          const line = linesRef.current.find(line => line.lineId === lineId);
          if (!line?.locked || !line.priceEditable) break;
          const baseline = piLinePriceBaselineRef.current.get(key)!;
          const nextValue = String(line[field] ?? "");
          if (normalizedPriceText(baseline) === normalizedPriceText(nextValue)) { piLinePriceBaselineRef.current.delete(key); piSaveFailures.report(key, false); break; }
          setError(null);
          setSavingPiLinePriceKey(key);
          setAutoSaveStatus("正在保存价格，可继续编辑");
          const result = await businessNotice.run({ background: true,
            pending: { title: "正在保存 PI 价格", operation: { action: "pi.line-price.save", objectType: "pi_line", objectId: lineId, actorAccountId: "admin-1" } },
            success: output => piLinePriceSuccessNotice(output.updated_counts, output.preserved_manual_counts),
            failure: caught => ({ title: "PI 价格保存失败", summary: userFacingErrorMessage(caught, { action: "保存 PI 价格" }) }),
          }, () => fetchPiLinePriceUpdate({ apiBaseUrl, piId: requestPiId, lineId,
            ...(field === "unitPrice" ? { unitPrice: nextValue } : { purchaseUnitPrice: nextValue }) }));
          if (editorEpochRef.current !== epoch) return;
          piSaveFailures.report(key, false);
          const savedLine = apiPiToDraft(result.record.pi, result.record.pi_id).items?.find(line => line.lineId === lineId);
          piPriceEditsRef.current.record(lineId, field, savedLine?.[field] ?? nextValue);
          const latest = linesRef.current.find(line => line.lineId === lineId);
          if (String(latest?.[field] ?? "") === nextValue) piLinePriceBaselineRef.current.delete(key);
          else piLinePriceBaselineRef.current.set(key, savedLine?.[field] ?? nextValue);
          const next = linesRef.current.map(row => row.lineId === lineId ? { ...row,
            ...(String(row[field] ?? "") === nextValue ? { [field]: savedLine?.[field] ?? nextValue } : {}),
            priceEditable: savedLine?.priceEditable ?? row.priceEditable,
            priceLockedReason: savedLine?.priceLockedReason ?? row.priceLockedReason,
          } : row);
          linesRef.current = next; setLines(next);
          piSaveSessionRef.current.accept(result.record);
          persistedPiUpdatedAtRef.current = result.record.updated_at;
          setGeneratedFilesStale(result.record.generated_files_stale);
          setPriceModifiedAfterHandoff(piRecordHasModifiedPrices(result.record));
          invalidatePiQueries(result.record.pi_id);
          setAutoSaveStatus("价格已保存");
        }
      } catch (caught) { if (editorEpochRef.current === epoch) piSaveFailures.report(key, true); setError(userFacingErrorMessage(caught, { action: "保存 PI 价格" })); setAutoSaveStatus("价格保存失败，修改已保留"); }
      finally { setSavingPiLinePriceKey(current => current === key ? "" : current); }
    });
    piLinePriceActiveRef.current.set(key, promise);
    piLinePriceSavePromisesRef.current.add(promise);
    void promise.then(() => { piLinePriceActiveRef.current.delete(key); piLinePriceSavePromisesRef.current.delete(promise); },
      () => { piLinePriceActiveRef.current.delete(key); piLinePriceSavePromisesRef.current.delete(promise); });
    return promise;
  }

  function handleItemsTablePaste(event: ClipboardEvent<HTMLElement>) {
    const target =
      event.target instanceof HTMLElement
        ? event.target.closest<HTMLElement>("[data-grid-field][data-grid-row]")
        : null;
    const fieldKey = target?.getAttribute("data-grid-field") ?? "";
    const rowAttr = target?.dataset.gridRow;
    if (rowAttr === undefined || !isPiPasteFieldKey(fieldKey)) {
      return;
    }

    const grid = parseGridClipboardText(event.clipboardData.getData("text/plain"));
    if (!grid) return;
    event.preventDefault();

    const startRow = Number(rowAttr);
    if (!Number.isInteger(startRow) || startRow < 0 || !ensurePiMutationAllowed()) return;

    const updates = new Map<number, Partial<Record<keyof BusinessPiLineDraft, string>>>();
    applyGridPaste({
      grid,
      startFieldKey: fieldKey,
      fieldOrder: piLineTable.columns.map(column => piPasteColumnFieldMap[column.key]),
      apply: (rowOffset, key, value) => {
        const rowIndex = startRow + rowOffset;
        const line = lines[rowIndex];
        if (!line) return;
        if (line.locked === true) {
          if (!lineOrderSaving && line.priceEditable === true && isPiPriceField(key)) {
            updateLinePrice(rowIndex, key, value);
          }
          return;
        }
        const rowUpdates = updates.get(rowIndex) ?? {};
        rowUpdates[key] = value;
        updates.set(rowIndex, rowUpdates);
      },
    });

    if (updates.size) {
      setLines(rows => rows.map((row, rowIndex) => {
        const rowUpdates = updates.get(rowIndex);
        if (!rowUpdates) return row;
        return recalculatePiPastedLine(row, rowUpdates, piPasteRecalculationOrder);
      }));
      markPiDraftDirty({ saveImmediately: true });
    }

    const ignoredRows = Math.max(0, startRow + grid.length - lines.length);
    if (ignoredRows > 0) {
      setStatus(`粘贴超出现有行数，多余 ${ignoredRows} 行已忽略；如需新行请先加入产品`);
    }
  }

  function toggleLineProductSync(index: number, checked: boolean) {
    setLines((rows) =>
      rows.map((row, currentIndex) => (currentIndex === index && row.locked !== true ? { ...row, syncToProduct: checked } : row)),
    );
  }

  function updateLineEnabled(index: number, enabled: boolean) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    setLines((rows) =>
      rows.map((row, currentIndex) => (currentIndex === index && row.locked !== true ? { ...row, enabled } : row)),
    );
    markPiDraftDirty({ saveImmediately: true });
  }

  function updateLineLargeImage(index: number) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    setLines((rows) =>
      rows.map((row, currentIndex) =>
        currentIndex === index && row.locked !== true
          ? { ...row, largeImage: togglePiLargeImageMode(row.largeImage) }
          : row,
      ),
    );
    markPiDraftDirty({ saveImmediately: true });
  }

  function applyDimensions(index: number) {
    setLines((rows) =>
      rows.map((row, currentIndex) => (currentIndex === index && row.locked !== true ? recalculatePiLine(row, "cartonDimensions") : row)),
    );
  }

  function addSelectedCatalogProducts() {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    if (!selectedCatalogProducts.length) {
      setStatus("请先勾选要加入 PI 的产品");
      return;
    }
    setLines((rows) => [
      ...rows,
      ...selectedCatalogProducts.map((product) => buildPiLineDraftFromProduct(productToHandoff(product))),
    ]);
    markPiDraftDirty({ saveImmediately: true });
    setSelectedCatalogProducts([]);
    setStatus(`已加入 ${selectedCatalogProducts.length} 个产品，可继续填写数量、颜色明细和价格`);
  }

  function updatePendingPiImageUploads(
    updater: (current: Map<string, PendingPiImageUpload[]>) => Map<string, PendingPiImageUpload[]>,
  ) {
    const next = updater(pendingPiImageUploadsRef.current);
    pendingPiImageUploadsRef.current = next;
    setPendingPiImageUploads(next);
  }

  function updatePendingPiImageUpload(
    lineId: string,
    uploadId: string,
    updates: Partial<PendingPiImageUpload>,
  ) {
    let updatedTask: PendingPiImageUpload | null = null;
    updatePendingPiImageUploads((current) => {
      const tasks = current.get(lineId) ?? [];
      let changed = false;
      const nextTasks = tasks.map((task) => {
        if (task.uploadId !== uploadId) {
          return task;
        }
        changed = true;
        updatedTask = { ...task, ...updates };
        return updatedTask;
      });
      if (!changed) {
        return current;
      }
      const next = new Map(current);
      next.set(lineId, nextTasks);
      return next;
    });
    if (updatedTask) {
      showPiImageUploadNotice(updatedTask);
    }
  }

  function pendingPiImageUpload(lineId: string, uploadId: string): PendingPiImageUpload | null {
    return (pendingPiImageUploadsRef.current.get(lineId) ?? []).find((task) => task.uploadId === uploadId) ?? null;
  }

  function discardPendingPiImageUpload(lineId: string, uploadId: string): string | null {
    const task = pendingPiImageUpload(lineId, uploadId);
    if (!task) {
      return null;
    }
    cancelledPiImageUploadIdsRef.current.add(uploadId);
    piImageUploadControllersRef.current.get(uploadId)?.abort();
    piImageUploadControllersRef.current.delete(uploadId);
    URL.revokeObjectURL(task.localUrl);
    businessNotice.clear(piImageUploadNoticeId(uploadId));
    updatePendingPiImageUploads((current) => {
      const nextTasks = (current.get(lineId) ?? []).filter((candidate) => candidate.uploadId !== uploadId);
      const next = new Map(current);
      if (nextTasks.length) {
        next.set(lineId, nextTasks);
      } else {
        next.delete(lineId);
      }
      return next;
    });
    return task.storagePath;
  }

  function clearPendingPiImageUploadsForLine(lineId: string) {
    releasePiImagePreviews(lineId);
    for (const task of pendingPiImageUploadsRef.current.get(lineId) ?? []) {
      discardPendingPiImageUpload(lineId, task.uploadId);
    }
  }

  function clearAllPendingPiImageUploads() {
    releasePiImagePreviews();
    for (const [lineId, tasks] of pendingPiImageUploadsRef.current) {
      for (const task of tasks) {
        discardPendingPiImageUpload(lineId, task.uploadId);
      }
    }
  }

  function addPiLineImages(lineId: string, files: FileList | File[]) {
    if (!ensurePiFileMutationAllowed()) {
      return;
    }
    const line = linesRef.current.find((candidate) => candidate.lineId === lineId);
    if (!line || !files.length) {
      return;
    }
    if (line.locked === true) {
      setStatus(line.lockedReason || "已生成采购订单，只读");
      return;
    }
    setError(null);
    const tasks = Array.from(files).map<PendingPiImageUpload>((file) => ({
      error: null,
      file,
      lineId,
      localUrl: URL.createObjectURL(file),
      productId: line.productId.trim() || lineId,
      progress: 0,
      state: "queued",
      storagePath: null,
      uploadId: newPiImageUploadId(),
    }));
    updatePendingPiImageUploads((current) => {
      const next = new Map(current);
      next.set(lineId, [...(current.get(lineId) ?? []), ...tasks]);
      return next;
    });
    for (const task of tasks) {
      showPiImageUploadNotice(task, "queued");
    }
    queuePiImageUploads(tasks);
  }

  function showPiImageUploadNotice(
    task: PendingPiImageUpload,
    explicitPhase?: PiImageUploadNoticePhase,
  ) {
    const phase: PiImageUploadNoticePhase = explicitPhase ??
      (task.error || task.state === "failed" ? "error" : task.state === "uploaded" ? "success" : task.state);
    const notice = piImageUploadNoticeView({
      uploadId: task.uploadId,
      fileName: task.file.name,
      phase,
      progress: task.progress,
      error: task.error,
    });
    if (phase === "success") {
      businessNotice.succeed(notice.id, notice);
    } else if (phase === "error") {
      businessNotice.fail(notice.id, notice);
    } else {
      businessNotice.start({ ...notice, id: notice.id });
    }
  }

  function recordPiImageUploadBatch(
    tasks: PendingPiImageUpload[],
    result: "success" | "partial" | "failure",
    uploadedCount: number,
    failures: PiImageUploadFailure[],
  ) {
    const failedCount = failures.length;
    void businessNotice.record({
      action: "pi.images.upload",
      objectType: "business_pi",
      objectId: piId.trim() || orderNo.trim() || undefined,
      actorAccountId: "admin-1",
      result,
      title: result === "failure" ? "PI 图片上传失败" : "PI 图片上传完成",
      summary: `选择 ${tasks.length} 张，成功 ${uploadedCount} 张，失败 ${failedCount} 张`,
      groups: failures.length
        ? [{ label: "失败文件", items: failures.map((failure) => `${failure.fileName}：${failure.reason}`) }]
        : [],
      metadata: {
        selected_count: tasks.length,
        uploaded_count: uploadedCount,
        failed_count: failedCount,
        failed_uploads: failures.map((failure) => ({
          file_name: failure.fileName,
          reason: failure.reason,
          upload_id: failure.uploadId,
        })),
      },
    });
  }

  function queuePiImageUploads(tasks: PendingPiImageUpload[]) {
    const runs = tasks.map((task) => {
      const run = processPiImageUpload(task);
      piImageUploadPromisesRef.current.set(task.uploadId, run);
      void run.then(
        () => {
          if (piImageUploadPromisesRef.current.get(task.uploadId) === run) {
            piImageUploadPromisesRef.current.delete(task.uploadId);
          }
        },
        () => {
          if (piImageUploadPromisesRef.current.get(task.uploadId) === run) {
            piImageUploadPromisesRef.current.delete(task.uploadId);
          }
        },
      );
      return run;
    });
    void Promise.allSettled(runs).then((results) => {
      const uploadedCount = results.filter((result) => result.status === "fulfilled").length;
      const failures = results.flatMap<PiImageUploadFailure>((result, index) => {
        const task = tasks[index];
        if (
          !task
          || result.status !== "rejected"
          || cancelledPiImageUploadIdsRef.current.has(task.uploadId)
          || (result.reason instanceof Error && result.reason.name === "AbortError")
        ) {
          return [];
        }
        return [{
          fileName: task.file.name || "未命名图片",
          reason: userFacingErrorMessage(result.reason, { action: "上传 PI 产品图片" }),
          uploadId: task.uploadId,
        }];
      });
      const failedCount = failures.length;
      if (!uploadedCount && !failedCount) {
        return;
      }
      recordPiImageUploadBatch(
        tasks,
        failedCount ? (uploadedCount ? "partial" : "failure") : "success",
        uploadedCount,
        failures,
      );
    });
  }

  async function ensurePiRecordPersistedForImageUpload(lineId: string): Promise<string> {
    if (persistedPiIdRef.current && persistedPiLineIdsRef.current.has(lineId)) {
      return persistedPiIdRef.current;
    }
    const editorEpoch = editorEpochRef.current;
    if (initialPiImageSaveRef.current?.editorEpoch === editorEpoch) {
      return initialPiImageSaveRef.current.promise;
    }
    const promise = saveCurrentPiDraft("编辑中", { silent: true })
      .then((saved) => saved.pi_id)
      .finally(() => {
        if (initialPiImageSaveRef.current?.editorEpoch === editorEpoch) {
          initialPiImageSaveRef.current = null;
        }
      });
    initialPiImageSaveRef.current = { editorEpoch, promise };
    return promise;
  }

  async function processPiImageUpload(task: PendingPiImageUpload) {
    const epoch = editorEpochRef.current;
    const waitingStarted = performance.now();
    updatePendingPiImageUpload(task.lineId, task.uploadId, { state: "saving" });
    let targetPiId: string;
    try {
      targetPiId = await ensurePiRecordPersistedForImageUpload(task.lineId);
    } catch (caught) {
      updatePendingPiImageUpload(task.lineId, task.uploadId, {
        state: "failed",
        progress: 0,
        error: `保存当前 PI 失败，图片尚未上传：${userFacingErrorMessage(caught, { action: "保存 PI" })}`,
      });
      throw caught;
    }
    if (editorEpochRef.current !== epoch || cancelledPiImageUploadIdsRef.current.has(task.uploadId)) {
      throw new DOMException("图片上传已取消", "AbortError");
    }
    const controller = new AbortController();
    piImageUploadControllersRef.current.set(task.uploadId, controller);
    let storagePath: string;
    try {
      controller.signal.throwIfAborted();
      if (editorEpochRef.current !== epoch) throw new DOMException("PI 已切换", "AbortError");
      updatePendingPiImageUpload(task.lineId, task.uploadId, { state: "preparing", progress: 0, error: null });
      const result = await uploadDurableFile({
        apiBaseUrl,
        actorId: "authenticated-operator",
        uploadKind: "pi_image",
        owner: {
          objectType: "pi_line",
          objectId: `${targetPiId}:${task.lineId}`,
          role: "image",
          linkKey: task.uploadId,
        },
        file: task.file,
        clientUploadId: task.uploadId,
        signal: controller.signal,
        waitForSaveMs: performance.now() - waitingStarted,
        withOwnerMutation: confirm => piWriteQueueRef.current.run(async () => {
          controller.signal.throwIfAborted();
          if (editorEpochRef.current !== epoch || !linesRef.current.some(line => line.lineId === task.lineId)) {
            throw new DOMException("PI 行已删除或切换", "AbortError");
          }
          const confirmed = await confirm();
          controller.signal.throwIfAborted();
          if (editorEpochRef.current !== epoch || !linesRef.current.some(line => line.lineId === task.lineId)) {
            throw new DOMException("PI 行已删除或切换", "AbortError");
          }
          const ownerUpdate = confirmed.owner_update;
          if (ownerUpdate) {
            if (ownerUpdate.pi_id !== targetPiId || ownerUpdate.line_id !== task.lineId
                || ![ownerUpdate.previous_updated_at, ownerUpdate.updated_at].includes(persistedPiUpdatedAtRef.current)) {
              throw new Error("图片已保存，PI 已被其他页面修改，请重新打开后继续编辑");
            }
            piSaveSessionRef.current.acceptImage(ownerUpdate, confirmed.logical_path);
            persistedPiUpdatedAtRef.current = ownerUpdate.updated_at;
          }
          // Install the local preview before publishing the persisted image path.
          // A render between confirmation and upload completion must not fetch a thumbnail.
          const previews = new Map(piImagePreviewsRef.current);
          const previewKey = `${task.lineId}:${confirmed.logical_path}`;
          const previousPreview = previews.get(previewKey);
          if (previousPreview && previousPreview.localUrl !== task.localUrl) URL.revokeObjectURL(previousPreview.localUrl);
          previews.set(previewKey, { lineId: task.lineId, localUrl: task.localUrl });
          updatePiImagePreviews(previews);
          updatePendingPiImageUpload(task.lineId, task.uploadId, { storagePath: confirmed.logical_path });
          piImageEditsRef.current.record(task.lineId, confirmed.logical_path, true);
          const next = updatePiLineById(linesRef.current, task.lineId, row => ({
            ...row, photos: uniqueTextList([...(row.photos ?? []), confirmed.logical_path]),
          }));
          linesRef.current = next;
          setLines(next);
          return confirmed;
        }),
        onPhase: (phase) => {
          if (phase === "completed") return;
          const state = phase === "hashing" || phase === "authorizing" ? "preparing"
            : phase === "transferring" ? "uploading" : phase === "confirming" ? "processing" : phase;
          updatePendingPiImageUpload(task.lineId, task.uploadId, { state, error: null });
        },
        onProgress: (progress) => {
          updatePendingPiImageUpload(task.lineId, task.uploadId, {
            state: progress >= 1 ? "processing" : "uploading",
            progress: Math.round(progress * 100),
            error: null,
          });
        },
      });
      if (editorEpochRef.current !== epoch || cancelledPiImageUploadIdsRef.current.has(task.uploadId)) {
        throw new DOMException("图片上传已取消", "AbortError");
      }
      storagePath = result.logical_path;
    } catch (caught) {
      if (!cancelledPiImageUploadIdsRef.current.has(task.uploadId)) {
        updatePendingPiImageUpload(task.lineId, task.uploadId, {
          state: "failed",
          error: `上传图片失败：${userFacingErrorMessage(caught, { action: "上传 PI 产品图片" })}`,
        });
      }
      throw caught;
    } finally {
      piImageUploadControllersRef.current.delete(task.uploadId);
    }

    updatePendingPiImageUpload(task.lineId, task.uploadId, {
      state: "processing",
      progress: 100,
      storagePath,
    });
    const currentLines = linesRef.current;
    const currentLine = currentLines.find((line) => line.lineId === task.lineId);
    if (!currentLine) {
      discardPendingPiImageUpload(task.lineId, task.uploadId);
      throw new DOMException("PI 行已删除", "AbortError");
    }
    const nextLines = updatePiLineById(currentLines, task.lineId, (row) => ({
      ...row,
      photos: uniqueTextList([...(row.photos ?? []), storagePath]),
    }));
    linesRef.current = nextLines;
    setLines(nextLines);
    businessQueryCache.invalidate(["pi", "detail", targetPiId]);
    setGeneratedFilesStale(true);
    updatePendingPiImageUpload(task.lineId, task.uploadId, {
      state: "uploaded",
      progress: 100,
      storagePath,
      error: null,
    });
    updatePendingPiImageUploads((current) => {
      const next = new Map(current);
      const remaining = (next.get(task.lineId) ?? []).filter((candidate) => candidate.uploadId !== task.uploadId);
      if (remaining.length) next.set(task.lineId, remaining); else next.delete(task.lineId);
      return next;
    });
  }

  function retryPiImageUpload(lineId: string, uploadId: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    const task = pendingPiImageUpload(lineId, uploadId);
    if (!task || task.state !== "failed") {
      return;
    }
    cancelledPiImageUploadIdsRef.current.delete(uploadId);
    updatePendingPiImageUpload(lineId, uploadId, { state: "queued", progress: 0, error: null });
    queuePiImageUploads([task]);
  }

  function removePiLineImage(lineId: string, source: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    const line = linesRef.current.find((candidate) => candidate.lineId === lineId);
    if (line?.locked === true) {
      setStatus(line.lockedReason || "已生成采购订单，只读");
      return;
    }
    let sourceToRemove = source;
    if (source.startsWith("pending:")) {
      const uploadId = source.slice("pending:".length);
      const task = pendingPiImageUpload(lineId, uploadId);
      const storagePath = discardPendingPiImageUpload(lineId, uploadId);
      if (!storagePath) {
        setStatus("已取消当前图片上传");
        return;
      }
      sourceToRemove = storagePath;
    }
    piImageEditsRef.current.record(lineId, sourceToRemove, false);
    releasePiImagePreviews(lineId, sourceToRemove);
    setLines((rows) =>
      updatePiLineById(rows, lineId, (row) =>
        row.locked === true ? row : removePiLineImageSource(row, sourceToRemove, apiBaseUrl),
      ),
    );
    markPiDraftDirty({ saveImmediately: true });
    setStatus("已从当前 PI 明细删除图片，产品库原图不会被修改");
  }

  function openRecentImagePicker(lineId: string) {
    const line = lines.find((candidate) => candidate.lineId === lineId);
    if (!line) {
      return;
    }
    if (line.locked === true) {
      setStatus(line.lockedReason || "已生成采购订单，只读");
      return;
    }
    const productId = line.productId.trim();
    const itemNo = line.itemNo.trim();
    const productName = line.productName.trim();
    if (!(productId || itemNo)) {
      setStatus("请先填产品或货号，再挑选历史 PI 图片");
      return;
    }
    const picker: RecentImagePickerState = {
      lineId,
      productId,
      itemNo,
      productName,
      customerId: customerId.startsWith("cust-") ? "" : customerId.trim(),
      ledgerCustomerId: muledgerCustomerId.trim(),
      sameCustomer: false,
      groups: [],
      page: 1,
      pageSize: 10,
      hasMore: false,
      totalPiCount: 0,
      loading: true,
      loaded: false,
      error: null,
    };
    setRecentImagePicker(picker);
    setSelectedRecentImages(new Map<string, RecentImageSelection>());
    setRecentImageCollapsedPiIds(new Set<string>());
    setRecentImagePreview(null);
    void loadRecentPiImages(picker, 1, true);
  }

  async function loadRecentPiImages(picker: RecentImagePickerState, page: number, replace: boolean) {
    const requestId = ++recentImageRequestRef.current;
    setRecentImagePicker((current) =>
      current && current.lineId === picker.lineId && current.productId === picker.productId && current.itemNo === picker.itemNo
        ? { ...current, page, loading: true, error: null }
        : current,
    );
    try {
      const result = await fetchRecentPiProductImages({
        apiBaseUrl,
        payload: {
          product_id: picker.productId,
          item_no: picker.itemNo,
          page,
          page_size: picker.pageSize,
          ...(picker.sameCustomer ? { customer_id: picker.customerId, muledger_customer_id: picker.ledgerCustomerId } : {}),
        },
      });
      if (requestId !== recentImageRequestRef.current) return;
      setRecentImagePicker((current) => {
        if (!current || current.lineId !== picker.lineId || current.productId !== picker.productId || current.itemNo !== picker.itemNo || current.sameCustomer !== picker.sameCustomer || current.customerId !== picker.customerId || current.ledgerCustomerId !== picker.ledgerCustomerId || current.page !== page) {
          return current;
        }
        const nextGroups = replace ? result.groups : result.groups;
        return {
          ...current,
          groups: nextGroups,
          page: result.page,
          pageSize: result.page_size,
          hasMore: result.has_more,
          totalPiCount: result.total_pi_count,
          loading: false,
          loaded: true,
          error: null,
        };
      });
      setRecentImageCollapsedPiIds(defaultCollapsedRecentPiGroupIds(result.groups));
    } catch (caught) {
      if (requestId !== recentImageRequestRef.current) return;
      setRecentImagePicker((current) =>
        current && current.lineId === picker.lineId && current.productId === picker.productId && current.itemNo === picker.itemNo && current.sameCustomer === picker.sameCustomer && current.page === page
          ? { ...current, loading: false, loaded: true, error: userFacingErrorMessage(caught, { action: "读取历史 PI 图片" }) }
          : current,
      );
    }
  }

  function goToRecentPiImagePage(page: number) {
    if (!recentImagePicker || recentImagePicker.loading) {
      return;
    }
    const nextPage = Math.min(Math.max(page, 1), recentImagePageCount);
    if (nextPage === recentImagePicker.page) {
      return;
    }
    void loadRecentPiImages(recentImagePicker, nextPage, true);
  }

  function toggleRecentImageCustomer() {
    if (!recentImagePicker || recentImagePicker.loading || !(recentImagePicker.customerId || recentImagePicker.ledgerCustomerId)) return;
    const picker = { ...recentImagePicker, sameCustomer: !recentImagePicker.sameCustomer, page: 1, groups: [], loaded: false, loading: true, error: null };
    setRecentImagePicker(picker);
    void loadRecentPiImages(picker, 1, true);
  }

  function recentImageSelection(image: BusinessPiProductImage): RecentImageSelection | null {
    const imageUrl = normalizeBusinessDisplayImageSource(image.url || image.path, apiBaseUrl);
    if (!imageUrl || !image.path) {
      return null;
    }
    return { path: image.path, url: imageUrl };
  }

  function isRecentImageAlreadyAdded(image: BusinessPiProductImage): boolean {
    const imageUrl = normalizeBusinessDisplayImageSource(image.url || image.path, apiBaseUrl);
    return recentImageAlreadyAddedSources.has(image.path) || recentImageAlreadyAddedSources.has(image.url) || Boolean(imageUrl && recentImageAlreadyAddedSources.has(imageUrl));
  }

  function toggleRecentImageSelection(image: BusinessPiProductImage) {
    if (isRecentImageAlreadyAdded(image)) {
      return;
    }
    const selection = recentImageSelection(image);
    if (!selection) {
      return;
    }
    setSelectedRecentImages((current) => {
      const next = new Map<string, RecentImageSelection>(current);
      if (next.has(selection.path)) {
        next.delete(selection.path);
      } else {
        next.set(selection.path, selection);
      }
      return next;
    });
  }

  function removeRecentImageSelection(path: string) {
    setSelectedRecentImages((current) => {
      const next = new Map<string, RecentImageSelection>(current);
      next.delete(path);
      return next;
    });
  }

  function clearSelectedRecentImages() {
    setSelectedRecentImages(new Map<string, RecentImageSelection>());
  }

  function selectableRecentImages(group: BusinessPiProductImageGroup): RecentImageSelection[] {
    return group.images
      .filter((image) => !isRecentImageAlreadyAdded(image))
      .map((image) => recentImageSelection(image))
      .filter((image): image is RecentImageSelection => Boolean(image));
  }

  function selectedRecentImageCountForGroup(group: BusinessPiProductImageGroup): number {
    return selectableRecentImages(group).filter((image) => selectedRecentImages.has(image.path)).length;
  }

  function toggleRecentImageGroupSelection(group: BusinessPiProductImageGroup) {
    const images = selectableRecentImages(group);
    if (!images.length) {
      return;
    }
    const allSelected = images.every((image) => selectedRecentImages.has(image.path));
    setSelectedRecentImages((current) => {
      const next = new Map<string, RecentImageSelection>(current);
      for (const image of images) {
        if (allSelected) {
          next.delete(image.path);
        } else {
          next.set(image.path, image);
        }
      }
      return next;
    });
  }

  function toggleRecentImagePiCollapse(piId: string) {
    setRecentImageCollapsedPiIds((current) => {
      const next = new Set<string>(current);
      if (next.has(piId)) {
        next.delete(piId);
      } else {
        next.add(piId);
      }
      return next;
    });
  }

  function closeRecentImagePicker() {
    setRecentImagePicker(null);
    setSelectedRecentImages(new Map<string, RecentImageSelection>());
    setRecentImageCollapsedPiIds(new Set<string>());
    setRecentImagePreview(null);
  }

  async function requestCloseRecentImagePicker() {
    if (selectedRecentImages.size > 0) {
      const confirmed = await businessNotice.confirm({
        title: "放弃已选图片？",
        summary: `已选 ${selectedRecentImages.size} 张尚未插入，确定放弃并关闭？`,
        groups: [{ label: "尚未插入", items: [`${selectedRecentImages.size} 张图片`] }],
        confirmLabel: "放弃并关闭",
        tone: "danger",
      });
      if (!confirmed) {
        return;
      }
    }
    closeRecentImagePicker();
  }

  function openRecentImagePreview(image: BusinessPiProductImage | RecentImageSelection) {
    const imageUrl = normalizeBusinessDisplayImageSource(image.url || image.path, apiBaseUrl);
    if (!imageUrl || !image.path) {
      return;
    }
    setRecentImagePreview({ path: image.path, url: imageUrl });
  }

  function confirmRecentImageSelection() {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    if (!recentImagePicker || selectedRecentImages.size <= 0) {
      return;
    }
    const selectedPaths = Array.from(selectedRecentImages.values()).map(({ path }) => path);
    const currentLine = lines.find((line) => line.lineId === recentImagePicker.lineId);
    const beforeCount = uniqueTextList(currentLine?.photos ?? []).length;
    const afterCount = uniqueTextList([...(currentLine?.photos ?? []), ...selectedPaths]).length;
    setLines((rows) =>
      updatePiLineById(rows, recentImagePicker.lineId, (row) =>
        row.locked === true
          ? row
          : { ...row, photos: uniqueTextList([...(row.photos ?? []), ...selectedPaths]) },
      ),
    );
    markPiDraftDirty({ saveImmediately: true });
    closeRecentImagePicker();
    setStatus(`已插入 ${Math.max(0, afterCount - beforeCount)} 张历史 PI 图片，重复图片已自动忽略`);
  }

  function startNewPi() {
    void requestLeave(startNewPiNow).catch((caught) => {
      setError(userFacingErrorMessage(caught, { action: "新建 PI" }));
    });
  }

  function startNewPiNow() {
    const blank = {
      ...buildPiDraftFromProduct({
        productId: "",
        itemNo: "",
        productName: "",
        productType: "",
      }),
      piId: createLocalPiId(),
    };
    applyDraftToForm(blank);
    resetPiSaveTracking();
    setSelectedPiId(blank.piId);
    onPiOpenChange?.(null);
    setAutoSaveStatus("有修改，等待自动保存");
    setCurrentPiPdfMeta(null);
    setPiXlsxMeta(null);
    setGeneratedFilesStale(false);
    setPriceModifiedAfterHandoff(false);
    setPiPdfPreviewOpen(false);
    setPiPdfPreviewFile(null);
    setPiPdfPreviewError(null);
    setError(null);
    setStatus("新建 PI，先填写客户 ORDER NO，再从产品库勾选产品");
  }

  function returnToPiDirectory() {
    void requestLeave(returnToPiDirectoryNow).catch((caught) => {
      setError(userFacingErrorMessage(caught, { action: "返回 PI 列表" }));
    });
  }

  function returnToPiDirectoryNow() {
    resetPiSaveTracking();
    setSelectedPiId("");
    onPiOpenChange?.(null);
    void loadPiRecords();
  }

  async function openPiRecord(piId: string) {
    await requestLeave(() => loadPiRecord(piId));
  }

  async function loadPiRecord(piId: string) {
    setRecordDetailLoading(true);
    setError(null);
    try {
      const detailCacheKey = businessQueryKey(["pi", "detail", piId]);
      const cachedDetail = businessQueryCache.get<PiRecordDetail>(detailCacheKey);
      const detail =
        cachedDetail ??
        (await createAbortableBusinessRequest(
          businessQueryKey(["pi", "detail-request"]),
          (signal) => fetchPiRecordDetail({ apiBaseUrl, piId, signal }),
        ));
      if (!cachedDetail) {
        businessQueryCache.set(detailCacheKey, detail);
      }
      const draft = apiPiToDraft(detail.pi, detail.pi_id, {
        purchaseContractNo: detail.purchase_contract_no,
      });
      applyDraftToForm(draft);
      resetPiSaveTracking(`已打开 ${formatBusinessDateTime(detail.updated_at)}`);
      persistedPiIdRef.current = detail.pi_id;
      piSaveSessionRef.current.accept(detail);
      persistedPiUpdatedAtRef.current = detail.updated_at;
      persistedPiLineIdsRef.current = new Set((draft.items ?? []).flatMap(line => line.lineId ? [line.lineId] : []));
      setSelectedPiId(detail.pi_id);
      onPiOpenChange?.(detail.pi_id);
      setCurrentPiPdfMeta(currentPiFile(detail.generated_files, "pdf"));
      setPiXlsxMeta(currentPiFile(detail.generated_files, "xlsx"));
      setGeneratedFilesStale(detail.generated_files_stale);
      setPriceModifiedAfterHandoff(piRecordHasModifiedPrices(detail));
      setPiPdfPreviewOpen(false);
      setPiPdfPreviewFile(null);
      setPiPdfPreviewError(null);
      setStatus(`已打开 ${detail.order_no}，可继续编辑`);
    } catch (caught) {
      onPiOpenChange?.(null);
      setError(userFacingErrorMessage(caught, { action: "读取 PI" }));
    } finally {
      setRecordDetailLoading(false);
    }
  }

  async function deletePiRecord(record: PiRecordSummary) {
    if (!ensurePiFileMutationAllowed()) {
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: "删除 PI？",
      summary: `确认删除 PI：${record.order_no}？删除后该 PI 将不会再出现在列表中。`,
      groups: [{ label: "ORDER NO", items: [record.order_no || "未填写"] }],
      confirmLabel: "删除 PI",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setRecordListLoading(true);
    setError(null);
    try {
      await businessNotice.run(
        {
          pending: {
            title: `正在删除 PI ${record.order_no}`,
            operation: { action: "pi.delete", objectType: "pi", objectId: record.pi_id, actorAccountId: "admin-1" },
          },
          success: { title: `PI ${record.order_no} 已删除` },
          failure: (caught) => ({ title: "PI 删除失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchPiRecordDelete({ apiBaseUrl, piId: record.pi_id }),
      );
      invalidatePiQueries(record.pi_id);
      if (selectedPiId === record.pi_id) {
        setSelectedPiId("");
        onPiOpenChange?.(null);
      }
      await loadPiRecords({ nextPageIndex: 0, nextCursor: null, resetCursorHistory: true });
      setStatus(`已删除 PI：${record.order_no}`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "删除 PI" }));
    } finally {
      setRecordListLoading(false);
    }
  }

  function resetPiSaveTracking(message = "有修改，等待自动保存") {
    piSaveSessionRef.current.reset();
    piSaveFailures.reset();
    setCustomerMatchFallback(false);
    setCustomerOrderRebind(null);
    setReviewBuyer(false);
    setCustomerPickerOpen(false);
    customerMatchRequestIdsRef.current.clear();
    piAutosave.clear();
    piImageEditsRef.current.clear();
    piPriceEditsRef.current.clear();
    persistedPiLineIdsRef.current.clear();
    clearAllPendingPiImageUploads();
    editorEpochRef.current += 1;
    setPiGeneration(null);
    setGenerationProblem("");
    setGenerationRetrying(false);
    setGenerationRefresh((value) => value + 1);
    initialPiImageSaveRef.current = null;
    persistedPiIdRef.current = "";
    persistedPiUpdatedAtRef.current = "";
    lineOrderOperationRef.current += 1;
    deferredSaveAfterLineOrderRef.current = false;
    piLinePriceBaselineRef.current.clear();
    editRevisionRef.current = 0;
    persistedRevisionRef.current = 0;
    enqueuedRevisionRef.current = 0;
    setActivePiLineId("");
    setLineOrderSaving(false);
    setSavingPiLinePriceKey("");
    setAutoSaveStatus(message);
  }

  function markPiDraftDirty(options?: { saveImmediately?: boolean }) {
    editRevisionRef.current += 1;
    piAutosave.schedule("draft");
    setAutoSaveStatus("有修改，等待自动保存");
    if (options?.saveImmediately) {
      setSaveRequestVersion((current) => current + 1);
    }
  }

  function requestPiDraftSave() {
    if (editRevisionRef.current <= enqueuedRevisionRef.current) {
      return;
    }
    setSaveRequestVersion((current) => current + 1);
  }

  function handlePiEditorBlur(event: FocusEvent<HTMLFormElement>) {
    const target = event.target;
    if (!(target instanceof HTMLElement) || target.getAttribute("data-pi-draft-input") !== "true") {
      return;
    }
    if (target.getAttribute("data-pi-line-price") === "true") {
      return;
    }
    if (target.getAttribute("data-pi-discount") === "true" && target instanceof HTMLInputElement) {
      const validationError = piDiscountValidationError(linesRef.current, target.value);
      setDiscountError(validationError);
      if (validationError) {
        businessNotice.info({ title: "折扣未保存", summary: validationError });
        return;
      }
    }
    if (lineOrderSaving) {
      deferredSaveAfterLineOrderRef.current = true;
      return;
    }
    requestPiDraftSave();
  }

  async function saveCurrentPiDraft(nextStatus = "编辑中", options?: { silent?: boolean; draft?: BusinessPiDraft; keepStatusIfUnchanged?: boolean }) {
    if (!ensurePiMutationAllowed()) {
      throw new Error(storageMutation.reason || "系统当前为只读模式");
    }
    piAutosave.cancel("draft");
    const nextDraft = options?.draft ?? currentDraft();
    const validationError = piDiscountValidationError(nextDraft.items ?? [], nextDraft.discountAmount ?? "0");
    if (validationError) {
      setDiscountError(validationError);
      throw new Error(validationError);
    }
    const revision = editRevisionRef.current;
    enqueuedRevisionRef.current = Math.max(enqueuedRevisionRef.current, revision);
    return saveQueueRef.current!.request({
      draft: nextDraft,
      keepStatusIfUnchanged: options?.keepStatusIfUnchanged,
      imageRevision: piImageEditsRef.current.revision,
      priceRevision: piPriceEditsRef.current.revision,
      queuedAt: performance.now(),
      editorEpoch: editorEpochRef.current,
      revision,
      silent: options?.silent ?? false,
      status: nextStatus,
    });
  }

  async function flushPiDraftSaves() {
    await saveQueueRef.current!.flush();
  }

  async function flushPiBeforeLeave() {
    for (const line of linesRef.current) for (const field of ["unitPrice", "purchaseUnitPrice"] as const) {
      if (line.lineId && piLinePriceBaselineRef.current.has(piLinePriceKey(line.lineId, field))) await handlePiLinePriceBlur(line.lineId, field);
    }
    if (piLinePriceBaselineRef.current.size) throw new Error("PI 价格仍未保存，请重试");
    if (piLinePriceSavePromisesRef.current.size) {
      await Promise.allSettled([...piLinePriceSavePromisesRef.current]);
    }
    const failedTasks = failedPiImageTasks(pendingPiImageUploadsRef.current);
    if (failedTasks.length) {
      for (const task of failedTasks) {
        cancelledPiImageUploadIdsRef.current.delete(task.uploadId);
        updatePendingPiImageUpload(task.lineId, task.uploadId, {
          state: "queued",
          progress: 0,
          error: null,
        });
      }
      queuePiImageUploads(failedTasks);
    }

    const activeImageRuns = [...piImageUploadPromisesRef.current.values()];
    if (activeImageRuns.length) {
      await Promise.allSettled(activeImageRuns);
    }
    const unresolvedImages = failedPiImageTasks(pendingPiImageUploadsRef.current);
    if (unresolvedImages.length) {
      throw new Error(`PI 图片仍未保存：${unresolvedImages.map((task) => task.file.name || "未命名图片").join("、")}`);
    }
    if (hasBlockingPiImageTasks(pendingPiImageUploadsRef.current)) {
      throw new Error("PI 图片仍未保存，请重试");
    }

    if (editRevisionRef.current > enqueuedRevisionRef.current) {
      await saveCurrentPiDraft("编辑中", { silent: true });
    }
    await flushPiDraftSaves();
    if (editRevisionRef.current > persistedRevisionRef.current) {
      throw new Error("PI 修改仍未保存，请重试");
    }
  }

  function handlePiLineDragStart(event: DragStartEvent) {
    const lineId = String(event.active.id);
    const line = lines.find((candidate) => candidate.lineId === lineId);
    if (!lineId || lineOrderSaving || line?.locked === true) {
      return;
    }
    setActivePiLineId(lineId);
  }

  function handlePiLineDragCancel() {
    setActivePiLineId("");
  }

  function handlePiLineDragEnd(event: DragEndEvent) {
    setActivePiLineId("");
    if (!ensurePiMutationAllowed()) {
      return;
    }
    if (lineOrderSaving || !event.over) {
      return;
    }
    const previousLineOrder = piLineSortableIds(lines);
    const reorderedLines = reorderPiLinesWithinLockBoundaries(
      lines,
      String(event.active.id),
      String(event.over.id),
    );
    if (reorderedLines === lines) {
      return;
    }

    const operationId = lineOrderOperationRef.current + 1;
    const editorEpoch = editorEpochRef.current;
    lineOrderOperationRef.current = operationId;
    markPiDraftDirty();
    setLines(reorderedLines);
    setLineOrderSaving(true);
    setStatus("正在保存 PI 明细顺序");
    void businessNotice.run(
      {
        pending: {
          title: "正在保存 PI 明细顺序",
          operation: {
            action: "pi.line-order.save",
            objectType: "pi",
            objectId: piId || orderNo || undefined,
            actorAccountId: "admin-1",
          },
        },
        success: { title: "PI 明细顺序已保存" },
        failure: (caught) => ({
          title: "PI 明细顺序保存失败",
          summary: userFacingErrorMessage(caught, { action: "保存 PI 明细顺序" }),
        }),
      },
      () => saveCurrentPiDraft("编辑中", { silent: true, draft: currentDraft(reorderedLines) }),
    )
      .then(() => {
        if (lineOrderOperationRef.current === operationId && editorEpochRef.current === editorEpoch) {
          setStatus("PI 明细顺序已保存");
        }
      })
      .catch(() => {
        if (lineOrderOperationRef.current !== operationId || editorEpochRef.current !== editorEpoch) {
          return;
        }
        setLines((currentLines) => restorePiLineOrderById(currentLines, previousLineOrder));
        setStatus("PI 明细顺序保存失败，已恢复原顺序");
      })
      .finally(() => {
        if (lineOrderOperationRef.current !== operationId || editorEpochRef.current !== editorEpoch) {
          return;
        }
        setLineOrderSaving(false);
        if (deferredSaveAfterLineOrderRef.current) {
          deferredSaveAfterLineOrderRef.current = false;
          setSaveRequestVersion((current) => current + 1);
        }
      });
  }

  function removeLine(index: number) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    if (lines[index]?.locked === true) {
      setStatus(lines[index]?.lockedReason || "已生成采购订单，只读");
      return;
    }
    const lineId = lines[index]?.lineId ?? "";
    if (lineId) {
      clearPendingPiImageUploadsForLine(lineId);
    }
    setLines((rows) => {
      const next = rows.filter((row, currentIndex) => row.locked === true || currentIndex !== index);
      linesRef.current = next;
      return next;
    });
    markPiDraftDirty({ saveImmediately: true });
  }

  function currentDraft(draftLines = lines): BusinessPiDraft {
    const editorDraft = editorDraftRef.current;
    const sameOrder = editorDraft.orderNo.trim() === orderNo.trim();
    // Matching flushes the unbound draft before it can capture an authorized customer.
    const resolvedCustomerKey = customerMergeKey || customerName || orderNo;
    const first = draftLines[0];
    const purchaseContractNo =
      piDirectoryDrafts[piId]?.purchaseContractNo ??
      editorDraft.purchaseContractNo ??
      editorDraft.ledgerDefaults?.purchaseContractNo ??
      "";
    return {
      ...editorDraft,
      piId,
      orderNo,
      purchaseContractNo,
      muledgerCustomerId,
      customerRead,
      customerName,
      customerAddress,
      customerPhone,
      consignee,
      mark,
      tradeTerms,
      paymentTerms,
      deliveryDate,
      discountAmount,
      detailRemark,
      paidAmount: sameOrder ? editorDraft.paidAmount : undefined,
      paidCurrency: sameOrder ? editorDraft.paidCurrency : undefined,
      ledgerDefaults: {
        ...(sameOrder ? editorDraft.ledgerDefaults : undefined),
        orderNo,
        muledgerCustomerId,
        customerId,
        customerMergeKey: resolvedCustomerKey,
        customerName,
        customerAddress,
        customerPhone,
        consignee,
        mark,
        tradeTerms,
        paymentTerms,
        purchaseContractNo,
      },
      customerId,
      customerMergeKey: resolvedCustomerKey,
      productId: first?.productId ?? editorDraft.productId,
      itemNo: first?.itemNo ?? editorDraft.itemNo,
      productName: first?.productName ?? editorDraft.productName,
      productType: first?.productCategory ?? editorDraft.productType,
      quantity: first?.quantity ?? "0",
      unit: first?.unit ?? "PC",
      unitPrice: first?.unitPrice ?? "0",
      currency: first?.currency ?? "USD",
      packing: first?.packing ?? "",
      items: draftLines,
    };
  }

  latestCustomerDraftRef.current = currentDraft();

  async function resolveProductItemNo(productId: string): Promise<string> {
    const cached = selectedCatalogProducts.find((product) => product.product_id === productId)?.item_no?.trim();
    if (cached) {
      return cached;
    }
    try {
      const detail = await fetchProductMaintenanceDetail({ apiBaseUrl, productId });
      return detail.product.item_no.trim();
    } catch {
      return "";
    }
  }

  async function handleConvertToPurchaseOrder() {
    const mode = hasGeneratedPurchaseLines ? "incremental" : "initial";
    if (!ensurePiMutationAllowed()) {
      return;
    }
    setError(null);
    if (piImageUploadsBlocking) {
      setStatus("图片上传或 PI 关联尚未完成，完成后再生成采购明细");
      return;
    }
    if (purchaseTransferRef.current) return;
    purchaseTransferRef.current = true;
    setTransferringPurchase(true);
    const epoch = editorEpochRef.current;
    setStatus("正在检查 PI 明细货号");
    try {
      const candidateLines = pendingPurchaseLines;
      if (!candidateLines.length) {
        setError(mode === "incremental" ? "没有需要生成采购明细的新增行" : "请至少启用一行 PI 明细再转采购明细");
        setStatus("转采购明细失败");
        return;
      }
      const deletedProductLine = candidateLines.find((line) => line.sourceProductDeleted);
      if (deletedProductLine) {
        setError(deletedProductLine.sourceProductDeletedMessage || PI_DELETED_PRODUCT_MESSAGE);
        setStatus("转采购明细失败：来源产品已删除");
        return;
      }
      const resolved = await resolvePiLinesItemNos(candidateLines, { resolveProductItemNo });
      const resolvedCandidateLines = resolved.lines;
      const mergedLines = mergeResolvedPurchaseLines(lines, resolvedCandidateLines);
      if (mergedLines.some((line, index) => line !== lines[index])) {
        setLines(mergedLines);
      }
      if (resolved.missing.length) {
        setError(formatMissingPiItemNoMessage(resolved.missing));
        setStatus("转采购明细失败：货号为空");
        return;
      }
      await businessNotice.run(
        {
          pending: {
            title: mode === "incremental"
              ? `正在生成 ${orderNo || "当前 PI"} 的新增采购明细`
              : `正在生成 ${orderNo || "当前 PI"} 的采购明细`,
            operation: { action: "pi.purchase.generate", objectType: "pi", objectId: piId, actorAccountId: "admin-1" },
          },
          success: {
            title: mode === "incremental" ? "新增采购明细已保存" : "采购明细已保存",
            groups: [{ label: "已写入采购订单", items: [`${resolvedCandidateLines.length} 行 PI 明细`] }],
          },
          failure: (caught) => ({ title: "采购明细生成失败", summary: userFacingErrorMessage(caught) }),
        },
        async () => {
          const revision = editRevisionRef.current;
          const saved = await saveCurrentPiDraft("编辑中", { draft: currentDraft(mergedLines), silent: true, keepStatusIfUnchanged: true });
          if (revision !== editRevisionRef.current) throw new Error("PI 明细已修改，请重新转采购");
          if (epoch !== editorEpochRef.current) throw new Error("PI 已切换，请重新选择要转采购的明细");
          await savePurchaseFromPi(apiBaseUrl, buildPurchaseOrderDraftFromPi(currentDraft(resolvedCandidateLines)), saved.updated_at);
          businessQueryCache.invalidate(["purchase", "pool"]);
          businessQueryCache.invalidate(["products"]);
          invalidatePiQueries(piId);
        },
      );
      if (epoch === editorEpochRef.current) await onGoToPurchaseOrder?.(piId);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "生成采购明细" }));
      setStatus("转采购明细失败");
    } finally {
      purchaseTransferRef.current = false;
      setTransferringPurchase(false);
    }
  }

  useEffect(() => {
    onPiDraftReady?.(currentDraft());
    // Persist live form edits without resetting the form from the parent copy.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    piId,
    orderNo,
    customerId,
    customerMergeKey,
    muledgerCustomerId,
    customerRead,
    customerName,
    customerAddress,
    customerPhone,
    consignee,
    mark,
    tradeTerms,
    paymentTerms,
    deliveryDate,
    discountAmount,
    detailRemark,
    piDirectoryDrafts,
    lines,
    onPiDraftReady,
  ]);

  useEffect(() => {
    if (!selectedPiId || saveRequestVersion <= 0) {
      return;
    }
    if (editRevisionRef.current <= enqueuedRevisionRef.current) {
      return;
    }
    void saveCurrentPiDraft("编辑中", { silent: true }).catch(() => undefined);
    // The version is an explicit blur/action commit signal. Draft fields are read
    // from this render after React has applied all updates from the same event.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [saveRequestVersion]);

  useEffect(() => {
    if (!selectedPiId) return;
    let mounted = true;
    const beijingDate = beijingDateString(new Date());
    // Refresh already reuses today's record and falls back to the last saved rate.
    void refreshUsdCnyExchangeRate({ apiBaseUrl, beijingDate }).then(rate => {
      if (!mounted) return;
      setExchangeRate(rate.rate);
      setExchangeStatus(exchangeRateStatus(rate));
    }).catch(() => {
      if (mounted) setExchangeStatus("请手动录入今日汇率");
    });
    return () => { mounted = false; };
  }, [apiBaseUrl, selectedPiId]);

  function applyDraftToForm(draft: BusinessPiDraft) {
    editorDraftRef.current = draft;
    setPiId(draft.piId);
    setOrderNo(draft.orderNo);
    setCustomerId(draft.customerId);
    setCustomerMergeKey(draft.customerMergeKey ?? "");
    setMuLedgerCustomerId(draft.muledgerCustomerId ?? "");
    setCustomerRead(draft.customerRead);
    setCustomerName(draft.customerName);
    setCustomerAddress(draft.customerAddress);
    setCustomerPhone(draft.customerPhone);
    setConsignee(draft.consignee);
    setMark(draft.mark);
    setMarkSyncMessage(draft.markSyncMessage ?? (draft.markSyncState && draft.markSyncState !== "current" ? "最新唛头暂未核实" : undefined));
    setTradeTerms(draft.tradeTerms);
    setPaymentTerms(draft.paymentTerms);
    setDeliveryDate(draft.deliveryDate);
    setDiscountAmount(draft.discountAmount ?? "0");
    setDetailRemark(draft.detailRemark ?? "");
    const nextLines = ensurePiLineDraftIds(draft.items ?? linesRef.current);
    setDiscountError(piDiscountValidationError(nextLines, draft.discountAmount ?? "0"));
    linesRef.current = nextLines;
    setLines(nextLines);
  }

  async function refreshLineProductSource(lineId: string) {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    const index = lines.findIndex((line) => line.lineId === lineId);
    const line = lines[index];
    if (!piId || !line?.lineId || line.locked || lineOrderConflictLocked || piImageUploadsBlocking) {
      return;
    }
    setRefreshingProductLineId(line.lineId);
    setStatus(`正在恢复第 ${index + 1} 行产品库资料`);
    setError(null);
    try {
      const saved = await saveCurrentPiDraft("编辑中", { silent: true });
      await flushPiDraftSaves();
      const result = await businessNotice.run(
        {
          pending: {
            title: `正在恢复第 ${index + 1} 行产品库资料`,
            operation: { action: "pi.product.refresh", objectType: "pi_line", objectId: line.lineId, actorAccountId: "admin-1" },
          },
          success: { title: `第 ${index + 1} 行产品库资料已恢复` },
          failure: (caught) => ({ title: "产品库资料恢复失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchPiLineProductSourceRefresh({ apiBaseUrl, piId: saved.pi_id, lineId: line.lineId! }),
      );
      const refreshedDraft = apiPiToDraft(result.record.pi, result.record.pi_id, {
        purchaseContractNo: result.record.purchase_contract_no,
      });
      applyDraftToForm(refreshedDraft);
      resetPiSaveTracking(`已保存 ${formatBusinessDateTime(result.record.updated_at)}`);
      persistedPiIdRef.current = result.record.pi_id;
      piSaveSessionRef.current.accept(result.record);
      persistedPiUpdatedAtRef.current = result.record.updated_at;
      setSelectedPiId(result.record.pi_id);
      setGeneratedFilesStale(result.record.generated_files_stale);
      setPriceModifiedAfterHandoff(piRecordHasModifiedPrices(result.record));
      invalidatePiQueries(result.record.pi_id);
      setStatus(`已恢复第 ${index + 1} 行产品库资料`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "恢复产品库资料" }));
      setStatus("恢复产品库资料失败");
    } finally {
      setRefreshingProductLineId("");
    }
  }

  useEffect(() => {
    if (!piId || !selectedPiId || selectedPiId !== piId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const epoch = editorEpochRef.current;
    const current = () => !controller.signal.aborted && editorEpochRef.current === epoch;
    const submitted = piGeneration?.piId === piId ? piGeneration.task.task_id : undefined;
    let monitored = Boolean(submitted);

    function finish(task: PiGenerationTask, problem = "") {
      setPiGeneration({ piId, task });
      setGenerationProblem(problem);
      setGenerationRetrying(false);
      if (!monitored) return; // Reopening a PI restores its inline result without replaying notifications.
      const title = problem ? "PI 文件未更新" : "PI PDF 和 Excel 已生成";
      const summary = problem || "可预览或下载";
      if (problem) businessNotice.fail(generationNoticeId, { title, summary });
      else businessNotice.succeed(generationNoticeId, { title, summary });
      if (submitted) void businessNotice.record({
        action: "pi.pdf.generate", objectType: "pi", objectId: piId,
        title, summary, result: problem ? "failure" : "success", metadata: { taskId: task.task_id },
      });
    }

    async function poll(taskId?: string) {
      try {
        const savedAtBeforeRead = persistedPiUpdatedAtRef.current;
        const task = taskId
          ? await fetchPiGenerationTask({ apiBaseUrl, taskId, signal: controller.signal })
          : await fetchLatestPiGenerationTask({ apiBaseUrl, piId, signal: controller.signal });
        if (!current()) return;
        setGenerationRetrying(false);
        if (!task) return;
        if (!task.task_id || (taskId && task.task_id !== taskId) || (task.object_id && task.object_id !== piId)
          || (task.object_type && task.object_type !== "business_pi") || (task.task_type && task.task_type !== "pi")) {
          finish({ task_id: taskId ?? "", status: "failed" }, "任务与当前 PI 不一致，请重新打开 PI 核对");
          return;
        }
        if (["queued", "running"].includes(task.status)) {
          monitored = true;
          setPiGeneration({ piId, task });
          setGenerationProblem("");
          timer = setTimeout(() => void poll(task.task_id), 1500);
          return;
        }
        // The latest-task list omits both error details and publication references.
        if (!taskId) return await poll(task.task_id);
        if (task.status !== "succeeded") {
          finish(task, task.files?.find(file => file.error_summary)?.error_summary || "PI 生成未完成，请重新生成");
          return;
        }
        const result = task.pi_result;
        if (result && (result.pi_id !== piId || result.task_id !== task.task_id || result.state !== "current")) {
          finish(task, "该任务的文件已被更新或删除，请重新打开 PI 查看当前文件");
          return;
        }
        const detail = result?.updated_at && result.generated_files
          ? { ...result, updated_at: result.updated_at, generated_files: result.generated_files }
          : await fetchPiRecordDetail({ apiBaseUrl, piId, signal: controller.signal });
        if (!current()) return;
        const pdf = currentPiFile(detail.generated_files, "pdf");
        const xlsx = currentPiFile(detail.generated_files, "xlsx");
        // Older servers only return the publication identities on individual task files.
        const matches = (kind: string, file: RealFlowFile | null) => file?.storage_object_id && file.version_id
          && (!("pi" in detail) || task.files?.some(item => item.output_kind === kind && item.status === "succeeded"
            && item.downloadable && item.storage_object_id === file.storage_object_id && item.version_id === file.version_id));
        if (detail.pi_id !== piId || !matches("pdf", pdf) || !matches("xlsx", xlsx)) {
          finish(task, "未能核实本次 PDF 和 Excel，请重新打开 PI 核对");
          return;
        }
        await piWriteQueueRef.current.run(async () => {
          if (!current()) return;
          if (persistedPiUpdatedAtRef.current !== savedAtBeforeRead) {
            timer = setTimeout(() => void poll(taskId), 1500);
            return;
          }
          if ("pi" in detail) piSaveSessionRef.current.accept(detail);
          else if (monitored || persistedPiUpdatedAtRef.current !== detail.updated_at) piSaveSessionRef.current.reconcileBeforeNextSave(detail.updated_at);
          persistedPiUpdatedAtRef.current = detail.updated_at;
          setCurrentPiPdfMeta(pdf);
          setPiXlsxMeta(xlsx);
          setGeneratedFilesStale(detail.generated_files_stale || editRevisionRef.current > persistedRevisionRef.current);
          setPriceModifiedAfterHandoff(piRecordHasModifiedPrices(detail));
          setPiPdfPreviewFile(null);
          setPiPdfPreviewError(null);
          invalidatePiQueries(piId);
          finish(task);
        });
      } catch (caught) {
        if (!current()) return;
        if ([401, 403, 404].includes((caught as {status?: number})?.status ?? 0)) {
          finish({ task_id: taskId ?? "", status: "unavailable" }, "无法查看生成任务，请核对访问权限并重新打开 PI");
          return;
        }
        setGenerationRetrying(true);
        timer = setTimeout(() => void poll(taskId), 5000);
      }
    }
    void poll(submitted);
    return () => { controller.abort(); if (timer) clearTimeout(timer); };
  }, [apiBaseUrl, piId, selectedPiId, generationRefresh]);

  async function handleGenerate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ensurePiFileMutationAllowed()) {
      return;
    }
    setError(null);
    if (piImageUploadsBlocking) {
      setStatus("图片上传或 PI 关联尚未完成，完成后再生成 PI PDF");
      return;
    }
    if (piGenerationPending) return;
    const generationEpoch = editorEpochRef.current;
    setLoading(true);
    try {
      const enabledLines = enabledPiLines(lines);
      if (editRevisionRef.current > enqueuedRevisionRef.current) {
        await saveCurrentPiDraft("编辑中");
      }
      await flushPiDraftSaves();
      if (generationEpoch !== editorEpochRef.current) return;
      if (!enabledLines.length) {
        setError("请至少启用一行 PI 明细再生成");
        setStatus("PI 生成失败");
        return;
      }
      const output = await businessNotice.run(
        {
          id: generationNoticeId,
          queued: result => Boolean(result.task),
          pending: {
            title: `正在生成 ${orderNo || "当前 PI"} PDF`,
            operation: { action: "pi.pdf.generate", objectType: "pi", objectId: piId, actorAccountId: "admin-1" },
          },
          success: result => result.task
            ? { title: "PI 文件已排队", summary: "完成后自动更新下载文件，可继续操作" }
            : { title: "PI PDF 和 Excel 已生成" },
          failure: (caught) => ({ title: "PI PDF 生成失败", summary: userFacingErrorMessage(caught) }),
        },
        async () => {
          const result = await fetchRealFlowPiGenerate({ apiBaseUrl, draft: currentDraft(),
            expectedSourceUpdatedAt: persistedPiIdRef.current === piId ? persistedPiUpdatedAtRef.current || undefined : undefined });
          if (result.workflow_run_id !== piId || (result.task && !result.task.task_id)) {
            throw new Error("生成回执与当前 PI 不一致，请重新打开 PI 核对");
          }
          if (!result.task && (!currentPiFile(result.files, "pdf") || !currentPiFile(result.files, "xlsx"))) {
            throw new Error("未收到完整文件或生成任务，请重新打开 PI 核对");
          }
          return result;
        },
      );
      if (generationEpoch !== editorEpochRef.current) return;
      if (output.task) {
        invalidatePiQueries(piId);
        setGenerationProblem("");
        setGenerationRetrying(false);
        setPiGeneration({ piId: output.workflow_run_id, task: output.task });
        setGenerationRefresh((value) => value + 1);
        return;
      }
      const generatedPdf = currentPiFile(output.files, "pdf");
      const generatedXlsx = currentPiFile(output.files, "xlsx");
      setGenerationProblem("");
      setCurrentPiPdfMeta(generatedPdf);
      setPiXlsxMeta(generatedXlsx);
      setGeneratedFilesStale(false);
      setPriceModifiedAfterHandoff(false);
      setPiPdfPreviewFile(null);
      setPiPdfPreviewError(null);
      onPiDraftReady?.(currentDraft());
      void prefetchGeneratedPiPdf(output.workflow_run_id, generatedPdf);
    } catch (caught) {
      if (generationEpoch === editorEpochRef.current) {
        setError(userFacingErrorMessage(caught, { action: "生成 PI PDF" }));
      }
    } finally {
      setLoading(false);
    }
  }

  async function handleSaveExchangeRate() {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    setSavingExchangeRate(true);
    setError(null);
    try {
      const output = await businessNotice.run(
        {
          pending: {
            title: "正在保存美元汇率",
            operation: { action: "exchange_rate.save", objectType: "exchange_rate", objectId: "USD-CNY", actorAccountId: "admin-1" },
          },
          success: { title: "美元汇率已保存" },
          failure: (caught) => ({ title: "美元汇率保存失败", summary: userFacingErrorMessage(caught) }),
        },
        () => saveUsdCnyExchangeRate({ apiBaseUrl, beijingDate: beijingDateString(new Date()), rate: exchangeRate }),
      );
      setExchangeRate(output.rate);
      setExchangeStatus(`已保存${exchangeRateStatus(output)}`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "保存汇率" }));
    } finally {
      setSavingExchangeRate(false);
    }
  }

  async function syncSelectedPiLinesToProducts() {
    if (!ensurePiMutationAllowed()) {
      return;
    }
    const draft = currentDraft();
    const selectedLines = (draft.items ?? []).filter((line) => line.syncToProduct && !line.locked && line.productId);
    if (!selectedLines.length) {
      setStatus("请先勾选要同步回产品库的 PI 明细");
      return;
    }
    if (syncingProducts) return;
    setSyncingProducts(true);
    const updates = [...selectedPiProductDefaults(selectedLines)];
    setError(null);
    setStatus(`正在同步 ${selectedLines.length} 行产品资料`);
    try {
      await businessNotice.run(
        {
          pending: {
            title: `正在同步 ${selectedLines.length} 行产品资料`,
            operation: { action: "pi.product.sync", objectType: "pi", objectId: piId, actorAccountId: "admin-1" },
          },
          success: {
            title: `已同步 ${selectedLines.length} 行到产品库`,
            groups: [{ label: "已更新", items: selectedLines.map((line) => line.itemNo || line.productName || line.lineId || "未命名明细") }],
          },
          failure: (caught) => ({ title: "产品资料同步失败", summary: userFacingErrorMessage(caught) }),
        },
        async () => {
          const results = await Promise.allSettled(updates.map(([productId, payload]) =>
            fetchProductBusinessDefaultsUpdate({ apiBaseUrl, productId, payload })));
          const failures = results.flatMap((result, index) => {
            if (result.status === "fulfilled") return [];
            const productId = updates[index][0];
            const itemNo = selectedLines.find(line => line.productId === productId)?.itemNo || productId;
            return [`${itemNo}（${userFacingErrorMessage(result.reason)}）`];
          });
          if (failures.length < updates.length) businessQueryCache.invalidate(["products"]);
          if (failures.length) throw new Error(`已同步 ${updates.length - failures.length} 个产品。需要重试：${failures.join("、")}`);
        },
      );
      setStatus(`已同步 ${selectedLines.length} 行到产品库，后续同产品会沿用`);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "同步回产品" }));
      setStatus("同步回产品失败");
    } finally {
      setSyncingProducts(false);
    }
  }

  const buyerValues = {name: customerName, address: customerAddress, phone: customerPhone, consignee, mark};
  const matchedText = customerRead?.muledger_customer_id === muledgerCustomerId ? customerRead?.customer_text : undefined;
  const differences = matchedText ? buyerFields.filter(key => buyerValues[key] !== matchedText[key]) : [];

  function adoptBuyerFields(fields: BuyerField[]) {
    if (!matchedText || !ensurePiMutationAllowed()) return;
    const setters = {name: setCustomerName, address: setCustomerAddress, phone: setCustomerPhone, consignee: setConsignee};
    for (const field of fields) setters[field](matchedText[field]);
    markPiDraftDirty({saveImmediately: true});
    if (fields.length === differences.length) setReviewBuyer(false);
  }

  function applySelectedCustomer(read: CustomerProfileRead, profile?: MuLedgerOrderProfile) {
    const current = latestCustomerDraftRef.current;
    if (read.target_id !== current.piId || read.target_kind !== "pi") return;
    const sameCustomer = current.muledgerCustomerId === read.muledger_customer_id;
    const previous = sameCustomer && current.customerRead?.muledger_customer_id === read.muledger_customer_id
      ? current.customerRead.customer_text : undefined;
    const {text, conflicts} = mergePiBuyer({
      name: current.customerName, address: current.customerAddress, phone: current.customerPhone,
      consignee: current.consignee, mark: current.mark,
    }, previous, read.customer_text, Boolean(current.muledgerCustomerId) && !sameCustomer);
    const base = sameCustomer ? current : {
      ...current, ledgerDefaults: undefined, paidAmount: undefined, paidCurrency: undefined, markImageUrl: undefined,
    };
    const defaults = profile ? applyMuLedgerOrderProfileToPiDraft(base, profile) : base;
    const buyer = {
      customerId: read.customer_id, muledgerCustomerId: read.muledger_customer_id,
      customerMergeKey: read.customer_id, customerName: text.name, customerAddress: text.address,
      customerPhone: text.phone, mark: text.mark, consignee: text.consignee,
    };
    const draft = {...defaults, ...buyer, customerRead: read, piId: current.piId, orderNo: current.orderNo,
      legacyCustomerId: undefined, savedProfileReadId: read.read_id, markSyncState: "current", markSyncMessage: undefined,
      ledgerDefaults: {...defaults.ledgerDefaults, ...buyer, orderNo: current.orderNo}};
    applyDraftToForm(draft);
    markPiDraftDirty({saveImmediately: true});
    onPiDraftReady?.(draft);
    setReviewBuyer(conflicts.length > 0);
    setStatus(conflicts.length ? "已保留本单不同的内容，可逐项采用最新客户资料" : "客户资料已更新，本单内容可继续修改");
  }

  async function handleLookupOrderProfile(confirmed = false) {
    if (customerMatchRunningRef.current || !ensurePiMutationAllowed()) return;
    const current = latestCustomerDraftRef.current;
    const target = confirmed ? customerOrderRebind : {piId: current.piId, orderNo: current.orderNo, epoch: editorEpochRef.current};
    if (!target || !target.orderNo.trim()) return;
    const stillCurrent = () => target.epoch === editorEpochRef.current
      && latestCustomerDraftRef.current.piId === target.piId
      && latestCustomerDraftRef.current.orderNo === target.orderNo;
    customerMatchRunningRef.current = true;
    setLedgerLoading(true); setError(null); setLedgerMessage(""); setCustomerMatchFallback(false);
    try {
      let profile = confirmed ? customerOrderRebind?.profile : undefined;
      if (!profile) {
        const output = await fetchMuLedgerOrderProfilePreview({apiBaseUrl, orderNo: target.orderNo});
        if (!stillCurrent()) return;
        if (!output.found || !(output.profile?.muledger_customer_id || output.profile?.customer_id)) {
          setLedgerMessage(output.message || "ORDER NO 未匹配到唯一客户，可手动选择客户");
          setCustomerMatchFallback(true); return;
        }
        profile = output.profile;
      }
      const ledgerId = profile.muledger_customer_id || profile.customer_id;
      if (!ledgerId || !stillCurrent()) return;
      const boundId = latestCustomerDraftRef.current.muledgerCustomerId;
      if (boundId && boundId !== ledgerId && !confirmed) {
        setCustomerOrderRebind({...target, profile}); return;
      }
      await flushPiBeforeLeave();
      if (!stillCurrent()) return;
      const key = `${target.epoch}:${target.piId}:${target.orderNo}:${ledgerId}`;
      let requestId = customerMatchRequestIdsRef.current.get(key);
      if (!requestId) { requestId = crypto.randomUUID(); customerMatchRequestIdsRef.current.set(key, requestId); }
      const read = await captureCustomerProfile({apiBaseUrl, customerId: ledgerId, requestId,
        target: {target_kind: "pi", target_id: target.piId,
          expected_version: persistedPiUpdatedAtRef.current || "new", allow_rebind: confirmed}});
      if (!stillCurrent()) return;
      applySelectedCustomer(read, profile);
      customerMatchRequestIdsRef.current.delete(key);
      setCustomerOrderRebind(null);
    } catch (caught) {
      if (stillCurrent()) {
        const message = userFacingErrorMessage(caught, {action: "匹配客户"});
        setError(message); setLedgerMessage(message);
      }
    } finally {
      customerMatchRunningRef.current = false;
      setLedgerLoading(false);
    }
  }

  const totals = useMemo(
    () => summarizePiLines(lines, discountAmount),
    [discountAmount, lines],
  );
  const stickySummary = formatPiStickySummary({
    amount: money(totals.amount),
    packages: numberText(totals.packages),
    volume: numberText(totals.volume),
    grossWeight: piFooterIntegerText(totals.grossWeight),
    netWeight: piFooterIntegerText(totals.netWeight),
  });

  function piSummaryCells(kind: "discount" | "total") {
    return (
      <PersistentTableCells
        columns={piLineTable.columns}
        getPinnedCellState={piLineTable.getPinnedCellState}
        sourceColumns={piLineColumns}
      >
        <>
          {piLineColumns.map((column) => {
            let value: ReactNode = null;
            if (column.key === "englishName") {
              value = kind === "discount" ? "DISCOUNT" : "合计";
            } else if (column.key === "amount") {
              value = kind === "discount"
                ? formatPiDiscountAmount(discountAmount)
                : piFooterIntegerText(totals.amount);
            } else if (kind === "total" && column.key === "packages") {
              value = numberText(totals.packages);
            } else if (kind === "total" && column.key === "volume") {
              value = numberText(totals.volume);
            } else if (kind === "total" && column.key === "grossWeight") {
              value = piFooterIntegerText(totals.grossWeight);
            } else if (kind === "total" && column.key === "netWeight") {
              value = piFooterIntegerText(totals.netWeight);
            }
            return <td key={column.key}>{value}</td>;
          })}
        </>
      </PersistentTableCells>
    );
  }
  const piPdfPreviewUrl = (
    piPdfMeta ? generatedFileDataUrl(piPdfMeta, apiBaseUrl) : null
  ) ?? (
    piPdfPreviewFile ? generatedFileDataUrl(piPdfPreviewFile, apiBaseUrl) : null
  );

  function setCurrentPiPdfMeta(file: RealFlowFile | null) {
    piPdfStoragePathRef.current = file?.storage_path ?? "";
    piPdfPrefetchRef.current = null;
    setPiPdfMeta(file);
  }

  async function prefetchGeneratedPiPdf(targetPiId: string, fileMeta: RealFlowFile | null): Promise<RealFlowFile | null> {
    if (!fileMeta) {
      return null;
    }
    if (hasDurableFileIdentity(fileMeta)) {
      setPiPdfPreviewFile(fileMeta);
      return fileMeta;
    }
    const promise = fetchPiRecordFile({ apiBaseUrl, piId: targetPiId, kind: "pdf" });
    piPdfPrefetchRef.current = { path: fileMeta.storage_path, promise };
    try {
      const file = await promise;
      if (
        piPdfStoragePathRef.current === fileMeta.storage_path &&
        file.storage_path === fileMeta.storage_path
      ) {
        setPiPdfPreviewFile(file);
      }
      return file;
    } catch {
      return null;
    } finally {
      if (piPdfPrefetchRef.current?.promise === promise) {
        piPdfPrefetchRef.current = null;
      }
    }
  }

  async function loadCurrentPiPdfContent(): Promise<RealFlowFile | null> {
    if (!piPdfMeta) {
      return null;
    }
    if (hasDurableFileIdentity(piPdfMeta)) {
      setPiPdfPreviewFile(piPdfMeta);
      return piPdfMeta;
    }
    if (piPdfPreviewFile?.content_base64 && piPdfPreviewFile.storage_path === piPdfMeta.storage_path) {
      return piPdfPreviewFile;
    }
    const prefetched = piPdfPrefetchRef.current;
    if (prefetched?.path === piPdfMeta.storage_path) {
      const file = await prefetched.promise;
      if (file.storage_path === piPdfMeta.storage_path) {
        setPiPdfPreviewFile(file);
        return file;
      }
    }
    const file = await fetchPiRecordFile({ apiBaseUrl, piId: selectedPiId || piId, kind: "pdf" });
    setPiPdfPreviewFile(file);
    return file;
  }

  async function togglePiPdfPreview() {
    if (piPdfPreviewOpen) {
      setPiPdfPreviewOpen(false);
      return;
    }
    if (!storageFile.ensureReadable()) {
      return;
    }
    setPiPdfPreviewOpen(true);
    if (!piPdfMeta) {
      return;
    }
    setPiPdfPreviewLoading(true);
    setPiPdfPreviewError(null);
    try {
      await loadCurrentPiPdfContent();
    } catch (caught) {
      setPiPdfPreviewError(userFacingErrorMessage(caught, { action: "读取 PI PDF 预览" }));
    } finally {
      setPiPdfPreviewLoading(false);
    }
  }

  async function downloadCurrentPiPdf() {
    if (!storageFile.ensureReadable()) {
      return;
    }
    if (!piPdfMeta) {
      return;
    }
    setPiPdfPreviewError(null);
    try {
      const file = await loadCurrentPiPdfContent();
      if (file) {
        downloadGeneratedFile(file, apiBaseUrl);
      }
    } catch (caught) {
      setPiPdfPreviewError(userFacingErrorMessage(caught, { action: "下载 PI PDF" }));
    }
  }

  async function downloadCurrentPiXlsx() {
    if (!storageFile.ensureReadable()) {
      return;
    }
    if (!piXlsxMeta) {
      return;
    }
    setError(null);
    try {
      if (hasDurableFileIdentity(piXlsxMeta)) {
        downloadGeneratedFile(piXlsxMeta, apiBaseUrl);
        return;
      }
      const file = await fetchPiRecordFile({
        apiBaseUrl,
        piId: selectedPiId || piId,
        kind: "xlsx",
      });
      downloadGeneratedFile(file, apiBaseUrl);
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "下载 PI XLSX" }));
    }
  }

  function piLineImageInputItems(line: BusinessPiLineDraft): BusinessImageInputImage[] {
    const lineId = line.lineId ?? "";
    const pendingTasks = pendingPiImageUploads.get(lineId) ?? [];
    const pendingStoragePaths = new Set(
      pendingTasks.map((task) => task.storagePath).filter((value): value is string => Boolean(value)),
    );
    const persistedItems = piLineImageDisplayItems(line, apiBaseUrl)
      .filter((image) => !pendingStoragePaths.has(image.source))
      .map((image) => ({
        source: image.source,
        url: piImagePreviews.get(`${lineId}:${image.source}`)?.localUrl ?? image.url,
        alt: line.productName || line.itemNo || "PI 产品图",
      }));
    const uploadItems = pendingTasks.map<BusinessImageInputImage>((task) => {
      return {
        source: `pending:${task.uploadId}`,
        url: task.localUrl,
        alt: task.file.name || line.productName || line.itemNo || "待上传 PI 产品图",
        state: task.state,
        progress: task.progress,
        error: task.error,
        onRetry:
          task.state === "failed"
            ? () => retryPiImageUpload(lineId, task.uploadId)
            : undefined,
      };
    });
    return [...persistedItems, ...uploadItems];
  }

  const visiblePiRecords = filterBusinessRows(piRecords, {
    query: listQuery,
    selectedStatuses,
    getStatus: (record) => record.status,
    getSearchText: (record) => [
      record.order_no,
      record.customer_name ?? "",
      record.purchase_contract_no ?? "",
      record.remark ?? "",
      record.status,
    ].join("\n"),
  });
  const piStatusOptions = Array.from(
    new Set([...Object.keys(piRecordStatusCounts), ...piRecords.map((record) => record.status), ...selectedStatuses]),
  ).map((statusText) => ({ status: statusText, count: piRecordStatusCounts[statusText] }));

  function renderPiDirectoryCell(
    columnKey: string,
    record: PiRecordSummary,
    draft: PiDirectoryFieldDraft,
  ): ReactNode {
    switch (columnKey) {
      case "orderNo":
        return record.order_no;
      case "purchaseContractNo":
        return (
          <input
            aria-label={`${record.order_no} 采购合同号`}
            className="piRecordContractInput"
            readOnly={storageMutation.blocked}
            title={storageMutation.blocked ? storageMutation.reason : undefined}
            value={draft.purchaseContractNo}
            onBlur={() => void savePiDirectoryField(record, "purchaseContractNo")}
            onChange={(event) => updatePiDirectoryDraft(record.pi_id, "purchaseContractNo", event.target.value)}
          />
        );
      case "totalAmount":
        return formatColumnNumber(record.total_amount, displayPreferences, "pi-record-directory", "totalAmount");
      case "totalVolume":
        return formatColumnNumber(record.total_volume, displayPreferences, "pi-record-directory", "totalVolume");
      case "createdAt":
        return formatBusinessDateTime(record.created_at);
      case "status":
        return <BusinessStatusBadge status={record.status} />;
      case "actions":
        return (
          <div className="tableActionCell">
            <button
              className="secondaryButton denseTableButton"
              disabled={recordDetailLoading}
              type="button"
              onClick={() => openPiRecord(record.pi_id)}
            >
              打开
            </button>
            <button
              className="secondaryButton denseTableButton dangerButton"
              disabled={recordListLoading || fileMutation.blocked}
              title={fileMutation.blocked ? fileMutation.reason : "删除 PI"}
              type="button"
              onClick={() => deletePiRecord(record)}
            >
              删除
            </button>
          </div>
        );
      case "remark":
        return (
          <input
            aria-label={`${record.order_no} 备注`}
            className="piRecordContractInput"
            readOnly={storageMutation.blocked}
            title={storageMutation.blocked ? storageMutation.reason : undefined}
            value={draft.remark}
            onBlur={() => void savePiDirectoryField(record, "remark")}
            onChange={(event) => updatePiDirectoryDraft(record.pi_id, "remark", event.target.value)}
          />
        );
      default:
        return null;
    }
  }

  const piDirectoryDataColumns: Array<BusinessDataTableColumn<PiRecordSummary>> = piDirectoryColumns.map((column) => ({
    ...column,
    cell: (record, columnKey) => renderPiDirectoryCell(columnKey, record, piDirectoryDraft(record)),
  }));

  if (!selectedPiId) {
    return (
      <WorkspacePage
        title="报价与 PI"
        blurb={STEP_BLURBS.pi}
        step={{ index: 1, total: 6, label: "报价与 PI" }}
        primaryActions={
          <button
            disabled={storageMutation.blocked}
            title={storageMutation.blocked ? storageMutation.reason : "新建 PI"}
            type="button"
            onClick={startNewPi}
          >
            新建 PI
          </button>
        }
      >
        <AutosaveStatus dirty={piDirectoryPendingRef.current.size > 0} saving={piDirectorySaving > 0} failed={piDirectorySaveFailures.failedKeys.size > 0}
          onRetry={() => void Promise.all([...piDirectoryPendingRef.current.keys()].map(flushPiDirectorySave))} />
        <BusinessListToolbar
          ariaLabel="PI 状态筛选与搜索"
          backendSearchActive={backendSearch !== null}
          loading={recordListLoading}
          query={listQuery}
          searchPlaceholder="搜索 ORDER NO、客户、采购合同号或备注"
          selectedStatuses={selectedStatuses}
          statusOptions={piStatusOptions}
          onClear={clearPiDirectorySearch}
          onQueryChange={(query) => {
            setListQuery(query);
            setListState({ query });
          }}
          onSearch={runPiDirectoryBackendSearch}
          onToggleStatus={(statusText) => {
            const next = toggleStatusSelection(selectedStatuses, statusText);
            setSelectedStatuses(next);
            setListState({ statuses: [...next].sort() });
          }}
        />
        {recordListError && (
          <div role="alert" className="fieldError">
            {recordListError}{" "}
            <button type="button" className="secondaryButton" disabled={recordListLoading}
              onClick={runPiDirectoryBackendSearch}>重试读取</button>
          </div>
        )}
        <BusinessDataTable
          ariaLabel="PI 汇总表"
          columns={piDirectoryDataColumns}
          emptyText={recordListError ? "目录暂时无法读取" : listQuery.trim() || selectedStatuses.size ? "当前筛选无匹配 PI" : "暂无 PI，点击新建 PI 开始"}
          getRowKey={(record) => record.pi_id}
          loading={recordListLoading && !piRecords.length}
          rows={recordListError ? [] : visiblePiRecords}
          scrollContainerRef={scrollContainerRef}
          skeletonRows={8}
          tableClassName="responsiveBusinessTable piRecordTable"
          tableKey="pi-record-directory"
          wrapClassName="compactTableWrap responsiveTableWrap piRecordTableWrap"
          toolbar={({ resetWidths, columnSettings }) => <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />}
        />
        <div className="businessTablePager">
          <span>
            第 {piRecordPageIndex + 1} 页 · 显示 {visiblePiRecords.length}/{piRecordTotal}
          </span>
          <button
            className="secondaryButton"
            disabled={recordListLoading || piRecordPageIndex <= 0}
            type="button"
            onClick={() => movePiRecordPage("prev")}
          >
            上一页
          </button>
          <button
            className="secondaryButton"
            disabled={recordListLoading || !piRecordHasMore}
            type="button"
            onClick={() => movePiRecordPage("next")}
          >
            下一页
          </button>
        </div>
      </WorkspacePage>
    );
  }

  return (
    <WorkspacePage
      title="报价与 PI"
      blurb={STEP_BLURBS.pi}
      step={{ index: 1, total: 6, label: "报价与 PI" }}
      primaryActions={
        <>
          <button
            className="secondaryButton"
            title="返回 PI 列表"
            type="button"
            onClick={returnToPiDirectory}
          >
            返回列表
          </button>
          {persistedPiIdRef.current && <OrderTrace kind="pi" id={persistedPiIdRef.current} />}
          <button
            className="secondaryButton"
            disabled={!orderNo.trim() || lineOrderConflictLocked || storageMutation.blocked}
            title={storageMutation.blocked ? storageMutation.reason : "保存 PI 草稿"}
            type="button"
            onClick={() => {
              saveCurrentPiDraft()
                .then(() => setStatus("PI 草稿已保存"))
                .catch((caught) => {
                  setError(userFacingErrorMessage(caught, { action: "保存 PI 草稿" }));
                  setStatus("PI 草稿保存失败");
                });
            }}
          >
            保存草稿
          </button>
        </>
      }
    >

      {reviewBuyer && matchedText && differences.length ? (
        <BusinessDialog title="核对客户资料" size="large" onCancel={() => setReviewBuyer(false)}
          description="以下内容与本次匹配的客户资料不同，已保留本单填写的值。"
          footer={<div className="compactActionLine">
            <button type="button" className="secondaryButton" onClick={() => setReviewBuyer(false)}>保留本单内容</button>
            <button type="button" className="primaryButton" disabled={storageMutation.blocked}
              onClick={() => adoptBuyerFields(differences)}>全部采用最新资料</button>
          </div>}>
          {differences.map(key => <section className="formSection" key={key} style={{overflowWrap:"anywhere"}}>
            <strong>{buyerLabels[key]}</strong>
            <div>本单　{buyerValues[key] || "（空白）"}</div>
            <div>最新　{matchedText[key] || "（空白）"}</div>
            <button type="button" className="secondaryButton" disabled={storageMutation.blocked}
              onClick={() => adoptBuyerFields([key])}>采用最新{buyerLabels[key]}</button>
          </section>)}
        </BusinessDialog>
      ) : null}
      {customerPickerOpen ? <CustomerIdentityPicker apiBaseUrl={apiBaseUrl} boundCustomerId={muledgerCustomerId}
        onCancel={() => setCustomerPickerOpen(false)} onSelect={read => {
          if (latestCustomerDraftRef.current.orderNo === orderNo && latestCustomerDraftRef.current.piId === piId) applySelectedCustomer(read);
        }}
        prepareTarget={async () => {
          await flushPiBeforeLeave();
          return {target_kind: "pi", target_id: piId, expected_version: persistedPiUpdatedAtRef.current || "new"};
        }} /> : null}
      {customerOrderRebind ? <BusinessDialog title="确认更换客户" onCancel={ledgerLoading ? undefined : () => setCustomerOrderRebind(null)}>
        <p>ORDER NO 匹配到 {customerOrderRebind.profile.customer_name || customerOrderRebind.profile.customer_id}。确认后更换当前 PI 的客户；已保存的下游单据保持原客户。</p>
        <div className="compactActionLine">
          <button type="button" className="primaryButton" disabled={ledgerLoading || storageMutation.blocked}
            onClick={() => void handleLookupOrderProfile(true)}>确认更换客户</button>
          <button type="button" className="secondaryButton" disabled={ledgerLoading} onClick={() => setCustomerOrderRebind(null)}>取消</button>
        </div>
      </BusinessDialog> : null}
      <AutosaveStatus dirty={editRevisionRef.current > persistedRevisionRef.current || piLinePriceBaselineRef.current.size > 0}
        saving={piDraftSaving || Boolean(savingPiLinePriceKey)} failed={piSaveFailures.failedKeys.size > 0} saved={Boolean(persistedPiIdRef.current)}
        onRetry={() => void flushPiBeforeLeave().catch(caught => setError(userFacingErrorMessage(caught)))} />
      <form className="formSection piEditorForm" onBlur={handlePiEditorBlur} onSubmit={handleGenerate}>
        {differences.length ? <div className="compactActionLine">
          <button type="button" className="secondaryButton" onClick={() => setReviewBuyer(true)}>查看客户资料差异（{differences.length}）</button>
        </div> : null}
        <div className="fieldGrid piHeaderGrid">
          <div className="formField orderNoSyncField">
            <span>客户 ORDER NO</span>
            <div className="inlineInputAction">
              <input
                aria-label="客户 ORDER NO"
                data-pi-draft-input="true"
                readOnly={storageMutation.blocked}
                value={orderNo}
                onChange={(event) => updatePiHeaderField(setOrderNo, event.target.value)}
              />
              <button
                className="secondaryButton"
                disabled={storageMutation.blocked || ledgerLoading || !orderNo.trim()}
                type="button"
                onClick={() => void handleLookupOrderProfile()}
              >
                {ledgerLoading ? "匹配中" : "匹配客户"}
              </button>
              {customerMatchFallback ? <button type="button" className="secondaryButton"
                disabled={storageMutation.blocked || ledgerLoading} onClick={() => setCustomerPickerOpen(true)}>选择客户</button> : null}
            </div>
          </div>
          <label>
            <span>客户名称</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} value={customerName} onChange={(event) => updatePiHeaderField(setCustomerName, event.target.value)} />
          </label>
          <label>
            <span>客户电话</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} value={customerPhone} onChange={(event) => updatePiHeaderField(setCustomerPhone, event.target.value)} />
          </label>
          <label>
            <span>贸易条款</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} value={tradeTerms} onChange={(event) => updatePiHeaderField(setTradeTerms, event.target.value)} />
          </label>
          <label>
            <span>付款条款</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} value={paymentTerms} onChange={(event) => updatePiHeaderField(setPaymentTerms, event.target.value)} />
          </label>
          <label>
            <span>客户地址</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} value={customerAddress} onChange={(event) => updatePiHeaderField(setCustomerAddress, event.target.value)} />
          </label>
          <label>
            <span>收货人</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} list="pi-buyer-consignees" value={consignee} onChange={(event) => updatePiHeaderField(setConsignee, event.target.value)} />
          </label>
          <datalist id="pi-buyer-consignees">
            {customerRead?.profile?.consignees?.map(value => <option key={value} value={value} />)}
          </datalist>
          <label>
            <span>折扣金额</span>
            <input
              aria-invalid={Boolean(discountError)}
              data-pi-discount="true"
              data-pi-draft-input="true"
              inputMode="decimal"
              readOnly={storageMutation.blocked}
              value={discountAmount}
              onChange={(event) => {
                updatePiHeaderField(setDiscountAmount, event.target.value);
                setDiscountError(piDiscountValidationError(linesRef.current, event.target.value));
              }}
            />
            {discountError ? <small className="errorText">{discountError}</small> : null}
          </label>
          <label>
            <span>备注</span>
            <input
              data-pi-draft-input="true"
              readOnly={storageMutation.blocked}
              value={detailRemark}
              onChange={(event) => updatePiHeaderField(setDetailRemark, event.target.value)}
            />
          </label>
        </div>
        <div className="piExchangeRow">
          <label className="piExchangeMark">
            <span>唛头</span>
            <input data-pi-draft-input="true" readOnly title="唛头随客户资料更新" value={mark} onChange={(event) => updatePiHeaderField(setMark, event.target.value)} />
            {markSyncMessage ? <small className="errorText" role="status">{markSyncMessage}</small> : null}
          </label>
          <label className="piExchangeDelivery">
            <span>交期</span>
            <input data-pi-draft-input="true" readOnly={storageMutation.blocked} type="date" value={deliveryDate} onChange={(event) => updatePiHeaderField(setDeliveryDate, event.target.value)} />
          </label>
          <label className="piExchangeRate">
            <span>美元/人民币结汇汇率</span>
            <input readOnly={storageMutation.blocked} value={exchangeRate} onChange={(event) => setExchangeRate(event.target.value)} />
          </label>
          <div className="piExchangeSave">
            <span className="piExchangeStatus">{exchangeStatus}</span>
            <button
              className="secondaryButton piExchangeSaveBtn"
              disabled={savingExchangeRate || !exchangeRate.trim() || storageMutation.blocked}
              title={storageMutation.blocked ? storageMutation.reason : "保存汇率"}
              type="button"
              onClick={handleSaveExchangeRate}
            >
              {savingExchangeRate ? "保存中" : "保存汇率"}
            </button>
          </div>
        </div>
        {priceModifiedAfterHandoff ? (
          <div className="piPriceModifiedNotice" role="status">PI价格修改过</div>
        ) : null}

        <div className="piProductStickyToolbar">
          <div className="productCatalogInline">
            <ProductCatalogGallery
              apiBaseUrl={apiBaseUrl}
              autoLoad={false}
              catalogSort="pi_usage"
              collapsible
              customerKey={muledgerCustomerId || customerMergeKey || customerName || orderNo}
              inlinePager
              pagerTrailingAction={(
                <button
                  className="secondaryButton piAddToDetailBtn"
                  disabled={!selectedCatalogProducts.length || lineOrderConflictLocked || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : "加入 PI 明细"}
                  type="button"
                  onClick={addSelectedCatalogProducts}
                >
                  加入（{selectedCatalogProducts.length}）
                </button>
              )}
              selectable
              selectedIds={selectedCatalogProducts.map((product) => product.product_id)}
              onSelectionChange={setSelectedCatalogProducts}
            />
          </div>
        </div>

        <details className="fieldAuthorityHint">
          <summary>ⓘ 字段去向说明</summary>
          <p>数量、单价、颜色明细只属于本单。英文规格、包装、箱规等产品资料默认只改本单；勾选行后点「同步回产品」才回写产品库。</p>
        </details>

        <TableColumnWidthToolbar onReset={piLineTable.resetWidths} columnSettings={piLineTable.columnSettings} />
        <DndContext
          collisionDetection={closestCenter}
          sensors={piLineSensors}
          onDragCancel={handlePiLineDragCancel}
          onDragEnd={handlePiLineDragEnd}
          onDragStart={handlePiLineDragStart}
        >
          <div
            className="denseBusinessTableWrap piLineTableWrap"
            data-business-table-scroll-container="true"
            ref={piLineTable.attachScrollContainer}
            style={piLinePresentationStyle}
          >
            <table ref={piHighlightRef} className="denseBusinessTable piLineTable resizableBusinessTable" style={piLineTable.tableStyle} aria-label="PI 明细" onPaste={handleItemsTablePaste}>
              <PersistentTableColGroup columns={piLineTable.columns} widths={piLineTable.widths} />
              <thead>
                <tr>
                  {piLineTable.columns.map((column, index) => {
                    const pinState = piLineTable.getPinnedCellState(column.key);
                    return (
                      <ResizableHeaderCell
                        className={column.key === "actions" ? "piLineActionHeader" : undefined}
                        column={column}
                        index={index}
                        key={column.key}
                        onResizeStart={piLineTable.startResize}
                        pin={pinState.pin}
                        pinEdge={pinState.pinEdge}
                        style={pinState.style}
                      />
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                <SortableContext items={sortablePiLineIds} strategy={verticalListSortingStrategy}>
                {lines.map((line, index) => {
                const changedProductFacts = new Set(changedFactKeys(line, line.productFactBaseline));
                const factCell = (fieldKey: string, children: ReactNode) => (
                  <td className="piLineFactCell">
                    {children}
                    {changedProductFacts.has(fieldKey) ? (
                      <span className="cellOverrideBadge" title={writebackHint(fieldKey)} aria-label="本单已改" />
                    ) : null}
                  </td>
                );
                const lineLocked = line.locked === true;
                const lockedReason = line.lockedReason || "已生成采购订单，只读";
                const activeSequence = activePiLineSequence(lines, line.lineId);
                const priceReadOnly = Boolean(
                  storageMutation.blocked || lineOrderSaving || (lineLocked && line.priceEditable !== true),
                );
                const priceLockedReason = line.priceLockedReason || lockedReason;
                const itemNoText = line.itemNo.trim() || "-";
                const rowClassName = [
                  "businessRow",
                  line.enabled === false ? "piLineDisabled" : "",
                  lineLocked ? "piLineLocked" : "",
                  line.sourceProductDeleted ? "sourceDeletedRow" : "",
                ].filter(Boolean).join(" ") || undefined;
                return (
                <SortableBusinessTableRow
                  className={rowClassName}
                  disabled={lineLocked || lineOrderSaving || !line.lineId || storageMutation.blocked}
                  id={line.lineId ?? ""}
                  key={line.lineId}
                  data-row-key={line.lineId}
                >
                  {(dragHandleProps) => (
                  <PersistentTableCells
                    columns={piLineTable.columns}
                    getPinnedCellState={piLineTable.getPinnedCellState}
                    sourceColumns={piLineColumns}
                  >
                  <>
                  <td className="piLineSyncCell">
                    <input
                      aria-label={`同步第 ${index + 1} 行到产品库`}
                      checked={Boolean(line.syncToProduct)}
                      disabled={lineLocked || !line.productId || storageMutation.blocked}
                      type="checkbox"
                      onChange={(event) => toggleLineProductSync(index, event.target.checked)}
                    />
                  </td>
                  <td className="piLineSequenceCell">
                    <button
                      {...dragHandleProps.attributes}
                      {...dragHandleProps.listeners}
                      aria-label={`拖动第 ${index + 1} 行 PI 明细调整顺序`}
                      className="piLineDragHandle"
                      disabled={lineLocked || lineOrderSaving || !line.lineId || storageMutation.blocked}
                      ref={dragHandleProps.setActivatorNodeRef}
                      title={lineLocked ? lockedReason : lineOrderSaving ? "正在保存顺序" : "拖动调整顺序"}
                      type="button"
                    >
                      <GripVertical aria-hidden="true" size={12} strokeWidth={2} />
                      <span>{activeSequence ?? ""}</span>
                    </button>
                  </td>
                  {factCell(
                    "productName",
                    <textarea className="cellInput piEnglishNameInput" readOnly={lineLocked} value={line.productName} {...piGridInputAttrs(index, "productName")} onChange={(event) => updateLine(index, "productName", event.target.value)} />
                  )}
                  {factCell(
                    "specification",
                    <textarea className="cellInput" readOnly={lineLocked} value={line.specification || ""} {...piGridInputAttrs(index, "specification")} onChange={(event) => updateLine(index, "specification", event.target.value)} />
                  )}
                  {factCell(
                    "englishPacking",
                    <textarea className="cellInput" readOnly={lineLocked} value={line.englishPacking || ""} {...piGridInputAttrs(index, "englishPacking")} onChange={(event) => updateLine(index, "englishPacking", event.target.value)} />
                  )}
                  <td>
                    <div className="piLineImageCell">
                      <BusinessImageInput
                        disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked}
                        images={piLineImageInputItems(line)}
                        label={`第 ${index + 1} 行 PI 产品图片`}
                        multiple
                        onFiles={(files) => addPiLineImages(line.lineId ?? "", files)}
                        onRemove={lineLocked || lineOrderConflictLocked ? undefined : (source) => removePiLineImage(line.lineId ?? "", source)}
                      />
                      <button
                        aria-label={`第 ${index + 1} 行${line.largeImage === true ? "恢复标准图片" : "使用大图"}`}
                        aria-pressed={line.largeImage === true}
                        className="piLineLargeImageToggle"
                      disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked}
                      title={storageMutation.blocked ? storageMutation.reason : line.largeImage === true ? "当前 PI 行使用大图，点击恢复标准图片" : "当前 PI 行使用标准图片，点击切换大图"}
                        type="button"
                        onClick={() => updateLineLargeImage(index)}
                      >
                        <Maximize2 aria-hidden="true" size={13} strokeWidth={2} />
                      </button>
                    </div>
                  </td>
                  <td>
                    <textarea className="cellInput" readOnly={lineLocked} value={line.colorDetail} {...piGridInputAttrs(index, "colorDetail")} onChange={(event) => updateLine(index, "colorDetail", event.target.value)} />
                  </td>
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="quantity" value={String(line.quantity ?? "")} {...piGridInputAttrs(index, "quantity")} onValueChange={(value) => updateLine(index, "quantity", value)} />
                  </td>
                  <td>
                    <input className="cellInput" readOnly={lineLocked} value={line.unit} {...piGridInputAttrs(index, "unit")} onChange={(event) => updateLine(index, "unit", event.target.value)} />
                  </td>
                  <td>
                    <DisplayNumberInput
                      className="cellInput"
                      tableKey="pi-line"
                      fieldKey="unitPrice"
                      readOnly={priceReadOnly}
                      title={priceReadOnly ? priceLockedReason : undefined}
                      value={String(line.unitPrice ?? "")}
                      {...piGridInputAttrs(index, "unitPrice")}
                      data-pi-line-price={lineLocked ? "true" : undefined}
                      onBlur={() => void handlePiLinePriceBlur(line.lineId ?? "", "unitPrice")}
                      onValueChange={(value) => updateLinePrice(index, "unitPrice", value)}
                    />
                  </td>
                  <td>
                    <DisplayNumberInput
                      className="cellInput"
                      tableKey="pi-line"
                      fieldKey="purchaseUnitPrice"
                      readOnly={priceReadOnly}
                      title={priceReadOnly ? priceLockedReason : undefined}
                      value={String(line.purchaseUnitPrice ?? "")}
                      {...piGridInputAttrs(index, "purchaseUnitPrice")}
                      data-pi-line-price={lineLocked ? "true" : undefined}
                      onBlur={() => void handlePiLinePriceBlur(line.lineId ?? "", "purchaseUnitPrice")}
                      onValueChange={(value) => updateLinePrice(index, "purchaseUnitPrice", value)}
                    />
                  </td>
                  <td>
                    {(() => {
                      const marginText = grossMarginPercent({ purchaseUnitPrice: line.purchaseUnitPrice, exchangeRate, unitPrice: line.unitPrice });
                      return marginText ? `${formatPiNumber("margin", Number.parseFloat(marginText))}%` : "";
                    })()}
                  </td>
                  <td>{money(Number(line.quantity) * Number(line.unitPrice))}</td>
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="packages" value={String(line.packages ?? "")} {...piGridInputAttrs(index, "packages")} onValueChange={(value) => updateLine(index, "packages", value)} />
                  </td>
                  {factCell(
                    "outerCapacity",
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="outerCapacity" value={String(line.outerCapacity ?? "")} {...piGridInputAttrs(index, "outerCapacity")} onValueChange={(value) => updateLine(index, "outerCapacity", value)} />
                  )}
                  {factCell(
                    "cartonDimensions",
                    <input
                      className="cellInput"
                      {...piGridInputAttrs(index, "cartonDimensions")}
                      placeholder="长*宽*高"
                      readOnly={lineLocked}
                      value={line.cartonDimensions ?? [line.outerLength, line.outerWidth, line.outerHeight].filter(Boolean).join("*")}
                      onBlur={() => applyDimensions(index)}
                      onChange={(event) => updateLine(index, "cartonDimensions", event.target.value)}
                    />
                  )}
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="outerVolume" value={String(line.outerVolume ?? "")} {...piGridInputAttrs(index, "outerVolume")} onValueChange={(value) => updateLine(index, "outerVolume", value)} />
                  </td>
                  {factCell(
                    "outerGrossWeight",
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="outerGrossWeight" value={String(line.outerGrossWeight ?? "")} {...piGridInputAttrs(index, "outerGrossWeight")} onValueChange={(value) => updateLine(index, "outerGrossWeight", value)} />
                  )}
                  {factCell(
                    "outerNetWeight",
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="outerNetWeight" value={String(line.outerNetWeight ?? "")} {...piGridInputAttrs(index, "outerNetWeight")} onValueChange={(value) => updateLine(index, "outerNetWeight", value)} />
                  )}
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="volume" value={String(line.volume ?? "")} {...piGridInputAttrs(index, "volume")} onValueChange={(value) => updateLine(index, "volume", value)} />
                  </td>
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="grossWeight" value={String(line.grossWeight ?? "")} {...piGridInputAttrs(index, "grossWeight")} onValueChange={(value) => updateLine(index, "grossWeight", value)} />
                  </td>
                  <td>
                    <DisplayNumberInput className="cellInput" readOnly={lineLocked} tableKey="pi-line" fieldKey="netWeight" value={String(line.netWeight ?? "")} {...piGridInputAttrs(index, "netWeight")} onValueChange={(value) => updateLine(index, "netWeight", value)} />
                  </td>
                  {factCell(
                    "moqRemark",
                    <input className="cellInput" readOnly={lineLocked} value={line.moqRemark ?? ""} {...piGridInputAttrs(index, "moqRemark")} onChange={(event) => updateLine(index, "moqRemark", event.target.value)} />
                  )}
                  <td className="piLineItemNoCell">{itemNoText}</td>
                  <td className="piLineActionCell">
                    {line.sourceProductDeleted ? (
                      <span
                        className="sourceDeletedWarning"
                        title={line.sourceProductDeletedMessage || PI_DELETED_PRODUCT_MESSAGE}
                      >
                        来源产品已删除
                      </span>
                    ) : null}
                    {lineLocked ? (
                      <span className="piLineLockBadge" title={lockedReason} aria-label={lockedReason}>
                        <LockKeyhole aria-hidden="true" size={12} />
                      </span>
                    ) : null}
                    <button
                      aria-label={`第 ${index + 1} 行挑选最近图片`}
                      className="secondaryButton denseTableButton piLineRecentImageButton"
                      disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked || !(line.productId.trim() || line.itemNo.trim())}
                      title={storageMutation.blocked ? storageMutation.reason : lineLocked ? lockedReason : line.productId.trim() || line.itemNo.trim() ? "从历史 PI 挑选该产品图片" : "先填产品/货号"}
                      type="button"
                      onClick={() => openRecentImagePicker(line.lineId ?? "")}
                    >
                      <Images aria-hidden="true" size={14} />
                    </button>
                    <button
                      aria-checked={line.enabled !== false}
                      aria-label={`第 ${index + 1} 行 启用/禁用`}
                      className="piLineEnableSwitch"
                      disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked}
                      role="switch"
                      title={storageMutation.blocked ? storageMutation.reason : lineLocked ? lockedReason : line.enabled === false ? "启用该行" : "禁用该行"}
                      type="button"
                      onClick={() => updateLineEnabled(index, line.enabled === false)}
                    />
                    <button
                      aria-label={`删除第 ${index + 1} 行 PI 明细`}
                      className="secondaryButton denseTableButton piLineDeleteButton"
                      disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked}
                      title={storageMutation.blocked ? storageMutation.reason : lineLocked ? lockedReason : "删除"}
                      type="button"
                      onClick={() => removeLine(index)}
                    >
                      <Trash2 aria-hidden="true" size={14} />
                    </button>
                    <button
                      aria-label={`恢复第 ${index + 1} 行产品库资料`}
                      className="secondaryButton denseTableButton piLineRefreshProductButton"
                      disabled={lineLocked || lineOrderConflictLocked || storageMutation.blocked || piImageUploadsBlocking || refreshingProductLineId === line.lineId || !piId || !line.productId.trim()}
                      title={
                        storageMutation.blocked
                          ? storageMutation.reason
                          : lineLocked
                          ? lockedReason
                          : piImageUploadsBlocking
                            ? "图片上传和 PI 关联保存完成后再恢复产品库资料"
                          : line.productId.trim()
                            ? "恢复产品库资料（保留售价、数量、颜色和当前图片）"
                            : "先关联产品库产品"
                      }
                      type="button"
                      onClick={() => void refreshLineProductSource(line.lineId ?? "")}
                    >
                      <RefreshCw aria-hidden="true" size={14} strokeWidth={2} />
                    </button>
                    <button
                      aria-label={`维护第 ${index + 1} 行产品`}
                      className="secondaryButton denseTableButton piLineMaintenanceButton"
                      disabled={!line.productId.trim() || line.sourceProductDeleted === true}
                      title={line.sourceProductDeleted ? "来源产品已删除" : line.productId.trim() ? "打开产品最近报价" : "该行未关联产品库"}
                      type="button"
                      onClick={() => setMaintenanceProductId(line.productId)}
                    >
                      <Settings aria-hidden="true" size={14} strokeWidth={2} />
                    </button>
                  </td>
                  </>
                  </PersistentTableCells>
                  )}
                </SortableBusinessTableRow>
                );
              })}
                </SortableContext>
                {totals.discountAmount !== 0 ? (
                  <tr className="piDiscountRow" aria-label="PI 折扣">
                    {piSummaryCells("discount")}
                  </tr>
                ) : null}
                <tr className="totalRow">
                  {piSummaryCells("total")}
                </tr>
              </tbody>
            </table>
          </div>
        </DndContext>

        <div className="actionBar">
          {lines.some(line => line.syncToProduct && !line.locked && line.productId) ? <button className="secondaryButton" disabled={syncingProducts || lineOrderConflictLocked || storageMutation.blocked} title={storageMutation.blocked ? storageMutation.reason : "同步回产品"} type="button" onClick={syncSelectedPiLinesToProducts}>
            同步回产品
          </button> : null}
          <button disabled={loading || piGenerationPending || lineOrderConflictLocked || fileMutation.blocked || piImageUploadsBlocking || !orderNo.trim() || lines.length === 0} title={fileMutation.blocked ? fileMutation.reason : "生成 PI PDF"} type="submit">
            {loading ? "准备 PI 文件中" : piGenerationPending ? "PI 文件后台生成中" : "生成 PI PDF"}
          </button>
          {(!hasGeneratedPurchaseLines || pendingPurchaseLines.length > 0) && (
            <button className="secondaryButton" type="button"
              disabled={transferringPurchase || lineOrderConflictLocked || storageMutation.blocked || piImageUploadsBlocking || !onGoToPurchaseOrder || !orderNo.trim() || !pendingPurchaseLines.length}
              title={storageMutation.blocked ? storageMutation.reason : undefined}
              onClick={() => void handleConvertToPurchaseOrder()}>
              {hasGeneratedPurchaseLines ? "生成采购明细（新增行）" : "生成采购明细"}
            </button>
          )}
        </div>
        <div className="piStickySummary" role="status">{stickySummary}</div>
        {ledgerMessage ? <p className="emptyLine">{ledgerMessage}</p> : null}
      </form>

      {maintenanceProductId ? (
        <ProductMaintenanceModal
          apiBaseUrl={apiBaseUrl}
          initialSection="transaction"
          initialTransactionTab="sales"
          productId={maintenanceProductId}
          onClose={() => setMaintenanceProductId("")}
          onSaved={(productId) => {
            businessQueryCache.invalidate(["products"]);
            setStatus(`产品 ${productId} 已保存；当前 PI 行保持不变，需要更新时点击刷新`);
          }}
        />
      ) : null}

      {recentImagePicker ? (
        <BusinessDialog
          bodyClassName="recentPiImagePickerModal"
          className="recentPiImagePickerDialog"
          description={`${[recentImagePicker.productName || "当前产品", recentImagePicker.itemNo].filter(Boolean).join(" · ")}${
            recentImagePicker.totalPiCount ? ` · ${recentImagePicker.totalPiCount} 组历史订单图片` : ""
          }`}
          headerAction={(
            <button
              aria-label="关闭最近 PI 图片"
              className="iconButton"
              type="button"
              onClick={() => void requestCloseRecentImagePicker()}
            >
              <X aria-hidden="true" size={16} />
            </button>
          )}
          size="wide"
          title="挑选最近 PI 图片"
          onCancel={() => void requestCloseRecentImagePicker()}
        >
            <div className="compactActionLine recentPiImageFilter">
              <button className="secondaryButton" type="button" aria-pressed={recentImagePicker.sameCustomer}
                disabled={recentImagePicker.loading || !(recentImagePicker.customerId || recentImagePicker.ledgerCustomerId)}
                title={recentImagePicker.customerId || recentImagePicker.ledgerCustomerId ? "按当前 PI 的客户身份筛选" : "当前 PI 尚未关联客户，请先同步客户"}
                onClick={toggleRecentImageCustomer}>仅看当前客户</button>
              <small>{recentImagePicker.sameCustomer ? "当前客户 · 同一产品" : "所有客户 · 同一产品"}</small>
            </div>
            <div className="recentPiImageSelectionTray">
              <div>
                <strong>已选 {selectedRecentImages.size} 张</strong>
                <small>翻页后仍会保留，确认后插入当前行</small>
              </div>
              {selectedRecentImageList.length ? (
                <div className="recentPiImageSelectionThumbs" aria-label="已选图片">
                  {selectedRecentImageList.map((image) => (
                    <span className="recentPiImageSelectionThumb" key={image.path}>
                      <button
                        aria-label="查看已选图片大图"
                        className="recentPiImageSelectionPreviewButton"
                        type="button"
                        onClick={() => openRecentImagePreview(image)}
                      >
                        <StorageAwareImage alt="已选历史 PI 图片" src={image.url} />
                      </button>
                      <button
                        aria-label="移除已选图片"
                        className="recentPiImageSelectionRemove"
                        type="button"
                        onClick={() => removeRecentImageSelection(image.path)}
                      >
                        <X aria-hidden="true" size={12} />
                      </button>
                    </span>
                  ))}
                </div>
              ) : (
                <p className="recentPiImageSelectionEmpty">点图片或「本单全选」加入托盘</p>
              )}
              <button className="secondaryButton" disabled={!selectedRecentImages.size} type="button" onClick={clearSelectedRecentImages}>
                清空已选
              </button>
            </div>

            {recentImagePicker.error ? <p className="errorLine">{recentImagePicker.error}</p> : null}
            {recentImagePicker.loaded && !recentImagePicker.loading && !recentImagePicker.groups.length ? (
              <div className="recentPiImageEmptyState">
                <strong>该产品暂无历史 PI 图片</strong>
                <span>换一个产品或货号后再试</span>
              </div>
            ) : null}
            {recentImagePicker.loading && !recentImagePicker.loaded ? (
              <div className="recentPiImageLoadingState">
                <span className="recentPiImageSpinner" aria-hidden="true" />
                <strong>正在加载历史 PI 图片</strong>
              </div>
            ) : null}

            <div className="recentPiImageGroupList">
              {recentImagePicker.groups.map((group) => {
                const collapsed = recentImageCollapsedPiIds.has(group.pi_id);
                const selectableImages = selectableRecentImages(group);
                const selectedCount = selectedRecentImageCountForGroup(group);
                const allSelected = selectableImages.length > 0 && selectedCount === selectableImages.length;
                return (
                  <section className="recentPiImageGroup" key={group.pi_id}>
                    <div className="recentPiImageGroupHeader">
                      <button
                        className="recentPiImageGroupToggle"
                        type="button"
                        onClick={() => toggleRecentImagePiCollapse(group.pi_id)}
                      >
                        <span>{collapsed ? "▸" : "▾"}</span>
                        <strong>{group.order_no || group.pi_id}</strong>
                      </button>
                      <small>
                        {group.source_kind === "shipment" ? `出货补充${group.invoice_no ? ` · ${group.invoice_no}` : ""}` : "PI 图片"} · {" "}
                        {formatDateOnly(group.created_at)} · {group.images.length} 张（已选 {selectedCount}）
                      </small>
                      <button
                        className="secondaryButton denseTableButton recentPiImageGroupSelectButton"
                        disabled={!selectableImages.length}
                        type="button"
                        onClick={() => toggleRecentImageGroupSelection(group)}
                      >
                        {allSelected ? "取消本单" : "本单全选"}
                      </button>
                    </div>
                    {!collapsed ? (
                      <div className="recentPiImageGrid">
                        {group.images.map((image) => {
                          const imageUrl = normalizeBusinessDisplayImageSource(image.url || image.path, apiBaseUrl);
                          if (!imageUrl) {
                            return null;
                          }
                          const selected = selectedRecentImages.has(image.path);
                          const alreadyAdded = isRecentImageAlreadyAdded(image);
                          return (
                            <div
                              className={[
                                "recentPiImageTile",
                                selected ? "selected" : "",
                                alreadyAdded ? "recentPiImageTileAdded" : "",
                              ]
                                .filter(Boolean)
                                .join(" ")}
                              key={`${group.pi_id}-${image.path}`}
                            >
                              <button
                                aria-label={`${group.order_no || group.pi_id} 查看大图`}
                                className="recentPiImagePreviewButton"
                                type="button"
                                onClick={() => openRecentImagePreview(image)}
                              >
                                ⌕
                              </button>
                              <button
                                aria-label={`${group.order_no || group.pi_id} 选择图片`}
                                aria-pressed={selected}
                                className="recentPiImageTileButton"
                                disabled={alreadyAdded}
                                type="button"
                                onClick={() => toggleRecentImageSelection(image)}
                              >
                                <StorageAwareImage alt={`${group.order_no || group.pi_id} 产品图`} src={imageUrl} />
                                <span className="recentPiImageSelectMark" aria-hidden="true">
                                  {selected ? "✓" : ""}
                                </span>
                                {alreadyAdded ? <span className="recentPiImageAddedBadge">已添加</span> : null}
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    ) : null}
                  </section>
                );
              })}
            </div>

            {recentImagePicker.loading && recentImagePicker.loaded ? <p className="emptyLine">正在刷新当前页历史 PI 图片</p> : null}

            <div className="compactActionLine recentPiImagePickerActions">
              <div className="recentPiImagePagination">
                <button
                  className="secondaryButton"
                  disabled={recentImagePicker.loading || recentImagePicker.page <= 1}
                  type="button"
                  onClick={() => goToRecentPiImagePage(recentImagePicker.page - 1)}
                >
                  上一页
                </button>
                <span>
                  第 {recentImagePicker.page} / {recentImagePageCount} 页
                </span>
                <button
                  className="secondaryButton"
                  disabled={recentImagePicker.loading || recentImagePicker.page >= recentImagePageCount}
                  type="button"
                  onClick={() => goToRecentPiImagePage(recentImagePicker.page + 1)}
                >
                  下一页
                </button>
              </div>
              <div className="recentPiImagePrimaryActions">
                <button className="secondaryButton" type="button" onClick={() => void requestCloseRecentImagePicker()}>
                  取消
                </button>
                <button disabled={!selectedRecentImages.size} type="button" onClick={confirmRecentImageSelection}>
                  确认插入（{selectedRecentImages.size} 张）
                </button>
              </div>
            </div>
            {recentImagePreview ? (
              <BusinessDialog
                bodyClassName="recentPiImagePreviewPanel"
                headerAction={(
                  <button
                    aria-label="关闭历史 PI 图片大图"
                    className="iconButton"
                    type="button"
                    onClick={() => setRecentImagePreview(null)}
                  >
                    <X aria-hidden="true" size={16} />
                  </button>
                )}
                size="large"
                title="历史 PI 图片大图"
                onCancel={() => setRecentImagePreview(null)}
              >
                <StorageAwareImage alt="历史 PI 图片大图" src={recentImagePreview.url} />
              </BusinessDialog>
            ) : null}
        </BusinessDialog>
      ) : null}

      <dl className="metadataList">
        <div>
          <dt>保存状态</dt>
          <dd>{autoSaveStatus}</dd>
        </div>
        <div>
          <dt>PI 金额</dt>
          <dd>{money(totals.amount)} USD</dd>
        </div>
        <div>
          <dt>生成文件</dt>
          <dd>
            {piPdfMeta || piXlsxMeta || generationProblem || generationRetrying || piGenerationPending ? (
              <span className="piGeneratedFileList">
                {generationProblem ? (
                  <span role="alert" className="errorText">
                    本次文件未更新。{generationProblem}{piPdfMeta || piXlsxMeta ? "。下方仍为上一次成功生成的文件。" : ""}
                  </span>
                ) : generationRetrying ? (
                  <span role="status">暂时无法读取生成状态，正在重试</span>
                ) : piGenerationPending ? (
                  <span role="status">{piGeneration?.task.status === "queued" ? "排队中" : "生成中"}{piPdfMeta || piXlsxMeta ? "，下方仍为旧版" : ""}</span>
                ) : null}
                {generatedFilesStale ? (
                  <span className="piGeneratedFilesStale">有修改，请重新生成</span>
                ) : null}
                {piPdfMeta ? (
                  <button className="linkButton" disabled={storageFile.blocked} title={storageFile.blocked ? storageFile.reason : piPdfMeta.file_name} type="button" onClick={() => void downloadCurrentPiPdf()}>
                    {piPdfMeta.file_name}
                  </button>
                ) : null}
                {piXlsxMeta ? (
                  <button className="linkButton" disabled={storageFile.blocked} title={storageFile.blocked ? storageFile.reason : piXlsxMeta.file_name} type="button" onClick={() => void downloadCurrentPiXlsx()}>
                    {piXlsxMeta.file_name}
                  </button>
                ) : null}
              </span>
            ) : (
              "未生成"
            )}
          </dd>
        </div>
      </dl>
      <section className="bundleSection piPdfPreviewSection" aria-label="PI PDF 预览">
        <div className="businessPanelHeader compactPanelHeader">
          <div>
            <h3>PI PDF 预览</h3>
            <p>{piPdfMeta ? piPdfMeta.file_name : "尚未生成"}</p>
          </div>
          <button className="secondaryButton denseTableButton" disabled={!piPdfMeta || (!piPdfPreviewOpen && storageFile.blocked)} title={!piPdfPreviewOpen && storageFile.blocked ? storageFile.reason : "展开或收起 PI PDF 预览"} type="button" onClick={() => void togglePiPdfPreview()}>
            {piPdfPreviewOpen ? "收起预览" : "展开预览"}
          </button>
        </div>
        {!piPdfMeta ? <p className="emptyStateText">尚未生成</p> : null}
        {piPdfPreviewError ? <p className="errorText">{piPdfPreviewError}</p> : null}
        {piPdfPreviewOpen && piPdfMeta ? (
          piPdfPreviewLoading ? (
            <p className="emptyStateText">正在读取 PI PDF 预览</p>
          ) : piPdfPreviewUrl ? (
            <iframe title="PI PDF 预览" src={piPdfPreviewUrl} />
          ) : (
            <p className="emptyStateText">展开预览</p>
          )
        ) : null}
      </section>
    </WorkspacePage>
  );
}

function piFooterIntegerText(value: number): string {
  return numberText(Math.round(Number.isFinite(value) ? value : 0), 0);
}

function uniqueTextList(values: string[]): string[] {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean)));
}

function productToHandoff(product: ProductCatalogEntry) {
  return {
    productId: product.product_id,
    itemNo: product.item_no,
    productName: product.display_name,
    chineseName: product.chinese_name,
    productType: product.product_type,
    category: product.category,
    specification: product.english_specification,
    englishSpecification: product.english_specification,
    chineseSpecification: product.chinese_specification,
    packing: product.english_packing,
    chinesePacking: product.chinese_packing,
    englishPacking: product.english_packing || "",
    unit: (product.english_unit ?? translateUnitToEnglishSeed(product.purchase_unit ?? product.unit)) || product.unit,
    purchaseUnit: product.purchase_unit ?? "",
    englishUnit: (product.english_unit ?? translateUnitToEnglishSeed(product.purchase_unit ?? product.unit)) || product.unit,
    outerCapacity: product.outer_capacity,
    outerLength: product.outer_length,
    outerWidth: product.outer_width,
    outerHeight: product.outer_height,
    outerVolume: product.outer_volume,
    outerGrossWeight: product.outer_gross_weight,
    outerNetWeight: product.outer_net_weight,
    defaultFactory: product.default_factory,
    defaultPurchaseUnitPrice: product.default_purchase_unit_price,
    defaultQuoteUnitPrice: product.customer_quote_unit_price ?? product.default_quote_unit_price,
    moqRemark: product.moq_remark,
    photos: product.photos ?? [],
    photoUrls: product.photo_urls ?? [],
    piLargeImageEffective: product.pi_large_image_effective === true,
  };
}

function apiPiToDraft(
  value: Record<string, unknown>,
  piId: string,
  options: { purchaseContractNo?: string | null } = {},
): BusinessPiDraft {
  const customer = (value.customer ?? {}) as Record<string, string>;
  const markSync = customer.mark_sync as unknown as {state?: string; message?: string} | undefined;
  const lines = Array.isArray(value.lines) ? value.lines : [];
  const draftLines: BusinessPiLineDraft[] = lines.map((lineValue) => {
    const line = lineValue as Record<string, unknown>;
    const outerLength = String(line.outer_length ?? "");
    const outerWidth = String(line.outer_width ?? "");
    const outerHeight = String(line.outer_height ?? "");
    const cartonDimensions = [outerLength, outerWidth, outerHeight].every((value) => Number(value) > 0)
      ? `${outerLength}*${outerWidth}*${outerHeight}`
      : "";
    return {
      lineId: String(line.line_id ?? line.lineId ?? ""),
      enabled: line.enabled === false ? false : undefined,
      productId: String(line.product_id ?? ""),
      itemNo: String(line.item_no ?? ""),
      productName: String(line.product_name ?? ""),
      chineseName: String(line.chinese_name ?? ""),
      productCategory: String(line.product_category ?? ""),
      sourceProductDeleted: line.source_product_deleted === true,
      sourceProductDeletedMessage: String(line.source_product_deleted_message ?? ""),
      locked: line.locked === true,
      lockedReason: String(line.locked_reason ?? line.lockedReason ?? ""),
      priceEditable: line.locked === true ? line.price_editable === true : true,
      priceLockedReason: String(line.price_locked_reason ?? line.priceLockedReason ?? ""),
      quantity: String(line.order_quantity ?? "0"),
      unit: String(line.english_unit ?? line.unit ?? "pc"),
      englishUnit: String(line.english_unit ?? line.unit ?? "pc"),
      purchaseUnit: String(line.purchase_unit ?? ""),
      unitPrice: String(line.unit_price ?? "0"),
      currency: String(value.currency ?? "USD"),
      packing: String(line.specification_packing ?? ""),
      englishPacking: String(line.specification_packing ?? ""),
      specification: String(line.english_specification ?? line.display_specification ?? line.specification ?? ""),
      englishSpecification: String(line.english_specification ?? line.display_specification ?? line.specification ?? ""),
      chineseSpecification: String(line.chinese_specification ?? ""),
      chinesePacking: String(line.chinese_packing ?? ""),
      colorDetail: String(line.color_detail ?? ""),
      packages: String(line.packages ?? ""),
      volume: String(line.volume ?? ""),
      grossWeight: String(line.gross_weight ?? ""),
      netWeight: String(line.net_weight ?? ""),
      outerCapacity: String(line.outer_capacity ?? ""),
      outerLength,
      outerWidth,
      outerHeight,
      cartonDimensions,
      outerVolume: String(line.carton_volume ?? ""),
      outerGrossWeight: String(line.carton_gross_weight ?? ""),
      outerNetWeight: String(line.carton_net_weight ?? ""),
      moqRemark: String(line.moq_remark ?? ""),
      photos: Array.isArray(line.image_paths) ? line.image_paths.map(String) : [],
      photoUrls: [],
      largeImage: line.large_image === true,
      factory: String(line.factory ?? ""),
      purchaseUnitPrice: String(line.purchase_unit_price ?? ""),
      productFactBaseline: stringRecord(line.product_fact_baseline),
    };
  });
  const first = draftLines[0];
  return {
    piId,
    orderNo: String(value.order_no ?? ""),
    purchaseContractNo: String(options.purchaseContractNo ?? value.purchase_contract_no ?? ""),
    customerId: customer.customer_id ?? "",
    legacyCustomerId: customer.customer_id ? undefined : String(value.customer_id ?? ""),
    savedProfileReadId: customer.profile_read_id || undefined,
    customerMergeKey: customer.customer_key ?? "",
    muledgerCustomerId: String(customer.muledger_customer_id ?? ""),
    customerRead: (value.customer as {profile_snapshot?: CustomerProfileRead} | undefined)?.profile_snapshot,
    customerName: customer.name ?? "",
    customerAddress: customer.address ?? "",
    customerPhone: customer.phone ?? "",
    consignee: customer.consignee ?? "",
    mark: customer.mark ?? "",
    markSyncState: markSync?.state,
    markSyncMessage: markSync?.message,
    productId: first?.productId ?? "",
    itemNo: first?.itemNo ?? "",
    productName: first?.productName ?? "",
    productType: first?.productCategory ?? "",
    quantity: first?.quantity ?? "0",
    unit: first?.unit ?? "pc",
    unitPrice: first?.unitPrice ?? "0",
    currency: String(value.currency ?? "USD"),
    discountAmount: String(value.discount_amount ?? "0"),
    detailRemark: String(value.detail_remark ?? ""),
    packing: first?.packing ?? "",
    tradeTerms: String(value.trade_terms ?? ""),
    paymentTerms: String(value.payment_terms ?? ""),
    deliveryDate: String(value.delivery_date ?? ""),
    items: draftLines,
  };
}

function stringRecord(value: unknown): Record<string, string> | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return undefined;
  }
  return Object.fromEntries(Object.entries(value).map(([key, entry]) => [key, String(entry ?? "")]));
}

function formatDateOnly(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return beijingDateString(parsed);
}

function beijingDateString(value: Date): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(value);
}

function exchangeRateStatus(rate: UsdCnyExchangeRate): string {
  const effectiveDate = rate.effective_date.replaceAll("-", "/");
  if (rate.is_fallback) {
    return `使用 ${effectiveDate} 汇率`;
  }
  return rate.manual ? `手动汇率 ${effectiveDate}` : `自动汇率 ${effectiveDate}`;
}

function defaultCollapsedRecentPiGroupIds(groups: BusinessPiProductImageGroup[]): Set<string> {
  return new Set<string>(groups.slice(1).map((group) => group.pi_id));
}

function createLocalPiId(): string {
  return `pi-draft-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function newPiImageUploadId(): string {
  const randomId = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `pi-image-upload-${randomId}`;
}
