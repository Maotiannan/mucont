"use client";

import { usesStaffLogin } from "@/lib/auth";

import { useEffect, useRef, useState } from "react";
import { ProductCategoryOptions } from "./ProductCategoryOptions";
import { X } from "lucide-react";

import { DisplayNumberInput } from "@/components/DisplayNumberInput";
import { ProductAttachmentInheritanceEditor } from "@/components/ProductAttachmentInheritanceEditor";
import { ProductCategoryAttachmentTemplatePanel } from "@/components/ProductCategoryAttachmentTemplatePanel";
import {
  BusinessDialog,
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useDatabaseMutationGuard,
  useFileMutationGuard,
} from "@/components/page";
import { removeBusinessImageSource } from "@/lib/businessImageSources";
import { volumeFromDimensionsText } from "@/lib/businessPiCalculations";
import {
  durableFileReference,
  uploadDurableFile,
  type ConfirmedDurableFile,
  type DurableFileReference,
} from "@/lib/durableFileUpload";
import { productAttachmentSharedFields } from "@/lib/productAttachmentInheritance";
import {
  getCachedProductMaintenanceDetail,
  loadProductMaintenanceDetail,
  refreshProductMaintenanceDetail,
  setCachedProductMaintenanceDetail,
} from "@/lib/productMaintenanceCache";
import type {
  ProductAttachmentCustomizationSummary,
  ProductAttachmentDefaultPayload,
  ProductBusinessDefaultsPayload,
  ProductCatalogEntry,
  ProductCategoryAttachmentDefaultPayload,
  ProductMaintenanceDetail,
  ProductMaintenancePayload,
  ProductTransactionHistory,
  ProductTransactionRow,
} from "@/lib/products";
import {
  fetchProductAttachmentCustomizationDelete,
  fetchProductAttachmentCustomizations,
  fetchProductMaintenanceUpdate,
  fetchProductCategoryAttachmentDefault,
  saveProductCategoryAttachmentDefault,
  saveProductCategoryDisplayPreference,
  fetchProductTransactionHistory,
} from "@/lib/products";

const maintenanceSections = [
  { id: "product", label: "产品资料" },
  { id: "attachment", label: "合同附页" },
  { id: "category-attachment", label: "品类附页模版" },
  { id: "customizations", label: "客制化" },
  { id: "transaction", label: "交易记录" },
] as const;
const defaultPurchaseCurrency = "CNY";

export type MaintenanceSectionId = (typeof maintenanceSections)[number]["id"];

export type ProductMaintenanceModalProps = {
  apiBaseUrl: string;
  productId: string;
  initialProduct?: ProductCatalogEntry | null;
  initialSection?: MaintenanceSectionId;
  initialTransactionTab?: "sales" | "purchases";
  bulkTargetProductIds?: string[];
  nextProductId?: string | null;
  onClose: () => void;
  onSaved: (productId: string, detail: ProductMaintenanceDetail) => void;
  onOpenNext?: (productId: string) => void;
};

export function ProductMaintenanceModal({
  apiBaseUrl,
  productId,
  initialProduct = null,
  initialSection = "product",
  initialTransactionTab = "sales",
  bulkTargetProductIds = [],
  nextProductId = null,
  onClose,
  onSaved,
  onOpenNext,
}: ProductMaintenanceModalProps) {
  const initialCachedDetail = getCachedProductMaintenanceDetail(apiBaseUrl, productId);
  const [maintenanceDraft, setMaintenanceDraft] = useState<ProductMaintenancePayload | null>(() =>
    initialCachedDetail
      ? maintenancePayloadFromDetail(initialCachedDetail)
      : initialProduct
        ? maintenancePayloadFromProduct(initialProduct)
        : null,
  );
  const [maintenanceDetail, setMaintenanceDetail] = useState<ProductMaintenanceDetail | null>(initialCachedDetail ?? null);
  const [activeSection, setActiveSection] = useState<MaintenanceSectionId>(initialSection);
  const [loadingMaintenance, setLoadingMaintenance] = useState(!initialCachedDetail);
  const [savingMaintenance, setSavingMaintenance] = useState(false);
  const [transactionHistory, setTransactionHistory] = useState<ProductTransactionHistory | null>(null);
  const [loadingTransactions, setLoadingTransactions] = useState(false);
  const [transactionTab, setTransactionTab] = useState<"sales" | "purchases">(initialTransactionTab);
  const [customizations, setCustomizations] = useState<ProductAttachmentCustomizationSummary[]>([]);
  const [loadingCustomizations, setLoadingCustomizations] = useState(false);
  const [deletingCustomizationKey, setDeletingCustomizationKey] = useState<string | null>(null);
  const [categoryAttachmentDraft, setCategoryAttachmentDraft] = useState<ProductCategoryAttachmentDefaultPayload | null>(
    initialCachedDetail?.category_attachment_default ?? null,
  );
  const [loadingCategoryAttachment, setLoadingCategoryAttachment] = useState(false);
  const [savingCategoryAttachment, setSavingCategoryAttachment] = useState(false);
  const [status, setStatus] = useState(
    initialCachedDetail
      ? "已显示缓存中的产品维护资料"
      : initialProduct
        ? "已显示产品概要；完整资料将在后台补齐"
        : "正在读取产品完整维护资料",
  );
  const maintenanceDraftDirtyRef = useRef(false);
  const categoryAttachmentDirtyRef = useRef(false);
  const maintenanceEditRevisionRef = useRef(0);
  const categoryAttachmentEditRevisionRef = useRef(0);
  const maintenanceDraftRef = useRef(maintenanceDraft);
  const categoryAttachmentDraftRef = useRef(categoryAttachmentDraft);
  const activeMaintenanceMutationsRef = useRef<Set<Promise<unknown>>>(new Set());
  const maintenanceDetailRevisionRef = useRef(0);
  const activeProductIdRef = useRef(productId);
  const transactionHistoryProductRef = useRef<string | null>(null);
  const transactionLoadingProductRef = useRef<string | null>(null);
  const customizationsLoadedProductRef = useRef<string | null>(null);
  const customizationsLoadingProductRef = useRef<string | null>(null);
  const businessNotice = useBusinessNotice({ status });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();
  const { requestLeave } = useBusinessLeaveProtection();
  maintenanceDraftRef.current = maintenanceDraft;
  categoryAttachmentDraftRef.current = categoryAttachmentDraft;

  useBusinessLeaveParticipant({
    id: `product-maintenance:${productId}`,
    label: `产品维护 ${maintenanceDraft?.item_no || productId}`,
    isDirty: () => maintenanceDraftDirtyRef.current || categoryAttachmentDirtyRef.current,
    isSaving: () => activeMaintenanceMutationsRef.current.size > 0,
    save: flushProductMaintenanceBeforeLeave,
  });

  function runProductMaintenanceMutation<T>(input: {
    pendingTitle: string;
    successTitle: string;
    action: string;
    objectType: string;
    objectId?: string;
    requiresFiles?: boolean;
  }, request: () => Promise<T>): Promise<T> {
    const guard = input.requiresFiles ? fileMutation : storageMutation;
    if (!guard.ensureWritable()) {
      return Promise.reject(new Error(guard.reason || "系统当前为只读模式"));
    }
    const operation = businessNotice.run({
      pending: {
        title: input.pendingTitle,
        operation: {
          action: input.action,
          objectType: input.objectType,
          objectId: input.objectId,
          actorAccountId: "admin-1",
        },
      },
      success: { title: input.successTitle },
    }, request);
    activeMaintenanceMutationsRef.current.add(operation);
    void operation.then(
      () => activeMaintenanceMutationsRef.current.delete(operation),
      () => activeMaintenanceMutationsRef.current.delete(operation),
    );
    return operation;
  }

  useEffect(() => {
    let cancelled = false;
    const detailRevision = maintenanceDetailRevisionRef.current + 1;
    maintenanceDetailRevisionRef.current = detailRevision;
    const cachedDetail = getCachedProductMaintenanceDetail(apiBaseUrl, productId);
    maintenanceDraftDirtyRef.current = false;
    categoryAttachmentDirtyRef.current = false;
    maintenanceEditRevisionRef.current = 0;
    categoryAttachmentEditRevisionRef.current = 0;
    activeProductIdRef.current = productId;
    transactionHistoryProductRef.current = null;
    transactionLoadingProductRef.current = null;
    customizationsLoadedProductRef.current = null;
    customizationsLoadingProductRef.current = null;
    const nextMaintenanceDraft =
      cachedDetail
        ? maintenancePayloadFromDetail(cachedDetail)
        : initialProduct
          ? maintenancePayloadFromProduct(initialProduct)
          : null;
    maintenanceDraftRef.current = nextMaintenanceDraft;
    setMaintenanceDraft(nextMaintenanceDraft);
    setMaintenanceDetail(cachedDetail ?? null);
    setActiveSection(initialSection);
    setTransactionHistory(null);
    setTransactionTab(initialTransactionTab);
    setCustomizations([]);
    const nextCategoryAttachmentDraft = cachedDetail?.category_attachment_default ?? null;
    categoryAttachmentDraftRef.current = nextCategoryAttachmentDraft;
    setCategoryAttachmentDraft(nextCategoryAttachmentDraft);
    setLoadingCustomizations(false);
    setLoadingMaintenance(!cachedDetail);
    setStatus(
      cachedDetail
        ? "已显示缓存资料；后台校验不影响编辑"
        : initialProduct
          ? "已显示产品概要；完整资料将在后台补齐"
          : "正在读取产品完整维护资料",
    );
    const detailRequest = cachedDetail
      ? refreshProductMaintenanceDetail({ apiBaseUrl, productId })
      : loadProductMaintenanceDetail({ apiBaseUrl, productId });
    detailRequest
      .then((detail) => {
        if (cancelled || maintenanceDetailRevisionRef.current !== detailRevision) {
          return;
        }
        setMaintenanceDetail(detail);
        if (!maintenanceDraftDirtyRef.current) {
          const refreshedDraft = maintenancePayloadFromDetail(detail);
          maintenanceDraftRef.current = refreshedDraft;
          setMaintenanceDraft(refreshedDraft);
        }
        if (!categoryAttachmentDirtyRef.current) {
          categoryAttachmentDraftRef.current = detail.category_attachment_default;
          setCategoryAttachmentDraft(detail.category_attachment_default);
        }
        setStatus(
          maintenanceDraftDirtyRef.current
            ? "完整资料已刷新；当前编辑内容保持不变"
            : cachedDetail
              ? "产品维护资料已刷新"
              : "产品维护资料已读取",
        );
      })
      .catch((caught) => {
        if (!cancelled && maintenanceDetailRevisionRef.current === detailRevision) {
          setStatus(caught instanceof Error ? caught.message : "产品维护资料读取失败");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoadingMaintenance(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [apiBaseUrl, initialSection, initialTransactionTab, productId]);

  async function ensureAttachmentCustomizations() {
    if (
      customizationsLoadedProductRef.current === productId ||
      customizationsLoadingProductRef.current === productId
    ) {
      return;
    }
    const requestedProductId = productId;
    customizationsLoadingProductRef.current = requestedProductId;
    setLoadingCustomizations(true);
    try {
      const result = await fetchProductAttachmentCustomizations({ apiBaseUrl, productId: requestedProductId });
      if (activeProductIdRef.current !== requestedProductId) {
        return;
      }
      setCustomizations(result.customizations);
      customizationsLoadedProductRef.current = requestedProductId;
    } catch (caught) {
      if (activeProductIdRef.current === requestedProductId) {
        setStatus(caught instanceof Error ? caught.message : "客户专属附页默认读取失败");
      }
    } finally {
      if (customizationsLoadingProductRef.current === requestedProductId) {
        customizationsLoadingProductRef.current = null;
      }
      if (activeProductIdRef.current === requestedProductId) {
        setLoadingCustomizations(false);
      }
    }
  }

  async function ensureTransactionHistory() {
    if (
      transactionHistoryProductRef.current === productId
      || transactionLoadingProductRef.current === productId
    ) {
      return;
    }
    const requestedProductId = productId;
    transactionLoadingProductRef.current = requestedProductId;
    setLoadingTransactions(true);
    try {
      const history = await fetchProductTransactionHistory({ apiBaseUrl, productId: requestedProductId });
      if (activeProductIdRef.current !== requestedProductId) {
        return;
      }
      setTransactionHistory(history);
      transactionHistoryProductRef.current = requestedProductId;
    } catch (caught) {
      if (activeProductIdRef.current === requestedProductId) {
        setStatus(caught instanceof Error ? caught.message : "交易记录读取失败");
      }
    } finally {
      if (transactionLoadingProductRef.current === requestedProductId) {
        transactionLoadingProductRef.current = null;
      }
      if (activeProductIdRef.current === requestedProductId) {
        setLoadingTransactions(false);
      }
    }
  }

  useEffect(() => {
    if (activeSection === "transaction") {
      void ensureTransactionHistory();
    }
    // The request is keyed and deduplicated by product refs above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSection, productId]);

  async function ensureCategoryAttachmentTemplate() {
    const category = String(maintenanceDraftRef.current?.business_defaults.category ?? "").trim();
    if (!category) {
      if (!categoryAttachmentDirtyRef.current) {
        categoryAttachmentDraftRef.current = null;
        setCategoryAttachmentDraft(null);
      }
      return;
    }
    if (categoryAttachmentDraftRef.current?.category === category || loadingCategoryAttachment) {
      return;
    }
    const revisionToLoad = categoryAttachmentEditRevisionRef.current;
    setLoadingCategoryAttachment(true);
    setStatus(`正在读取“${category}”品类附页模版`);
    try {
      const template = await fetchProductCategoryAttachmentDefault({ apiBaseUrl, category });
      if (
        activeProductIdRef.current !== productId
        || categoryAttachmentEditRevisionRef.current !== revisionToLoad
        || String(maintenanceDraftRef.current?.business_defaults.category ?? "").trim() !== category
      ) {
        setStatus(`“${category}”品类附页模版已读取；当前编辑内容保持不变`);
        return;
      }
      categoryAttachmentDraftRef.current = template;
      setCategoryAttachmentDraft(template);
      setMaintenanceDetail((detail) => (detail ? detailWithCategoryTemplate(detail, template) : detail));
      setStatus(`已读取“${category}”品类附页模版`);
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "品类附页模版读取失败");
    } finally {
      setLoadingCategoryAttachment(false);
    }
  }

  async function saveCurrentCategoryAttachmentDraft(): Promise<ProductCategoryAttachmentDefaultPayload | null> {
    const draftToSave = categoryAttachmentDraftRef.current;
    const category = String(
      draftToSave?.category || maintenanceDraftRef.current?.business_defaults.category || "",
    ).trim();
    if (!category || !draftToSave) {
      setStatus("请先填写产品品类");
      return null;
    }
    const revisionToSave = categoryAttachmentEditRevisionRef.current;
    setSavingCategoryAttachment(true);
    setStatus(`正在保存“${category}”品类附页模版`);
    try {
      const saved = await runProductMaintenanceMutation(
        {
          pendingTitle: `正在保存“${category}”品类附页模版`,
          successTitle: `“${category}”品类附页模版已保存`,
          action: "product-category-attachment.save",
          objectType: "product-category",
          objectId: category,
        },
        () => saveProductCategoryAttachmentDefault({
          apiBaseUrl,
          category,
          payload: { ...draftToSave, category },
        }),
      );
      setMaintenanceDetail((detail) => (detail ? detailWithCategoryTemplate(detail, saved) : detail));
      if (
        activeProductIdRef.current === productId
        && categoryAttachmentEditRevisionRef.current === revisionToSave
      ) {
        categoryAttachmentDraftRef.current = saved;
        setCategoryAttachmentDraft(saved);
        categoryAttachmentDirtyRef.current = false;
      }
      setStatus(`“${category}”品类附页模版已保存，产品专属字段保持不变`);
      return saved;
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "品类附页模版保存失败");
      return null;
    } finally {
      setSavingCategoryAttachment(false);
    }
  }

  async function handleSaveCategoryAttachmentTemplate() {
    if (usesStaffLogin() && !await businessNotice.confirm({
      title:"保存品类标准附页？",
      summary:"首次保存将建立自己的标准，默认共享给全部获准人员。其他账号的原版和产品、客户专属内容保持不变。",
      confirmLabel:"保存品类标准",
    })) return;
    await saveCurrentCategoryAttachmentDraft();
  }

  async function handleToggleLargeImage() {
    const category = String(maintenanceDraft?.business_defaults.category ?? "").trim();
    const currentOverride = maintenanceDraft?.business_defaults.pi_large_image_override;
    const currentEffective =
      currentOverride == null ? Boolean(maintenanceDetail?.pi_large_image_effective) : Boolean(currentOverride);
    const nextValue = !currentEffective;
    const applyToCategory = Boolean(
      category &&
        await businessNotice.confirm({
          title: "应用到整个品类？",
          summary: `是否把“${category}”品类的 PI 图片默认改为${nextValue ? "大图" : "标准图"}？`,
          groups: [
            { label: "修改品类", items: [`同品类产品以后默认使用${nextValue ? "大图" : "标准图"}`] },
            { label: "只改当前产品", items: ["选择“只改当前产品”不会修改品类默认"] },
          ],
          confirmLabel: "修改品类默认",
          cancelLabel: "只改当前产品",
        }),
    );
    if (!applyToCategory) {
      updateBusinessDefaults({ pi_large_image_override: nextValue });
      setStatus(`当前产品已改为${nextValue ? "大图" : "标准图"}，保存产品后生效`);
      return;
    }
    setStatus(`正在保存“${category}”品类 PI 图片默认`);
    try {
      await runProductMaintenanceMutation(
        {
          pendingTitle: `正在保存“${category}”品类 PI 图片默认`,
          successTitle: `“${category}”品类 PI 图片默认已保存`,
          action: "product-category-display.save",
          objectType: "product-category",
          objectId: category,
        },
        () => saveProductCategoryDisplayPreference({
          apiBaseUrl,
          category,
          piLargeImageDefault: nextValue,
        }),
      );
      updateBusinessDefaults({ pi_large_image_override: null });
      setMaintenanceDetail((detail) =>
        detail
          ? { ...detail, pi_large_image_override: null, pi_large_image_effective: nextValue }
          : detail,
      );
      setStatus(`“${category}”品类以后加入 PI 时默认使用${nextValue ? "大图" : "标准图"}`);
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "品类 PI 图片默认保存失败");
    }
  }

  async function saveCurrentMaintenanceDraft(statusText: string): Promise<ProductMaintenanceDetail | null> {
    const draftToSave = maintenanceDraftRef.current;
    if (!draftToSave) {
      setStatus("维护资料未加载");
      return null;
    }
    const currentDraft = maintenancePayloadWithComputedVolume(draftToSave);
    const revisionToSave = maintenanceEditRevisionRef.current;
    setSavingMaintenance(true);
    setStatus(statusText);
    try {
      const updated = await runProductMaintenanceMutation(
        {
          pendingTitle: statusText,
          successTitle: "产品维护资料已保存",
          action: "product-maintenance.save",
          objectType: "product",
          objectId: productId,
        },
        () => fetchProductMaintenanceUpdate({
          apiBaseUrl,
          productId,
          payload: {
            ...currentDraft,
            ...(bulkTargetProductIds.length ? { bulk_target_product_ids: bulkTargetProductIds } : {}),
            updated_at: new Date().toISOString(),
          },
        }),
      );
      maintenanceDetailRevisionRef.current += 1;
      setMaintenanceDetail(updated);
      if (activeProductIdRef.current === productId && maintenanceEditRevisionRef.current === revisionToSave) {
        const savedDraft = maintenancePayloadFromDetail(updated);
        maintenanceDraftRef.current = savedDraft;
        setMaintenanceDraft(savedDraft);
        maintenanceDraftDirtyRef.current = false;
      }
      onSaved(productId, updated);
      setCachedProductMaintenanceDetail(apiBaseUrl, productId, updated);
      return updated;
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "产品维护资料保存失败");
      return null;
    } finally {
      setSavingMaintenance(false);
    }
  }

  async function handleSaveDefaults() {
    const selectedCount = bulkTargetProductIds.length;
    const updated = await saveCurrentMaintenanceDraft("正在保存产品维护资料");
    if (updated) {
      setStatus(
        selectedCount
          ? `已保存：勾选为产品专属的合同附页字段已同步到所选 ${selectedCount} 个产品，产品图片和产品要求只更新当前产品`
          : "已保存：后续 PI、采购订单和合同附页会从这里带出默认资料",
      );
    }
  }

  async function handleSaveAndNext() {
    const updated = await saveCurrentMaintenanceDraft("正在保存产品维护资料");
    if (!updated) {
      return;
    }
    if (!nextProductId || !onOpenNext) {
      setStatus("已保存：当前页没有下一个待维护产品");
      return;
    }
    await requestLeave(() => onOpenNext(nextProductId));
  }

  async function flushProductMaintenanceBeforeLeave() {
    await Promise.allSettled([...activeMaintenanceMutationsRef.current]);
    if (maintenanceDraftDirtyRef.current) {
      const updated = await saveCurrentMaintenanceDraft("正在保存产品维护资料");
      if (!updated) {
        throw new Error("产品维护资料仍未保存");
      }
    }
    if (categoryAttachmentDirtyRef.current) {
      if (usesStaffLogin()) {
        throw new Error("请先在品类附页模版中点击保存品类标准附页，或选择放弃更改。");
      }
      const saved = await saveCurrentCategoryAttachmentDraft();
      if (!saved) {
        throw new Error("品类附页模版仍未保存");
      }
    }
    if (maintenanceDraftDirtyRef.current || categoryAttachmentDirtyRef.current) {
      throw new Error("产品维护仍有内容未保存");
    }
  }

  function closeProductMaintenance() {
    void requestLeave(onClose).catch((caught) => {
      setStatus(caught instanceof Error ? caught.message : "产品维护无法关闭");
    });
  }

  async function refreshAttachmentCustomizations() {
    const result = await fetchProductAttachmentCustomizations({ apiBaseUrl, productId });
    setCustomizations(result.customizations);
    customizationsLoadedProductRef.current = productId;
    return result;
  }

  async function handleDeleteCustomization(customerKey: string) {
    const confirmed = await businessNotice.confirm({
      title: "删除客户专属附页默认？",
      summary: `确认删除客户 ${customerKey} 的客户专属附页默认？删除后该产品会回到通用/品类标准附页规则。`,
      groups: [
        { label: "客户", items: [customerKey] },
        { label: "删除后", items: ["该产品恢复通用或品类标准附页规则"] },
      ],
      confirmLabel: "删除专属默认",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    const revisionBeforeDelete = maintenanceEditRevisionRef.current;
    setDeletingCustomizationKey(customerKey);
    setStatus("正在删除客户专属附页默认");
    try {
      await runProductMaintenanceMutation(
        {
          pendingTitle: "正在删除客户专属附页默认",
          successTitle: "客户专属附页默认已删除",
          action: "product-attachment-customization.delete",
          objectType: "product",
          objectId: productId,
        },
        () => fetchProductAttachmentCustomizationDelete({ apiBaseUrl, productId, customerKey }),
      );
      await refreshAttachmentCustomizations();
      const detail = await refreshProductMaintenanceDetail({ apiBaseUrl, productId });
      maintenanceDetailRevisionRef.current += 1;
      setMaintenanceDetail(detail);
      if (maintenanceEditRevisionRef.current === revisionBeforeDelete) {
        const refreshedDraft = maintenancePayloadFromDetail(detail);
        maintenanceDraftRef.current = refreshedDraft;
        setMaintenanceDraft(refreshedDraft);
        maintenanceDraftDirtyRef.current = false;
      }
      onSaved(productId, detail);
      setCachedProductMaintenanceDetail(apiBaseUrl, productId, detail);
      setStatus("客户专属附页默认已删除，产品库筛选已刷新");
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "客户专属附页默认删除失败");
    } finally {
      setDeletingCustomizationKey(null);
    }
  }

  function updateBusinessDefaults(patch: Partial<ProductBusinessDefaultsPayload>) {
    maintenanceDraftDirtyRef.current = true;
    maintenanceEditRevisionRef.current += 1;
    const nextDraft = maintenanceDraftRef.current
        ? {
            ...maintenanceDraftRef.current,
            business_defaults: { ...maintenanceDraftRef.current.business_defaults, ...patch },
          }
        : maintenanceDraftRef.current;
    maintenanceDraftRef.current = nextDraft;
    setMaintenanceDraft(nextDraft);
  }

  function updateBusinessDimension(field: "outer_length" | "outer_width" | "outer_height", value: string) {
    const nextDefaults: Partial<ProductBusinessDefaultsPayload> = { ...(businessDefaults ?? {}), [field]: value };
    updateBusinessDefaults({
      [field]: value,
      ...computedOuterVolumePatch(nextDefaults),
    });
  }

  function updateAttachmentDefaults(patch: Partial<ProductAttachmentDefaultPayload>) {
    maintenanceDraftDirtyRef.current = true;
    maintenanceEditRevisionRef.current += 1;
    const nextDraft = maintenanceDraftRef.current
        ? {
            ...maintenanceDraftRef.current,
            attachment_defaults: pruneAttachmentDurableReferences({
              ...maintenanceDraftRef.current.attachment_defaults,
              ...patch,
            }),
          }
        : maintenanceDraftRef.current;
    maintenanceDraftRef.current = nextDraft;
    setMaintenanceDraft(nextDraft);
  }

  async function uploadAttachmentImageFiles(
    files: File[],
    kind: "product" | "packing" | "side-mark",
    owner: { objectType: "product" | "product_category"; objectId: string } = {
      objectType: "product",
      objectId: productId,
    },
  ): Promise<ConfirmedDurableFile[]> {
    if (!fileMutation.ensureWritable()) {
      return [];
    }
    if (!attachmentDefaults) {
      setStatus("请先选择产品");
      return [];
    }
    return Promise.all(
      files.map(async (file) => {
        const clientUploadId = newDurableUploadId("product-image");
        return uploadDurableFile({
          apiBaseUrl,
          actorId: "authenticated-operator",
          uploadKind: kind === "product" ? "product_image" : "contract_attachment_image",
          owner: {
            ...owner,
            role: kind === "product" ? "product_image" : kind === "packing" ? "packing_image" : "side_mark_image",
            linkKey: clientUploadId,
          },
          file,
          clientUploadId,
        });
      }),
    );
  }

  async function replaceProductImagePath(files: File[]) {
    if (!attachmentDefaults) {
      setStatus("请先选择产品");
      return;
    }
    setStatus("正在替换产品图片");
    try {
      const uploaded = await runProductMaintenanceMutation(
        {
          pendingTitle: "正在替换产品图片",
          successTitle: "产品图片已上传",
          action: "product-image.upload",
          objectType: "product",
          objectId: productId,
          requiresFiles: true,
        },
        () => uploadAttachmentImageFiles(files.slice(0, 1), "product"),
      );
      const uploadedPaths = uploaded.map((file) => file.logical_path);
      updateAttachmentDefaults({
        product_image_paths: uploadedPaths.slice(0, 1),
        durable_file_refs: mergeDurableFileReferences(
          (attachmentDefaults.durable_file_refs ?? []).filter(
            (reference) => !attachmentDefaults.product_image_paths.includes(reference.logical_path),
          ),
          uploaded.map(durableFileReference),
        ),
      });
      setStatus("产品图片已替换为单张主图，点击保存后刷新仍会使用这张图");
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "产品图片上传失败");
    }
  }

  async function addAttachmentImagePaths(
    field: "packing_image_paths" | "side_mark_image_path",
    files: File[],
    kind: "packing" | "side-mark",
  ) {
    if (!attachmentDefaults) {
      setStatus("请先选择产品");
      return;
    }
    setStatus("正在上传图片");
    try {
      const uploaded = await runProductMaintenanceMutation(
        {
          pendingTitle: "正在上传合同附页图片",
          successTitle: "合同附页图片已上传",
          action: "product-attachment-image.upload",
          objectType: "product",
          objectId: productId,
          requiresFiles: true,
        },
        () => uploadAttachmentImageFiles(files, kind),
      );
      const uploadedPaths = uploaded.map((file) => file.logical_path);
      const durableFileRefs = mergeDurableFileReferences(
        attachmentDefaults.durable_file_refs ?? [],
        uploaded.map(durableFileReference),
      );
      updateAttachmentDefaults(
        field === "packing_image_paths"
          ? {
              packing_image_paths: uniqueList([...(attachmentDefaults.packing_image_paths ?? []), ...uploadedPaths]),
              durable_file_refs: durableFileRefs,
            }
          : {
              side_mark_image_path: uploadedPaths[0] ?? null,
              durable_file_refs: mergeDurableFileReferences(
                (attachmentDefaults.durable_file_refs ?? []).filter(
                  (reference) => reference.logical_path !== attachmentDefaults.side_mark_image_path,
                ),
                uploaded.slice(0, 1).map(durableFileReference),
              ),
            },
      );
      setStatus("图片已添加到当前产品维护草稿，点击保存后长期生效");
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "图片上传失败");
    }
  }

  function removeAttachmentImagePath(
    field: "product_image_paths" | "packing_image_paths" | "side_mark_image_path",
    source: string,
  ) {
    if (!attachmentDefaults) {
      return;
    }
    if (field === "product_image_paths") {
      updateAttachmentDefaults({
        product_image_paths: removeBusinessImageSource(attachmentDefaults.product_image_paths ?? [], source, apiBaseUrl),
      });
    } else if (field === "packing_image_paths") {
      updateAttachmentDefaults({
        packing_image_paths: removeBusinessImageSource(attachmentDefaults.packing_image_paths ?? [], source, apiBaseUrl),
      });
    } else {
      updateAttachmentDefaults({ side_mark_image_path: null });
    }
    setStatus("图片已从当前产品维护草稿删除，点击保存后长期生效");
  }

  async function addCategoryAttachmentImages(
    field: "packing_image_paths" | "side_mark_image_path",
    files: File[],
  ) {
    if (!categoryAttachmentDraft) {
      return;
    }
    setStatus("正在上传品类附页图片");
    try {
      const uploaded = await runProductMaintenanceMutation(
        {
          pendingTitle: "正在上传品类附页图片",
          successTitle: "品类附页图片已上传",
          action: "product-category-attachment-image.upload",
          objectType: "product-category",
          objectId: categoryAttachmentDraft.category,
          requiresFiles: true,
        },
        () => uploadAttachmentImageFiles(
          field === "packing_image_paths" ? files : files.slice(0, 1),
          field === "packing_image_paths" ? "packing" : "side-mark",
          { objectType: "product_category", objectId: categoryAttachmentDraft.category },
        ),
      );
      const uploadedPaths = uploaded.map((file) => file.logical_path);
      categoryAttachmentDirtyRef.current = true;
      categoryAttachmentEditRevisionRef.current += 1;
      const currentDraft = categoryAttachmentDraftRef.current;
      const nextDraft = currentDraft
          ? pruneCategoryDurableReferences({
              ...currentDraft,
              durable_file_refs: mergeDurableFileReferences(
                (currentDraft.durable_file_refs ?? []).filter(
                  (reference) => field !== "side_mark_image_path" || reference.logical_path !== currentDraft.side_mark_image_path,
                ),
                uploaded.map(durableFileReference),
              ),
              ...(field === "packing_image_paths"
                ? { packing_image_paths: uniqueList([...(currentDraft.packing_image_paths ?? []), ...uploadedPaths]) }
                : { side_mark_image_path: uploadedPaths[0] ?? null }),
            })
          : currentDraft;
      categoryAttachmentDraftRef.current = nextDraft;
      setCategoryAttachmentDraft(nextDraft);
      setStatus("图片已加入品类附页模版，点击保存后生效");
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "品类附页图片上传失败");
    }
  }

  function removeCategoryAttachmentImage(
    field: "packing_image_paths" | "side_mark_image_path",
    source: string,
  ) {
    categoryAttachmentDirtyRef.current = true;
    categoryAttachmentEditRevisionRef.current += 1;
    const currentDraft = categoryAttachmentDraftRef.current;
    const nextDraft = currentDraft
        ? pruneCategoryDurableReferences({
            ...currentDraft,
            ...(field === "packing_image_paths"
              ? { packing_image_paths: removeBusinessImageSource(currentDraft.packing_image_paths, source, apiBaseUrl) }
              : { side_mark_image_path: null }),
          })
        : currentDraft;
    categoryAttachmentDraftRef.current = nextDraft;
    setCategoryAttachmentDraft(nextDraft);
  }

  const businessDefaults = maintenanceDraft?.business_defaults;
  const attachmentDefaults = maintenanceDraft?.attachment_defaults;
  const computedOuterVolume = businessDefaults ? computedOuterVolumeFromDefaults(businessDefaults) : null;
  const headerItemNo = maintenanceDraft?.item_no ?? maintenanceDetail?.product.item_no ?? initialProduct?.item_no ?? productId;
  const headerName = maintenanceDetail?.product.english_name ?? initialProduct?.display_name ?? headerItemNo;

  return (
    <BusinessDialog
      bodyClassName="productEditModal"
      closeOnBackdrop={false}
      description={headerName}
      headerAction={(
        <button aria-label="关闭产品维护" className="iconButton" type="button" onClick={closeProductMaintenance}>
          <X aria-hidden="true" size={16} />
        </button>
      )}
      footer={activeSection === "customizations" || activeSection === "category-attachment" ? null : (
          <>
            <button className="secondaryButton" disabled={storageMutation.blocked || savingMaintenance || loadingMaintenance || !maintenanceDraft || !maintenanceDetail} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={handleSaveDefaults}>
              {savingMaintenance ? "保存中" : "保存"}
            </button>
            {onOpenNext ? (
              <button className="primaryButton" disabled={storageMutation.blocked || savingMaintenance || loadingMaintenance || !maintenanceDraft || !maintenanceDetail} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={handleSaveAndNext}>
                保存并下一个
              </button>
            ) : null}
          </>
        )}
      size="wide"
      title={`${headerItemNo} 产品维护`}
      onCancel={closeProductMaintenance}
    >
        <div className="productMaintenanceTabs" role="tablist" aria-label="产品维护分区">
          {maintenanceSections.map((section) => (
            <button
              aria-selected={activeSection === section.id}
              className={activeSection === section.id ? "active" : ""}
              key={section.id}
              role="tab"
              type="button"
              onClick={() => {
                setActiveSection(section.id);
                if (section.id === "category-attachment") {
                  void ensureCategoryAttachmentTemplate();
                }
                if (section.id === "customizations") {
                  void ensureAttachmentCustomizations();
                }
              }}
            >
              {section.label}
            </button>
          ))}
        </div>

        {activeSection === "transaction" ? (
          <div className="productMaintenanceSection productTransactionSection">
            <div className="productTransactionTabs" role="tablist" aria-label="交易记录类型">
              <button
                aria-selected={transactionTab === "sales"}
                className={transactionTab === "sales" ? "active" : ""}
                role="tab"
                type="button"
                onClick={() => setTransactionTab("sales")}
              >
                销售记录（{transactionHistory?.sales.length ?? 0}）
              </button>
              <button
                aria-selected={transactionTab === "purchases"}
                className={transactionTab === "purchases" ? "active" : ""}
                role="tab"
                type="button"
                onClick={() => setTransactionTab("purchases")}
              >
                采购记录（{transactionHistory?.purchases.length ?? 0}）
              </button>
            </div>
            {loadingTransactions ? (
              <p className="productMaintenanceLoading">正在读取交易记录</p>
            ) : (
              <ProductTransactionTable
                rows={transactionTab === "sales" ? transactionHistory?.sales ?? [] : transactionHistory?.purchases ?? []}
                showFactory={transactionTab === "purchases"}
              />
            )}
          </div>
        ) : null}

        {!maintenanceDraft || !businessDefaults || !attachmentDefaults ? (
          <p className="productMaintenanceLoading">{loadingMaintenance ? "正在读取维护资料" : "维护资料未加载"}</p>
        ) : null}

        {businessDefaults && activeSection === "product" ? (
          <div className="productMaintenanceSection fieldGrid">
            <label>
              <span>货号</span>
              <input
                placeholder="复制产品后请补充货号"
                value={maintenanceDraft?.item_no ?? ""}
                onChange={(event) => {
                  maintenanceDraftDirtyRef.current = true;
                  maintenanceEditRevisionRef.current += 1;
                  const currentDraft = maintenanceDraftRef.current;
                  const nextDraft = currentDraft ? { ...currentDraft, item_no: event.target.value } : currentDraft;
                  maintenanceDraftRef.current = nextDraft;
                  setMaintenanceDraft(nextDraft);
                }}
              />
            </label>
            <label>
              <span>英文品名</span>
              <input value={businessDefaults.display_name ?? ""} onChange={(event) => updateBusinessDefaults({ display_name: event.target.value })} />
            </label>
            <label>
              <span>中文品名</span>
              <input value={businessDefaults.chinese_name ?? ""} onChange={(event) => updateBusinessDefaults({ chinese_name: event.target.value })} />
            </label>
            <label>
              <span>英文规格</span>
              <textarea rows={2}
                value={businessDefaults.english_specification ?? ""}
                onChange={(event) => updateBusinessDefaults({ english_specification: event.target.value })}
              />
            </label>
            <label>
              <span>中文规格</span>
              <textarea rows={2}
                value={businessDefaults.chinese_specification ?? ""}
                onChange={(event) => updateBusinessDefaults({ chinese_specification: event.target.value })}
              />
            </label>
            <label>
              <span>类别</span>
              <ProductCategoryOptions id="maintenance-categories" base={apiBaseUrl} />
              <input list="maintenance-categories" value={businessDefaults.category ?? ""} onChange={(event) => updateBusinessDefaults({ category: event.target.value })} />
            </label>
            <label>
              <span>物料/材质</span>
              <input value={businessDefaults.material ?? ""} onChange={(event) => updateBusinessDefaults({ material: event.target.value })} />
            </label>
            <label>
              <span>默认工厂</span>
              <input value={businessDefaults.default_factory ?? ""} onChange={(event) => updateBusinessDefaults({ default_factory: event.target.value })} />
            </label>
            <label>
              <span>采购币种</span>
              <input
                value={businessDefaults.purchase_currency ?? defaultPurchaseCurrency}
                onChange={(event) => updateBusinessDefaults({ purchase_currency: event.target.value })}
              />
            </label>
            <label>
              <span>默认采购价</span>
              <DisplayNumberInput
                tableKey="pi-line"
                fieldKey="purchaseUnitPrice"
                value={businessDefaults.default_purchase_unit_price ?? ""}
                onValueChange={(value) => updateBusinessDefaults({ default_purchase_unit_price: value })}
              />
            </label>
            <label>
              <span>单位</span>
              <input value={businessDefaults.purchase_unit ?? ""} onChange={(event) => updateBusinessDefaults({ purchase_unit: event.target.value })} />
            </label>
            <label>
              <span>英文单位</span>
              <input value={businessDefaults.english_unit ?? ""} onChange={(event) => updateBusinessDefaults({ english_unit: event.target.value })} />
            </label>
            <label>
              <span>默认报价</span>
              <DisplayNumberInput
                tableKey="pi-line"
                fieldKey="unitPrice"
                value={businessDefaults.default_quote_unit_price ?? ""}
                onValueChange={(value) => updateBusinessDefaults({ default_quote_unit_price: value })}
              />
            </label>
            <label className="wideField">
              <span>MOQ/备注</span>
              <textarea value={businessDefaults.moq_remark ?? ""} onChange={(event) => updateBusinessDefaults({ moq_remark: event.target.value })} />
            </label>
            <label>
              <span>中文包装</span>
              <textarea rows={2} value={businessDefaults.chinese_packing ?? ""} onChange={(event) => updateBusinessDefaults({ chinese_packing: event.target.value })} />
            </label>
            <label className="wideField">
              <span>英文包装</span>
              <textarea rows={2} value={businessDefaults.english_packing ?? ""} onChange={(event) => updateBusinessDefaults({ english_packing: event.target.value })} />
            </label>
            <label>
              <span>外箱装量</span>
              <input value={businessDefaults.outer_capacity ?? ""} onChange={(event) => updateBusinessDefaults({ outer_capacity: event.target.value })} />
            </label>
            <label>
              <span>长(cm)</span>
              <input value={businessDefaults.outer_length ?? ""} onChange={(event) => updateBusinessDimension("outer_length", event.target.value)} />
            </label>
            <label>
              <span>宽(cm)</span>
              <input value={businessDefaults.outer_width ?? ""} onChange={(event) => updateBusinessDimension("outer_width", event.target.value)} />
            </label>
            <label>
              <span>高(cm)</span>
              <input value={businessDefaults.outer_height ?? ""} onChange={(event) => updateBusinessDimension("outer_height", event.target.value)} />
            </label>
            <label>
              <span>单箱体积</span>
              <DisplayNumberInput
                tableKey="pi-line"
                fieldKey="outerVolume"
                readOnly={Boolean(computedOuterVolume)}
                title={computedOuterVolume ? "根据长、宽、高自动计算，单位为立方米" : "没有完整长宽高时可手动维护"}
                value={computedOuterVolume ?? businessDefaults.outer_volume ?? ""}
                onValueChange={(value) => updateBusinessDefaults({ outer_volume: value })}
              />
            </label>
            <label>
              <span>单箱毛重</span>
              <DisplayNumberInput
                tableKey="pi-line"
                fieldKey="outerGrossWeight"
                value={businessDefaults.outer_gross_weight ?? ""}
                onValueChange={(value) => updateBusinessDefaults({ outer_gross_weight: value })}
              />
            </label>
            <label>
              <span>单箱净重</span>
              <DisplayNumberInput
                tableKey="pi-line"
                fieldKey="outerNetWeight"
                value={businessDefaults.outer_net_weight ?? ""}
                onValueChange={(value) => updateBusinessDefaults({ outer_net_weight: value })}
              />
            </label>
          </div>
        ) : null}

        {attachmentDefaults && maintenanceDetail && activeSection === "attachment" ? (
          <div className="productMaintenanceSection productMaintenanceAttachmentGrid">
            <ProductAttachmentInheritanceEditor
              apiBaseUrl={apiBaseUrl}
              detail={maintenanceDetail}
              largeImageEffective={Boolean(
                businessDefaults?.pi_large_image_override ?? maintenanceDetail.pi_large_image_effective,
              )}
              largeImageOverride={businessDefaults?.pi_large_image_override ?? maintenanceDetail.pi_large_image_override}
              productName={headerName}
              value={attachmentDefaults}
              onAddSharedImages={(field, files) =>
                addAttachmentImagePaths(
                  field,
                  files,
                  field === "packing_image_paths" ? "packing" : "side-mark",
                )
              }
              onChange={(value) => updateAttachmentDefaults(value)}
              onRemoveProductImage={(source) => removeAttachmentImagePath("product_image_paths", source)}
              onRemoveSharedImage={removeAttachmentImagePath}
              onReplaceProductImage={replaceProductImagePath}
              onToggleLargeImage={handleToggleLargeImage}
            />
          </div>
        ) : null}

        {activeSection === "category-attachment" ? (
          <div className="productMaintenanceSection">
            <ProductCategoryAttachmentTemplatePanel
              apiBaseUrl={apiBaseUrl}
              category={String(businessDefaults?.category ?? "").trim()}
              saving={savingCategoryAttachment || loadingCategoryAttachment}
              value={loadingCategoryAttachment ? null : categoryAttachmentDraft}
              onAddImages={addCategoryAttachmentImages}
              onChange={(value) => {
                categoryAttachmentDirtyRef.current = true;
                categoryAttachmentEditRevisionRef.current += 1;
                categoryAttachmentDraftRef.current = value;
                setCategoryAttachmentDraft(value);
              }}
              onRemoveImage={removeCategoryAttachmentImage}
              onSave={handleSaveCategoryAttachmentTemplate}
            />
          </div>
        ) : null}

        {activeSection === "customizations" ? (
          <div className="productMaintenanceSection">
            <p className="productMaintenanceMeta">客户专属附页默认只影响指定客户；删除后不影响历史单据和通用默认。</p>
            {loadingCustomizations ? (
              <p className="productMaintenanceLoading">正在读取客户专属附页默认</p>
            ) : customizations.length ? (
              <div className="denseBusinessTableWrap productCustomizationWrap">
                <table className="denseBusinessTable productCustomizationTable" aria-label="客户专属附页默认">
                  <thead>
                    <tr>
                      <th>客户</th>
                      <th>定制字段</th>
                      <th>最后保存时间</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {customizations.map((customization) => (
                      <tr key={customization.customer_key}>
                        <td>{customization.customer_key}</td>
                        <td>{customization.customized_fields.join("、") || "未记录字段"}</td>
                        <td>{customization.updated_at || "-"}</td>
                        <td>
                          <button
                            className="secondaryButton dangerButton"
                            disabled={deletingCustomizationKey === customization.customer_key}
                            type="button"
                            onClick={() => void handleDeleteCustomization(customization.customer_key)}
                          >
                            {deletingCustomizationKey === customization.customer_key ? "删除中" : "删除"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="emptyLine">暂无客户专属附页默认</p>
            )}
          </div>
        ) : null}

    </BusinessDialog>
  );
}

function businessDefaultsFromProduct(product: ProductCatalogEntry): ProductBusinessDefaultsPayload {
  return {
    display_name: product.display_name ?? "",
    english_specification: product.english_specification ?? "",
    chinese_name: product.chinese_name ?? "",
    chinese_specification: product.chinese_specification ?? product.display_specification ?? "",
    chinese_packing: product.chinese_packing ?? product.packing ?? "",
    category: product.category ?? "",
    default_factory: product.default_factory ?? "",
    default_purchase_unit_price: product.default_purchase_unit_price ?? "",
    purchase_unit: product.purchase_unit ?? "",
    english_unit: product.english_unit ?? "",
    purchase_currency: product.purchase_currency ?? defaultPurchaseCurrency,
    default_quote_unit_price: product.default_quote_unit_price ?? "",
    english_packing: product.english_packing ?? "",
    english_packing_confirmed: true,
    moq_remark: product.moq_remark ?? "",
    outer_capacity: product.outer_capacity ?? "",
    outer_length: product.outer_length ?? "",
    outer_width: product.outer_width ?? "",
    outer_height: product.outer_height ?? "",
    outer_volume: product.outer_volume ?? "",
    outer_gross_weight: product.outer_gross_weight ?? "",
    outer_net_weight: product.outer_net_weight ?? "",
  };
}

function computedOuterVolumeFromDefaults(defaults: Partial<ProductBusinessDefaultsPayload>): string | null {
  const dimensions = [defaults.outer_length, defaults.outer_width, defaults.outer_height].map((value) => String(value ?? "").trim());
  if (dimensions.some((value) => !value)) {
    return null;
  }
  return volumeFromDimensionsText(dimensions.join("*"))?.outerVolume ?? null;
}

function computedOuterVolumePatch(defaults: Partial<ProductBusinessDefaultsPayload>): Partial<ProductBusinessDefaultsPayload> {
  const outerVolume = computedOuterVolumeFromDefaults(defaults);
  return outerVolume ? { outer_volume: outerVolume } : {};
}

function maintenancePayloadWithComputedVolume(payload: ProductMaintenancePayload): ProductMaintenancePayload {
  const outerVolume = computedOuterVolumeFromDefaults(payload.business_defaults);
  if (!outerVolume) {
    return payload;
  }
  return {
    ...payload,
    business_defaults: {
      ...payload.business_defaults,
      outer_volume: outerVolume,
    },
  };
}

function maintenancePayloadFromProduct(product: ProductCatalogEntry): ProductMaintenancePayload {
  return {
    item_no: product.item_no ?? "",
    business_defaults: businessDefaultsFromProduct(product),
    attachment_defaults: {
      customer_key: null,
      override_fields: [],
      delivery_place: "",
      color_quantity_note: "",
      show_color_quantity_note: true,
      product_image_paths: product.photos ?? [],
      packing_text: "",
      packing_image_paths: [],
      quality_text: "",
      product_requirements: [],
      other_requirements: [],
      mark_image_path: product.attachment_default_mark_image_path ?? "",
      side_mark_image_path: "",
      side_mark_text: product.attachment_default_side_mark_text ?? "",
    },
    review: {
      maintenance_status: product.maintenance_status === "approved" ? "approved" : "draft",
      maintenance_note: product.maintenance_note ?? "",
      maintenance_reviewed_by_account_id: "",
    },
  };
}

function maintenancePayloadFromDetail(detail: ProductMaintenanceDetail): ProductMaintenancePayload {
  const {
    display_specification: _legacySpecification,
    packing: _legacyPacking,
    ...canonicalDefaults
  } = detail.business_defaults;
  return {
    item_no: detail.product.item_no ?? "",
    business_defaults: {
      ...canonicalDefaults,
      chinese_specification: canonicalDefaults.chinese_specification ?? _legacySpecification ?? "",
      chinese_packing: canonicalDefaults.chinese_packing ?? _legacyPacking ?? "",
    },
    attachment_defaults: detail.attachment_defaults,
    review: {
      maintenance_status: detail.review.maintenance_status === "approved" ? "approved" : "draft",
      maintenance_note: detail.review.maintenance_note ?? "",
      maintenance_reviewed_by_account_id: detail.review.maintenance_reviewed_by_account_id ?? "",
    },
  };
}

function detailWithCategoryTemplate(
  detail: ProductMaintenanceDetail,
  template: ProductCategoryAttachmentDefaultPayload,
): ProductMaintenanceDetail {
  if (!template.updated_at) {
    return { ...detail, category_attachment_default: template };
  }
  const overrides = new Set(detail.attachment_defaults.override_fields ?? []);
  const effective = { ...detail.effective_attachment_defaults };
  const sources = { ...detail.attachment_field_sources };
  for (const field of productAttachmentSharedFields) {
    if (overrides.has(field)) {
      continue;
    }
    effective[field] = template[field];
    sources[field] = {
      source: "category",
      source_id: template.category,
      source_updated_at: template.updated_at,
    };
  }
  return {
    ...detail,
    category_attachment_default: template,
    effective_attachment_defaults: effective,
    attachment_field_sources: sources,
  };
}

function mergeDurableFileReferences(
  current: DurableFileReference[],
  additions: DurableFileReference[],
): DurableFileReference[] {
  return Array.from(
    new Map([...current, ...additions].map((reference) => [reference.version_id, reference])).values(),
  );
}

function pruneAttachmentDurableReferences(
  payload: ProductAttachmentDefaultPayload,
): ProductAttachmentDefaultPayload {
  const activePaths = new Set([
    ...payload.product_image_paths,
    ...payload.packing_image_paths,
    payload.side_mark_image_path ?? "",
  ].filter(Boolean));
  return {
    ...payload,
    durable_file_refs: (payload.durable_file_refs ?? []).filter(
      (reference) => activePaths.has(reference.logical_path),
    ),
  };
}

function pruneCategoryDurableReferences(
  payload: ProductCategoryAttachmentDefaultPayload,
): ProductCategoryAttachmentDefaultPayload {
  const activePaths = new Set([
    ...payload.packing_image_paths,
    payload.side_mark_image_path ?? "",
  ].filter(Boolean));
  return {
    ...payload,
    durable_file_refs: (payload.durable_file_refs ?? []).filter(
      (reference) => activePaths.has(reference.logical_path),
    ),
  };
}

function newDurableUploadId(prefix: string): string {
  return `${prefix}-${crypto.randomUUID()}`;
}

function uniqueList(values: string[]): string[] {
  return Array.from(new Set(values.filter(Boolean)));
}

function ProductTransactionTable({ rows, showFactory }: { rows: ProductTransactionRow[]; showFactory: boolean }) {
  if (!rows.length) {
    return <p className="emptyLine">暂无记录</p>;
  }
  return (
    <div className="denseBusinessTableWrap productTransactionWrap">
      <table className="denseBusinessTable productTransactionTable" aria-label="交易记录">
        <thead>
          <tr>
            <th>ORDER NO</th>
            {showFactory ? <th>工厂名字</th> : null}
            <th>单价</th>
            <th>采购单价</th>
            <th>单位</th>
            <th>规格</th>
            <th>英文包装</th>
            <th>数量</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${row.order_no}-${row.factory}-${index}`}>
              <td>{row.order_no || "-"}</td>
              {showFactory ? <td>{row.factory || "-"}</td> : null}
              <td>{row.unit_price || "-"}</td>
              <td>{row.purchase_unit_price || "-"}</td>
              <td>{row.unit || "-"}</td>
              <td>{row.specification || "-"}</td>
              <td>{row.english_packing || "-"}</td>
              <td>{row.order_quantity || "-"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
