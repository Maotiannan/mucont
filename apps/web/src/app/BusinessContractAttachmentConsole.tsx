"use client";

import { StandardShareDialog } from "@/components/StandardShareDialog";
import { staffCan, usesStaffLogin } from "@/lib/auth";

import {
  slashReferenceQuery,
  replaceSlashReferenceToken,
  extractSlashReferenceTokens,
  removeSlashReferenceToken,
  removeTextRangeWithWholeSlashTokens,
} from "@/lib/attachmentSlashReferences";
import { graphicCandidateIdentity, loadContractGraphicCandidates } from "@/lib/contractGraphicCandidates";

import { useEditorRecovery } from "@/components/page/useEditorRecovery";
import { createLatestSaveQueue } from "@/lib/latestSaveQueue";
import { AutosaveStatus } from "@/components/page/AutosaveStatus";
import { useAutosaveScheduler } from "@/components/page/useAutosaveScheduler";
import { useAutosaveFailures } from "@/components/page/useAutosaveFailures";

import { useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent, TextareaHTMLAttributes } from "react";
import { ChevronDown, ChevronRight, RefreshCw, Trash2 } from "lucide-react";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import { apiRequest } from "@/lib/apiRequest";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import {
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
import { STEP_BLURBS } from "@/lib/uiGlossary";
import {
  durableFileReference,
  uploadDurableFile,
  type ConfirmedDurableFile,
  type DurableFileReference,
} from "@/lib/durableFileUpload";

import { BusinessImageInput } from "./BusinessImageInput";
import type { BusinessImageInputImage } from "./BusinessImageInput";
import { PersistentTableCells, TableColumnWidthToolbar } from "@/components/PersistentBusinessTable";
import { DenseReadonlyCell } from "@/components/DenseEditableCell";
import { TableSkeletonRows } from "@/components/BusinessSkeleton";
import { BusinessListToolbar } from "@/components/BusinessListToolbar";
import { BusinessStatusBadge } from "@/components/BusinessStatusBadge";
import { buildBusinessIdFromNumber, buildInitialBusinessNumber } from "@/lib/businessHandoff";
import type { BusinessAttachmentDraft } from "@/lib/businessHandoff";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import {
  businessQueryCache,
  businessQueryKey,
  createAbortableBusinessRequest,
  isBusinessRequestAbort,
} from "@/lib/businessQueryCache";
import {
  overriddenAttachmentKeys,
  restoreAttachmentDefaultsWithSummary,
} from "@/lib/attachmentFactDiff";
import {
  businessImageItemsFromSources,
  generatedBusinessMarkImageSource,
  nextBusinessMarkImageFallback,
  normalizeBusinessDisplayImageSource,
  normalizeBusinessImageSource,
  removeBusinessImageSource,
} from "@/lib/businessImageSources";
import {
  CONTRACT_GRAPHICS_CHANGED_EVENT,
} from "@/lib/products";
import type { ContractGraphicAsset } from "@/lib/products";
import {
  ContractAttachmentFromPurchaseOrderOutput,
  ContractAttachmentBatchOutput,
  ContractAttachmentBatchFileOutput,
  ContractAttachmentDraftOutput,
  ContractAttachmentDirectoryPageItem,
  ContractAttachmentDirectoryPageResult,
  ContractAttachmentDirectoryDraft,
  ContractAttachmentDownloadResult,
  ContractAttachmentProductGroup,
  ContractAttachmentRequirementRow,
  ContractAttachmentSpecificationLine,
  buildContractAttachmentBatchDeleteDirectoriesPayload,
  contractAttachmentFileContentUrl,
  contractAttachmentFileDownloadName,
  contractAttachmentPdfPreviewDataUrl,
  fetchContractAttachmentBatchDeleteDirectories,
  fetchContractAttachmentCategoryDefaultGet,
  fetchContractAttachmentCategoryDefaultSave,
  fetchContractAttachmentCustomerFieldDefaultSave,
  fetchContractAttachmentDirectoryPage,
  fetchContractAttachmentDraftDetail,
  fetchContractAttachmentDraftSave,
  fetchContractAttachmentFileDocxDownload,
  fetchContractAttachmentFileDownload,
  fetchContractAttachmentFilePdfPreview,
  fetchContractAttachmentFileSnapshot,
  fetchContractAttachmentFromPurchaseLinesPreview,
  queuePurchaseLinesForAttachment,
  fetchContractAttachmentFromPurchaseOrderGenerate,
  fetchContractAttachmentPurchaseContractNosRefresh,
  fetchContractAttachmentProductDefaultSave,
  fetchContractAttachmentRefreshLinks,
  buildContractAttachmentDirectoryDrafts,
  contractAttachmentPurchaseContractNosForOrderNos,
  isMissingPurchaseLinePreviewError,
  resolvePurchaseOrderApiBaseUrl,
  sortContractAttachmentDirectoryDrafts,
  sortContractAttachmentDirectoryParentGroups,
} from "@/lib/purchaseOrders";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";
import { filterBusinessRows, pendingDirectoryFilters, toggleStatusSelection, type DirectorySearch } from "@/lib/businessListFilters";
import { runControlledBatch, type BatchOperationFailure } from "@/lib/batchOperation";
import { triggerBase64FileDownload, triggerFileDownload } from "@/lib/fileDownload";
import { durableFileContentUrl } from "@/lib/durableFileUrl";

const defaultApiBaseUrl = resolvePurchaseOrderApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
const ATTACHMENT_DIRECTORY_PAGE_SIZE = 50;
const CONTRACT_ATTACHMENT_BULK_DOWNLOAD_CONCURRENCY = 4;
const CONTRACT_ATTACHMENT_BULK_DOWNLOAD_TRIGGER_DELAY_MS = 25;
const CONTRACT_ATTACHMENT_GENERATION_CONCURRENCY = 2;

function invalidateAttachmentDirectoryQueries(draftId?: string | null, fileId?: string | null) {
  businessQueryCache.invalidate(["attachments", "directory"]);
  if (draftId) {
    businessQueryCache.invalidate(["attachments", "draft", draftId]);
  }
  if (fileId) {
    businessQueryCache.invalidate(["attachments", "file", fileId]);
  }
}

function isAbortError(value: unknown): boolean {
  return isBusinessRequestAbort(value);
}

type BusinessContractAttachmentConsoleProps = {
  initialDraft?: BusinessAttachmentDraft | null;
  initialOpenAttachment?: AttachmentOpenFocus | null;
  onAttachmentDraftChange?: (draft: BusinessAttachmentDraft) => void;
  onHandoffConsumed?: (handoff: BusinessAttachmentDraft) => void;
  onOpenAttachmentChange?: (focus: AttachmentOpenFocus | null) => void;
};

type AttachmentOpenFocus = {
  kind: "attachment-draft" | "attachment-file";
  id: string;
};


type ContractAttachmentCustomerField = "packing_text" | "quality_text" | "side_mark_text";
type ContractAttachmentUploadRole = "product_image" | "packing_image" | "mark_image" | "side_mark_image";

const customerFieldLabels: Record<ContractAttachmentCustomerField, string> = {
  packing_text: "包装",
  quality_text: "品质",
  side_mark_text: "侧唛",
};

const attachmentSourceFieldLabels: Record<string, string> = {
  packing_text: "包装",
  quality_text: "品质",
  side_mark_text: "侧唛",
  other_requirements: "七、其他要求",
  "line.specification": "中文规格",
  "line.chinese_packing": "中文包装",
  "line.requirements": "产品要求",
};

type DirectoryGeneratedAttachment = {
  batch: ContractAttachmentBatchOutput;
  file: ContractAttachmentBatchFileOutput;
};

type DraftAttachmentDirectoryEntry = {
  directory: ContractAttachmentDirectoryDraft;
  draft: ContractAttachmentDraftOutput;
};

type AttachmentDirectoryBackendSearch = {
  query: string;
  statuses: string[];
};

type DirectoryGenerationInput = {
  directory: ContractAttachmentDirectoryDraft;
  generated: DirectoryGeneratedAttachment | null;
  draft: ContractAttachmentDraftOutput | null;
};

type DirectoryGenerationTarget = {
  selectionKey: string;
  directory: ContractAttachmentDirectoryDraft;
  draftId: string | null;
};

const contractAttachmentDirectoryColumns: BusinessTableColumn[] = [
  { key: "select", label: "选择", width: 44, minWidth: 38, maxWidth: 58 },
  { key: "orderNo", label: "ORDER NO", width: 140, minWidth: 90, maxWidth: 220 },
  { key: "factory", label: "工厂", width: 120, minWidth: 80, maxWidth: 220 },
  { key: "productCategory", label: "品类", width: 110, minWidth: 70, maxWidth: 180 },
  { key: "lineCount", label: "明细行", width: 70, minWidth: 52, maxWidth: 100 },
  { key: "purchaseContractNo", label: "采购合同号", width: 186, minWidth: 160, maxWidth: 240 },
  { key: "attachmentCount", label: "附页数", width: 70, minWidth: 52, maxWidth: 100 },
  { key: "mark", label: "唛头", width: 90, minWidth: 60, maxWidth: 130 },
  { key: "status", label: "状态", width: 84, minWidth: 68, maxWidth: 120 },
  { key: "actions", label: "操作", width: 280, minWidth: 240, maxWidth: 380 },
  { key: "lastSavedAt", label: "最后保存时间", width: 150, minWidth: 130, maxWidth: 190 },
  { key: "generatedAt", label: "生成时间", width: 110, minWidth: 90, maxWidth: 140 },
];

export function BusinessContractAttachmentConsole({
  initialDraft,
  initialOpenAttachment,
  onAttachmentDraftChange,
  onHandoffConsumed,
  onOpenAttachmentChange,
}: BusinessContractAttachmentConsoleProps) {
  const {
    currentTabStateReady,
    listState,
    pruneIds,
    scrollContainerRef,
    setExpandedIds,
    setListState,
    setSelectedIds,
  } = useBusinessScreenState("contract-attachment", "contract-attachment-directory");
  const initialBackendSearch = listState.query || listState.statuses.length
    ? { query: listState.query, statuses: [...listState.statuses].sort() }
    : null;
  const autoPreviewLoaded = useRef("");
  const [handoffReadFailed, setHandoffReadFailed] = useState(false);
  const lastSavedDraftSignature = useRef("");
  const attachmentEditRevisionRef = useRef(0);
  const attachmentPersistedRevisionRef = useRef(0);
  const attachmentSaveQueueRef = useRef(createLatestSaveQueue<
    () => Promise<{ saved: ContractAttachmentDraftOutput; revision: number; signature: string }>,
    { saved: ContractAttachmentDraftOutput; revision: number; signature: string }
  >(execute => execute()));
  const attachmentAppliedSaveRef = useRef("");
  const attachmentSaveFailures = useAutosaveFailures();
  const [attachmentSaving, setAttachmentSaving] = useState(0);
  const attachmentSavePendingCountRef = useRef(0);
  const currentAttachmentDraftRef = useRef<ContractAttachmentDraftOutput | null>(null);
  // 仅当用户真正编辑过预览才允许自动保存草稿。自动加载/纯浏览预览不应擅自在后端建草稿，
  // 否则目录会无端冒出一条把整张采购单所有品名挤在一格的维护记录。
  const previewEditedRef = useRef(false);
  // 记录当前选中目录所含的 group_id，用于在 directoryKey 因编辑而变化时稳定锁定同一份目录。
  const selectedDirectoryGroupIdsRef = useRef<Set<string>>(new Set());
  const latestAttachmentDraftByLineSignatureRef = useRef<Map<string, ContractAttachmentDraftOutput>>(new Map());
  const [assetCandidateRevision, setAssetCandidateRevision] = useState(0);
  const maintenanceSectionRef = useRef<HTMLElement | null>(null);
  const maintenanceOpenRef = useRef(false);
  const restoredAttachmentFocusRef = useRef("");
  const [fallbackIdentifiers] = useState(() => {
    const purchaseOrderNo = initialDraft?.orderNos?.join("/") || initialDraft?.purchaseOrderNo || buildInitialBusinessNumber("PO");
    return {
      purchaseOrderId: initialDraft?.purchaseOrderId ?? buildBusinessIdFromNumber(purchaseOrderNo, "po"),
      purchaseOrderNo,
      documentNumber: initialDraft?.documentNumber ?? buildInitialBusinessNumber("ATT"),
    };
  });
  const [apiBaseUrl] = useState(defaultApiBaseUrl);
  const [purchaseOrderId, setPurchaseOrderId] = useState(fallbackIdentifiers.purchaseOrderId);
  const [purchaseOrderNo, setPurchaseOrderNo] = useState(fallbackIdentifiers.purchaseOrderNo);
  const [documentNumber, setDocumentNumber] = useState(fallbackIdentifiers.documentNumber);
  const [supplierName, setSupplierName] = useState(initialDraft?.supplierName === "Default Supplier" ? "" : initialDraft?.supplierName ?? "");
  const [batchName, setBatchName] = useState(`${fallbackIdentifiers.purchaseOrderNo} ${initialDraft?.supplierName === "Default Supplier" ? "" : initialDraft?.supplierName ?? ""}`.trim());
  const [specialTerms] = useState("");
  const [confirmedByAccountId] = useState("ops-1");
  const [preview, setPreview] = useState<ContractAttachmentFromPurchaseOrderOutput | null>(null);
  const [selectedDirectoryKey, setSelectedDirectoryKey] = useState("");
  const [selectedDirectoryRowKeys, setSelectedDirectoryRowKeys] = useState<Set<string>>(() => new Set());
  const [expandedAttachmentOrderNos, setExpandedAttachmentOrderNos] = useState<Set<string>>(() => new Set());
  const [attachmentBatches, setAttachmentBatches] = useState<ContractAttachmentBatchOutput[]>([]);
  const [attachmentDrafts, setAttachmentDrafts] = useState<ContractAttachmentDraftOutput[]>([]);
  const [directoryPageIndex, setDirectoryPageIndex] = useState(Math.max(0, listState.page - 1));
  const [directoryPageCursors, setDirectoryPageCursors] = useState<Array<string | null>>([null]);
  const [directoryNextCursor, setDirectoryNextCursor] = useState<string | null>(null);
  const [directoryHasMore, setDirectoryHasMore] = useState(false);
  const [directoryTotal, setDirectoryTotal] = useState(0);
  const [directoryMarkSearchIncomplete, setDirectoryMarkSearchIncomplete] = useState(false);
  const [directoryStatusCounts, setDirectoryStatusCounts] = useState<Record<string, number>>({});
  const [listQuery, setListQuery] = useState(listState.query);
  const [selectedStatuses, setSelectedStatuses] = useState<Set<string>>(() => new Set(listState.statuses));
  const [loadedSearch, setLoadedSearch] = useState<DirectorySearch | null>(null);
  const [backendSearch, setBackendSearch] = useState<AttachmentDirectoryBackendSearch | null>(initialBackendSearch);
  const [sharingStandards,setSharingStandards]=useState(false);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [currentAttachmentDraft, setCurrentAttachmentDraft] = useState<ContractAttachmentDraftOutput | null>(null);
  const [directoryPreview, setDirectoryPreview] = useState<ContractAttachmentFromPurchaseOrderOutput | null>(null);
  const [filePreview, setFilePreview] = useState<{ fileName: string; url: string } | null>(null);
  const [maintenanceOpen, setMaintenanceOpen] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const businessNotice = useBusinessNotice({ status, error });
  const { requestLeave } = useBusinessLeaveProtection();
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const storageFile = useFileReadGuard();
  const [directoryLoadError, setDirectoryLoadError] = useState<string | null>(null);
  const [lastSaveNotice, setLastSaveNotice] = useState("");
  const [loading, setLoading] = useState<"preview" | "execute" | "list" | "batch" | "download" | "categoryDefault" | "categoryPull" | "productDefault" | "customerFieldDefault" | "refresh" | null>(null);
  const [assetCandidates, setAssetCandidates] = useState<Record<string, ContractGraphicAsset[]>>({});
  const [attachmentGroupDefaults, setAttachmentGroupDefaults] = useState<Record<string, ContractAttachmentProductGroup | null>>({});
  const [attachmentGroupDefaultFailures, setAttachmentGroupDefaultFailures] = useState<Record<string, boolean>>({});
  const batchListLoadRunRef = useRef(0);
  const attachmentDetailLoadRunRef = useRef(0);
  const restoredDirectoryStateRef = useRef(false);
  const [ignoredInitialLineIdSignature, setIgnoredInitialLineIdSignature] = useState("");
  const initialLineIds = normalizedInitialPurchaseOrderLineIds(initialDraft);
  const initialLineIdSignature = initialLineIds.join("\n");
  const hasIgnoredInitialLineIds = Boolean(initialLineIdSignature && ignoredInitialLineIdSignature === initialLineIdSignature);
  const activeInitialLineIds = hasIgnoredInitialLineIds ? [] : initialLineIds;
  const activeInitialLineIdSignature = activeInitialLineIds.join("\n");
  currentAttachmentDraftRef.current = currentAttachmentDraft;
  const attachmentAutosave = useAutosaveScheduler(async () => {
    if (!preview || !maintenanceOpen || !previewEditedRef.current
      || attachmentEditRevisionRef.current <= attachmentPersistedRevisionRef.current) return;
    // Compare the full preview only after typing settles, not on every keystroke.
    const signature = JSON.stringify({ batchName, preview, selectedDirectoryKey });
    if (signature !== lastSavedDraftSignature.current) await saveCurrentAttachmentDraft({ silent: true });
  }, caught => setError(userFacingErrorMessage(caught)));

  useBusinessLeaveParticipant(maintenanceOpen && preview ? {
    id: "contract-attachment-maintenance",
    label: batchName.trim() ? `合同附页 ${batchName.trim()}` : "合同附页维护",
    isDirty: () => attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current,
    isSaving: () => attachmentSavePendingCountRef.current > 0,
    save: flushAttachmentBeforeLeave,
  } : null);

  useEditorRecovery({
    id: maintenanceOpen ? `attachment:${currentAttachmentDraft?.draft_id || purchaseOrderId + ":" + selectedDirectoryKey}` : null,
    ready: maintenanceOpen && Boolean(preview), label: "合同附页维护",
    dirty: () => attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current,
    capture: () => ({ preview: preview!, batchName, updatedAt: currentAttachmentDraftRef.current?.updated_at ?? "" }),
    restore: value => {
      if (value.updatedAt !== (currentAttachmentDraftRef.current?.updated_at ?? "")) throw new Error("附页已在服务器更新，整份恢复需要核对");
      setPreview(value.preview); setBatchName(value.batchName); markAttachmentDraftDirty();
    },
  });

  function ensureAttachmentMutationAllowed(): boolean {
    return storageMutation.ensureWritable();
  }

  function ensureAttachmentFileMutationAllowed(): boolean {
    return fileMutation.ensureWritable();
  }

  function markAttachmentDraftDirty() {
    previewEditedRef.current = true;
    attachmentEditRevisionRef.current += 1;
  }

  function resetAttachmentDraftTracking() {
    attachmentAutosave.clear();
    attachmentSaveFailures.reset();
    lastSavedDraftSignature.current = "";
    previewEditedRef.current = false;
    attachmentEditRevisionRef.current = 0;
    attachmentPersistedRevisionRef.current = 0;
  }

  useEffect(() => {
    if (!initialDraft?.purchaseOrderId && ignoredInitialLineIdSignature) {
      setIgnoredInitialLineIdSignature("");
    }
  }, [ignoredInitialLineIdSignature, initialDraft?.purchaseOrderId]);

  useEffect(() => {
    setBatchName(`${purchaseOrderNo || fallbackIdentifiers.purchaseOrderNo} ${supplierName || "供应商"}`.trim());
  }, [fallbackIdentifiers.purchaseOrderNo, purchaseOrderNo, supplierName]);

  useEffect(() => {
    void restoreAttachmentDirectoryState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl]);

  useEffect(() => {
    const focusId = initialOpenAttachment?.id.trim() ?? "";
    const signature = focusId ? `${initialOpenAttachment?.kind}:${focusId}` : "";
    if (!signature) {
      restoredAttachmentFocusRef.current = "";
      return;
    }
    if (restoredAttachmentFocusRef.current === signature) {
      return;
    }
    restoredAttachmentFocusRef.current = signature;
    void restoreOpenAttachment({
      kind: initialOpenAttachment?.kind ?? "attachment-draft",
      id: focusId,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialOpenAttachment?.id, initialOpenAttachment?.kind]);

  useEffect(() => {
    if (hasIgnoredInitialLineIds) {
      return;
    }
    if (!activeInitialLineIds.length) {
      return;
    }
    const key = activeInitialLineIdSignature;
    if (autoPreviewLoaded.current === key) {
      return;
    }
    autoPreviewLoaded.current = key;
    void queueHandoffSelection();
  }, [activeInitialLineIdSignature, hasIgnoredInitialLineIds]);

  useEffect(() => {
    if (
      !preview
      || !maintenanceOpen
      || !previewEditedRef.current
      || attachmentEditRevisionRef.current <= attachmentPersistedRevisionRef.current
    ) {
      return;
    }
    attachmentAutosave.schedule("draft");
    return () => attachmentAutosave.cancel("draft");
  }, [apiBaseUrl, batchName, currentAttachmentDraft?.draft_id, maintenanceOpen, preview, selectedDirectoryKey]);

  function scrollMaintenanceIntoView() {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        maintenanceSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
  }

  function setMaintenanceOpenState(open: boolean) {
    maintenanceOpenRef.current = open;
    setMaintenanceOpen(open);
  }

  function closeAttachmentMaintenance() {
    void requestLeave(closeAttachmentMaintenanceNow).catch((caught) => {
      setError(userFacingErrorMessage(caught, { action: "关闭合同附页维护" }));
    });
  }

  function closeAttachmentMaintenanceNow() {
    setMaintenanceOpenState(false);
    setDirectoryPreview(null);
    setPreview(null);
    setSelectedDirectoryKey("");
    setCurrentAttachmentDraft(null);
    selectedDirectoryGroupIdsRef.current = new Set();
    resetAttachmentDraftTracking();
    onOpenAttachmentChange?.(null);
  }

  async function restoreOpenAttachment(focus: AttachmentOpenFocus) {
    try {
      if (focus.kind === "attachment-draft") {
        const draft = await fetchContractAttachmentDraftDetail({
          apiBaseUrl,
          payload: { draft_id: focus.id },
        });
        setAttachmentDrafts((drafts) => upsertAttachmentDraft(drafts, draft));
        await openAttachmentDraft(draft);
        return;
      }
      await openGeneratedAttachmentById(focus.id);
    } catch (caught) {
      onOpenAttachmentChange?.(null);
      setError(userFacingErrorMessage(caught, { action: "恢复合同附页维护内容" }));
      setStatus("合同附页维护内容恢复失败");
    }
  }

  async function openGeneratedAttachmentById(fileId: string): Promise<void> {
    setError(null);
    setLoading("download");
    setStatus("正在恢复合同附页维护内容");
    try {
      const snapshotResult = await fetchContractAttachmentFileSnapshot({
        apiBaseUrl,
        payload: { file_id: fileId },
      });
      const draft = generatedSnapshotDraft(snapshotResult.snapshot);
      if (!draft) {
        throw new Error("该附页缺少可维护的快照内容，请重新生成后再打开维护");
      }
      const normalized = normalizeAttachmentPreview(draft);
      const restoredBatchName = `${normalized.purchase_order_no} ${normalized.supplier_name}`.trim();
      const directories = buildContractAttachmentDirectoryDrafts(normalized, {
        documentNumber: normalized.document_number,
        batchName: restoredBatchName,
      });
      const selectedDirectory = directories[0] ?? null;
      setCurrentAttachmentDraft(null);
      setPurchaseOrderId(normalized.purchase_order_id);
      setPurchaseOrderNo(normalized.purchase_order_no);
      setDocumentNumber(normalized.document_number);
      setSupplierName(normalized.supplier_name);
      setBatchName(restoredBatchName);
      resetAttachmentDraftTracking();
      setDirectoryPreview(normalized);
      setPreview(normalized);
      setSelectedDirectoryKey(selectedDirectory?.directoryKey ?? "");
      setMaintenanceOpenState(true);
      setLastSaveNotice("已恢复已生成附页的最新维护内容");
      setStatus(`已恢复 ${attachmentDirectoryDisplayName(selectedDirectory, restoredBatchName)} 的维护内容`);
      onOpenAttachmentChange?.({ kind: "attachment-file", id: fileId });
      scrollMaintenanceIntoView();
    } finally {
      setLoading(null);
    }
  }

  function consumeAttachmentHandoff() {
    if (initialLineIdSignature) {
      setIgnoredInitialLineIdSignature(initialLineIdSignature);
    }
    if (onHandoffConsumed && initialDraft) {
      onHandoffConsumed(initialDraft);
      return;
    }
    onAttachmentDraftChange?.({
      purchaseOrderId: "",
      purchaseOrderNo: "",
      documentNumber: "",
      supplierName: "",
      purchaseOrderLineIds: [],
      orderNos: [],
    });
  }

  async function openGeneratedAttachmentDraft(
    batch: ContractAttachmentBatchOutput,
    file: ContractAttachmentBatchFileOutput,
  ): Promise<boolean> {
    const runId = attachmentDetailLoadRunRef.current + 1;
    attachmentDetailLoadRunRef.current = runId;
    const isStale = () => runId !== attachmentDetailLoadRunRef.current;
    setError(null);
    setLoading("download");
    setStatus("正在读取合同附页维护内容");
    try {
      const draft = await fetchGeneratedAttachmentDraft(file);
      if (isStale()) {
        return false;
      }
      if (!draft) {
        setError("该附页缺少可维护的快照内容，请重新生成后再打开维护");
        setStatus("合同附页维护内容不可用");
        return false;
      }
      const normalized = normalizeAttachmentPreview(draft);
      const snapshotDirectories = buildContractAttachmentDirectoryDrafts(normalized, {
        documentNumber: normalized.document_number,
        batchName: batch.batch_name,
      });
      const selectedDirectory = snapshotDirectories[0] ?? null;
      setCurrentAttachmentDraft(null);
      setPurchaseOrderId(normalized.purchase_order_id);
      setPurchaseOrderNo(normalized.purchase_order_no);
      setDocumentNumber(normalized.document_number);
      setSupplierName(normalized.supplier_name);
      setBatchName(batch.batch_name);
      resetAttachmentDraftTracking();
      setDirectoryPreview(normalized);
      setPreview(normalized);
      setSelectedDirectoryKey(selectedDirectory?.directoryKey ?? "");
      setMaintenanceOpenState(true);
      setError(null);
      setLastSaveNotice(file.created_at ? `已于 ${formatAttachmentTimestamp(file.created_at)} 生成保存` : "");
      setStatus(`已打开 ${attachmentDirectoryDisplayName(selectedDirectory, file.file_name)} 的最新维护内容`);
      onOpenAttachmentChange?.({ kind: "attachment-file", id: file.file_id });
      scrollMaintenanceIntoView();
      return true;
    } catch (caught) {
      if (isStale() || isAbortError(caught)) {
        return false;
      }
      setError(caught instanceof Error ? caught.message : "合同附页维护内容读取失败");
      setStatus("合同附页维护内容读取失败");
      return false;
    } finally {
      if (!isStale()) {
        setLoading(null);
      }
    }
  }

  async function requestOpenGeneratedAttachmentDraft(
    batch: ContractAttachmentBatchOutput,
    file: ContractAttachmentBatchFileOutput,
  ): Promise<boolean> {
    let opened = false;
    const left = await requestLeave(async () => {
      opened = await openGeneratedAttachmentDraft(batch, file);
    });
    return left && opened;
  }

  async function fetchGeneratedAttachmentDraft(
    file: ContractAttachmentBatchFileOutput,
  ): Promise<ContractAttachmentFromPurchaseOrderOutput | null> {
    const cacheKey = businessQueryKey(["attachments", "file", file.file_id]);
    const cached = businessQueryCache.get<ContractAttachmentFromPurchaseOrderOutput | null>(cacheKey);
    if (cached !== undefined) {
      return cached;
    }
    const snapshotResult = await createAbortableBusinessRequest(
      businessQueryKey(["attachments", "file-request", file.file_id]),
      (signal) =>
        fetchContractAttachmentFileSnapshot({
          apiBaseUrl,
          payload: { file_id: file.file_id },
          fetcher: (url, init) => apiRequest(url, { ...init, signal }),
        }),
    );
    const draft = generatedSnapshotDraft(snapshotResult.snapshot);
    businessQueryCache.set(cacheKey, draft);
    return draft;
  }

  async function generatedAttachmentDirectoryFromSnapshot(
    batch: ContractAttachmentBatchOutput,
    file: ContractAttachmentBatchFileOutput,
    targetLineIds: Set<string>,
  ): Promise<ContractAttachmentDirectoryDraft | null> {
    const draft = await fetchGeneratedAttachmentDraft(file);
    if (!draft) {
      return null;
    }
    return buildContractAttachmentDirectoryDrafts(normalizeAttachmentPreview(draft), {
      documentNumber: draft.document_number,
      batchName: batch.batch_name,
    }).find((candidate) => setsEqual(directoryLineIdSet(candidate), targetLineIds)) ?? null;
  }

  function rememberLatestAttachmentDraft(draft: ContractAttachmentDraftOutput) {
    const signature = sortedSignature(draft.line_ids);
    if (signature) {
      latestAttachmentDraftByLineSignatureRef.current.set(signature, draft);
    }
  }

  function invalidateGeneratedFileCacheForLineSignature(signature: string) {
    if (!signature) {
      return;
    }
    for (const batch of attachmentBatches) {
      for (const file of batch.files) {
        if (lineSignatureFromSet(fileLineIdSet(file)) === signature) {
          businessQueryCache.invalidate(["attachments", "file", file.file_id]);
        }
      }
    }
  }

  function forgetLatestAttachmentDraftForDirectories(directories: ContractAttachmentDirectoryDraft[]) {
    for (const directory of directories) {
      const signature = lineSignatureFromSet(directoryLineIdSet(directory));
      if (signature) {
        latestAttachmentDraftByLineSignatureRef.current.delete(signature);
      }
    }
  }

  async function loadFullAttachmentDraft(
    draft: ContractAttachmentDraftOutput,
  ): Promise<ContractAttachmentDraftOutput> {
    if (draft.draft.snapshot.__directory_summary_only !== true) {
      return draft;
    }
    const cacheKey = businessQueryKey(["attachments", "draft", draft.draft_id]);
    const cached = businessQueryCache.get<ContractAttachmentDraftOutput>(cacheKey);
    const fullDraft =
      cached ??
      (await createAbortableBusinessRequest(
        businessQueryKey(["attachments", "draft-request", draft.draft_id]),
        (signal) =>
          fetchContractAttachmentDraftDetail({
            apiBaseUrl,
            payload: { draft_id: draft.draft_id },
            fetcher: (url, init) => apiRequest(url, { ...init, signal }),
          }),
      ));
    if (!cached) {
      businessQueryCache.set(cacheKey, fullDraft);
    }
    rememberLatestAttachmentDraft(fullDraft);
    setAttachmentDrafts((drafts) => upsertAttachmentDraft(drafts, fullDraft));
    return fullDraft;
  }

  async function openAttachmentDraft(
    draft: ContractAttachmentDraftOutput,
    targetDirectory?: ContractAttachmentDirectoryDraft,
  ): Promise<void> {
    const runId = attachmentDetailLoadRunRef.current + 1;
    attachmentDetailLoadRunRef.current = runId;
    const isStale = () => runId !== attachmentDetailLoadRunRef.current;
    setLoading("download");
    setStatus("正在读取合同附页维护内容");
    try {
      const fullDraft = await loadFullAttachmentDraft(draft);
      if (isStale()) {
        return;
      }
      const normalized = normalizeAttachmentPreview(fullDraft.draft);
      const draftBatchName = fullDraft.batch_name?.trim() || `${normalized.purchase_order_no} ${normalized.supplier_name}`.trim();
      const directories = buildContractAttachmentDirectoryDrafts(normalized, {
        documentNumber: normalized.document_number,
        batchName: draftBatchName,
      });
      const targetLineIds = targetDirectory ? directoryLineIdSet(targetDirectory) : null;
      const selectedDirectory =
        (targetLineIds
          ? directories.find((directory) => setsEqual(directoryLineIdSet(directory), targetLineIds))
          : null) ??
        directories.find((directory) => directory.directoryKey === fullDraft.selected_directory_key) ??
        directories[0] ??
        null;
      setCurrentAttachmentDraft(fullDraft);
      setPurchaseOrderId(normalized.purchase_order_id);
      setPurchaseOrderNo(normalized.purchase_order_no);
      setDocumentNumber(normalized.document_number);
      setSupplierName(normalized.supplier_name);
      setBatchName(draftBatchName);
      resetAttachmentDraftTracking();
      setDirectoryPreview(normalized);
      setPreview(normalized);
      setSelectedDirectoryKey(selectedDirectory?.directoryKey ?? fullDraft.selected_directory_key ?? "");
      setMaintenanceOpenState(true);
      setError(null);
      setLastSaveNotice(fullDraft.updated_at ? `已于 ${formatAttachmentTimestamp(fullDraft.updated_at)} 保存维护内容` : "");
      setStatus(`已打开 ${attachmentDirectoryDisplayName(selectedDirectory, draftBatchName)} 的待生成维护内容`);
      onOpenAttachmentChange?.({ kind: "attachment-draft", id: fullDraft.draft_id });
      scrollMaintenanceIntoView();
    } catch (caught) {
      if (isStale() || isAbortError(caught)) {
        return;
      }
      setError(caught instanceof Error ? caught.message : "合同附页维护内容读取失败");
      setStatus("合同附页维护内容读取失败");
    } finally {
      if (!isStale()) {
        setLoading(null);
      }
    }
  }

  async function requestOpenAttachmentDraft(
    draft: ContractAttachmentDraftOutput,
    targetDirectory?: ContractAttachmentDirectoryDraft,
  ): Promise<void> {
    await requestLeave(() => openAttachmentDraft(draft, targetDirectory));
  }

  async function queueHandoffSelection() {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const targetLineIds = activeInitialLineIds;
    if (!targetLineIds.length) {
      return;
    }
    setError(null);
    setHandoffReadFailed(false);
    setLoading("preview");
    setStatus("正在按拆分规则排入合同附页目录");
    try {
      const queued = await businessNotice.run(
        {
          pending: {
            title: "正在按拆分规则排入合同附页目录",
            operation: { action: "attachment.queue", objectType: "purchase_line", actorAccountId: confirmedByAccountId },
          },
          success: { title: "采购明细已排入合同附页目录" },
          failure: (caught) => ({ title: "排入合同附页目录失败", summary: userFacingErrorMessage(caught) }),
        },
        () => queuePurchaseLinesForAttachment({
          apiBaseUrl, payload: {
            line_ids: targetLineIds, document_number: documentNumber.trim(), special_terms: splitLines(specialTerms),
            requested_by_account_id: confirmedByAccountId.trim() || null, now: new Date().toISOString(),
          },
        }),
      );
      setDirectoryPreview(null);
      setPreview(null);
      setCurrentAttachmentDraft(null);
      setSelectedDirectoryKey("");
      setLastSaveNotice("");
      setMaintenanceOpenState(false);
      businessQueryCache.invalidate(["purchase", "pool"]);
      consumeAttachmentHandoff();
      await refreshAttachmentDirectoryPage(null, null, { resetToFirstPage: true });
      const rowCount = queued.directory_count;
      setStatus(`已按拆分规则排入 ${rowCount} 条待生成附页；点击行内「打开维护」可逐张调整`);
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : "排入合同附页目录失败";
      if (targetLineIds.length && isMissingPurchaseLinePreviewError(message)) {
        setIgnoredInitialLineIdSignature(initialLineIdSignature);
        setDirectoryPreview(null);
        setPreview(null);
        setCurrentAttachmentDraft(null);
        setError(null);
        setMaintenanceOpenState(false);
        consumeAttachmentHandoff();
        setStatus("采购明细已过期，请从采购明细池重新勾选生成合同附页");
        return;
      }
      setError(userFacingErrorMessage(caught, { action: "排入合同附页目录" }));
      setHandoffReadFailed(true);
      setStatus("采购明细尚未加入附页目录，可重新读取");
    } finally {
      setLoading(null);
    }
  }

  async function resolveDirectoryGenerationTarget(
    directory: ContractAttachmentDirectoryDraft,
    generated: DirectoryGeneratedAttachment | null,
    directoryDraft: ContractAttachmentDraftOutput | null,
  ): Promise<{ directory: ContractAttachmentDirectoryDraft; draftId: string | null } | null> {
    const targetLineIds = directoryLineIdSet(directory);
    const currentDirectory = preview
      ? buildContractAttachmentDirectoryDrafts(preview, {
          documentNumber: documentNumber.trim(),
          batchName: batchName.trim(),
        }).find((candidate) => setsEqual(directoryLineIdSet(candidate), targetLineIds)) ?? null
      : null;
    const savedDraftSummary =
      directoryDraft ??
      findAttachmentDraftForDirectory(directory, attachmentDrafts);
    const savedDraftFromRecentEdit = latestAttachmentDraftByLineSignatureRef.current.get(lineSignatureFromSet(targetLineIds)) ?? null;
    const savedDraft = savedDraftFromRecentEdit ?? (savedDraftSummary ? await loadFullAttachmentDraft(savedDraftSummary) : null);
    const savedDirectory = savedDraft
      ? buildDraftAttachmentDirectoryEntries([savedDraft])[0]?.directory ?? null
      : null;
    let generatedDirectory: ContractAttachmentDirectoryDraft | null = null;
    if (generated && !currentDirectory && !savedDirectory) {
      generatedDirectory = await generatedAttachmentDirectoryFromSnapshot(generated.batch, generated.file, targetLineIds);
    }
    const targetDirectory = currentDirectory ?? savedDirectory ?? generatedDirectory ?? directory;
    const sourceDraft =
      currentDirectory && currentAttachmentDraft
        ? currentAttachmentDraft
        : savedDraft;
    const targetDraftId =
      sourceDraft && setsEqual(new Set(sourceDraft.line_ids), targetLineIds)
        ? sourceDraft.draft_id
        : null;
    return { directory: targetDirectory, draftId: targetDraftId };
  }

  async function prepareDirectoryGenerationTargets(
    inputs: DirectoryGenerationInput[],
  ): Promise<{
    noticeId: string;
    targets: DirectoryGenerationTarget[];
    failures: Array<BatchOperationFailure<DirectoryGenerationInput>>;
  } | null> {
    if (!ensureAttachmentFileMutationAllowed()) {
      return null;
    }
    setError(null);
    setLoading("execute");
    const initialStatus = `正在准备合同附页 0/${inputs.length}`;
    setStatus(initialStatus);
    const noticeId = businessNotice.start({
      title: initialStatus,
      summary: "正在读取每张附页的最新维护内容。",
      operation: {
        action: "attachment.generate",
        objectType: "contract_attachment",
        actorAccountId: confirmedByAccountId,
      },
    });
    try {
      const prepared = await runControlledBatch({
        items: inputs,
        keyOf: (input) => input.directory.directoryKey,
        concurrency: CONTRACT_ATTACHMENT_GENERATION_CONCURRENCY,
        run: async (input) => {
          const resolved = await resolveDirectoryGenerationTarget(
            input.directory,
            input.generated,
            input.draft,
          );
          if (!resolved) {
            throw new Error("合同附页维护内容不可用");
          }
          return {
            selectionKey: input.directory.directoryKey,
            directory: resolved.directory,
            draftId: resolved.draftId,
          } satisfies DirectoryGenerationTarget;
        },
        onProgress: (progress) => {
          const nextStatus = `正在准备合同附页 ${progress.completed}/${progress.total}`;
          setStatus(nextStatus);
          businessNotice.start({
            id: noticeId,
            title: nextStatus,
            summary: progress.failed
              ? `${progress.failed} 张维护内容读取失败，其余仍在继续。`
              : "正在读取每张附页的最新维护内容。",
          });
        },
      });
      return {
        noticeId,
        targets: prepared.successes.map((item) => item.value),
        failures: prepared.failures,
      };
    } catch (caught) {
      const message = `合同附页准备失败：${userFacingErrorMessage(caught)}`;
      setError(message);
      setStatus(message);
      businessNotice.fail(noticeId, { title: "合同附页准备失败", summary: userFacingErrorMessage(caught) });
      setLoading(null);
      return null;
    }
  }

  async function handleGenerateDirectoryRow(
    directory: ContractAttachmentDirectoryDraft,
    generated: DirectoryGeneratedAttachment | null,
    directoryDraft: ContractAttachmentDraftOutput | null,
  ) {
    if (generated) {
      const confirmed = await businessNotice.confirm({
        title: "覆盖并重新生成合同附页？",
        summary: "附页已生成，是否覆盖原附页并再次生成？",
        groups: [{ label: "当前目录", items: [[directory.orderNos.join("/"), directory.factory, directory.productCategory].filter(Boolean).join(" ")] }],
        confirmLabel: "覆盖生成",
        tone: "danger",
      });
      if (!confirmed) {
        setStatus("已取消生成，原合同附页保持不变");
        return;
      }
    }
    const prepared = await prepareDirectoryGenerationTargets([{ directory, generated, draft: directoryDraft }]);
    if (!prepared) {
      return;
    }
    await generateContractAttachmentDirectories(prepared.targets, {
      noticeId: prepared.noticeId,
      preparationFailures: prepared.failures,
      skipExistingGeneratedConfirmation: Boolean(generated),
      startStatus: "正在生成当前合同附页",
      successStatus: generated
        ? "当前合同附页已覆盖生成，最新维护内容已生效"
        : "已生成当前合同附页，可下载；配货清单已同步生成",
      onGenerated: (result) => {
        const target = prepared.targets[0];
        if (result.successCount <= 0 || !target) {
          return;
        }
        if (target.draftId && currentAttachmentDraft?.draft_id === target.draftId) {
          setCurrentAttachmentDraft(null);
        }
      },
    });
  }

  async function handleGenerateDirectoryGroup(group: ContractAttachmentDirectoryGroup) {
    const confirmed = await businessNotice.confirm({
      title: `重新生成 ${group.orderNo} 全部附页？`,
      summary: `将重新生成 ${group.directories.length} 张附页并覆盖已有文件，确认？`,
      groups: [
        { label: "ORDER NO", items: [group.orderNo] },
        { label: "影响范围", items: [`${group.directories.length} 张合同附页`, "已有文件会被覆盖"] },
      ],
      confirmLabel: "覆盖生成全部",
      tone: "danger",
    });
    if (!confirmed) {
      setStatus("已取消母行生成，原合同附页保持不变");
      return;
    }
    const prepared = await prepareDirectoryGenerationTargets(
      group.directories.map((directory) => ({
        directory,
        generated: findGeneratedAttachmentForDirectory(directory, attachmentBatches),
        draft:
          draftByHomeDirectoryKey.get(directory.directoryKey) ??
          findAttachmentDraftForDirectory(directory, attachmentDrafts),
      })),
    );
    if (!prepared) {
      return;
    }
    await generateContractAttachmentDirectories(prepared.targets, {
      noticeId: prepared.noticeId,
      preparationFailures: prepared.failures,
      skipExistingGeneratedConfirmation: true,
      startStatus: `正在生成 ${group.orderNo} 的附页`,
      successStatus: `已生成 ${group.orderNo} 的附页`,
    });
  }

  async function handleBatchGenerateSelected() {
    const selectedDirectories = homeAttachmentDirectories.filter((directory) =>
      selectedDirectoryRowKeys.has(directory.directoryKey),
    );
    const pendingDirectories = selectedDirectories.filter((directory) =>
      draftByHomeDirectoryKey.has(directory.directoryKey),
    );
    if (!pendingDirectories.length) {
      setStatus("请先选择待生成的合同附页目录");
      return;
    }
    const existingGeneratedCount = pendingDirectories.filter((directory) =>
      findGeneratedAttachmentForDirectory(directory, attachmentBatches) !== null,
    ).length;
    const confirmed = await businessNotice.confirm({
      title: `生成选中的 ${pendingDirectories.length} 张附页？`,
      summary: `其中 ${existingGeneratedCount} 张已存在，继续后会被覆盖。`,
      groups: [
        { label: "待生成", items: [`${pendingDirectories.length} 张`] },
        { label: "将被覆盖", items: [`${existingGeneratedCount} 张已生成附页`] },
      ],
      confirmLabel: "确认生成",
      tone: existingGeneratedCount > 0 ? "danger" : "default",
    });
    if (!confirmed) {
      setStatus("已取消批量生成，原合同附页保持不变");
      return;
    }
    const prepared = await prepareDirectoryGenerationTargets(
      pendingDirectories.map((directory) => ({
        directory,
        generated: findGeneratedAttachmentForDirectory(directory, attachmentBatches),
        draft:
          draftByHomeDirectoryKey.get(directory.directoryKey) ??
          findAttachmentDraftForDirectory(directory, attachmentDrafts),
      })),
    );
    if (!prepared) {
      return;
    }
    await generateContractAttachmentDirectories(prepared.targets, {
      noticeId: prepared.noticeId,
      preparationFailures: prepared.failures,
      skipExistingGeneratedConfirmation: true,
      startStatus: "正在批量生成合同附页",
      successStatus: "已完成合同附页批量生成",
      onGenerated: (result) => setSelectedDirectoryRowKeys(new Set(result.failedKeys)),
    });
  }

  async function generateContractAttachmentDirectories(
    targets: DirectoryGenerationTarget[],
    options: {
      noticeId: string;
      preparationFailures?: Array<BatchOperationFailure<DirectoryGenerationInput>>;
      onGenerated?: (result: {
        failedKeys: string[];
        successCount: number;
        failureCount: number;
      }) => void;
      skipExistingGeneratedConfirmation?: boolean;
      startStatus: string;
      successStatus: string;
    },
  ) {
    const preparationFailures = options.preparationFailures ?? [];
    const failBeforeGeneration = (message: string, { cancelled = false }: { cancelled?: boolean } = {}) => {
      const failedKeys = [...new Set([
        ...preparationFailures.map((failure) => failure.key),
        ...targets.map((target) => target.selectionKey),
      ])];
      setError(cancelled ? null : message);
      setStatus(message);
      cancelled
        ? businessNotice.warn(options.noticeId, { title: message })
        : businessNotice.fail(options.noticeId, { title: message });
      options.onGenerated?.({ failedKeys, successCount: 0, failureCount: cancelled ? 0 : failedKeys.length });
      setLoading(null);
    };
    if (!ensureAttachmentFileMutationAllowed()) {
      failBeforeGeneration(fileMutation.reason || "文件服务暂时不可用，合同附页未生成");
      return;
    }
    if (targets.some((target) => contractAttachmentDirectoryNeedsSideMarkSelection(target.directory))) {
      failBeforeGeneration("请先在附页维护中选择侧唛后再生成");
      return;
    }
    const hasUncategorizedCategory = targets.some((target) => target.directory.hasUncategorizedCategory);
    if (hasUncategorizedCategory) {
      const uncategorizedConfirmed = await businessNotice.confirm({
        title: "按“未分类”合并生成？",
        summary: "存在产品品类为空的合同附页，将按同工厂“未分类”合并生成。确认继续生成吗？",
        groups: [{ label: "分组规则", items: ["品类为空的产品按同一工厂合并到“未分类”目录"] }],
        confirmLabel: "继续生成",
      });
      if (!uncategorizedConfirmed) {
        failBeforeGeneration("已取消生成，请先维护产品品类后再生成", { cancelled: true });
        return;
      }
    }
    const existingGeneratedCount = targets.filter((target) =>
      findGeneratedAttachmentForDirectory(target.directory, attachmentBatches) !== null,
    ).length;
    if (!options.skipExistingGeneratedConfirmation && existingGeneratedCount > 0) {
      const overwriteConfirmed = await businessNotice.confirm({
        title: "覆盖已生成合同附页？",
        summary: "附页已生成，是否覆盖继续生成？",
        groups: [{ label: "将被覆盖", items: [`${existingGeneratedCount} 张已生成附页`] }],
        confirmLabel: "覆盖并继续",
        tone: "danger",
      });
      if (!overwriteConfirmed) {
        failBeforeGeneration("已取消生成，原合同附页保持不变", { cancelled: true });
        return;
      }
    }
    setError(null);
    setStatus(options.startStatus);
    try {
      const generated = await runControlledBatch({
        items: targets,
        keyOf: (target) => target.selectionKey,
        concurrency: CONTRACT_ATTACHMENT_GENERATION_CONCURRENCY,
        run: (target) =>
          fetchContractAttachmentFromPurchaseOrderGenerate({
              apiBaseUrl,
              payload: {
                draft: target.directory.draft,
                request_id: crypto.randomUUID(),
                requested_by_account_id: confirmedByAccountId.trim() || null,
                now: new Date().toISOString(),
                include_content_base64: false,
                batch_name: target.directory.batchName,
                draft_id: target.draftId,
              },
            }),
        onProgress: (progress) => {
          const nextStatus = `正在生成合同附页 ${progress.completed}/${progress.total}`;
          setStatus(nextStatus);
          businessNotice.start({
            id: options.noticeId,
            title: nextStatus,
            summary: progress.failed
              ? `${progress.failed} 张生成失败，其余仍在继续。`
              : options.startStatus,
          });
        },
      });
      const results = generated.successes.map((item) => item.value);
      const failedKeys = [...new Set([
        ...preparationFailures.map((failure) => failure.key),
        ...generated.failedKeys,
      ])];
      const failures = [
        ...preparationFailures.map((failure) => ({
          label: attachmentDirectoryDisplayName(failure.item.directory, failure.item.directory.batchName),
          error: failure.error,
        })),
        ...generated.failures.map((failure) => ({
          label: attachmentDirectoryDisplayName(failure.item.directory, failure.item.directory.batchName),
          error: failure.error,
        })),
      ];
      if (results.length) {
        await refreshAttachmentDirectoryPage();
      }
      const outcome = {
        failedKeys,
        successCount: results.length,
        failureCount: failures.length,
      };
      options.onGenerated?.(outcome);
      const groups = [
        ...(results.length
          ? [{ label: "已生成", items: results.map((result) => result.file.file_name) }]
          : []),
        ...(failures.length
          ? [{
              label: "生成失败",
              items: failures.map((failure) => `${failure.label}：${userFacingErrorMessage(failure.error)}`),
            }]
          : []),
      ];
      if (!failures.length) {
        setStatus(options.successStatus);
        businessNotice.succeed(options.noticeId, { title: options.successStatus, groups });
      } else if (results.length) {
        const partialStatus = `合同附页生成完成：成功 ${results.length} 张，失败 ${failures.length} 张`;
        setStatus(partialStatus);
        businessNotice.warn(options.noticeId, { title: partialStatus, groups });
      } else {
        const failureStatus = `合同附页生成失败：${failures.length} 张均未生成`;
        setError(failureStatus);
        setStatus(failureStatus);
        businessNotice.fail(options.noticeId, { title: failureStatus, groups });
      }
      void businessNotice.record({
        action: "attachment.generate",
        objectType: "contract_attachment",
        actorAccountId: confirmedByAccountId,
        result: failures.length ? (results.length ? "partial" : "failure") : "success",
        title: failures.length ? "合同附页批量生成已结束" : options.successStatus,
        summary: `成功 ${results.length} 张，失败 ${failures.length} 张`,
        groups,
      });
    } catch (caught) {
      const message = userFacingErrorMessage(caught);
      const failedKeys = [...new Set([
        ...preparationFailures.map((failure) => failure.key),
        ...targets.map((target) => target.selectionKey),
      ])];
      setError(`合同附页生成失败：${message}`);
      setStatus("合同附页生成失败");
      businessNotice.fail(options.noticeId, { title: "合同附页生成失败", summary: message });
      options.onGenerated?.({ failedKeys, successCount: 0, failureCount: failedKeys.length });
    } finally {
      setLoading(null);
    }
  }

  async function handleLoadBatches(options?: {
    silent?: boolean;
    nextPageIndex?: number;
    nextCursor?: string | null;
    resetCursorHistory?: boolean;
    backendSearch?: AttachmentDirectoryBackendSearch | null;
  }): Promise<ContractAttachmentDirectoryPageResult | null> {
    const runId = batchListLoadRunRef.current + 1;
    batchListLoadRunRef.current = runId;
    const isStale = () => runId !== batchListLoadRunRef.current;
    const targetPageIndex = options?.nextPageIndex ?? directoryPageIndex;
    const targetCursor =
      options && "nextCursor" in options
        ? options.nextCursor ?? null
        : directoryPageCursors[targetPageIndex] ?? null;
    const activeBackendSearch = options && "backendSearch" in options ? options.backendSearch : backendSearch;
    const activeStatuses = [...(activeBackendSearch?.statuses ?? [])].sort();
    const cacheKey = businessQueryKey([
      "attachments",
      "directory",
      apiBaseUrl,
      ATTACHMENT_DIRECTORY_PAGE_SIZE,
      targetCursor,
      activeBackendSearch?.query ?? "",
      activeStatuses.join("\n"),
    ]);
    setDirectoryLoading(true);
    if (!options?.silent) {
      setError(null);
      setDirectoryLoadError(null);
      setLoading("list");
      setStatus("正在读取合同附页清单");
    }
    try {
      const cached = businessQueryCache.get<ContractAttachmentDirectoryPageResult>(cacheKey);
      const result =
        cached ??
        (await createAbortableBusinessRequest(
          businessQueryKey(["attachments", "directory-request"]),
          (signal) =>
            fetchContractAttachmentDirectoryPage({
              apiBaseUrl,
              payload: {
                include_generated: true,
                include_drafts: true,
                limit: ATTACHMENT_DIRECTORY_PAGE_SIZE,
                cursor: targetCursor,
                query: activeBackendSearch?.query,
                statuses: activeStatuses,
              },
              fetcher: (url, init) => apiRequest(url, { ...init, signal }),
            }),
        ));
      if (isStale()) {
        return null;
      }
      if (!result.items.length && targetPageIndex > 0) {
        const previousPageIndex = targetPageIndex - 1;
        setListState({ page: previousPageIndex + 1 });
        return await handleLoadBatches({
          ...options,
          silent: true,
          backendSearch: activeBackendSearch,
          nextPageIndex: previousPageIndex,
          nextCursor: directoryPageCursors[previousPageIndex] ?? null,
        });
      }
      if (!cached) {
        businessQueryCache.set(cacheKey, result);
      }
      const pageState = attachmentDirectoryPageState(result.items);
      setLoadedSearch({ query: activeBackendSearch?.query ?? "", statuses: activeStatuses });
      setAttachmentBatches(pageState.batches);
      setAttachmentDrafts(pageState.drafts);
      setDirectoryPageIndex(targetPageIndex);
      setDirectoryNextCursor(result.nextCursor ?? null);
      setDirectoryHasMore(result.hasMore);
      setDirectoryTotal(result.summary.total);
      setDirectoryMarkSearchIncomplete(Boolean(result.summary.mark_search_incomplete));
      if (!activeBackendSearch) {
        setDirectoryStatusCounts(result.summary.status_counts);
      }
      setDirectoryPageCursors((current) => {
        const next = options?.resetCursorHistory ? [null] : [...current];
        next[targetPageIndex] = targetCursor;
        return next.slice(0, targetPageIndex + 1);
      });
      setDirectoryLoadError(null);
      if (!options?.silent) {
        setStatus(result.summary.total ? `已读取 ${result.items.length} 个合同附页目录` : "暂无合同附页目录");
      }
      return result;
    } catch (caught) {
      if (isStale()) {
        return null;
      }
      if (isBusinessRequestAbort(caught)) {
        return null;
      }
      const message = caught instanceof Error ? caught.message : "合同附页清单读取失败";
      setDirectoryLoadError(message);
      if (!options?.silent) {
        setStatus("合同附页清单读取失败");
      }
      return null;
    } finally {
      if (!isStale()) {
        setDirectoryLoading(false);
      }
      if (!options?.silent && !isStale()) {
        setLoading(null);
      }
    }
  }

  async function restoreAttachmentDirectoryState() {
    const targetPage = Math.max(1, listState.page);
    let cursor: string | null = null;
    let reachedPage = 0;
    for (let pageIndex = 0; pageIndex < targetPage; pageIndex += 1) {
      const result = await handleLoadBatches({
        silent: true,
        nextPageIndex: pageIndex,
        nextCursor: cursor,
        resetCursorHistory: pageIndex === 0,
        backendSearch: initialBackendSearch,
      });
      if (!result) {
        break;
      }
      reachedPage = pageIndex + 1;
      if (reachedPage >= targetPage || !result.nextCursor) {
        break;
      }
      cursor = result.nextCursor;
    }
    if (reachedPage && reachedPage !== listState.page) {
      setListState({ page: reachedPage });
    }
  }

  function runAttachmentDirectoryBackendSearch() {
    const nextSearch = {
      query: listQuery.trim(),
      statuses: [...selectedStatuses].sort(),
    };
    const activeSearch = nextSearch.query || nextSearch.statuses.length ? nextSearch : null;
    setBackendSearch(activeSearch);
    setListState({ query: nextSearch.query, statuses: nextSearch.statuses, page: 1 });
    void handleLoadBatches({
      silent: true,
      nextPageIndex: 0,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: activeSearch,
    });
  }

  function clearAttachmentDirectorySearch() {
    setListQuery("");
    setSelectedStatuses(new Set());
    setBackendSearch(null);
    setListState({ query: "", statuses: [], page: 1 });
    void handleLoadBatches({
      silent: true,
      nextPageIndex: 0,
      nextCursor: null,
      resetCursorHistory: true,
      backendSearch: null,
    });
  }

  async function refreshAttachmentDirectoryPage(
    draftId?: string | null,
    fileId?: string | null,
    options: { resetToFirstPage?: boolean } = {},
  ) {
    invalidateAttachmentDirectoryQueries(draftId, fileId);
    if (options.resetToFirstPage) {
      setListState({ page: 1 });
    }
    await handleLoadBatches(
      options.resetToFirstPage
        ? {
            silent: true,
            nextPageIndex: 0,
            nextCursor: null,
            resetCursorHistory: true,
          }
        : { silent: true },
    );
  }

  function moveAttachmentDirectoryPage(direction: "prev" | "next") {
    if (direction === "next") {
      if (!directoryNextCursor) {
        return;
      }
      void handleLoadBatches({
        silent: true,
        nextPageIndex: directoryPageIndex + 1,
        nextCursor: directoryNextCursor,
      });
      setListState({ page: directoryPageIndex + 2 });
      return;
    }
    const previousPageIndex = Math.max(0, directoryPageIndex - 1);
    void handleLoadBatches({
      silent: true,
      nextPageIndex: previousPageIndex,
      nextCursor: directoryPageCursors[previousPageIndex] ?? null,
    });
    setListState({ page: previousPageIndex + 1 });
  }

  async function fetchAttachmentFileDownloadResult(
    file: ContractAttachmentBatchFileOutput,
    format: "pdf" | "docx",
  ): Promise<ContractAttachmentDownloadResult> {
    const error = format === "docx" ? file.docx_download_error : file.pdf_download_error;
    if (error) throw new Error(error);
    return format === "docx"
      ? fetchContractAttachmentFileDocxDownload({
          apiBaseUrl,
          payload: { file_id: file.file_id },
        })
      : fetchContractAttachmentFileDownload({
          apiBaseUrl,
          payload: { file_id: file.file_id },
        });
  }

  async function handleDownloadFile(file: ContractAttachmentBatchFileOutput, format: "pdf" | "docx" = "pdf") {
    if (!storageFile.ensureReadable()) {
      return;
    }
    setError(null);
    setLoading("download");
    setStatus(format === "docx" ? "正在读取合同附页 Word 文件" : "正在读取合同附页 PDF 文件");
    try {
      const stableUrl = contractAttachmentFileContentUrl(
        file,
        apiBaseUrl,
        "attachment",
        format,
      );
      if (stableUrl) {
        const downloadName = contractAttachmentFileDownloadName(file.file_name, format);
        triggerContractAttachmentUrl(stableUrl, downloadName);
        setStatus(`已发起下载 ${downloadName}`);
        return;
      }
      const result = await fetchAttachmentFileDownloadResult(file, format);
      triggerContractAttachmentDownload(result, apiBaseUrl);
      setStatus(`已发起下载 ${result.file_name}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页文件下载失败");
      setStatus("合同附页文件下载失败");
    } finally {
      setLoading(null);
    }
  }

  function warnEmptyAttachmentDownload(orderNo: string, format: "pdf" | "docx") {
    const formatLabel = format === "docx" ? "Word" : "PDF";
    businessNotice.warn(`attachment-download-empty:${orderNo}:${format}`, {
      title: `${orderNo || "当前订单"} 暂无已生成合同附页可下载`,
      summary: `当前没有可下载的合同附页 ${formatLabel} 文件`,
    });
  }

  async function handleDownloadAttachmentFiles(
    files: ContractAttachmentBatchFileOutput[],
    format: "pdf" | "docx",
    orderNo: string,
  ) {
    if (!storageFile.ensureReadable()) {
      return;
    }
    if (!files.length) {
      warnEmptyAttachmentDownload(orderNo, format);
      return;
    }
    const formatLabel = format === "docx" ? "Word" : "PDF";
    setError(null);
    setLoading("download");
    setStatus(`正在读取 ${orderNo} 的 ${files.length} 个合同附页 ${formatLabel} 文件`);
    try {
      const pending: ContractAttachmentBatchFileOutput[] = [];
      let directCount = 0;
      for (const file of files) {
        const url = contractAttachmentFileContentUrl(file, apiBaseUrl, "attachment", format);
        if (!url) {
          pending.push(file);
          continue;
        }
        triggerContractAttachmentUrl(url, contractAttachmentFileDownloadName(file.file_name, format));
        directCount += 1;
        await waitForBulkDownloadTrigger();
      }
      const { successes, failures } = await runControlledBatch({
        items: pending,
        keyOf: (file) => file.file_id,
        concurrency: CONTRACT_ATTACHMENT_BULK_DOWNLOAD_CONCURRENCY,
        run: async (file) => {
          const result = await fetchAttachmentFileDownloadResult(file, format);
          triggerContractAttachmentDownload(result, apiBaseUrl);
          await waitForBulkDownloadTrigger();
        },
      });
      if (failures.length) {
        setError(failures.map(({ item, error }) =>
          `${contractAttachmentFileDownloadName(item.file_name, format)}：${error.message}`,
        ).join("\n"));
      }
      const started = directCount + successes.length;
      setStatus(started
        ? `已发起下载 ${orderNo} 的 ${started} 个合同附页 ${formatLabel} 文件`
        : "合同附页文件下载失败");
    } finally {
      setLoading(null);
    }
  }

  async function handlePreviewFile(file: ContractAttachmentBatchFileOutput) {
    if (!storageFile.ensureReadable()) {
      return;
    }
    setError(null);
    setLoading("download");
    setStatus("正在生成合同附页预览");
    try {
      if (file.pdf_download_error) throw new Error(file.pdf_download_error);
      const stableUrl = contractAttachmentFileContentUrl(file, apiBaseUrl, "inline");
      if (stableUrl) {
        setFilePreview({ fileName: file.file_name, url: stableUrl });
        setStatus(`已打开预览 ${file.file_name}`);
        return;
      }
      const result = await fetchContractAttachmentFilePdfPreview({
        apiBaseUrl,
        payload: { file_id: file.file_id },
      });
      const url = contractAttachmentPdfPreviewDataUrl(result);
      if (!url) {
        throw new Error("合同附页预览文件为空");
      }
      setFilePreview({ fileName: result.file_name, url });
      setStatus(`已打开预览 ${result.file_name}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页预览失败");
      setStatus("合同附页预览失败");
    } finally {
      setLoading(null);
    }
  }

  async function deleteAttachmentDirectoriesWithNotice(
    payload: ReturnType<typeof buildContractAttachmentBatchDeleteDirectoriesPayload>,
    title: string,
  ) {
    if (!ensureAttachmentFileMutationAllowed()) {
      throw new Error(fileMutation.reason || "文件操作暂不可用");
    }
    return businessNotice.run(
      {
        pending: {
          title,
          operation: { action: "attachment.delete", objectType: "contract_attachment", actorAccountId: confirmedByAccountId },
        },
        success: (result) => ({
          title: "合同附页目录已删除",
          groups: [
            { label: "已删除", items: [`文件 ${result.deleted_files} 份`, `草稿 ${result.deleted_drafts} 份`] },
            ...(result.locked_skipped ? [{ label: "已跳过", items: [`已配货锁定 ${result.locked_skipped} 份`] }] : []),
          ],
        }),
        successResult: (result) => result.locked_skipped ? "partial" : "success",
        failure: (caught) => ({ title: "合同附页目录删除失败", summary: userFacingErrorMessage(caught) }),
      },
      () => fetchContractAttachmentBatchDeleteDirectories({ apiBaseUrl, payload }),
    );
  }

  async function handleDeleteDirectory(
    directory: ContractAttachmentDirectoryDraft,
    generated: DirectoryGeneratedAttachment | null,
    draftToDelete?: ContractAttachmentDraftOutput | null,
  ) {
    if (generated?.file && contractAttachmentFileDeleteLocked(generated.file)) {
      const message = generated.file.shipment_delete_locked_reason || "已经配货完成并进入出货，不能删除合同附页";
      setError(message);
      setStatus(message);
      return;
    }
    const label = [directory.orderNos.join("/"), directory.factory, directory.productCategory].filter(Boolean).join(" ");
    const confirmed = await businessNotice.confirm({
      title: "删除合同附页？",
      summary: `确认删除合同附页 ${label || directory.directoryKey}？`,
      groups: [
        { label: "合同附页", items: [label || directory.directoryKey] },
        { label: "删除后", items: ["对应采购订单明细回到待生成合同附页"] },
      ],
      confirmLabel: "删除附页",
      tone: "danger",
    });
    if (!confirmed) {
      setStatus("已取消删除");
      return;
    }
    const targetLineIds = directoryLineIdSet(directory);
    const targetGroupIds = new Set(directory.draft.groups.map((group) => group.group_id));
    const payload = buildContractAttachmentBatchDeleteDirectoriesPayload(
      [
        {
          directory,
          draft:
            draftToDelete ??
            draftByHomeDirectoryKey.get(directory.directoryKey) ??
            (currentAttachmentDraft && setsEqual(new Set(currentAttachmentDraft.line_ids), targetLineIds)
              ? currentAttachmentDraft
              : null) ??
            findAttachmentDraftForDirectory(directory, attachmentDrafts),
          file: generated?.file ?? null,
        },
      ],
      {
        requestedByAccountId: confirmedByAccountId.trim() || null,
        now: new Date().toISOString(),
      },
    );
    if (!(payload.file_ids?.length || payload.draft_group_removals?.length)) {
      setStatus("没有可删除的合同附页目录");
      return;
    }
    const deletingOpenDirectory = [...targetGroupIds].some((groupId) =>
      selectedDirectoryGroupIdsRef.current.has(groupId),
    );
    setError(null);
    setLoading("batch");
    setStatus("正在删除合同附页目录行");
    try {
      const result = await deleteAttachmentDirectoriesWithNotice(payload, "正在删除合同附页目录行");
      const deleted = result.deleted_files + result.deleted_drafts + result.updated_drafts > 0;
      if (deleted) {
        forgetLatestAttachmentDraftForDirectories([directory]);
        setDirectoryPreview((draft) => removePreviewGroups(draft, targetGroupIds));
        setPreview((draft) => removePreviewGroups(draft, targetGroupIds));
        setSelectedDirectoryKey("");
      }
      if (
        deleted &&
        (deletingOpenDirectory ||
          (currentAttachmentDraft?.draft_id &&
            [...result.deleted_draft_ids, ...result.updated_draft_ids].includes(currentAttachmentDraft.draft_id)))
      ) {
        setMaintenanceOpenState(false);
        if (result.deleted_draft_ids.includes(currentAttachmentDraft?.draft_id ?? "")) {
          setCurrentAttachmentDraft(null);
        }
      }
      for (const draftId of [...result.deleted_draft_ids, ...result.updated_draft_ids]) {
        invalidateAttachmentDirectoryQueries(draftId, null);
      }
      for (const fileId of result.deleted_file_ids) {
        invalidateAttachmentDirectoryQueries(null, fileId);
      }
      await refreshAttachmentDirectoryPage();
      const deletedCount = deleted ? 1 : 0;
      setStatus(`已删除 ${deletedCount} 张，跳过 ${result.locked_skipped} 张（已配货锁定）`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页目录行删除失败");
      setStatus("合同附页目录行删除失败");
    } finally {
      setLoading(null);
    }
  }

  async function handleBatchDeleteSelected() {
    const selectedDirectories = homeAttachmentDirectories.filter((directory) =>
      selectedDirectoryRowKeys.has(directory.directoryKey),
    );
    if (!selectedDirectories.length) {
      setStatus("请先选择要删除的合同附页目录");
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: `删除选中的 ${selectedDirectories.length} 张附页？`,
      summary: "删除后对应采购明细会回到待生成。",
      groups: [
        { label: "删除数量", items: [`${selectedDirectories.length} 张合同附页`] },
        { label: "删除后", items: ["对应采购明细回到待生成"] },
      ],
      confirmLabel: "批量删除",
      tone: "danger",
    });
    if (!confirmed) {
      setStatus("已取消批量删除");
      return;
    }
    setError(null);
    setLoading("batch");
    setStatus(`正在批量删除 ${selectedDirectories.length} 张附页`);
    try {
      const selections = selectedDirectories.map((directory) => {
        const generated = findGeneratedAttachmentForDirectory(directory, attachmentBatches);
        const draftToDelete =
          draftByHomeDirectoryKey.get(directory.directoryKey) ?? findAttachmentDraftForDirectory(directory, attachmentDrafts);
        return { directory, draft: draftToDelete, file: generated?.file ?? null };
      });
      const payload = buildContractAttachmentBatchDeleteDirectoriesPayload(selections, {
        requestedByAccountId: confirmedByAccountId.trim() || null,
        now: new Date().toISOString(),
      });
      const targetGroupIds = new Set(
        payload.draft_group_removals?.flatMap((removal) => removal.group_ids) ?? [],
      );
      const deletingOpenDirectory = [...targetGroupIds].some((groupId) =>
        selectedDirectoryGroupIdsRef.current.has(groupId),
      );
      if (!(payload.file_ids?.length || payload.draft_group_removals?.length)) {
        setStatus("没有可删除的合同附页目录");
        return;
      }
      const result = await deleteAttachmentDirectoriesWithNotice(payload, `正在批量删除 ${selectedDirectories.length} 张附页`);
      forgetLatestAttachmentDraftForDirectories(selectedDirectories);
      setDirectoryPreview((draft) => removePreviewGroups(draft, targetGroupIds));
      setPreview((draft) => removePreviewGroups(draft, targetGroupIds));
      setSelectedDirectoryKey("");
      if (
        deletingOpenDirectory ||
        (currentAttachmentDraft?.draft_id &&
          [...result.deleted_draft_ids, ...result.updated_draft_ids].includes(currentAttachmentDraft.draft_id))
      ) {
        setMaintenanceOpenState(false);
        if (result.deleted_draft_ids.includes(currentAttachmentDraft?.draft_id ?? "")) {
          setCurrentAttachmentDraft(null);
        }
      }
      setSelectedDirectoryRowKeys(new Set());
      for (const draftId of [...result.deleted_draft_ids, ...result.updated_draft_ids]) {
        invalidateAttachmentDirectoryQueries(draftId, null);
      }
      for (const fileId of result.deleted_file_ids) {
        invalidateAttachmentDirectoryQueries(null, fileId);
      }
      await refreshAttachmentDirectoryPage();
      const deleted = Math.max(0, selectedDirectories.length - result.locked_skipped);
      setStatus(`已删除 ${deleted} 张，跳过 ${result.locked_skipped} 张（已配货锁定）`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页批量删除失败");
      setStatus("合同附页批量删除失败");
    } finally {
      setLoading(null);
    }
  }

  async function handleDeleteDirectoryGroup(group: ContractAttachmentDirectoryGroup) {
    const confirmed = await businessNotice.confirm({
      title: `删除 ${group.orderNo} 全部合同附页？`,
      summary: `将删除该 ORDER NO 下 ${group.directories.length} 张附页。`,
      groups: [
        { label: "ORDER NO", items: [group.orderNo] },
        { label: "删除数量", items: [`${group.directories.length} 张合同附页`] },
        { label: "删除后", items: ["对应采购明细回到待生成"] },
      ],
      confirmLabel: "删除全部附页",
      tone: "danger",
    });
    if (!confirmed) {
      setStatus("已取消母行删除");
      return;
    }
    const selections = group.directories.map((directory) => {
      const generated = findGeneratedAttachmentForDirectory(directory, attachmentBatches);
      const targetLineIds = directoryLineIdSet(directory);
      const draftToDelete =
        draftByHomeDirectoryKey.get(directory.directoryKey) ??
        (currentAttachmentDraft && setsEqual(new Set(currentAttachmentDraft.line_ids), targetLineIds)
          ? currentAttachmentDraft
          : null) ??
        findAttachmentDraftForDirectory(directory, attachmentDrafts);
      return { directory, draft: draftToDelete, file: generated?.file ?? null };
    });
    const payload = buildContractAttachmentBatchDeleteDirectoriesPayload(selections, {
      requestedByAccountId: confirmedByAccountId.trim() || null,
      now: new Date().toISOString(),
    });
    if (!(payload.file_ids?.length || payload.draft_group_removals?.length)) {
      setStatus("没有可删除的合同附页目录");
      return;
    }
    const targetGroupIds = new Set(
      group.directories.flatMap((directory) => directory.draft.groups.map((draftGroup) => draftGroup.group_id)),
    );
    const deletingOpenDirectory = [...targetGroupIds].some((groupId) =>
      selectedDirectoryGroupIdsRef.current.has(groupId),
    );
    setError(null);
    setLoading("batch");
    setStatus(`正在删除 ${group.orderNo} 下 ${group.directories.length} 张附页`);
    try {
      const result = await deleteAttachmentDirectoriesWithNotice(
        payload,
        `正在删除 ${group.orderNo} 下 ${group.directories.length} 张附页`,
      );
      forgetLatestAttachmentDraftForDirectories(group.directories);
      setDirectoryPreview((draft) => removePreviewGroups(draft, targetGroupIds));
      setPreview((draft) => removePreviewGroups(draft, targetGroupIds));
      setSelectedDirectoryKey("");
      if (
        deletingOpenDirectory ||
        (currentAttachmentDraft?.draft_id &&
          [...result.deleted_draft_ids, ...result.updated_draft_ids].includes(currentAttachmentDraft.draft_id))
      ) {
        setMaintenanceOpenState(false);
        if (result.deleted_draft_ids.includes(currentAttachmentDraft?.draft_id ?? "")) {
          setCurrentAttachmentDraft(null);
        }
      }
      setSelectedDirectoryRowKeys((current) => {
        const groupKeys = new Set(group.directories.map((directory) => directory.directoryKey));
        const next = new Set(current);
        for (const key of groupKeys) {
          next.delete(key);
        }
        return next;
      });
      for (const draftId of [...result.deleted_draft_ids, ...result.updated_draft_ids]) {
        invalidateAttachmentDirectoryQueries(draftId, null);
      }
      for (const fileId of result.deleted_file_ids) {
        invalidateAttachmentDirectoryQueries(null, fileId);
      }
      await refreshAttachmentDirectoryPage();
      const deleted = Math.max(0, group.directories.length - result.locked_skipped);
      setStatus(`已删除 ${deleted} 张，跳过 ${result.locked_skipped} 张（已配货锁定）`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页母行删除失败");
      setStatus("合同附页母行删除失败");
    } finally {
      setLoading(null);
    }
  }

  async function refreshAttachmentDirectorySelections(
    selections: Array<{
      directory: ContractAttachmentDirectoryDraft;
      draft?: ContractAttachmentDraftOutput | null;
      file?: ContractAttachmentBatchFileOutput | null;
    }>,
    label: string,
  ) {
    const refreshable = selections
      .map((selection) => {
        const targetLineIds = directoryLineIdSet(selection.directory);
        const openDraft =
          currentAttachmentDraft && setsEqual(new Set(currentAttachmentDraft.line_ids), targetLineIds)
            ? currentAttachmentDraft
            : null;
        const draft = selection.draft ?? openDraft;
        return {
          directory: selection.directory,
          draft,
          file: draft ? null : selection.file ?? null,
        };
      })
      .filter((selection) => selection.draft || selection.file);
    if (!refreshable.length) {
      setStatus("没有可刷新的合同附页目录");
      return;
    }
    setError(null);
    setLoading("refresh");
    setStatus(`正在刷新${label}`);
    try {
      const refreshResult = await businessNotice.run(
        {
          pending: {
            title: `正在刷新${label}`,
            operation: { action: "attachment.source.refresh", objectType: "contract_attachment", actorAccountId: confirmedByAccountId },
          },
          success: (result) => ({
            title: "关联来源已刷新",
            summary: `更新 ${result.updatedFields} 项，保持现有 ${result.preservedFields} 项`,
            groups: [
              { label: "已更新", items: result.updatedFieldLabels.length ? result.updatedFieldLabels : ["无"] },
              { label: "保持现有", items: result.preservedFieldLabels.length ? result.preservedFieldLabels : ["无"] },
            ],
          }),
          failure: (caught) => ({ title: "合同附页刷新失败", summary: userFacingErrorMessage(caught) }),
        },
        async () => {
          let updatedFields = 0;
          let preservedFields = 0;
          let updatedFieldLabels: string[] = [];
          let preservedFieldLabels: string[] = [];
          const refreshedDrafts: ContractAttachmentDraftOutput[] = [];
          for (const selection of refreshable) {
            const result = await fetchContractAttachmentRefreshLinks({
              apiBaseUrl,
              payload: {
                draft_id: selection.draft?.draft_id ?? null,
                file_id: selection.draft ? null : selection.file?.file_id ?? null,
                requested_by_account_id: confirmedByAccountId.trim() || null,
                now: new Date().toISOString(),
              },
            });
            updatedFields += result.updated_fields;
            preservedFields += result.preserved_fields;
            updatedFieldLabels = uniqueList([...updatedFieldLabels, ...(result.updated_field_labels ?? [])]);
            preservedFieldLabels = uniqueList([...preservedFieldLabels, ...(result.preserved_field_labels ?? [])]);
            refreshedDrafts.push(...result.drafts);
            for (const fileId of result.refreshed_file_ids) {
              invalidateAttachmentDirectoryQueries(null, fileId);
            }
          }
          return { updatedFields, preservedFields, updatedFieldLabels, preservedFieldLabels, refreshedDrafts };
        },
      );
      const { updatedFields, preservedFields, refreshedDrafts } = refreshResult;
      if (refreshedDrafts.length) {
        setAttachmentDrafts((drafts) => refreshedDrafts.reduce((next, draft) => upsertAttachmentDraft(next, draft), drafts));
        for (const draft of refreshedDrafts) {
          businessQueryCache.set(businessQueryKey(["attachments", "draft", draft.draft_id]), draft);
        }
      }
      const selectedLineSet = selectedAttachmentDirectory ? directoryLineIdSet(selectedAttachmentDirectory) : null;
      const reopenedDraft =
        refreshedDrafts.find((draft) => currentAttachmentDraft?.draft_id && draft.draft_id === currentAttachmentDraft.draft_id) ??
        refreshedDrafts.find((draft) => selectedLineSet && setsEqual(new Set(draft.line_ids), selectedLineSet)) ??
        null;
      if (reopenedDraft) {
        await openAttachmentDraft(reopenedDraft, selectedAttachmentDirectory ?? undefined);
      }
      await refreshAttachmentDirectoryPage();
      setStatus(`关联来源已刷新：更新 ${updatedFields} 项，保持现有 ${preservedFields} 项`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "合同附页刷新失败");
      setStatus("合同附页刷新失败");
    } finally {
      setLoading(null);
    }
  }

  async function handleRefreshDirectory(
    directory: ContractAttachmentDirectoryDraft,
    generated: DirectoryGeneratedAttachment | null,
    draftToRefresh?: ContractAttachmentDraftOutput | null,
  ) {
    if (!ensureAttachmentFileMutationAllowed()) {
      return;
    }
    await refreshAttachmentDirectorySelections(
      [{ directory, draft: draftToRefresh, file: generated?.file ?? null }],
      "合同附页目录",
    );
  }

  async function handleRefreshDirectoryGroup(group: ContractAttachmentDirectoryGroup) {
    if (!ensureAttachmentFileMutationAllowed()) {
      return;
    }
    await refreshAttachmentDirectorySelections(
      group.directories.map((directory) => {
        const targetLineIds = directoryLineIdSet(directory);
        const generated = findGeneratedAttachmentForDirectory(directory, attachmentBatches);
        const draft =
          draftByHomeDirectoryKey.get(directory.directoryKey) ??
          (currentAttachmentDraft && setsEqual(new Set(currentAttachmentDraft.line_ids), targetLineIds)
            ? currentAttachmentDraft
            : null) ??
          findAttachmentDraftForDirectory(directory, attachmentDrafts);
        return { directory, draft, file: generated?.file ?? null };
      }),
      `${group.orderNo} 下 ${group.directories.length} 张附页`,
    );
  }

  async function handleRefreshDirectoryPurchaseContractNos(directories: ContractAttachmentDirectoryDraft[]) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const lineIds = uniqueList(directories.flatMap((directory) => [...directoryLineIdSet(directory)]));
    if (!lineIds.length) {
      setStatus("这条附页目录没有可回填的采购明细行");
      return;
    }
    setError(null);
    setLoading("preview");
    setStatus("正在从 PI 回填采购合同号");
    try {
      const result = await businessNotice.run(
        {
          pending: {
            title: "正在从 PI 回填采购合同号",
            operation: { action: "attachment.purchase_contract.refresh", objectType: "contract_attachment", actorAccountId: confirmedByAccountId },
          },
          success: (output) => ({
            title: output.updated_line_ids.length ? "采购合同号已回填" : "采购合同号已是最新",
            groups: output.purchase_contract_nos.length ? [{ label: "采购合同号", items: output.purchase_contract_nos }] : [],
          }),
          failure: (caught) => ({ title: "采购合同号回填失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchContractAttachmentPurchaseContractNosRefresh({
          apiBaseUrl,
          payload: { line_ids: lineIds, requested_by_account_id: confirmedByAccountId.trim() || null, now: new Date().toISOString() },
        }),
      );
      await refreshAttachmentDirectoryPage();
      const countText = result.updated_line_ids.length
        ? `已回填 ${result.updated_line_ids.length} 条采购明细`
        : "采购合同号已是最新";
      const valueText = result.purchase_contract_nos.length
        ? `：${result.purchase_contract_nos.join(" / ")}`
        : "";
      setStatus(`${countText}${valueText}`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "采购合同号回填失败");
      setStatus("采购合同号回填失败");
    } finally {
      setLoading(null);
    }
  }

  async function saveCurrentAttachmentDraft(options: {
    silent?: boolean;
    selectedDirectoryKey?: string;
    throwOnError?: boolean;
  } = {}) {
    if (!ensureAttachmentMutationAllowed()) {
      if (options.throwOnError) {
        throw new Error(storageMutation.reason || "系统当前为只读模式");
      }
      return null;
    }
    if (!preview) {
      if (options.throwOnError) {
        throw new Error("合同附页维护内容不可用");
      }
      return null;
    }
    setError(null);
    const capturedPreview = preview;
    const capturedBatchName = batchName;
    const capturedSignature = JSON.stringify({ batchName, preview, selectedDirectoryKey });
    const capturedRevision = attachmentEditRevisionRef.current;
    const targetSelectedDirectoryKey = options.selectedDirectoryKey ?? selectedDirectoryKey;
    attachmentSavePendingCountRef.current += 1;
    setAttachmentSaving(count => count + 1);
    setLastSaveNotice("保存中，可继续编辑");
    const executeSave = async () => {
      const draftId = currentAttachmentDraftRef.current?.draft_id ?? null;
      const saveRequest = () => fetchContractAttachmentDraftSave({
        apiBaseUrl,
        payload: {
          draft: capturedPreview,
          draft_id: draftId,
          selected_directory_key: targetSelectedDirectoryKey || null,
          batch_name: capturedBatchName.trim() || null,
          requested_by_account_id: confirmedByAccountId.trim() || null,
          now: new Date().toISOString(),
        },
      });
      const saved = await (options.silent
        ? saveRequest()
        : businessNotice.run(
            {
              pending: {
                title: "正在保存合同附页维护内容",
                operation: { action: "attachment.draft.save", objectType: "contract_attachment", objectId: draftId ?? undefined, actorAccountId: confirmedByAccountId },
              },
              success: { title: "合同附页维护内容已保存" },
              failure: (caught) => ({ title: "合同附页维护内容保存失败", summary: userFacingErrorMessage(caught) }),
            },
            saveRequest,
          ));
      // Publish the allocated identity before the queue starts the next snapshot.
      currentAttachmentDraftRef.current = saved;
      return { saved, revision: capturedRevision, signature: capturedSignature };
    };
    try {
      const outcome = await attachmentSaveQueueRef.current.request(executeSave);
      attachmentSaveFailures.report("draft", false);
      const { saved } = outcome;
      const appliedKey = `${saved.draft_id}:${saved.updated_at}`;
      if (attachmentAppliedSaveRef.current === appliedKey) return saved;
      attachmentAppliedSaveRef.current = appliedKey;
      currentAttachmentDraftRef.current = saved;
      setCurrentAttachmentDraft(saved);
      setAttachmentDrafts((drafts) => upsertAttachmentDraft(drafts, saved));
      businessQueryCache.set(businessQueryKey(["attachments", "draft", saved.draft_id]), saved);
      rememberLatestAttachmentDraft(saved);
      invalidateGeneratedFileCacheForLineSignature(sortedSignature(saved.line_ids));
      if (activeInitialLineIds.length && sortedSignature(saved.line_ids) === sortedSignature(activeInitialLineIds)) {
        businessQueryCache.invalidate(["purchase", "pool"]);
        consumeAttachmentHandoff();
      }
      attachmentPersistedRevisionRef.current = Math.max(
        attachmentPersistedRevisionRef.current,
        outcome.revision,
      );
      previewEditedRef.current = attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current;
      lastSavedDraftSignature.current = outcome.signature;
      // Directory refresh is auxiliary; its failure cannot turn a committed draft into a failed save.
      void refreshAttachmentDirectoryPage().catch(() => setDirectoryLoadError("维护内容已保存，目录刷新失败，请重新读取目录"));
      const savedText = formatAttachmentTimestamp(saved.updated_at);
      setLastSaveNotice(`已于 ${savedText} ${options.silent ? "自动保存" : "手动保存"}`);
      if (!options.silent) {
        setStatus(`合同附页维护内容已保存：${savedText}`);
      }
      return saved;
    } catch (caught) {
      attachmentSaveFailures.report("draft", true);
      setError(caught instanceof Error ? caught.message : "合同附页维护内容保存失败");
      setStatus("合同附页维护内容保存失败");
      if (options.throwOnError) {
        throw caught;
      }
      return null;
    } finally {
      attachmentSavePendingCountRef.current = Math.max(0, attachmentSavePendingCountRef.current - 1);
      setAttachmentSaving(count => Math.max(0, count - 1));
    }
  }

  async function flushAttachmentBeforeLeave() {
    attachmentAutosave.cancel("draft");
    if (attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current) {
      await saveCurrentAttachmentDraft({ silent: true, throwOnError: true });
    }
    await attachmentSaveQueueRef.current.flush();
    if (attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current) {
      throw new Error("合同附页维护内容仍未保存，请重试");
    }
  }

  function updatePreview<K extends keyof ContractAttachmentFromPurchaseOrderOutput>(
    field: K,
    value: ContractAttachmentFromPurchaseOrderOutput[K],
  ) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    markAttachmentDraftDirty();
    setPreview((draft) => {
      if (!draft) {
        return draft;
      }
      if (field === "document_other_requirements") {
        const rows = value as ContractAttachmentFromPurchaseOrderOutput["document_other_requirements"];
        const targetGroupIds = selectedDirectoryGroupIdsRef.current;
        return {
          ...draft,
          document_other_requirements: rows,
          groups: draft.groups.map((group) =>
            !targetGroupIds.size || targetGroupIds.has(group.group_id)
              ? markAttachmentEditedFields({ ...group, other_requirements: rows }, ["other_requirements"])
              : group,
          ),
        };
      }
      return { ...draft, [field]: value };
    });
  }

  function updateAttachmentHeaderPurchaseContractToggle(checked: boolean) {
    markAttachmentDraftDirty();
    setPreview((draft) =>
      draft
        ? {
            ...draft,
            show_purchase_contract_no_in_header: checked,
            snapshot: {
              ...draft.snapshot,
              show_purchase_contract_no_in_header: checked,
            },
          }
        : draft,
    );
  }

  function updateGroup(index: number, patch: Partial<ContractAttachmentProductGroup>) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    markAttachmentDraftDirty();
    const editedKeys = Object.keys(patch).filter((key) => key !== "edited_fields");
    setPreview((draft) =>
      draft
        ? {
            ...draft,
            groups: draft.groups.map((group, current) =>
              current === index
                ? markAttachmentEditedFields<ContractAttachmentProductGroup>(
                    { ...group, ...patch } as ContractAttachmentProductGroup,
                    editedKeys,
                  )
                : group,
            ),
          }
        : draft,
    );
  }

  function updateLine(
    groupIndex: number,
    lineIndex: number,
    patch: Partial<ContractAttachmentSpecificationLine>,
  ) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    markAttachmentDraftDirty();
    const editedKeys = Object.keys(patch).filter((key) => key !== "edited_fields");
    setPreview((draft): ContractAttachmentFromPurchaseOrderOutput | null => {
      if (!draft) {
        return draft;
      }
      return {
        ...draft,
        groups: draft.groups.map((group, currentGroup) => {
          if (currentGroup !== groupIndex) {
            return group;
          }
          const lines: ContractAttachmentSpecificationLine[] = group.lines.map((line, currentLine) => {
            if (currentLine !== lineIndex) {
              return line;
            }
            return markAttachmentEditedFields<ContractAttachmentSpecificationLine>(
              { ...line, ...patch } as ContractAttachmentSpecificationLine,
              editedKeys,
            );
          });
          return { ...group, lines };
        }),
      };
    });
  }

  async function loadAttachmentGroupDefaults(
    group: ContractAttachmentProductGroup,
    options: { force?: boolean } = {},
  ): Promise<ContractAttachmentProductGroup | null> {
    if (!options.force && Object.prototype.hasOwnProperty.call(attachmentGroupDefaults, group.group_id)) {
      return attachmentGroupDefaults[group.group_id] ?? null;
    }
    const lineIds = group.lines.map((line) => line.line_id).filter(Boolean);
    if (!lineIds.length) {
      setAttachmentGroupDefaultFailures((current) => ({ ...current, [group.group_id]: true }));
      return null;
    }
    try {
      const result = await fetchContractAttachmentFromPurchaseLinesPreview({
        apiBaseUrl,
        payload: {
          line_ids: lineIds,
          document_number: documentNumber.trim(),
          special_terms: splitLines(specialTerms),
        },
      });
      const normalized = normalizeAttachmentPreview(result);
      const defaultGroup = matchingDefaultGroup(normalized.groups, lineIds) ?? normalized.groups[0] ?? null;
      setAttachmentGroupDefaults((current) => ({
        ...current,
        [group.group_id]: defaultGroup,
      }));
      setAttachmentGroupDefaultFailures((current) => ({ ...current, [group.group_id]: false }));
      return defaultGroup;
    } catch {
      setAttachmentGroupDefaultFailures((current) => ({ ...current, [group.group_id]: true }));
      setAttachmentGroupDefaults((current) => ({ ...current, [group.group_id]: null }));
      return null;
    }
  }

  async function restoreGroupProductDefaults(groupIndex: number) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    if (!preview) {
      return;
    }
    const group = preview.groups[groupIndex];
    if (!group) {
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: "恢复来源默认",
      summary: "只恢复仍与来源保持关联的字段。",
      groups: [
        { label: "将更新", items: ["未维护字段：读取产品库和采购明细最新值"] },
        { label: "保持现有", items: ["已维护字段"] },
        { label: "不会改变", items: ["图片", "颜色清单", "交货期", "交货地点"] },
      ],
      confirmLabel: "恢复默认",
      cancelLabel: "取消",
    });
    if (!confirmed) {
      return;
    }
    setStatus("正在读取产品库和采购明细的最新来源值");
    const restoreNoticeId = businessNotice.start({ title: "正在恢复来源默认" });
    const defaultGroup = await loadAttachmentGroupDefaults(group, { force: true });
    if (!defaultGroup) {
      businessNotice.fail(restoreNoticeId, { title: "来源默认读取失败", summary: "请稍后重新打开维护" });
      setStatus("来源默认读取失败，请稍后重新打开维护");
      return;
    }
    const restoreResult = restoreAttachmentDefaultsWithSummary(
      { ...group, other_requirements: preview.document_other_requirements },
      defaultGroup as unknown as Record<string, unknown>,
    );
    const restored = restoreResult.restored as ContractAttachmentProductGroup;
    markAttachmentDraftDirty();
    setPreview((draft) =>
      draft
        ? {
            ...draft,
            document_other_requirements: restored.other_requirements,
            groups: draft.groups.map((current, currentIndex) => (currentIndex === groupIndex ? restored : current)),
          }
        : draft,
    );
    businessNotice.succeed(restoreNoticeId, {
      title: "来源默认已恢复",
      summary: `更新 ${restoreResult.updatedKeys.length} 项，保持现有 ${restoreResult.preservedKeys.length} 项`,
      groups: [
        { label: "已更新", items: restoreResult.updatedKeys.map((key) => attachmentSourceFieldLabels[key] ?? key) },
        { label: "保持现有", items: restoreResult.preservedKeys.map((key) => attachmentSourceFieldLabels[key] ?? key) },
      ],
    });
  }

  async function uploadAttachmentImage(
    purchaseOrderId: string,
    file: File,
    role: ContractAttachmentUploadRole,
  ): Promise<ConfirmedDurableFile> {
    const clientUploadId = `contract-attachment-image-${crypto.randomUUID()}`;
    return uploadDurableFile({
      apiBaseUrl,
      actorId: confirmedByAccountId.trim() || "authenticated-operator",
      uploadKind: "contract_attachment_image",
      owner: {
        objectType: "contract_attachment",
        objectId: purchaseOrderId,
        role,
        linkKey: clientUploadId,
      },
      file,
      clientUploadId,
    });
  }

  async function addLineImages(groupIndex: number, lineIndex: number, files: FileList | File[]) {
    if (!ensureAttachmentFileMutationAllowed()) {
      return;
    }
    const line = preview?.groups[groupIndex]?.lines[lineIndex];
    if (!line) {
      return;
    }
    setError(null);
    setLoading("batch");
    try {
      const uploaded = await businessNotice.run(
        {
          pending: {
            title: `正在上传 ${files.length} 张产品图片`,
            operation: {
              action: "attachment.image.upload",
              objectType: "contract_attachment",
              objectId: line.product_id,
              actorAccountId: confirmedByAccountId,
            },
          },
          success: { title: "合同附页产品图片已上传" },
          failure: (caught) => ({ title: "合同附页产品图片上传失败", summary: userFacingErrorMessage(caught) }),
        },
        () => Promise.all(
          Array.from(files).map((file) =>
            uploadAttachmentImage(preview.purchase_order_id, file, "product_image"),
          ),
        ),
      );
      markAttachmentDraftDirty();
      setPreview((draft) => {
        if (!draft) {
          return draft;
        }
        const paths = uploaded.map((file) => file.logical_path);
        return {
          ...draft,
          durable_file_refs: mergeDurableFileReferences(
            draft.durable_file_refs ?? [],
            uploaded.map(durableFileReference),
          ),
          groups: draft.groups.map((group, currentGroup) => {
            if (currentGroup !== groupIndex) {
              return group;
            }
            return {
              ...group,
              lines: group.lines.map((currentLine, currentLineIndex) =>
                currentLineIndex === lineIndex
                  ? markAttachmentEditedFields(
                      { ...currentLine, image_paths: uniqueList([...currentLine.image_paths, ...paths]) },
                      ["image_paths"],
                    )
                  : currentLine,
              ),
            };
          }),
        };
      });
      setStatus("产品图片已添加并保存到可复用图片目录；确认生成后会跟随产品复用");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图片上传失败");
      setStatus("图片上传失败");
    } finally {
      setLoading(null);
    }
  }

  async function saveGroupAsCategoryDefault(groupIndex: number) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    if (!preview || !group) {
      return;
    }
    const categoryName = group.product_category.trim();
    const confirmed = await businessNotice.confirm({
      title: `保存为「${categoryName || "未分类"}」品类标准附页？`,
      summary: usesStaffLogin() ? "保存后优先使用你自己的品类标准。新标准默认共享给全体获准人员，产品和客户专属内容不共享。" : "产品专属内容不会被修改。",
      groups: [
        { label: "保存字段", items: ["交货地点、颜色提示、包装、品质、七其他要求、侧唛", "页眉采购合同号开关"] },
        { label: "保持不变", items: ["产品专属附页内容"] },
      ],
      confirmLabel: "保存品类标准",
    });
    if (!confirmed) {
      setStatus("已取消保存品类标准附页");
      return;
    }
    setError(null);
    setLoading("categoryDefault");
    try {
      await businessNotice.run(
        {
          pending: {
            title: `正在保存「${categoryName || "未分类"}」品类标准附页`,
            operation: {
              action: "attachment.category-default.save",
              objectType: "contract_attachment_category_default",
              objectId: categoryName || undefined,
              actorAccountId: confirmedByAccountId,
            },
          },
          success: { title: `「${categoryName || "未分类"}」品类标准附页已保存` },
          failure: (caught) => ({ title: "品类标准附页保存失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchContractAttachmentCategoryDefaultSave({
          apiBaseUrl,
          payload: {
            draft: preview,
            group_id: group.group_id,
            requested_by_account_id: confirmedByAccountId.trim() || null,
            now: new Date().toISOString(),
          },
        }),
      );
      setStatus(`已保存「${categoryName || "未分类"}」品类标准附页，现有产品专属内容保持不变`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "保存品类标准附页失败");
      setStatus("保存品类标准附页失败");
    } finally {
      setLoading(null);
    }
  }

  async function pullGroupCategoryDefault(groupIndex: number) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    if (!preview || !group) {
      return;
    }
    const categoryName = group.product_category.trim();
    if (!categoryName) {
      setError("当前附页缺少产品品类，不能提取类别附页");
      setStatus("提取类别附页失败");
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: `提取「${categoryName}」品类标准附页？`,
      summary: "以下当前附页字段会被品类标准覆盖。",
      groups: [{ label: "覆盖字段", items: ["交货地点、颜色提示、包装、品质、七其他要求、侧唛", "页眉采购合同号开关"] }],
      confirmLabel: "覆盖当前字段",
      tone: "danger",
    });
    if (!confirmed) {
      setStatus("已取消提取类别附页");
      return;
    }
    setError(null);
    setLoading("categoryPull");
    try {
      const result = await fetchContractAttachmentCategoryDefaultGet({
        apiBaseUrl,
        payload: { category: categoryName },
      });
      if (!result.default) {
        setStatus("该品类暂无标准，可先用本附页“保存品类标准附页”建立");
        return;
      }
      const categoryDefault = result.default;
      const otherRequirements = categoryDefault.other_requirements ?? [];
      markAttachmentDraftDirty();
      setPreview((draft) =>
        draft
          ? {
              ...draft,
              document_other_requirements: otherRequirements,
              show_purchase_contract_no_in_header: categoryDefault.show_purchase_contract_no_in_header,
              snapshot: {
                ...draft.snapshot,
                show_purchase_contract_no_in_header: categoryDefault.show_purchase_contract_no_in_header,
              },
              groups: draft.groups.map((current, currentIndex) =>
                currentIndex === groupIndex
                  ? {
                      ...current,
                      delivery_place: categoryDefault.delivery_place,
                      color_quantity_note: categoryDefault.color_quantity_note,
                      show_color_quantity_note: categoryDefault.show_color_quantity_note,
                      packing_text: categoryDefault.packing_text,
                      packing_image_paths: categoryDefault.packing_image_paths,
                      quality_text: categoryDefault.quality_text,
                      other_requirements: otherRequirements,
                      side_mark_text: categoryDefault.side_mark_text,
                      side_mark_image_path: categoryDefault.side_mark_image_path,
                      side_mark_selected: categoryDefault.side_mark_text,
                      side_mark_candidates: [categoryDefault.side_mark_text].filter(Boolean),
                      side_mark_image_selected: categoryDefault.side_mark_image_path,
                      side_mark_image_candidates: [categoryDefault.side_mark_image_path].filter(Boolean),
                    }
                  : current,
              ),
            }
          : draft,
      );
      setStatus(result.found ? `已提取「${categoryName}」品类标准附页` : "暂无可用的品类标准，已使用系统默认内容");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "提取类别附页失败");
      setStatus("提取类别附页失败");
    } finally {
      setLoading(null);
    }
  }

  async function saveGroupAsProductDefault(groupIndex: number) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    if (!preview || !group) {
      return;
    }
    const productCount = uniqueList(group.lines.map((line) => line.product_id).filter(Boolean)).length;
    const confirmed = await businessNotice.confirm({
      title: `保存 ${productCount} 个产品的专属附页内容？`,
      summary: "当前组的共用附页内容会启用为这些产品的专属内容。",
      groups: [
        { label: "目标产品", items: [`本附页 ${productCount} 个产品`] },
        { label: "保存字段", items: ["交货地点、颜色提示、包装文字和图片、品质、七其他要求、侧唛文字和图片"] },
      ],
      confirmLabel: "保存产品专属",
    });
    if (!confirmed) {
      setStatus("已取消保存产品专属附页");
      return;
    }
    setError(null);
    setLoading("productDefault");
    try {
      const saved = await businessNotice.run(
        {
          pending: {
            title: "正在保存产品专属附页字段",
            operation: {
              action: "attachment.product-default.save",
              objectType: "contract_attachment_product_default",
              objectId: group.group_id,
              actorAccountId: confirmedByAccountId,
            },
          },
          success: { title: "产品专属附页字段已保存" },
          failure: (caught) => ({ title: "产品专属附页字段保存失败", summary: userFacingErrorMessage(caught) }),
        },
        () => fetchContractAttachmentProductDefaultSave({
          apiBaseUrl,
          payload: {
            draft: preview,
            group_id: group.group_id,
            customer_key: contractAttachmentCustomerKey(preview) || null,
            requested_by_account_id: confirmedByAccountId.trim() || null,
            now: new Date().toISOString(),
          },
        }),
      );
      setStatus(`已为本附页 ${saved.product_ids.length} 个产品启用产品专属附页字段`);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "保存产品专属附页失败");
      setStatus("保存产品专属附页失败");
    } finally {
      setLoading(null);
    }
  }

  async function saveGroupCustomerFieldDefault(
    groupIndex: number,
    field: ContractAttachmentCustomerField,
    value: string,
  ) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    if (!preview || !group) {
      return;
    }
    const customerKey = contractAttachmentCustomerKey(preview);
    if (!customerKey) {
      setError("当前附页无客户标识，不能存为本客户专属");
      setStatus("存为本客户专属失败");
      return;
    }
    const productIds = uniqueList(group.lines.map((line) => line.product_id).filter(Boolean));
    if (!productIds.length) {
      setError("当前产品组缺少产品，不能存为本客户专属");
      setStatus("存为本客户专属失败");
      return;
    }
    setError(null);
    setLoading("customerFieldDefault");
    try {
      await businessNotice.run(
        {
          pending: {
            title: `正在保存客户专属“${customerFieldLabels[field]}”`,
            operation: {
              action: "attachment.customer-default.save",
              objectType: "contract_attachment_customer_default",
              objectId: customerKey,
              actorAccountId: confirmedByAccountId,
            },
          },
          success: { title: `客户专属“${customerFieldLabels[field]}”已保存` },
          failure: (caught) => ({ title: "客户专属附页字段保存失败", summary: userFacingErrorMessage(caught) }),
        },
        () => Promise.all(
          productIds.map((productId) =>
            fetchContractAttachmentCustomerFieldDefaultSave({
              apiBaseUrl,
              payload: {
                product_id: productId,
                purchase_line_ids: group.lines.filter(line => line.product_id === productId).map(line => line.line_id),
                customer_key: customerKey,
                field,
                value,
                requested_by_account_id: confirmedByAccountId.trim() || null,
                now: new Date().toISOString(),
              },
            }),
          ),
        ),
      );
      setStatus(
        `已存为客户 ${customerKey} 的专属『${customerFieldLabels[field]}』，覆盖 ${productIds.length} 个产品`,
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "存为本客户专属失败");
      setStatus("存为本客户专属失败");
    } finally {
      setLoading(null);
    }
  }

  function removeLineImage(groupIndex: number, lineIndex: number, source: string) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const line = preview?.groups[groupIndex]?.lines[lineIndex];
    if (!line) {
      return;
    }
    markAttachmentDraftDirty();
    setPreview((draft) => {
      if (!draft) {
        return draft;
      }
      const nextDraft = {
        ...draft,
        groups: draft.groups.map((group, currentGroup) => {
          if (currentGroup !== groupIndex) {
            return group;
          }
          return {
            ...group,
            lines: group.lines.map((currentLine, currentLineIndex) =>
              currentLineIndex === lineIndex
                ? markAttachmentEditedFields(
                    {
                      ...currentLine,
                      image_paths: removeBusinessImageSource(currentLine.image_paths, source, apiBaseUrl),
                      image_urls: removeBusinessImageSource(currentLine.image_urls, source, apiBaseUrl),
                    },
                    ["image_paths", "image_urls"],
                  )
                : currentLine,
            ),
          };
        }),
      };
      return pruneAttachmentDurableFileReferences(nextDraft);
    });
    setStatus("已从当前合同附页明细删除图片，PI 和产品库原图不会被修改");
  }

  async function addGroupImages(groupIndex: number, files: FileList | File[], kind: "packing" | "mark" | "side_mark") {
    if (!ensureAttachmentFileMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    const firstProductId = group?.lines[0]?.product_id ?? "";
    if (!group || !firstProductId) {
      return;
    }
    setError(null);
    setLoading("batch");
    try {
      const role: ContractAttachmentUploadRole = kind === "packing"
        ? "packing_image"
        : kind === "mark"
          ? "mark_image"
          : "side_mark_image";
      const uploadFiles = kind === "side_mark" ? Array.from(files).slice(0, 1) : Array.from(files);
      const uploaded = await businessNotice.run(
        {
          pending: {
            title: `正在上传 ${files.length} 张合同附页图片`,
            operation: {
              action: "attachment.image.upload",
              objectType: "contract_attachment",
              objectId: group.group_id,
              actorAccountId: confirmedByAccountId,
            },
          },
          success: { title: "合同附页图片已上传" },
          failure: (caught) => ({ title: "合同附页图片上传失败", summary: userFacingErrorMessage(caught) }),
        },
        () => Promise.all(
          uploadFiles.map((file) => uploadAttachmentImage(preview.purchase_order_id, file, role)),
        ),
      );
      markAttachmentDraftDirty();
      setPreview((draft) => {
        if (!draft) {
          return draft;
        }
        const paths = uploaded.map((file) => file.logical_path);
        return {
          ...draft,
          durable_file_refs: mergeDurableFileReferences(
            draft.durable_file_refs ?? [],
            uploaded.map(durableFileReference),
          ),
          groups: draft.groups.map((currentGroup, currentGroupIndex) => {
            if (currentGroupIndex !== groupIndex) {
              return currentGroup;
            }
            const patch = kind === "packing"
              ? { packing_image_paths: uniqueList([...currentGroup.packing_image_paths, ...paths]) }
              : kind === "mark"
                ? (() => {
                    const markImagePaths = uniqueList([...(currentGroup.mark_image_paths ?? []), ...paths]);
                    return { mark_image_path: markImagePaths[0] ?? "", mark_image_paths: markImagePaths };
                  })()
                : { side_mark_image_path: paths[0] ?? currentGroup.side_mark_image_path };
            return markAttachmentEditedFields(
              { ...currentGroup, ...patch },
              Object.keys(patch),
            );
          }),
        };
      });
      setStatus(
        kind === "packing"
          ? "包装图片已添加并持久化到产品附页默认值"
          : kind === "mark"
            ? "唛头图片已添加并持久化到产品附页默认值"
            : "侧唛图片已添加并持久化到产品附页默认值",
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图片上传失败");
      setStatus("图片上传失败");
    } finally {
      setLoading(null);
    }
  }

  function removeGroupImage(groupIndex: number, kind: "packing" | "mark" | "side_mark", source: string) {
    if (!ensureAttachmentMutationAllowed()) {
      return;
    }
    const group = preview?.groups[groupIndex];
    if (!group) {
      return;
    }
    markAttachmentDraftDirty();
    setPreview((draft) => {
      if (!draft) {
        return draft;
      }
      const nextDraft = {
        ...draft,
        groups: draft.groups.map((currentGroup, currentGroupIndex) => {
          if (currentGroupIndex !== groupIndex) {
            return currentGroup;
          }
          const patch = kind === "packing"
            ? {
                packing_image_paths: removeBusinessImageSource(
                  currentGroup.packing_image_paths,
                  source,
                  apiBaseUrl,
                ),
              }
            : kind === "mark"
              ? (() => {
                  const markImagePaths = removeBusinessImageSource(
                    currentGroup.mark_image_paths ?? (currentGroup.mark_image_path ? [currentGroup.mark_image_path] : []),
                    source,
                    apiBaseUrl,
                  );
                  return { mark_image_path: markImagePaths[0] ?? "", mark_image_paths: markImagePaths };
                })()
              : { side_mark_image_path: "" };
          return markAttachmentEditedFields(
            { ...currentGroup, ...patch },
            Object.keys(patch),
          );
        }),
      };
      return pruneAttachmentDurableFileReferences(nextDraft);
    });
    setStatus("已从当前合同附页删除图片，PI 和产品库原图不会被修改");
  }

  const {
    generatedAttachmentDirectories, draftByHomeDirectoryKey, allHomeAttachmentDirectories,
    generatedFilesByGeneratedDirectoryKey, allHomeLastSavedAtByDirectoryKey,
  } = useMemo(() => {
    const generatedAttachmentDirectories = buildGeneratedAttachmentDirectories(attachmentBatches);
    const generatedAttachmentLineSets = generatedAttachmentDirectories.map((directory) => directoryLineIdSet(directory));
    const draftAttachmentDirectoryEntries = buildDraftAttachmentDirectoryEntries(attachmentDrafts).filter(
      ({ directory }) =>
        !generatedAttachmentLineSets.some((lineSet) => setContainsAll(lineSet, directoryLineIdSet(directory))),
    );
    const draftByHomeDirectoryKey = new Map(
      draftAttachmentDirectoryEntries.map((entry) => [entry.directory.directoryKey, entry.draft] as const),
    );
    const allHomeAttachmentDirectories = sortContractAttachmentDirectoryDrafts([
      ...draftAttachmentDirectoryEntries.map((entry) => entry.directory),
      ...generatedAttachmentDirectories,
    ]);
    const generatedFilesByGeneratedDirectoryKey = new Map(
      generatedAttachmentDirectories
        .map((directory) => [directory.directoryKey, findGeneratedAttachmentForDirectory(directory, attachmentBatches)] as const)
        .filter((entry): entry is readonly [string, DirectoryGeneratedAttachment] => entry[1] !== null),
    );
    const allHomeLastSavedAtByDirectoryKey = new Map(
      allHomeAttachmentDirectories.map((directory) => [
        directory.directoryKey,
        directoryLastSavedAt(directory, generatedFilesByGeneratedDirectoryKey.get(directory.directoryKey) ?? null, null, attachmentDrafts),
      ] as const),
    );
    return { generatedAttachmentDirectories, draftByHomeDirectoryKey, allHomeAttachmentDirectories, generatedFilesByGeneratedDirectoryKey, allHomeLastSavedAtByDirectoryKey };
  }, [attachmentBatches, attachmentDrafts]);
  const homeAttachmentDirectories = useMemo(() => filterBusinessRows(allHomeAttachmentDirectories, {
    ...pendingDirectoryFilters(listQuery, selectedStatuses, loadedSearch),
    getStatus: (directory) => contractAttachmentDirectoryDisplayStatus(
      directory,
      generatedFilesByGeneratedDirectoryKey.get(directory.directoryKey) ?? null,
    ),
    getSearchText: (directory) => {
      const generated = generatedFilesByGeneratedDirectoryKey.get(directory.directoryKey) ?? null;
      return [
        directory.orderNos.join(" "),
        directory.purchaseContractNos.join(" "),
        directory.factory,
        directory.productCategory,
        directory.draft.goods_name,
        contractAttachmentDirectoryDisplayStatus(directory, generated),
        allHomeLastSavedAtByDirectoryKey.get(directory.directoryKey) ?? "",
        generated?.file.created_at ?? "",
      ].join("\n");
    },
  }), [allHomeAttachmentDirectories, listQuery, selectedStatuses, loadedSearch, generatedFilesByGeneratedDirectoryKey, allHomeLastSavedAtByDirectoryKey]);
  const selectedHomeAttachmentDirectories = homeAttachmentDirectories.filter((directory) =>
    selectedDirectoryRowKeys.has(directory.directoryKey),
  );
  const selectedPendingDirectoryCount = selectedHomeAttachmentDirectories.filter((directory) =>
    draftByHomeDirectoryKey.has(directory.directoryKey),
  ).length;
  const selectedDirectoryCount = selectedHomeAttachmentDirectories.length;
  const homeAttachmentParentRowCount = uniqueList(
    homeAttachmentDirectories.map((directory) => directory.orderNos.length ? directory.orderNos.join("/") : "未维护 ORDER NO"),
  ).length;
  const homeDirectoryKeySignature = homeAttachmentDirectories.map((directory) => directory.directoryKey).join("|");
  const homeOrderNos = uniqueList(
    homeAttachmentDirectories.map((directory) =>
      directory.orderNos.length ? directory.orderNos.join("/") : "未维护 ORDER NO",
    ),
  );
  const homeOrderNoSignature = homeOrderNos.join("|");
  const homeLastSavedAtByDirectoryKey = allHomeLastSavedAtByDirectoryKey;
  const attachmentStatusOptions = Array.from(
    new Set([
      ...Object.keys(directoryStatusCounts),
      ...allHomeAttachmentDirectories.map((directory) => contractAttachmentDirectoryDisplayStatus(
        directory,
        generatedFilesByGeneratedDirectoryKey.get(directory.directoryKey) ?? null,
      )),
      ...selectedStatuses,
    ]),
  ).map((statusText) => ({ status: statusText, count: directoryStatusCounts[statusText] }));

  // 维护区与目录在同一个渲染树中，派生数据和 hook 始终在 return 之前计算。
  const directorySourcePreview = directoryPreview ?? preview;
  const attachmentDirectories = directorySourcePreview
    ? buildContractAttachmentDirectoryDrafts(directorySourcePreview, {
        documentNumber: documentNumber.trim(),
        batchName: batchName.trim(),
      })
    : [];
  // directoryKey 里编入了模板/需求文本（templateSignature），编辑「七、其他要求」等字段会让它变化。
  // 若只按 key 匹配选中目录，一打字 key 就失配、编辑器跳回 directories[0]，导致输入框重挂载、失焦、滚到顶，
  // 斜杠候选也随之消失。因此先按 key 精确匹配，失配再用稳定的 group_id 兜底，锁住当前正在编辑的那份目录。
  const selectedAttachmentDirectory =
    attachmentDirectories.find((directory) => directory.directoryKey === selectedDirectoryKey) ??
    attachmentDirectories.find((directory) =>
      directory.draft.groups.some((group) => selectedDirectoryGroupIdsRef.current.has(group.group_id)),
    ) ??
    attachmentDirectories[0] ??
    null;
  const selectedGroupIds = new Set(selectedAttachmentDirectory?.draft.groups.map((group) => group.group_id) ?? []);
  // 缓存当前目录的 group_id 集合，供下一次渲染在 directoryKey 因编辑变化时按 group_id 兜底锁定同一目录。
  selectedDirectoryGroupIdsRef.current = selectedGroupIds;
  const selectedGroups = preview
    ? preview.groups
        .map((group, groupIndex) => ({ group, groupIndex }))
        .filter(({ group }) => selectedGroupIds.has(group.group_id))
    : [];
  const selectedDirectoryTitle = selectedAttachmentDirectory?.draft.title ?? preview?.title ?? "";
  const documentOtherDefaultGroup = selectedGroups[0] ? attachmentGroupDefaults[selectedGroups[0].group.group_id] ?? null : null;
  const documentOtherOverridden = Boolean(
    preview &&
      documentOtherDefaultGroup &&
      overriddenAttachmentKeys(
        { ...selectedGroups[0].group, other_requirements: preview.document_other_requirements },
        documentOtherDefaultGroup as unknown as Record<string, unknown>,
      ).includes("other_requirements"),
  );

  useEffect(() => {
    if (!currentTabStateReady || directoryLoading || restoredDirectoryStateRef.current) {
      return;
    }
    const restored = pruneIds({
      validExpandedIds: homeOrderNos,
      validSelectedIds: homeAttachmentDirectories.map((directory) => directory.directoryKey),
    });
    restoredDirectoryStateRef.current = true;
    setExpandedAttachmentOrderNos(new Set(restored.expandedIds));
    setSelectedDirectoryRowKeys(new Set(restored.selectedIds));
    // Restore only after the directory page has resolved.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentTabStateReady, directoryLoading, homeDirectoryKeySignature, homeOrderNoSignature]);

  useEffect(() => {
    if (restoredDirectoryStateRef.current) {
      setExpandedIds([...expandedAttachmentOrderNos].sort());
    }
  }, [expandedAttachmentOrderNos, setExpandedIds]);

  useEffect(() => {
    if (restoredDirectoryStateRef.current) {
      setSelectedIds([...selectedDirectoryRowKeys].sort());
    }
  }, [selectedDirectoryRowKeys, setSelectedIds]);

  useEffect(() => {
    setSelectedDirectoryRowKeys((current) => {
      if (!current.size) {
        return current;
      }
      const visibleKeys = new Set(homeAttachmentDirectories.map((directory) => directory.directoryKey));
      const next = new Set([...current].filter((key) => visibleKeys.has(key)));
      return next.size === current.size ? current : next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [homeDirectoryKeySignature]);

  useEffect(() => {
    if (!restoredDirectoryStateRef.current) {
      return;
    }
    const visibleOrderNos = new Set(homeOrderNos);
    setExpandedAttachmentOrderNos((current) => {
      const next = new Set([...current].filter((orderNo) => visibleOrderNos.has(orderNo)));
      return next.size === current.size ? current : next;
    });
  }, [homeOrderNoSignature]);

  const candidateCustomerKey = preview ? contractAttachmentCustomerKey(preview) : "";
  const candidateGroups = selectedGroups.map(({ group }) => group);
  const candidateIdentity = graphicCandidateIdentity(candidateCustomerKey, candidateGroups);
  const lastCandidateIdentityRef = useRef("");
  useEffect(() => {
    if (!maintenanceOpen) return;
    const refresh = () => setAssetCandidateRevision(value => value + 1);
    window.addEventListener(CONTRACT_GRAPHICS_CHANGED_EVENT, refresh);
    window.addEventListener("online", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      window.removeEventListener(CONTRACT_GRAPHICS_CHANGED_EVENT, refresh);
      window.removeEventListener("online", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, [maintenanceOpen]);
  useEffect(() => {
    if (!maintenanceOpen || !preview || !candidateGroups.length) {
      lastCandidateIdentityRef.current = "";
      return;
    }
    if (lastCandidateIdentityRef.current !== candidateIdentity) setAssetCandidates({});
    lastCandidateIdentityRef.current = candidateIdentity;
    const controller = new AbortController();
    void loadContractGraphicCandidates({ apiBaseUrl, customerKey: candidateCustomerKey,
      groups: candidateGroups, signal: controller.signal,
    }).then(({ candidates, failedBatches }) => {
      if (controller.signal.aborted) return;
      setAssetCandidates(current => ({ ...current, ...candidates }));
      if (failedBatches) setStatus("部分图库候选读取失败，重新打开维护页或恢复网络后会重试。");
    }).catch(() => {
      if (!controller.signal.aborted) setStatus("图库候选读取失败，重新打开维护页或恢复网络后会重试。");
    });
    return () => controller.abort();
    // Identity includes every matching input, but deliberately excludes editable prose.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidateIdentity, maintenanceOpen, apiBaseUrl, assetCandidateRevision]);

  const homeList = (
    <>
      {homeAttachmentDirectories.length ? (
        <div className="actionBar compactActionBar">
          <button
            className="secondaryButton"
            disabled={loading !== null || fileMutation.blocked || selectedPendingDirectoryCount === 0}
            title={fileMutation.blocked ? fileMutation.reason : "生成选中合同附页"}
            type="button"
            onClick={() => void handleBatchGenerateSelected()}
          >
            {loading === "execute" ? "生成中" : `生成选中(${selectedPendingDirectoryCount})`}
          </button>
          <button
            className="secondaryButton dangerButton"
            disabled={loading !== null || fileMutation.blocked || selectedDirectoryCount === 0}
            title={fileMutation.blocked ? fileMutation.reason : "删除选中合同附页"}
            type="button"
            onClick={() => void handleBatchDeleteSelected()}
          >
            删除选中({selectedDirectoryCount})
          </button>
        </div>
      ) : null}
      {filePreview ? (
        <section className="bundleSection contractAttachmentPdfPreview" aria-label="合同附页 PDF 预览">
          <div className="businessPanelHeader compactPanelHeader">
            <div>
              <h3>{filePreview.fileName}</h3>
            </div>
            <button className="secondaryButton denseTableButton" type="button" onClick={() => setFilePreview(null)}>
              关闭预览
            </button>
          </div>
          <iframe title={filePreview.fileName} src={filePreview.url} />
        </section>
      ) : null}
    </>
  );

  return (
    <WorkspacePage
      title="合同附页"
      blurb={STEP_BLURBS["contract-attachment"]}
      step={{ index: 3, total: 6, label: "合同附页" }}
    >
      <BusinessListToolbar
        ariaLabel="合同附页状态筛选与搜索"
        backendSearchActive={backendSearch !== null}
        loading={directoryLoading}
        query={listQuery}
        searchPlaceholder="搜索 ORDER NO、采购合同号、工厂、品类或唛头"
        selectedStatuses={selectedStatuses}
        statusOptions={attachmentStatusOptions}
        onClear={clearAttachmentDirectorySearch}
        onQueryChange={(query) => {
          setListQuery(query);
          setListState({ query });
        }}
        onSearch={runAttachmentDirectoryBackendSearch}
        onToggleStatus={(statusText) => {
          const next = toggleStatusSelection(selectedStatuses, statusText);
          setSelectedStatuses(next);
          setListState({ statuses: [...next].sort() });
        }}
      />
      {directoryMarkSearchIncomplete ? <p className="errorLine" role="status">部分客户最新唛头暂未读取成功；本次搜索不包含这些客户的唛头，请稍后重试。</p> : null}
      {homeList}

      {handoffReadFailed && activeInitialLineIds.length > 0 ? (
        <div className="compactActionLine" role="alert">
          <span>采购明细尚未加入附页目录。</span>
          <button type="button" className="secondaryButton" disabled={loading !== null}
            onClick={() => void queueHandoffSelection()}>重新读取采购明细</button>
        </div>
      ) : null}
      {directoryLoadError ? (
        <div className="contractAttachmentEmptyState contractAttachmentDirectoryError">
          <p className="errorLine">合同附页目录读取失败：{directoryLoadError}</p>
          <button
            className="secondaryButton denseTableButton"
            disabled={loading !== null}
            type="button"
            onClick={() => void handleLoadBatches()}
          >
            重试
          </button>
        </div>
      ) : directoryLoading && !homeAttachmentDirectories.length ? (
        <section className="bundleSection contractAttachmentDirectory" aria-label="合同附页目录加载中">
          <div className="businessPanelHeader">
            <div>
              <h3>合同附页目录</h3>
            </div>
          </div>
          <div className="denseBusinessTableWrap compactTableWrap">
            <table className="denseBusinessTable contractAttachmentDirectoryTable">
              <tbody>
                <TableSkeletonRows rows={8} columns={contractAttachmentDirectoryColumns.length} />
              </tbody>
            </table>
          </div>
        </section>
      ) : homeAttachmentDirectories.length ? (
        <>
          <ContractAttachmentDirectory
            apiBaseUrl={apiBaseUrl}
            directories={homeAttachmentDirectories}
            expandedAttachmentOrderNos={expandedAttachmentOrderNos}
            generatedFilesByDirectoryKey={generatedFilesByGeneratedDirectoryKey}
            lastSavedAtByDirectoryKey={homeLastSavedAtByDirectoryKey}
            selectedDirectoryKey={maintenanceOpen ? selectedDirectoryKey : ""}
            onSelect={(directory, generated) => {
              const savedDraft = draftByHomeDirectoryKey.get(directory.directoryKey) ?? findAttachmentDraftForDirectory(directory, attachmentDrafts);
              if (savedDraft) {
                void requestOpenAttachmentDraft(savedDraft, directory);
                return;
              }
              if (generated) {
                void requestOpenGeneratedAttachmentDraft(generated.batch, generated.file).then((opened) => {
                  if (!opened) {
                    scrollMaintenanceIntoView();
                  }
                });
              }
            }}
            onDelete={(directory, generated) =>
              void handleDeleteDirectory(
                directory,
                generated,
                draftByHomeDirectoryKey.get(directory.directoryKey) ?? findAttachmentDraftForDirectory(directory, attachmentDrafts),
              )}
            onRefresh={(directory, generated) =>
              void handleRefreshDirectory(
                directory,
                generated,
                draftByHomeDirectoryKey.get(directory.directoryKey) ?? findAttachmentDraftForDirectory(directory, attachmentDrafts),
              )}
            onGenerate={(directory, generated) =>
              void handleGenerateDirectoryRow(
                directory,
                generated,
                draftByHomeDirectoryKey.get(directory.directoryKey) ?? null,
              )}
            onGenerateGroup={(group) => void handleGenerateDirectoryGroup(group)}
            onToggleExpanded={(orderNo) => setExpandedAttachmentOrderNos((current) => {
              const next = new Set(current);
              if (next.has(orderNo)) {
                next.delete(orderNo);
              } else {
                next.add(orderNo);
              }
              return next;
            })}
            onDeleteGroup={(group) => void handleDeleteDirectoryGroup(group)}
            onRefreshGroup={(group) => void handleRefreshDirectoryGroup(group)}
            onRefreshPurchaseContractNos={(directories) => void handleRefreshDirectoryPurchaseContractNos(directories)}
            selectedDirectoryRowKeys={selectedDirectoryRowKeys}
            onToggleSelected={(directory, checked) => {
              setSelectedDirectoryRowKeys((current) => {
                const next = new Set(current);
                if (checked) {
                  next.add(directory.directoryKey);
                } else {
                  next.delete(directory.directoryKey);
                }
                return next;
              });
            }}
            onToggleAllSelected={(checked) => {
              setSelectedDirectoryRowKeys(checked ? new Set(homeAttachmentDirectories.map((directory) => directory.directoryKey)) : new Set());
            }}
            onPreview={(file) => void handlePreviewFile(file)}
            onDownload={(file, format) => handleDownloadFile(file, format)}
            onDownloadGroup={(files, format, orderNo) => handleDownloadAttachmentFiles(files, format, orderNo)}
            onEmptyDownload={warnEmptyAttachmentDownload}
            scrollContainerRef={scrollContainerRef}
            loading={loading}
          />
          <div className="businessTablePager">
            <span>
              第 {directoryPageIndex + 1} 页 · 显示 {homeAttachmentParentRowCount}/{directoryTotal}
            </span>
            <button
              className="secondaryButton denseTableButton"
              disabled={directoryLoading || directoryPageIndex <= 0}
              type="button"
              onClick={() => moveAttachmentDirectoryPage("prev")}
            >
              上一页
            </button>
            <button
              className="secondaryButton denseTableButton"
              disabled={directoryLoading || !directoryHasMore}
              type="button"
              onClick={() => moveAttachmentDirectoryPage("next")}
            >
              下一页
            </button>
          </div>
        </>
      ) : (
        <div className="contractAttachmentEmptyState">
          <p className="emptyLine">
            {listQuery.trim() || selectedStatuses.size
              ? "当前筛选无匹配合同附页"
              : "暂无合同附页目录；待生成采购明细请在采购明细池处理。"}
          </p>
        </div>
      )}

      {maintenanceOpen && preview ? (
        <section
          className="bundleSection contractAttachmentMaintenance"
          aria-label="合同附页维护"
          onBlur={event => {
            if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement) {
              if (attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current) {
                attachmentAutosave.cancel("draft");
                void saveCurrentAttachmentDraft({ silent: true });
              }
            }
          }}
          ref={maintenanceSectionRef}
        >
          {[...new Set(Object.values(preview.mark_sync ?? {}).filter((mark) => mark.state !== "current")
            .map((mark) => mark.message || "部分客户最新唛头暂未核实"))].map((message) => (
            <p className="errorLine" role="status" key={message}>{message}</p>
          ))}
          <div className="contractAttachmentMaintenanceBar">
            <strong>
              正在维护：{selectedAttachmentDirectory?.factory || supplierName || "未填写工厂"} / {selectedAttachmentDirectory?.productCategory || "未分类"}
            </strong>
            <div className="actionBar compactActionBar">
              {!currentAttachmentDraft ? (
                <button
                  className="secondaryButton"
                  disabled={loading !== null || attachmentSaving > 0 || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : "将当前附页内容保存为可继续编辑的维护草稿"}
                  type="button"
                  onClick={() => void saveCurrentAttachmentDraft()}
                >
                  保存为维护草稿
                </button>
              ) : null}
              <button
                className="secondaryButton"
                type="button"
                onClick={closeAttachmentMaintenance}
              >
                关闭维护
              </button>
              {usesStaffLogin() && staffCan("contract.write") && <button type="button" className="secondaryButton"
                disabled={storageMutation.blocked || !!loading} onClick={()=>setSharingStandards(true)}>品类模板共享</button>}
              {sharingStandards && <StandardShareDialog base={apiBaseUrl} close={()=>setSharingStandards(false)}/>}
              <AutosaveStatus dirty={attachmentEditRevisionRef.current > attachmentPersistedRevisionRef.current}
                saving={attachmentSaving > 0} failed={attachmentSaveFailures.failedKeys.size > 0}
                onRetry={() => void flushAttachmentBeforeLeave().catch(caught => setError(userFacingErrorMessage(caught)))} />
              {lastSaveNotice ? <span className="contractAttachmentSaveNotice">{lastSaveNotice}</span> : null}
            </div>
          </div>
          <div className="businessPanelHeader">
            <div>
              <h3>合同附页维护</h3>
            </div>
          </div>
          <div className="fieldGrid">
            <label className="wideField">
              <span>页眉</span>
              <input value={selectedDirectoryTitle} readOnly />
            </label>
            <label className="contractAttachmentHeaderToggle">
              <span>显示采购合同号</span>
              <input
                checked={Boolean(preview?.show_purchase_contract_no_in_header)}
                disabled={!preview || loading !== null || storageMutation.blocked}
                title={storageMutation.blocked ? storageMutation.reason : "显示采购合同号"}
                type="checkbox"
                onChange={(event) => updateAttachmentHeaderPurchaseContractToggle(event.target.checked)}
              />
              <span className="iosSwitch" aria-hidden="true">
                <span />
              </span>
            </label>
          </div>

          {selectedAttachmentDirectory ? (
            <section
              className="bundleSection contractA4Sheet contractAttachmentDirectorySheet"
              // 用稳定的首个 group_id 作 key，而非 directoryKey：directoryKey 含模板/需求文本，
              // 编辑包装/品质/侧唛/七要求时会变化，若用它作 key 会让整个编辑器卸载重建，
              // 导致输入框失焦、页面滚到顶、斜杠候选弹不出来。group_id 在内容编辑时保持不变，
              // 仅切换到另一份目录时变化（此时正应重置编辑器内部状态）。
              key={selectedAttachmentDirectory.draft.groups[0]?.group_id ?? "attachment-directory-sheet"}
              aria-label={`合同附页目录 ${selectedAttachmentDirectory.factory} ${selectedAttachmentDirectory.productCategory}`}
            >
              <div className="contractDirectorySheetHeader">
                <span>{selectedAttachmentDirectory.factory}</span>
                <span>{selectedAttachmentDirectory.productCategory || "未分类"}</span>
                <span>
                  {selectedAttachmentDirectory.groupCount} 个产品组 / {selectedAttachmentDirectory.lineCount} 行明细
                </span>
              </div>
              {selectedGroups.map(({ group, groupIndex }) => {
                const defaultGroup = attachmentGroupDefaults[group.group_id] ?? null;
                const defaultLoadFailed = Boolean(attachmentGroupDefaultFailures[group.group_id]);
                const groupForDiff = { ...group, other_requirements: preview.document_other_requirements };
                const overrideKeys = new Set(defaultGroup ? overriddenAttachmentKeys(groupForDiff, defaultGroup as unknown as Record<string, unknown>) : []);
                const customerKey = contractAttachmentCustomerKey(preview);
                return (
                <section className="contractDirectoryGroupBlock" key={group.group_id} aria-label={`产品组 ${groupIndex + 1}`}>
              <div className="contractDirectoryGroupActions">
                <button
                  className="secondaryButton denseTableButton"
                  disabled={loading !== null || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : "用已保存的品类标准覆盖当前附页共用内容"}
                  type="button"
                  onClick={() => void pullGroupCategoryDefault(groupIndex)}
                >
                  提取类别附页
                </button>
                <button
                  className="secondaryButton denseTableButton"
                  disabled={loading !== null || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : "保存当前附页共用内容为品类标准，不修改任何产品专属内容"}
                  type="button"
                  onClick={() => void saveGroupAsCategoryDefault(groupIndex)}
                >
                  保存品类标准附页
                </button>
                <button
                  className="secondaryButton denseTableButton"
                  disabled={loading !== null || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : "将当前共用字段显式保存为本附页所含产品的专属附页"}
                  type="button"
                  onClick={() => void saveGroupAsProductDefault(groupIndex)}
                >
                  保存为产品专属附页
                </button>
                <button
                  className="secondaryButton denseTableButton"
                  disabled={loading !== null || storageMutation.blocked}
                  title={storageMutation.blocked ? storageMutation.reason : defaultLoadFailed ? "来源默认读取失败，点击后会重试" : defaultGroup ? "只恢复来源默认文字，图片和颜色清单不变" : "点击后读取来源默认文字"}
                  type="button"
                  onClick={() => void restoreGroupProductDefaults(groupIndex)}
                >
                  恢复来源默认
                </button>
              </div>
              <div className="fieldGrid">
                <label>
                  <span>产品名称</span>
                  <input
                    value={group.product_name}
                    onChange={(event) => updateGroup(groupIndex, { product_name: event.target.value })}
                  />
                </label>
                <label>
                  <span>生产工厂</span>
                  <input value={group.factory} onChange={(event) => updateGroup(groupIndex, { factory: event.target.value })} />
                </label>
                <label>
                  <span>产品类别</span>
                  <input
                    value={group.product_category}
                    onChange={(event) => updateGroup(groupIndex, { product_category: event.target.value })}
                  />
                </label>
                <label>
                  <span>一、交货期</span>
                  <input
                    type="date"
                    value={group.delivery_date}
                    onChange={(event) => updateGroup(groupIndex, { delivery_date: event.target.value })}
                  />
                </label>
                <label>
                  <span>交货地点</span>
                  <input
                    value={group.delivery_place || "宁波外贸仓库"}
                    onChange={(event) => updateGroup(groupIndex, { delivery_place: event.target.value })}
                  />
                </label>
              </div>
              <div className="contractLineList" aria-label={`${group.product_name} 附页明细`}>
                <div className="contractLineListHead">二、货名规格 · 颜色清单 · 数量（每个产品一块，打印不横向滚动）</div>
                {group.lines.map((line, lineIndex) => {
                  const defaultLine = defaultGroup?.lines.find((item) => item.line_id === line.line_id);
                  const lineRequirementOverridden = Boolean(
                    defaultGroup &&
                      overriddenAttachmentKeys(
                        { ...group, lines: [line] },
                        { ...defaultGroup, lines: defaultLine ? [defaultLine] : [] } as unknown as Record<string, unknown>,
                      ).includes("line.requirements"),
                  );
                  return (
                  <div className="contractLineCard" key={line.line_id}>
                    <div className="contractLineMain">
                      <span className="contractLineSeq">{lineIndex + 1}</span>
                      <label className="contractLineField cliSpec">
                        <span>规格</span>
                        <AutoGrowTextarea
                          className="cellInput"
                          value={line.specification}
                          onChange={(event) => updateLine(groupIndex, lineIndex, { specification: event.target.value })}
                        />
                      </label>
                      <label className="contractLineField cliPacking">
                        <span>中文包装</span>
                        <AutoGrowTextarea
                          className="cellInput"
                          value={line.chinese_packing}
                          onChange={(event) => updateLine(groupIndex, lineIndex, { chinese_packing: event.target.value })}
                        />
                      </label>
                      <label className="contractLineField cliQty">
                        <span>数量</span>
                        <input
                          className="cellInput"
                          value={line.quantity}
                          onChange={(event) => updateLine(groupIndex, lineIndex, { quantity: event.target.value })}
                        />
                      </label>
                      <label className="contractLineField cliUnit">
                        <span>单位</span>
                        <input className="cellInput" value={line.unit} onChange={(event) => updateLine(groupIndex, lineIndex, { unit: event.target.value })} />
                      </label>
                      <label className="contractLineField cliMark">
                        <span>唛头</span>
                        <AutoGrowTextarea className="cellInput" readOnly title="唛头随客户资料更新" value={line.mark} onChange={(event) => updateLine(groupIndex, lineIndex, { mark: event.target.value })} />
                      </label>
                      <div className="contractLineField cliImg">
                        <span>产品图</span>
                        <BusinessImageInput
                          images={attachmentImageItems(line, apiBaseUrl, `${line.item_no} 产品图`)}
                          label={`${line.item_no} 产品图片`}
                          multiple
                          onFiles={(files) => addLineImages(groupIndex, lineIndex, files)}
                          onRemove={(source) => removeLineImage(groupIndex, lineIndex, source)}
                        />
                      </div>
                    </div>
                    <label className="contractLineField contractLineWide">
                      <span>颜色清单</span>
                      <AutoGrowTextarea
                        className="cellInput"
                        value={line.color_detail}
                        onChange={(event) => updateLine(groupIndex, lineIndex, { color_detail: event.target.value })}
                      />
                    </label>
                    <div className="contractLineField contractLineWide">
                      <span>要求{attachmentOverrideBadge(lineRequirementOverridden)}</span>
                      <RequirementRowsEditor
                        apiBaseUrl={apiBaseUrl}
                        assets={assetCandidates[assetCandidateKey(group.group_id, "other")] ?? []}
                        otherAssets={assetCandidates[assetCandidateKey(group.group_id, "other", "otherGlobal")] ?? []}
                        allAssets={assetCandidates[assetCandidateKey(group.group_id, "other", "all")] ?? []}
                        rows={line.requirements}
                        onChange={(requirements) => updateLine(groupIndex, lineIndex, { requirements })}
                      />
                    </div>
                  </div>
                  );
                })}
                <div className="contractLineSubtotal">
                  <span className="contractLineSubtotalLabel">小计</span>
                  <label className="contractLineField cliQty">
                    <span>合计数量</span>
                    <input
                      className="cellInput"
                      value={group.total_quantity}
                      onChange={(event) => updateGroup(groupIndex, { total_quantity: event.target.value })}
                    />
                  </label>
                  <label className="contractLineField cliUnit">
                    <span>单位</span>
                    <input className="cellInput" value={group.unit} onChange={(event) => updateGroup(groupIndex, { unit: event.target.value })} />
                  </label>
                  <span className="contractLineSubtotalText">{group.subtotal_text}</span>
                </div>
              </div>
              <div className="fieldGrid">
                <label className="wideField">
                  <span>颜色数量提示（第三点）</span>
                  <input
                    value={group.color_quantity_note}
                    onChange={(event) => updateGroup(groupIndex, { color_quantity_note: event.target.value })}
                  />
                </label>
                <label className="checkboxField">
                  <input
                    checked={group.show_color_quantity_note}
                    type="checkbox"
                    onChange={(event) => updateGroup(groupIndex, { show_color_quantity_note: event.target.checked })}
                  />
                  <span>附页显示颜色提示</span>
                </label>
              </div>
              <div className="fieldGrid">
                <label className="wideField">
                  <span className="inlineInputAction">
                    <span>包装（第四点）{attachmentOverrideBadge(overrideKeys.has("packing_text"))}</span>
                    <button
                      className="secondaryButton denseTableButton"
                      disabled={loading !== null || !customerKey}
                      title={customerKey ? `保存为客户 ${customerKey} 的专属包装` : "当前附页无客户标识"}
                      type="button"
                      onClick={() => void saveGroupCustomerFieldDefault(groupIndex, "packing_text", group.packing_text)}
                    >
                      存为本客户专属
                    </button>
                  </span>
                  <SlashAssetTextarea
                    apiBaseUrl={apiBaseUrl}
                    assets={assetCandidates[assetCandidateKey(group.group_id, "packing")] ?? []}
                    otherAssets={assetCandidates[assetCandidateKey(group.group_id, "packing", "otherGlobal")] ?? []}
                    allAssets={assetCandidates[assetCandidateKey(group.group_id, "packing", "all")] ?? []}
                    className="cellInput"
                    value={group.packing_text}
                    onValueChange={(value) => updateGroup(groupIndex, { packing_text: value })}
                  />
                </label>
                <label className="wideField">
                  <span>包装图片</span>
                  <BusinessImageInput
                    images={businessImageItemsFromSources(group.packing_image_paths, apiBaseUrl, `${group.product_name} 包装图`)}
                    label={`${group.product_name} 包装图片`}
                    multiple
                    onFiles={(files) => addGroupImages(groupIndex, files, "packing")}
                    onRemove={(source) => removeGroupImage(groupIndex, "packing", source)}
                  />
                </label>
                <label className="wideField">
                  <span className="inlineInputAction">
                    <span>五、品质{attachmentOverrideBadge(overrideKeys.has("quality_text"))}</span>
                    <button
                      className="secondaryButton denseTableButton"
                      disabled={loading !== null || !customerKey}
                      title={customerKey ? `保存为客户 ${customerKey} 的专属品质` : "当前附页无客户标识"}
                      type="button"
                      onClick={() => void saveGroupCustomerFieldDefault(groupIndex, "quality_text", group.quality_text)}
                    >
                      存为本客户专属
                    </button>
                  </span>
                  <SlashAssetTextarea
                    apiBaseUrl={apiBaseUrl}
                    assets={assetCandidates[assetCandidateKey(group.group_id, "quality")] ?? []}
                    otherAssets={assetCandidates[assetCandidateKey(group.group_id, "quality", "otherGlobal")] ?? []}
                    allAssets={assetCandidates[assetCandidateKey(group.group_id, "quality", "all")] ?? []}
                    className="cellInput"
                    value={group.quality_text}
                    onValueChange={(value) => updateGroup(groupIndex, { quality_text: value })}
                  />
                </label>
                <label className="wideField">
                  <span>主唛文本（第六点）</span>
                  <AutoGrowTextarea
                    className="cellInput"
                    readOnly title="唛头随客户资料更新"
                    value={group.mark_text}
                    onChange={(event) => updateGroup(groupIndex, { mark_text: event.target.value })}
                  />
                </label>
                <label className="wideField">
                  <span>主唛图片</span>
                  <div className="contractMarkPreview" aria-label="主唛预览（与生成的唛头图一致）">
                    {markImage(
                      group.mark_image_paths?.[0] ?? group.mark_image_path ?? "",
                      group.mark_text,
                      apiBaseUrl,
                    )}
                  </div>
                  <BusinessImageInput
                    images={businessImageItemsFromSources(
                      group.mark_image_paths ?? (group.mark_image_path ? [group.mark_image_path] : []),
                      apiBaseUrl,
                      `${group.product_name} 主唛图`,
                    )}
                    label={`${group.product_name} 主唛图片`}
                    multiple
                    onFiles={(files) => addGroupImages(groupIndex, files, "mark")}
                    onRemove={(source) => removeGroupImage(groupIndex, "mark", source)}
                  />
                </label>
                <label className="wideField">
                  <span className="inlineInputAction">
                    <span>侧唛{attachmentOverrideBadge(overrideKeys.has("side_mark_text"))}</span>
                    <button
                      className="secondaryButton denseTableButton"
                      disabled={loading !== null || !customerKey}
                      title={customerKey ? `保存为客户 ${customerKey} 的专属侧唛` : "当前附页无客户标识"}
                      type="button"
                      onClick={() => void saveGroupCustomerFieldDefault(groupIndex, "side_mark_text", group.side_mark_text)}
                    >
                      存为本客户专属
                    </button>
                  </span>
                  {uniqueList(group.side_mark_candidates ?? []).length > 1 ? (
                    <select
                      className="cellInput"
                      value={group.side_mark_selected ?? ""}
                      onChange={(event) => {
                        const selected = event.target.value;
                        updateGroup(groupIndex, {
                          side_mark_selected: selected,
                          side_mark_text: selected,
                        });
                      }}
                    >
                      <option value="">请选择侧唛</option>
                      {uniqueList(group.side_mark_candidates ?? []).map((candidate) => (
                        <option key={candidate} value={candidate}>
                          {candidate}
                        </option>
                      ))}
                    </select>
                  ) : null}
                  {uniqueList(group.side_mark_image_candidates ?? []).length > 1 ? (
                    <select
                      className="cellInput"
                      value={group.side_mark_image_selected ?? ""}
                      onChange={(event) => {
                        const selected = event.target.value;
                        updateGroup(groupIndex, {
                          side_mark_image_selected: selected,
                          side_mark_image_path: selected,
                        });
                      }}
                    >
                      <option value="">请选择侧唛图片</option>
                      {uniqueList(group.side_mark_image_candidates ?? []).map((candidate) => (
                        <option key={candidate} value={candidate}>
                          {candidate}
                        </option>
                      ))}
                    </select>
                  ) : null}
                  <SlashAssetTextarea
                    apiBaseUrl={apiBaseUrl}
                    assets={assetCandidates[assetCandidateKey(group.group_id, "side_mark")] ?? []}
                    otherAssets={assetCandidates[assetCandidateKey(group.group_id, "side_mark", "otherGlobal")] ?? []}
                    allAssets={assetCandidates[assetCandidateKey(group.group_id, "side_mark", "all")] ?? []}
                    className="cellInput"
                    value={group.side_mark_text}
                    onValueChange={(value) => updateGroup(groupIndex, { side_mark_text: value })}
                  />
                </label>
              </div>
                </section>
                );
              })}
            </section>
          ) : null}
          <section className="bundleSection contractA4Sheet contractDocOtherReq" aria-label="本附页·七其他要求">
            <label className="wideField">
              <span>七、其他要求（整份附页一条，放在最底部；留空则不出现在 PDF）{attachmentOverrideBadge(documentOtherOverridden)}</span>
              <RequirementRowsEditor
                apiBaseUrl={apiBaseUrl}
                assets={assetCandidates[documentAssetCandidateKey()] ?? []}
                otherAssets={assetCandidates[documentAssetCandidateKey("otherGlobal")] ?? []}
                allAssets={assetCandidates[documentAssetCandidateKey("all")] ?? []}
                rows={preview.document_other_requirements}
                onChange={(document_other_requirements) => updatePreview("document_other_requirements", document_other_requirements)}
              />
            </label>
          </section>
        </section>
      ) : null}
    </WorkspacePage>
  );
}

function ContractAttachmentDirectory({
  apiBaseUrl,
  directories,
  expandedAttachmentOrderNos,
  generatedFilesByDirectoryKey,
  lastSavedAtByDirectoryKey,
  selectedDirectoryKey,
  selectedDirectoryRowKeys,
  onDelete,
  onDeleteGroup,
  onRefresh,
  onRefreshGroup,
  onRefreshPurchaseContractNos,
  onSelect,
  onGenerate,
  onGenerateGroup,
  onToggleExpanded,
  onToggleSelected,
  onToggleAllSelected,
  onPreview,
  onDownload,
  onDownloadGroup,
  onEmptyDownload,
  scrollContainerRef,
  loading,
}: {
  apiBaseUrl: string;
  directories: ContractAttachmentDirectoryDraft[];
  expandedAttachmentOrderNos: Set<string>;
  generatedFilesByDirectoryKey: Map<string, DirectoryGeneratedAttachment>;
  lastSavedAtByDirectoryKey: Map<string, string>;
  selectedDirectoryKey: string;
  selectedDirectoryRowKeys: Set<string>;
  onDelete: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void;
  onDeleteGroup: (group: ContractAttachmentDirectoryGroup) => void;
  onRefresh: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void;
  onRefreshGroup: (group: ContractAttachmentDirectoryGroup) => void;
  onRefreshPurchaseContractNos: (directories: ContractAttachmentDirectoryDraft[]) => void;
  onSelect: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void;
  onGenerate: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void;
  onGenerateGroup: (group: ContractAttachmentDirectoryGroup) => void;
  onToggleExpanded: (orderNo: string) => void;
  onToggleSelected: (directory: ContractAttachmentDirectoryDraft, checked: boolean) => void;
  onToggleAllSelected: (checked: boolean) => void;
  onPreview: (file: ContractAttachmentBatchFileOutput) => void;
  onDownload: (file: ContractAttachmentBatchFileOutput, format: "pdf" | "docx") => Promise<void>;
  onDownloadGroup: (files: ContractAttachmentBatchFileOutput[], format: "pdf" | "docx", orderNo: string) => Promise<void>;
  onEmptyDownload: (orderNo: string, format: "pdf" | "docx") => void;
  scrollContainerRef: (element: HTMLDivElement | null) => void;
  loading: string | null;
}) {
  const storageMutation = useFileMutationGuard();
  const storageFile = useFileReadGuard();
  const selectedCount = directories.filter((directory) => selectedDirectoryRowKeys.has(directory.directoryKey)).length;
  const allSelected = directories.length > 0 && selectedCount === directories.length;
  const directoryGroups = groupContractAttachmentDirectories(
    directories,
    generatedFilesByDirectoryKey,
    lastSavedAtByDirectoryKey,
  );
  function toggleAttachmentGroupRows(group: ContractAttachmentDirectoryGroup, checked: boolean) {
    for (const directory of group.directories) {
      onToggleSelected(directory, checked);
    }
  }
  async function downloadAttachmentGroupFiles(group: ContractAttachmentDirectoryGroup, format: "pdf" | "docx") {
    if (!group.generatedFiles.length) {
      onEmptyDownload(group.orderNo, format);
      return;
    }
    await onDownloadGroup(group.generatedFiles, format, group.orderNo);
  }
  const directoryDataColumns: Array<BusinessDataTableColumn<ContractAttachmentDirectoryGroup>> =
    contractAttachmentDirectoryColumns.map((column) => ({
      ...column,
      headerClassName: column.key === "select" ? "compactSelectHeader" : undefined,
      headerCell:
        column.key === "select"
          ? () => (
              <input
                aria-label={allSelected ? "取消选择全部合同附页目录" : "选择全部合同附页目录"}
                checked={allSelected}
                disabled={!directories.length || loading !== null}
                type="checkbox"
                onChange={(event) => onToggleAllSelected(event.currentTarget.checked)}
              />
            )
          : undefined,
      cell: (group, columnKey) =>
        renderContractAttachmentDirectoryParentCell(
          columnKey,
          group,
          expandedAttachmentOrderNos.has(group.orderNo),
          selectedDirectoryRowKeys,
          apiBaseUrl,
          loading,
          onToggleExpanded,
          toggleAttachmentGroupRows,
          downloadAttachmentGroupFiles,
          onGenerateGroup,
          onDeleteGroup,
          onRefreshGroup,
          onRefreshPurchaseContractNos,
          storageMutation.blocked,
          storageMutation.reason,
          storageFile.blocked,
          storageFile.reason,
        ),
    }));
  return (
    <section className="bundleSection contractAttachmentDirectory" aria-label="合同附页目录">
      <div className="businessPanelHeader">
        <div>
          <h3>合同附页目录</h3>
        </div>
      </div>
      <BusinessDataTable
        ariaLabel="合同附页目录"
        columns={directoryDataColumns}
        getRowKey={(group) => group.orderNo}
        rows={directoryGroups}
        scrollContainerRef={scrollContainerRef}
        tableClassName="contractAttachmentDirectoryTable"
        tableKey="contract-attachment-directory"
        wrapClassName="compactTableWrap"
        rowClassName={() => "businessParentRow contractAttachmentDirectoryParentRow"}
        toolbar={({ resetWidths, columnSettings }) => <TableColumnWidthToolbar onReset={resetWidths} columnSettings={columnSettings} />}
        renderAfterRow={(group, _rowIndex, _visibleColumnCount, visibleColumns, _visibleWidths, getPinnedCellState) =>
          expandedAttachmentOrderNos.has(group.orderNo)
            ? group.directories.map((directory) => (
                <tr className="businessChildRow" key={`${group.orderNo}:${directory.directoryKey}`}>
                  <PersistentTableCells columns={visibleColumns} getPinnedCellState={getPinnedCellState}>
                    {visibleColumns.map((column) => (
                      <td key={column.key}>
                        {renderContractAttachmentDirectoryCell(
                          column.key,
                          directory,
                          generatedFilesByDirectoryKey.get(directory.directoryKey) ?? null,
                          lastSavedAtByDirectoryKey.get(directory.directoryKey) ?? "",
                          apiBaseUrl,
                          selectedDirectoryKey,
                          selectedDirectoryRowKeys.has(directory.directoryKey),
                          onToggleSelected,
                          onDelete,
                          onRefresh,
                          onRefreshPurchaseContractNos,
                          onSelect,
                          onGenerate,
                          onPreview,
                          onDownload,
                          loading,
                          storageMutation.blocked,
                          storageMutation.reason,
                          storageFile.blocked,
                          storageFile.reason,
                        )}
                      </td>
                    ))}
                  </PersistentTableCells>
                </tr>
              ))
            : null
        }
      />
    </section>
  );
}

function AttachmentFileTypeIcon({ format }: { format: "pdf" | "docx" }) {
  const isPdf = format === "pdf";
  return (
    <svg
      aria-hidden="true"
      className={isPdf ? "attachmentFileTypeIcon attachmentFileTypeIconPdf" : "attachmentFileTypeIcon attachmentFileTypeIconWord"}
      focusable="false"
      viewBox="0 0 24 24"
    >
      <path d="M6 2.75h8.25L18 6.5v14.75H6z" fill="none" stroke="currentColor" strokeLinejoin="round" strokeWidth="1.7" />
      <path d="M14.25 2.75V6.5H18" fill="none" stroke="currentColor" strokeLinejoin="round" strokeWidth="1.7" />
      <text className="attachmentFileTypeIconText" textAnchor="middle" x="12" y="16">
        {isPdf ? "PDF" : "W"}
      </text>
    </svg>
  );
}

function renderContractAttachmentDirectoryParentCell(
  columnKey: string,
  group: ContractAttachmentDirectoryGroup,
  expanded: boolean,
  selectedDirectoryRowKeys: Set<string>,
  apiBaseUrl: string,
  loading: string | null,
  onToggleExpanded: (orderNo: string) => void,
  onToggleGroupRows: (group: ContractAttachmentDirectoryGroup, checked: boolean) => void,
  onDownloadGroup: (group: ContractAttachmentDirectoryGroup, format: "pdf" | "docx") => void,
  onGenerateGroup: (group: ContractAttachmentDirectoryGroup) => void,
  onDeleteGroup: (group: ContractAttachmentDirectoryGroup) => void,
  onRefreshGroup: (group: ContractAttachmentDirectoryGroup) => void,
  onRefreshPurchaseContractNos: (directories: ContractAttachmentDirectoryDraft[]) => void,
  mutationBlocked: boolean,
  mutationReason: string | undefined,
  fileBlocked: boolean,
  fileReason: string | undefined,
) {
  const selected = group.directories.length > 0 && group.directories.every((directory) => selectedDirectoryRowKeys.has(directory.directoryKey));
  if (columnKey === "select") {
    return (
      <input
        aria-label={`选择 ${group.orderNo} 全部合同附页目录`}
        checked={selected}
        disabled={loading !== null}
        type="checkbox"
        onChange={(event) => onToggleGroupRows(group, event.currentTarget.checked)}
      />
    );
  }
  if (columnKey === "orderNo") {
    return (
      <button
        aria-expanded={expanded}
        className="tableGroupToggleButton"
        type="button"
        onClick={() => onToggleExpanded(group.orderNo)}
      >
        {expanded ? (
          <ChevronDown aria-hidden="true" size={14} />
        ) : (
          <ChevronRight aria-hidden="true" size={14} />
        )}
        <DenseReadonlyCell value={group.orderNo} />
      </button>
    );
  }
  if (columnKey === "generatedAt") {
    return <DenseReadonlyCell value={formatAttachmentTimestamp(group.generatedAt) || "—"} />;
  }
  if (columnKey === "attachmentCount") {
    return <DenseReadonlyCell value={group.attachmentCount} />;
  }
  if (columnKey === "purchaseContractNo") {
    const value = group.purchaseContractNos.join(" / ");
    return (
      value ? <DenseReadonlyCell value={value} /> :
        <PurchaseContractSync label={`从 PI 刷新 ${group.orderNo} 的采购合同号`}
          busy={loading !== null} blocked={mutationBlocked} reason={mutationReason}
          refresh={() => onRefreshPurchaseContractNos(group.directories)} />
    );
  }
  if (columnKey === "mark") {
    return renderAttachmentSummaryMark(group.mark, group.markImagePath, group.markInconsistent, apiBaseUrl);
  }
  if (columnKey === "status") {
    return <BusinessStatusBadge status={group.status} />;
  }
  if (columnKey === "actions") {
    return (
      <div className="tableActionCell">
        <button
          aria-expanded={expanded}
          className="secondaryButton denseTableButton groupExpandFallback"
          type="button"
          onClick={() => onToggleExpanded(group.orderNo)}
        >
          {expanded ? "收起" : "展开"}
        </button>
        {group.generatedFiles.length > 0 ? <>
          <button
            aria-label={`下载 ${group.orderNo} 全部 PDF 合同附页`}
            className="secondaryButton denseTableButton iconMiniButton"
            disabled={loading !== null || fileBlocked}
            title={fileBlocked ? fileReason : `下载全部 PDF (${group.generatedFiles.length})`}
            type="button"
            onClick={() => onDownloadGroup(group, "pdf")}
          >
            <AttachmentFileTypeIcon format="pdf" />
          </button>
          <button
            aria-label={`下载 ${group.orderNo} 全部 Word 合同附页`}
            className="secondaryButton denseTableButton iconMiniButton"
            disabled={loading !== null || fileBlocked}
            title={fileBlocked ? fileReason : `下载全部 Word (${group.generatedFiles.length})`}
            type="button"
            onClick={() => onDownloadGroup(group, "docx")}
          >
            <AttachmentFileTypeIcon format="docx" />
          </button>
        </> : null}
        <button
          aria-label={`刷新 ${group.orderNo} 全部合同附页最新值`}
          className="secondaryButton denseTableButton iconMiniButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "刷新全部"}
          type="button"
          onClick={() => onRefreshGroup(group)}
        >
          <RefreshCw aria-hidden="true" size={14} />
        </button>
        <button
          className="secondaryButton denseTableButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "生成全部合同附页"}
          type="button"
          onClick={() => onGenerateGroup(group)}
        >
          生成
        </button>
        <button
          aria-label={`删除 ${group.orderNo} 全部合同附页`}
          className="secondaryButton denseTableButton dangerButton iconMiniButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "删除全部"}
          type="button"
          onClick={() => onDeleteGroup(group)}
        >
          <Trash2 aria-hidden="true" size={14} />
        </button>
      </div>
    );
  }
  return null;
}

function renderContractAttachmentDirectoryCell(
  columnKey: string,
  directory: ContractAttachmentDirectoryDraft,
  generated: DirectoryGeneratedAttachment | null,
  lastSavedAt: string,
  apiBaseUrl: string,
  selectedDirectoryKey: string,
  selected: boolean,
  onToggleSelected: (directory: ContractAttachmentDirectoryDraft, checked: boolean) => void,
  onDelete: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void,
  onRefresh: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void,
  onRefreshPurchaseContractNos: (directories: ContractAttachmentDirectoryDraft[]) => void,
  onSelect: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void,
  onGenerate: (directory: ContractAttachmentDirectoryDraft, generated: DirectoryGeneratedAttachment | null) => void,
  onPreview: (file: ContractAttachmentBatchFileOutput) => void,
  onDownload: (file: ContractAttachmentBatchFileOutput, format: "pdf" | "docx") => Promise<void>,
  loading: string | null,
  mutationBlocked: boolean,
  mutationReason: string | undefined,
  fileBlocked: boolean,
  fileReason: string | undefined,
) {
  if (columnKey === "select") {
    return (
      <input
        aria-label={`选择合同附页 ${directory.orderNos.join("/") || directory.directoryKey}`}
        checked={selected}
        disabled={loading !== null}
        type="checkbox"
        onChange={(event) => onToggleSelected(directory, event.currentTarget.checked)}
      />
    );
  }
  if (columnKey === "orderNo") {
    return <DenseReadonlyCell value={directory.orderNos.join("/") || "—"} />;
  }
  if (columnKey === "generatedAt") {
    return <DenseReadonlyCell value={formatAttachmentTimestamp(lastSavedAt) || "—"} />;
  }
  if (columnKey === "factory") {
    return <DenseReadonlyCell value={directory.factory} />;
  }
  if (columnKey === "productCategory") {
    return (
      <>
        <DenseReadonlyCell value={directory.productCategory} />
        {directory.hasUncategorizedCategory ? <span className="inlineWarning">品类为空</span> : null}
      </>
    );
  }
  if (columnKey === "purchaseContractNo") {
    const value = directory.purchaseContractNos.join(" / ");
    return (
      value ? <DenseReadonlyCell value={value} /> :
        <PurchaseContractSync label={`从 PI 刷新合同附页 ${directory.orderNos.join("/") || directory.directoryKey} 的采购合同号`}
          busy={loading !== null} blocked={mutationBlocked} reason={mutationReason}
          refresh={() => onRefreshPurchaseContractNos([directory])} />
    );
  }
  if (columnKey === "lineCount") {
    return <DenseReadonlyCell value={directory.lineCount} />;
  }
  if (columnKey === "attachmentCount") {
    return <DenseReadonlyCell value={1} />;
  }
  if (columnKey === "mark") {
    const mark = directoryMarkSummary(directory);
    return renderAttachmentSummaryMark(mark.mark, mark.markImagePath, mark.markInconsistent, apiBaseUrl);
  }
  if (columnKey === "status") {
    return <BusinessStatusBadge status={contractAttachmentDirectoryDisplayStatus(directory, generated)} />;
  }
  if (columnKey === "lastSavedAt") {
    return <DenseReadonlyCell value={lastSavedAt || "—"} />;
  }
  if (columnKey === "actions") {
    return (
      <div className="tableActionCell">
        <button
          className={
            directory.directoryKey === selectedDirectoryKey
              ? "secondaryButton denseTableButton activeDirectoryButton"
              : "secondaryButton denseTableButton"
          }
          type="button"
          onClick={() => onSelect(directory, generated)}
        >
          打开维护
        </button>
        {generated ? (
          <>
            <button className="secondaryButton denseTableButton" disabled={loading !== null || fileBlocked} title={fileBlocked ? fileReason : "预览合同附页"} type="button" onClick={() => onPreview(generated.file)}>
              预览
            </button>
            <button
              aria-label={`下载 PDF 合同附页 ${generated.file.file_name}`}
              className="secondaryButton denseTableButton iconMiniButton"
              disabled={loading !== null || fileBlocked}
              title={fileBlocked ? fileReason : "下载 PDF"}
              type="button"
              onClick={() => onDownload(generated.file, "pdf")}
            >
              <AttachmentFileTypeIcon format="pdf" />
            </button>
            <button
              aria-label={`下载 Word 合同附页 ${contractAttachmentFileDownloadName(generated.file.file_name, "docx")}`}
              className="secondaryButton denseTableButton iconMiniButton"
              disabled={loading !== null || fileBlocked}
              title={fileBlocked ? fileReason : "下载 Word"}
              type="button"
              onClick={() => onDownload(generated.file, "docx")}
            >
              <AttachmentFileTypeIcon format="docx" />
            </button>
          </>
        ) : null}
        <button
          aria-label={`刷新合同附页 ${directory.orderNos.join("/") || directory.directoryKey} 最新值`}
          className="secondaryButton denseTableButton iconMiniButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "刷新最新值"}
          type="button"
          onClick={() => onRefresh(directory, generated)}
        >
          <RefreshCw aria-hidden="true" size={14} />
        </button>
        <button
          className="secondaryButton denseTableButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "生成合同附页"}
          type="button"
          onClick={() => onGenerate(directory, generated)}
        >
          生成
        </button>
        <button
          aria-label={`删除合同附页 ${directory.orderNos.join("/") || directory.directoryKey}`}
          className="secondaryButton denseTableButton dangerButton iconMiniButton"
          disabled={loading !== null || mutationBlocked}
          title={mutationBlocked ? mutationReason : "删除"}
          type="button"
          onClick={() => onDelete(directory, generated)}
        >
          <Trash2 aria-hidden="true" size={14} />
        </button>
      </div>
    );
  }
  return null;
}

type AutoGrowTextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement>;

function AutoGrowTextarea({ className, rows = 1, ...props }: AutoGrowTextareaProps) {
  return <textarea className={["autoGrowTextarea", className].filter(Boolean).join(" ")} rows={rows} {...props} />;
}

function SlashAssetTextarea({
  allAssets = [],
  assets,
  apiBaseUrl,
  className,
  onValueChange,
  otherAssets = [],
  value,
  rows = 1,
  ...props
}: Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "onChange" | "value"> & {
  allAssets?: ContractGraphicAsset[];
  assets: ContractGraphicAsset[];
  apiBaseUrl: string;
  onValueChange: (value: string) => void;
  otherAssets?: ContractGraphicAsset[];
  value: string;
}) {
  const [focused, setFocused] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [cursorIndex, setCursorIndex] = useState(value.length);
  const slashQuery = slashReferenceQuery(value, cursorIndex);
  const visibleAssets = filterSlashAssets(slashAssetsForCommand(slashQuery?.command ?? "/", assets, otherAssets, allAssets), slashQuery?.query ?? null);
  const showPicker = focused && slashQuery !== null && visibleAssets.length > 0;
  const tokens = extractSlashReferenceTokens(value);

  function insert(referenceName: string) {
    const nextValue = replaceSlashReferenceToken(value, cursorIndex, referenceName);
    onValueChange(nextValue);
    window.requestAnimationFrame(() => textareaRef.current?.focus());
  }

  function syncCursor(element: HTMLTextAreaElement) {
    setCursorIndex(element.selectionStart ?? element.value.length);
  }

  function handleProtectedDeleteKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Backspace" && event.key !== "Delete") {
      return;
    }
    const selectionStart = event.currentTarget.selectionStart ?? 0;
    const selectionEnd = event.currentTarget.selectionEnd ?? selectionStart;
    const rangeStart =
      selectionStart === selectionEnd && event.key === "Backspace" ? Math.max(0, selectionStart - 1) : selectionStart;
    const rangeEnd = selectionStart === selectionEnd && event.key === "Delete" ? Math.min(value.length, selectionEnd + 1) : selectionEnd;
    const removal = removeTextRangeWithWholeSlashTokens(value, rangeStart, rangeEnd);
    if (!removal.changed) {
      return;
    }
    event.preventDefault();
    onValueChange(removal.value);
    setCursorIndex(removal.cursorIndex);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus();
      textareaRef.current?.setSelectionRange(removal.cursorIndex, removal.cursorIndex);
    });
  }

  return (
    <div className="slashAssetInput">
      <textarea
        ref={textareaRef}
        className={["autoGrowTextarea", className].filter(Boolean).join(" ")}
        rows={rows}
        value={value}
        onBlur={() => {
          window.setTimeout(() => setFocused(false), 120);
        }}
        onChange={(event) => {
          onValueChange(event.target.value);
          syncCursor(event.currentTarget);
        }}
        onClick={(event) => syncCursor(event.currentTarget)}
        onFocus={(event) => {
          setFocused(true);
          syncCursor(event.currentTarget);
        }}
        onKeyDown={handleProtectedDeleteKey}
        onKeyUp={(event) => syncCursor(event.currentTarget)}
        onSelect={(event) => syncCursor(event.currentTarget)}
        {...props}
      />
      {tokens.length ? (
        <div className="slashReferenceTokens" aria-label="已引用图片">
          {tokens.map((token, index) => (
            <button
              className="slashReferenceToken"
              key={`${token.referenceName}-${token.start}-${index}`}
              title="删除这条图片引用"
              type="button"
              onClick={() => onValueChange(removeSlashReferenceToken(value, token))}
            >
              /{token.referenceName}
            </button>
          ))}
        </div>
      ) : null}
      {showPicker ? (
        <div className="slashAssetPicker" role="listbox" aria-label="斜杠图片建议">
          {visibleAssets.map((asset) => {
            const previewUrl = normalizeAttachmentImageSource(asset.active_version?.preview_storage_path ?? "", apiBaseUrl);
            return (
              <button
                className="slashAssetOption"
                key={asset.asset_id}
                type="button"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => insert(asset.reference_name)}
              >
                {previewUrl ? <StorageAwareImage alt={asset.display_name} src={previewUrl} /> : null}
                <span>/{asset.reference_name}</span>
                <small>{asset.display_name}</small>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function RequirementRowsEditor({
  allAssets = [],
  apiBaseUrl,
  assets = [],
  otherAssets = [],
  rows,
  onChange,
}: {
  allAssets?: ContractGraphicAsset[];
  apiBaseUrl?: string;
  assets?: ContractGraphicAsset[];
  otherAssets?: ContractGraphicAsset[];
  rows: ContractAttachmentRequirementRow[];
  onChange: (rows: ContractAttachmentRequirementRow[]) => void;
}) {
  function updateRequirementRow(index: number, patch: Partial<ContractAttachmentRequirementRow>) {
    onChange(rows.map((row, currentIndex) => (currentIndex === index ? { ...row, ...patch } : row)));
  }

  function addRequirementRow() {
    onChange([...rows, newRequirementRow()]);
  }

  function removeRequirementRow(index: number) {
    onChange(rows.filter((_, currentIndex) => currentIndex !== index));
  }

  return (
    <div className="requirementRowsEditor plainRequirementRowsEditor">
      {rows.map((row, index) => (
        <div className="plainRequirementRow" key={index}>
          {apiBaseUrl ? (
            <SlashAssetTextarea
              aria-label={`第 ${index + 1} 行要求`}
              apiBaseUrl={apiBaseUrl}
              allAssets={allAssets}
              assets={assets}
              className="cellInput"
              otherAssets={otherAssets}
              value={row.text}
              onValueChange={(text) => updateRequirementRow(index, { text })}
            />
          ) : (
            <AutoGrowTextarea
              aria-label={`第 ${index + 1} 行要求`}
              className="cellInput"
              value={row.text}
              onChange={(event) => updateRequirementRow(index, { text: event.target.value })}
            />
          )}
          <button
            aria-label={`删除第 ${index + 1} 行要求`}
            className="secondaryButton denseTableButton iconMiniButton"
            title="删除"
            type="button"
            onClick={() => removeRequirementRow(index)}
          >
            <Trash2 aria-hidden="true" size={14} />
          </button>
        </div>
      ))}
      {!rows.length ? <p className="emptyLine">暂无要求</p> : null}
      <button className="secondaryButton denseTableButton requirementAddButton" type="button" onClick={addRequirementRow}>
        新增要求
      </button>
    </div>
  );
}

function splitLines(value: string): string[] {
  return value
    .split(/\r?\n|,/)
    .map((line) => line.trim())
    .filter(Boolean);
}

function assetCandidateKey(groupId: string, module: string, scope = "current"): string {
  return `${groupId}:${module}:${scope}`;
}

function documentAssetCandidateKey(scope = "current"): string {
  return `document:other:${scope}`;
}

function filterSlashAssets(assets: ContractGraphicAsset[], query: string | null): ContractGraphicAsset[] {
  if (query === null) {
    return [];
  }
  const visibleAssets = assets.filter((asset) => asset.active_version?.preview_storage_path);
  if (!query) {
    return visibleAssets.slice(0, 8);
  }
  return visibleAssets
    .filter((asset) => {
      const text = `${asset.reference_name} ${asset.display_name} ${asset.asset_type} ${asset.categories.join(" ")}`.toLowerCase();
      return text.includes(query);
    })
    .slice(0, 8);
}

function slashAssetsForCommand(
  command: "/" | "//" | "///",
  currentAssets: ContractGraphicAsset[],
  otherAssets: ContractGraphicAsset[],
  allAssets: ContractGraphicAsset[],
): ContractGraphicAsset[] {
  if (command === "//") {
    return otherAssets;
  }
  if (command === "///") {
    return allAssets;
  }
  return currentAssets;
}

function contractAttachmentCustomerKey(draft: ContractAttachmentFromPurchaseOrderOutput): string {
  const snapshot = draft.snapshot ?? {};
  const purchaseOrder = snapshot.purchase_order;
  if (purchaseOrder && typeof purchaseOrder === "object") {
    const customerMergeKey = (purchaseOrder as Record<string, unknown>).customer_merge_key;
    if (typeof customerMergeKey === "string" && customerMergeKey.trim()) {
      return customerMergeKey.trim();
    }
    const ledgerDefaults = (purchaseOrder as Record<string, unknown>).ledger_defaults;
    if (ledgerDefaults && typeof ledgerDefaults === "object") {
      const ledgerCustomerKey = (ledgerDefaults as Record<string, unknown>).customer_merge_key;
      if (typeof ledgerCustomerKey === "string" && ledgerCustomerKey.trim()) {
        return ledgerCustomerKey.trim();
      }
    }
  }
  const orderNo = readSnapshotString(snapshot, "order_no") || draft.purchase_order_no;
  if (!draft.customer_id && orderNo.includes("-")) {
    return orderNo.split("-")[0]?.trim() ?? orderNo;
  }
  return draft.customer_id || orderNo;
}

function readSnapshotString(snapshot: Record<string, unknown>, key: string): string {
  const value = snapshot[key];
  return typeof value === "string" ? value.trim() : "";
}

function newRequirementRow(): ContractAttachmentRequirementRow {
  return {
    text: "",
    font_size: 10,
    bold: false,
    alignment: "left",
  };
}

function normalizeAttachmentPreview(
  preview: ContractAttachmentFromPurchaseOrderOutput,
): ContractAttachmentFromPurchaseOrderOutput {
  return {
    ...preview,
    durable_file_refs: preview.durable_file_refs ?? [],
    document_other_requirements: preview.document_other_requirements ?? [],
    show_purchase_contract_no_in_header: Boolean(preview.show_purchase_contract_no_in_header),
    groups: preview.groups.map((group) => ({
      ...group,
      delivery_place: group.delivery_place || "宁波外贸仓库",
      mark_image_paths: group.mark_image_paths?.length ? group.mark_image_paths : group.mark_image_path ? [group.mark_image_path] : [],
      side_mark_image_path: group.side_mark_image_path || "",
      side_mark_text: group.side_mark_text || "",
      side_mark_candidates: group.side_mark_candidates ?? [],
      side_mark_selected: group.side_mark_selected || "",
      side_mark_image_candidates: group.side_mark_image_candidates ?? [],
      side_mark_image_selected: group.side_mark_image_selected || "",
      lines: group.lines.map((line) => ({
        ...line,
        chinese_packing: line.chinese_packing || "",
      })),
    })),
  };
}

function matchingDefaultGroup(
  groups: ContractAttachmentProductGroup[],
  lineIds: string[],
): ContractAttachmentProductGroup | null {
  const targetSignature = sortedSignature(lineIds);
  return groups.find((group) => sortedSignature(group.lines.map((line) => line.line_id)) === targetSignature) ?? null;
}

function sortedSignature(values: string[]): string {
  return values.filter(Boolean).sort().join("\n");
}

function lineSignatureFromSet(values: Set<string>): string {
  return sortedSignature([...values]);
}

function attachmentOverrideBadge(show: boolean) {
  return show ? <span className="attachmentOverrideBadge">本附页覆盖</span> : null;
}

function generatedFileDraft(file: ContractAttachmentBatchFileOutput): ContractAttachmentFromPurchaseOrderOutput | null {
  return generatedSnapshotDraft(file.snapshot ?? {});
}

function generatedSnapshotDraft(snapshot: Record<string, unknown>): ContractAttachmentFromPurchaseOrderOutput | null {
  const draft = snapshot.draft;
  if (!draft || typeof draft !== "object" || Array.isArray(draft)) {
    return null;
  }
  return draft as ContractAttachmentFromPurchaseOrderOutput;
}

type DirectoryMarkSummary = {
  mark: string;
  markImagePath: string;
  markInconsistent: boolean;
};

type ContractAttachmentDirectoryGroup = {
  orderNo: string;
  directories: ContractAttachmentDirectoryDraft[];
  purchaseContractNos: string[];
  generatedAt: string;
  attachmentCount: number;
  mark: string;
  markImagePath: string;
  markInconsistent: boolean;
  status: "待生成" | "部分生成" | "已生成";
  generatedFiles: ContractAttachmentBatchFileOutput[];
};

function groupContractAttachmentDirectories(
  directories: ContractAttachmentDirectoryDraft[],
  generatedFilesByDirectoryKey: Map<string, DirectoryGeneratedAttachment>,
  lastSavedAtByDirectoryKey: Map<string, string>,
): ContractAttachmentDirectoryGroup[] {
  const groups = new Map<string, ContractAttachmentDirectoryDraft[]>();
  for (const directory of directories) {
    const orderNo = directory.orderNos.length ? directory.orderNos.join("/") : "未维护 ORDER NO";
    groups.set(orderNo, [...(groups.get(orderNo) ?? []), directory]);
  }
  return sortContractAttachmentDirectoryParentGroups(
    [...groups.entries()].map(([orderNo, rawGroupDirectories]) => {
      const groupDirectories = sortContractAttachmentDirectoryDrafts(rawGroupDirectories);
      const generatedFiles = groupDirectories
        .map((directory) => generatedFilesByDirectoryKey.get(directory.directoryKey)?.file ?? null)
        .filter((file): file is ContractAttachmentBatchFileOutput => file !== null);
      const generatedCount = generatedFiles.length;
      const marks = groupDirectories.map((directory) => directoryMarkSummary(directory));
      const markTexts = uniqueList(groupDirectories.flatMap((directory) => directoryMarkTexts(directory)));
      const markImages = uniqueList(marks.map((mark) => mark.markImagePath));
      const markInconsistent = markTexts.length > 1;
      return {
        orderNo,
        directories: groupDirectories,
        purchaseContractNos: uniqueList(groupDirectories.flatMap((directory) => directory.purchaseContractNos)),
        generatedAt: earliestTextTimestamp(groupDirectories.map((directory) => lastSavedAtByDirectoryKey.get(directory.directoryKey) ?? "")),
        attachmentCount: groupDirectories.length,
        mark: markInconsistent ? "多个" : (markTexts[0] ?? ""),
        markImagePath: markInconsistent ? "" : (markImages[0] ?? ""),
        markInconsistent,
        status: generatedCount === 0 ? "待生成" : generatedCount === groupDirectories.length ? "已生成" : "部分生成",
        generatedFiles,
      };
    }),
  );
}

function waitForBulkDownloadTrigger(): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, CONTRACT_ATTACHMENT_BULK_DOWNLOAD_TRIGGER_DELAY_MS));
}

function directoryMarkSummary(directory: ContractAttachmentDirectoryDraft): DirectoryMarkSummary {
  const marks = directoryMarkTexts(directory);
  const markImages = uniqueList(
    directory.draft.groups.flatMap((group) => [
      ...(group.mark_image_paths ?? []),
      group.mark_image_path,
      ...group.lines.map((line) => line.mark_image_path),
    ]),
  );
  const markInconsistent = marks.length > 1;
  return {
    mark: markInconsistent ? "多个" : (marks[0] ?? ""),
    markImagePath: markImages[0] ?? "",
    markInconsistent,
  };
}

function directoryMarkTexts(directory: ContractAttachmentDirectoryDraft): string[] {
  return uniqueList(
    directory.draft.groups.flatMap((group) => [
      group.mark_text,
      ...group.lines.map((line) => line.mark),
    ]),
  );
}

function renderAttachmentSummaryMark(mark: string, imagePath: string, inconsistent: boolean, apiBaseUrl: string) {
  const imageSource = imagePath ? normalizeBusinessImageSource(imagePath, apiBaseUrl) : "";
  return (
    <span className="summaryMarkCell">
      <DenseReadonlyCell value={inconsistent ? "多个" : mark || "—"} />
      {!inconsistent && imageSource ? (
        <StorageAwareImage
          alt={mark || "唛头"}
          className="summaryMarkImage"
          decoding="async"
          loading="lazy"
          src={imageSource}
        />
      ) : null}
    </span>
  );
}

function earliestTextTimestamp(values: string[]): string {
  return values.filter(Boolean).sort((left, right) => timestampValue(left) - timestampValue(right))[0] ?? "";
}

function timestampValue(value: string): number {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? 0 : parsed.getTime();
}

function attachmentDirectoryPageState(
  items: ContractAttachmentDirectoryPageItem[],
): {
  batches: ContractAttachmentBatchOutput[];
  drafts: ContractAttachmentDraftOutput[];
} {
  const batches = new Map<string, ContractAttachmentBatchOutput>();
  const drafts: ContractAttachmentDraftOutput[] = [];
  for (const item of items) {
    const summary = {
      ...item.directory_summary,
      line_ids: item.directory_summary.line_ids?.length ? item.directory_summary.line_ids : item.line_ids,
    };
    const batchId = item.batch_id?.trim() || `directory-batch:${item.id}`;
    const fileId = item.file_id?.trim() || item.draft_id?.trim() || item.id;
    const file: ContractAttachmentBatchFileOutput = {
      file_id: fileId,
      document_number: item.document_number,
      file_name: item.file_name?.trim() || `${item.document_number}.pdf`,
      storage_path: "",
      mime_type: "application/pdf",
      file_size: 0,
      file_hash: "",
      storage_object_id: item.storage_object_id,
      version_id: item.version_id,
      docx_storage_object_id: item.docx_storage_object_id,
      docx_version_id: item.docx_version_id,
      pdf_download_error: item.pdf_download_error,
      docx_download_error: item.docx_download_error,
      created_at: item.created_at,
      status: item.status,
      snapshot: {},
      directory_summary: summary,
      shipment_statuses: item.shipment_statuses ?? [],
      shipment_delete_locked: item.shipment_delete_locked ?? false,
      shipment_delete_locked_reason: item.shipment_delete_locked_reason ?? null,
    };
    const batch: ContractAttachmentBatchOutput = {
      batch_id: batchId,
      batch_name: item.batch_name?.trim() || `${item.purchase_order_no} ${item.supplier_name}`.trim(),
      purchase_order_id: item.purchase_order_id,
      purchase_order_no: item.purchase_order_no,
      supplier_name: item.supplier_name,
      status: item.status,
      is_collapsed: true,
      file_count: 1,
      created_at: item.created_at,
      updated_at: item.updated_at,
      files: [file],
      snapshot: {},
    };
    if (item.kind === "generated") {
      const existing = batches.get(batchId);
      batches.set(
        batchId,
        existing
          ? {
              ...existing,
              file_count: existing.files.length + 1,
              files: [...existing.files, file],
              updated_at:
                timestampValue(item.updated_at) > timestampValue(existing.updated_at)
                  ? item.updated_at
                  : existing.updated_at,
            }
          : batch,
      );
      continue;
    }
    const summaryDirectory = generatedFileSummaryDirectory(batch, file);
    if (!summaryDirectory) {
      continue;
    }
    const draftId = item.draft_id?.trim() || item.id.replace(/^draft:/, "");
    drafts.push({
      draft_id: draftId,
      draft_key: `directory:${draftId}`,
      purchase_order_id: item.purchase_order_id,
      purchase_order_no: item.purchase_order_no,
      document_number: item.document_number,
      batch_name: item.batch_name,
      supplier_name: item.supplier_name,
      status: item.status,
      selected_directory_key: item.directory_key,
      line_ids: item.line_ids,
      draft: {
        ...summaryDirectory.draft,
        snapshot: {
          ...summaryDirectory.draft.snapshot,
          __directory_summary_only: true,
        },
      },
      generated_batch_id: null,
      generated_file_id: null,
      created_at: item.created_at,
      updated_at: item.updated_at,
    });
  }
  return {
    batches: [...batches.values()],
    drafts,
  };
}

function buildGeneratedAttachmentDirectories(
  batches: ContractAttachmentBatchOutput[],
): ContractAttachmentDirectoryDraft[] {
  return batches.flatMap((batch) =>
    batch.files.flatMap((file) => {
      if (isInvalidAttachmentFile(file)) {
        return [];
      }
      const summaryDirectory = generatedFileSummaryDirectory(batch, file);
      if (summaryDirectory) {
        return [summaryDirectory];
      }
      const draft = generatedFileDraft(file);
      if (!draft) {
        return [];
      }
      return buildContractAttachmentDirectoryDrafts(normalizeAttachmentPreview(draft), {
        documentNumber: draft.document_number,
        batchName: batch.batch_name,
      }).map((directory) => ({
        ...directory,
        directoryKey: `${directory.directoryKey}::file:${file.file_id}`,
        batchName: batch.batch_name,
      }));
    }),
  );
}

function generatedFileSummaryDirectory(
  batch: ContractAttachmentBatchOutput,
  file: ContractAttachmentBatchFileOutput,
): ContractAttachmentDirectoryDraft | null {
  const summary = file.directory_summary;
  if (!summary) {
    return null;
  }
  const lineIds = uniqueList(summary.line_ids ?? []);
  if (!lineIds.length) {
    return null;
  }
  const groupIds = uniqueList(summary.group_ids ?? []);
  const orderNos = uniqueList(summary.order_nos ?? []);
  const purchaseContractNos = uniqueList(summary.purchase_contract_nos ?? []);
  const factory = String(summary.factory ?? "").trim() || batch.supplier_name || "供应商";
  const productCategory = String(summary.product_category ?? "").trim();
  const goodsName = String(summary.goods_name ?? "").trim();
  const markImagePaths = uniqueList(summary.mark_image_paths ?? (summary.mark_image_path ? [summary.mark_image_path] : []));
  const sourcePiSequences = Array.isArray(summary.source_pi_sequences)
    ? summary.source_pi_sequences.map((value) => Number(value || 0))
    : [];
  const readdedAt = String(summary.readded_at ?? "").trim();
  const firstLineCreatedAt = String(summary.first_line_created_at ?? "").trim();
  const enteredAt = String(summary.entered_at ?? "").trim() || file.created_at || firstLineCreatedAt;
  const documentNumber = String(summary.document_number ?? "").trim() || file.document_number;
  const purchaseOrderId = String(summary.purchase_order_id ?? "").trim() || batch.purchase_order_id;
  const purchaseOrderNo = String(summary.purchase_order_no ?? "").trim() || batch.purchase_order_no;
  const supplierName = String(summary.supplier_name ?? "").trim() || batch.supplier_name;
  const title = orderNos.length ? `${orderNos.join("/")} 合同附页` : `${purchaseOrderNo} 合同附页`;
  const group: ContractAttachmentProductGroup = {
    group_id: groupIds[0] || `generated-${file.file_id}`,
    factory,
    product_name: goodsName,
    product_category: summary.has_uncategorized_category ? "" : productCategory,
    delivery_date: "",
    delivery_place: "",
    color_quantity_note: "",
    show_color_quantity_note: false,
    mark_text: String(summary.mark_text ?? "").trim(),
    mark_image_path: String(summary.mark_image_path ?? "").trim() || markImagePaths[0] || "",
    mark_image_paths: markImagePaths,
    side_mark_image_path: "",
    side_mark_text: "",
    side_mark_candidates: uniqueList(summary.side_mark_candidates ?? []),
    side_mark_selected: String(summary.side_mark_selected ?? "").trim(),
    side_mark_image_candidates: uniqueList(summary.side_mark_image_candidates ?? []),
    side_mark_image_selected: String(summary.side_mark_image_selected ?? "").trim(),
    total_quantity: "",
    unit: "",
    subtotal_text: "",
    lines: lineIds.map((lineId, index) => ({
      line_id: lineId,
      purchase_order_id: purchaseOrderId,
      purchase_order_no: purchaseOrderNo,
      order_no: orderNos[0] ?? "",
      purchase_contract_no: purchaseContractNos[0] ?? "",
      product_id: "",
      item_no: "",
      specification: "",
      chinese_packing: "",
      quantity: "",
      unit: "",
      outer_count: "",
      mark: "",
      mark_image_path: "",
      image_paths: [],
      image_urls: [],
      requirements: [],
      color_detail: "",
      subtotal_text: "",
      moq_remark: "",
      source_pi_sequence: sourcePiSequences[index] ?? 0,
    })),
    packing_text: "",
    packing_image_paths: [],
    quality_text: "",
    other_requirements: [],
  };
  const draft: ContractAttachmentFromPurchaseOrderOutput = {
    purchase_order_id: purchaseOrderId,
    purchase_order_no: purchaseOrderNo,
    document_number: documentNumber,
    document_kind: "contract_attachment",
    supplier_name: supplierName,
    customer_id: "",
    customer_name: "",
    currency: "",
    trade_terms: "",
    payment_terms: "",
    delivery_date: "",
    special_terms: [],
    items: [],
    title,
    delivery: { delivery_date: "", delivery_place: "" },
    goods_name: goodsName,
    color_quantity_note: "",
    groups: [group],
    mark_section: { mark_text: "", mark_image_path: "", cache_key: "" },
    manual_review_required: false,
    manual_review_reason: "",
    document_other_requirements: [],
    show_purchase_contract_no_in_header: false,
    snapshot: {
      document_number: documentNumber,
      order_no: orderNos.join("/"),
      order_nos: orderNos,
      purchase_contract_no_by_order_no: Object.fromEntries(orderNos.map((orderNo) => [orderNo, purchaseContractNos[0] ?? ""])),
      supplier_name: supplierName,
      attachment_directory_entered_at: enteredAt,
      attachment_directory_readded_at: readdedAt,
    },
  };
  return {
    directoryKey: `${factory}::${productCategory}::file:${file.file_id}`,
    factory,
    orderNos,
    purchaseContractNos,
    productCategory,
    templateSignature: "",
    hasUncategorizedCategory: Boolean(summary.has_uncategorized_category),
    groupCount: Number(summary.group_count ?? (groupIds.length || 1)),
    lineCount: Number(summary.line_count ?? lineIds.length),
    enteredAt,
    firstLineCreatedAt,
    readdedAt,
    draft,
    batchName: String(summary.batch_name ?? "").trim() || batch.batch_name,
  };
}

function buildDraftAttachmentDirectoryEntries(
  drafts: ContractAttachmentDraftOutput[],
): DraftAttachmentDirectoryEntry[] {
  return drafts.map((draft) => {
    const normalized = normalizeAttachmentPreview({
      ...draft.draft,
      document_number: draft.document_number,
    });
    const groups = normalized.groups;
    const factory = groups[0]?.factory.trim() || normalized.supplier_name.trim() || "供应商";
    const productCategories = uniqueList(groups.map((group) => group.product_category));
    const productCategory = productCategories.length === 1 ? productCategories[0] : productCategories.join("/");
    const goodsName = uniqueList(groups.map((group) => group.product_name)).join(" / ");
    const lineCount = groups.reduce((total, group) => total + group.lines.length, 0);
    const lineOrderNos = uniqueList(groups.flatMap((group) => group.lines.map((line) => line.order_no ?? "")));
    const snapshotOrderNos = Array.isArray(normalized.snapshot.order_nos)
      ? uniqueList(normalized.snapshot.order_nos.map((value) => String(value ?? "")))
      : [];
    const orderNos = customerOrderNoList([
      ...lineOrderNos,
      ...snapshotOrderNos,
      String(normalized.snapshot.order_no ?? ""),
    ]);
    const purchaseContractNos = contractAttachmentPurchaseContractNosForOrderNos(normalized.snapshot, orderNos);
    const orderNo = orderNos.join("/") || normalized.document_number;
    const batchName = draft.batch_name?.trim() || [orderNo, factory, productCategory || goodsName].filter(Boolean).join(" ");
    const enteredAt = String(normalized.snapshot.attachment_directory_entered_at ?? "").trim() || draft.created_at;
    return {
      directory: {
        directoryKey: `${factory}::${productCategory}::draft:${draft.draft_id}`,
        factory,
        orderNos,
        purchaseContractNos,
        productCategory,
        templateSignature: "",
        hasUncategorizedCategory: groups.some((group) => !group.product_category.trim()),
        groupCount: groups.length,
        lineCount,
        enteredAt,
        readdedAt: String(normalized.snapshot.attachment_directory_readded_at ?? "").trim(),
        draft: normalized,
        batchName,
      },
      draft,
    };
  });
}

function removePreviewGroups(
  preview: ContractAttachmentFromPurchaseOrderOutput | null,
  groupIds: Set<string>,
): ContractAttachmentFromPurchaseOrderOutput | null {
  return preview
    ? {
        ...preview,
        groups: preview.groups.filter((group) => !groupIds.has(group.group_id)),
      }
    : preview;
}

function findAttachmentDraftForDirectory(
  directory: ContractAttachmentDirectoryDraft,
  drafts: ContractAttachmentDraftOutput[],
): ContractAttachmentDraftOutput | null {
  const lineIds = directoryLineIdSet(directory);
  return drafts.find((draft) => setsEqual(new Set(draft.line_ids), lineIds)) ?? null;
}

function attachmentDirectoryDisplayName(
  directory: ContractAttachmentDirectoryDraft | null,
  fallback: string,
): string {
  const businessName = directory
    ? [directory.orderNos.join("/"), directory.factory, directory.productCategory]
        .map((value) => value.trim())
        .filter(Boolean)
        .join(" ")
    : "";
  return businessName || fallback.replace(/\.pdf$/i, "").trim() || "合同附页";
}

function formatAttachmentFieldLabels(labels: string[]): string {
  const uniqueLabels = uniqueList(labels.map((label) => label.trim()).filter(Boolean));
  const visible = uniqueLabels.slice(0, 8);
  const remaining = uniqueLabels.length - visible.length;
  return remaining > 0 ? `${visible.join("、")}等 ${uniqueLabels.length} 项` : visible.join("、");
}

function directoryLastSavedAt(
  directory: ContractAttachmentDirectoryDraft,
  generated: DirectoryGeneratedAttachment | null,
  currentDraft: ContractAttachmentDraftOutput | null,
  drafts: ContractAttachmentDraftOutput[],
): string {
  const lineIds = directoryLineIdSet(directory);
  const candidates = currentDraft ? [currentDraft, ...drafts] : drafts;
  const draft = candidates.find((candidate) => setContainsAll(new Set(candidate.line_ids), lineIds));
  const savedAt = latestAttachmentTimestamp([
    draft?.updated_at,
    generated?.file.created_at,
  ]);
  return formatAttachmentTimestamp(savedAt);
}

function latestAttachmentTimestamp(values: Array<string | null | undefined>): string {
  return values
    .map((value) => String(value ?? "").trim())
    .filter(Boolean)
    .sort((left, right) => {
      const leftTime = new Date(left).getTime();
      const rightTime = new Date(right).getTime();
      if (Number.isNaN(leftTime) || Number.isNaN(rightTime)) {
        return 0;
      }
      return rightTime - leftTime;
    })[0] ?? "";
}

function formatAttachmentTimestamp(value: string | null | undefined): string {
  const text = String(value ?? "").trim();
  if (!text) {
    return "";
  }
  return formatBusinessDateTime(text);
}

function contractAttachmentFileDeleteLocked(file: ContractAttachmentBatchFileOutput): boolean {
  if (file.shipment_delete_locked) {
    return true;
  }
  const statuses = file.shipment_statuses ?? [];
  return statuses.some((status) => status === "完成" || status === "进仓");
}

function normalizeAttachmentImageSource(value: string, apiBaseUrl: string): string | null {
  return normalizeBusinessDisplayImageSource(value, apiBaseUrl);
}

function attachmentImageItems(
  line: ContractAttachmentSpecificationLine,
  apiBaseUrl: string,
  alt: string,
): BusinessImageInputImage[] {
  return businessImageItemsFromSources([...line.image_urls, ...line.image_paths], apiBaseUrl, alt);
}

function normalizedInitialPurchaseOrderLineIds(draft?: BusinessAttachmentDraft | null): string[] {
  return uniqueList((draft?.purchaseOrderLineIds ?? []).map((lineId) => String(lineId ?? "")));
}

function uniqueList(values: string[]): string[] {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean)));
}

function markAttachmentEditedFields<T extends { edited_fields?: string[] }>(target: T, fieldKeys: string[]): T {
  const editedFields = uniqueList([
    ...(target.edited_fields ?? []),
    ...fieldKeys.map((field) => field.trim()).filter(Boolean),
  ]);
  return { ...target, edited_fields: editedFields };
}

function isInternalDraftBusinessNumber(value: string): boolean {
  return /^(po|pi|att)-draft-/i.test(value.trim());
}

function customerOrderNoList(values: string[]): string[] {
  return uniqueList(values).filter((value) => !isInternalDraftBusinessNumber(value));
}

function mergeDurableFileReferences(
  current: DurableFileReference[],
  additions: DurableFileReference[],
): DurableFileReference[] {
  return Array.from(
    new Map([...current, ...additions].map((reference) => [reference.version_id, reference])).values(),
  );
}

function pruneAttachmentDurableFileReferences(
  preview: ContractAttachmentFromPurchaseOrderOutput,
): ContractAttachmentFromPurchaseOrderOutput {
  const activePaths = new Set<string>();
  if (preview.mark_section.mark_image_path) {
    activePaths.add(preview.mark_section.mark_image_path);
  }
  for (const group of preview.groups) {
    for (const path of [
      ...group.packing_image_paths,
      ...(group.mark_image_paths ?? []),
      ...(group.side_mark_image_candidates ?? []),
      group.mark_image_path,
      group.side_mark_image_path,
      group.side_mark_image_selected ?? "",
    ]) {
      if (path) {
        activePaths.add(path);
      }
    }
    for (const line of group.lines) {
      for (const path of [...line.image_paths, line.mark_image_path]) {
        if (path) {
          activePaths.add(path);
        }
      }
    }
  }
  return {
    ...preview,
    durable_file_refs: (preview.durable_file_refs ?? []).filter((reference) =>
      activePaths.has(reference.logical_path),
    ),
  };
}

function isInvalidAttachmentFile(file: ContractAttachmentBatchFileOutput): boolean {
  return (file.status ?? "").trim() === "附页失效";
}

function findGeneratedAttachmentForDirectory(
  directory: ContractAttachmentDirectoryDraft,
  batches: ContractAttachmentBatchOutput[],
): DirectoryGeneratedAttachment | null {
  const directoryLineIds = directoryLineIdSet(directory);
  if (!directoryLineIds.size) {
    return null;
  }
  for (const batch of batches) {
    if (batch.purchase_order_id !== directory.draft.purchase_order_id) {
      continue;
    }
    for (const file of batch.files) {
      if (isInvalidAttachmentFile(file)) {
        continue;
      }
      if (setsEqual(directoryLineIds, fileLineIdSet(file))) {
        return { batch, file };
      }
    }
  }
  return null;
}

function directoryLineIdSet(directory: ContractAttachmentDirectoryDraft): Set<string> {
  return new Set(
    uniqueList(directory.draft.groups.flatMap((group) => group.lines.map((line) => line.line_id))),
  );
}

function contractAttachmentDirectoryNeedsSideMarkSelection(directory: ContractAttachmentDirectoryDraft): boolean {
  return directory.draft.groups.some((group) =>
    (uniqueList(group.side_mark_candidates ?? []).length > 1 && !String(group.side_mark_selected ?? "").trim()) ||
    (uniqueList(group.side_mark_image_candidates ?? []).length > 1 && !String(group.side_mark_image_selected ?? "").trim()),
  );
}

function contractAttachmentDirectoryDisplayStatus(
  directory: ContractAttachmentDirectoryDraft,
  generated: DirectoryGeneratedAttachment | null,
): string {
  if (contractAttachmentDirectoryNeedsSideMarkSelection(directory)) {
    return "待选择侧唛";
  }
  return generated ? "已生成" : "待生成";
}

function fileLineIdSet(file: ContractAttachmentBatchFileOutput): Set<string> {
  const summaryLineIds = file.directory_summary?.line_ids;
  if (Array.isArray(summaryLineIds)) {
    return new Set(uniqueList(summaryLineIds.map((value) => String(value ?? ""))));
  }
  const snapshotLineIds = file.snapshot?.line_ids;
  if (Array.isArray(snapshotLineIds)) {
    return new Set(uniqueList(snapshotLineIds.map((value) => String(value ?? ""))));
  }
  const draft = generatedFileDraft(file);
  const groups = draft?.groups ?? [];
  const lineIds = groups.flatMap((group) => {
    if (!group || typeof group !== "object" || !("lines" in group)) {
      return [];
    }
    const lines = (group as { lines?: unknown }).lines;
    if (!Array.isArray(lines)) {
      return [];
    }
    return lines.map((line) => {
      if (!line || typeof line !== "object" || !("line_id" in line)) {
        return "";
      }
      return String((line as { line_id?: unknown }).line_id ?? "").trim();
    });
  });
  return new Set(uniqueList(lineIds));
}

function setsEqual(left: Set<string>, right: Set<string>): boolean {
  if (left.size !== right.size) {
    return false;
  }
  for (const value of left) {
    if (!right.has(value)) {
      return false;
    }
  }
  return true;
}

function setContainsAll(container: Set<string>, subset: Set<string>): boolean {
  for (const value of subset) {
    if (!container.has(value)) {
      return false;
    }
  }
  return true;
}

function upsertAttachmentDraft(
  drafts: ContractAttachmentDraftOutput[],
  draft: ContractAttachmentDraftOutput,
): ContractAttachmentDraftOutput[] {
  const existing = drafts.some((item) => item.draft_id === draft.draft_id);
  if (existing) {
    return drafts.map((item) => (item.draft_id === draft.draft_id ? draft : item));
  }
  return [draft, ...drafts];
}

function triggerContractAttachmentDownload(file: ContractAttachmentDownloadResult, apiBaseUrl?: string | null) {
  if (file.content_base64) {
    triggerBase64FileDownload(file.file_name, file.mime_type, file.content_base64);
    return;
  }
  const downloadUrl = durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: file.storage_object_id,
    versionId: file.version_id,
    disposition: "attachment",
    downloadName: file.file_name,
  });
  if (!downloadUrl) throw new Error("合同附页文件没有可用的下载内容");
  triggerContractAttachmentUrl(downloadUrl, file.file_name);
}

function triggerContractAttachmentUrl(downloadUrl: string, fileName: string) {
  triggerFileDownload(downloadUrl, fileName);
}

// 主唛缩略图：与采购订单唛头图相同的显示逻辑——优先用上传图，否则按唛头文本实时
// 生成 /marks/image?text=…，再回退到占位图（避免出现旧版那种奇怪格式的唛头）。
function markImage(url: string, mark: string, apiBaseUrl: string) {
  const source = normalizeBusinessImageSource(url, apiBaseUrl);
  const generatedSource = generatedBusinessMarkImageSource(mark, apiBaseUrl);
  const placeholderSource = markPlaceholderDataUrl(mark);
  return (
    <StorageAwareImage
      alt="主唛图片"
      className="markThumbnail"
      data-generated-src={generatedSource ?? undefined}
      data-placeholder-src={placeholderSource}
      onError={(event) => {
        const image = event.currentTarget;
        const nextSource = nextBusinessMarkImageFallback(
          image.currentSrc || image.src,
          image.dataset.generatedSrc ?? null,
          image.dataset.placeholderSrc ?? placeholderSource,
        );
        if (nextSource) {
          image.src = nextSource;
        }
      }}
      src={source ?? generatedSource ?? placeholderSource}
    />
  );
}

function markPlaceholderDataUrl(mark: string): string {
  const text = escapeSvgText(mark.trim() || "MARK");
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="120" height="76" viewBox="0 0 120 76"><rect width="119" height="75" x="0.5" y="0.5" fill="white" stroke="#1f2937"/><text x="60" y="42" text-anchor="middle" font-family="Arial" font-size="18" font-weight="700" fill="#111827">${text}</text></svg>`;
  return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
}

function escapeSvgText(value: string): string {
  return value.replace(/[&<>"']/g, (char) => {
    const entities: Record<string, string> = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&apos;",
    };
    return entities[char] ?? char;
  });
}

function PurchaseContractSync({ label, busy, blocked, reason, refresh }: {
  label: string; busy: boolean; blocked: boolean; reason?: string; refresh: () => void;
}) {
  if (usesStaffLogin() && !(staffCan("pi.read") && staffCan("contract.read") && staffCan("contract.write"))) {
    return <DenseReadonlyCell value="请在 PI 列表填写采购合同号" />;
  }
  return <button aria-label={label} className="secondaryButton denseTableButton" type="button"
    disabled={busy || blocked} title={blocked ? reason : "刷新采购合同号"} onClick={refresh}>
    PI列表填写，点击同步 →
  </button>;
}
