"use client";

import { GraphicShareDialog } from "@/components/GraphicShareDialog";
import { staffCan, usesStaffLogin } from "@/lib/auth";

import { ChangeEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Settings, X } from "lucide-react";

import {
  BusinessDialog,
  StorageAwareImage,
  useBusinessLeaveParticipant,
  useBusinessLeaveProtection,
  useBusinessNotice,
  useFileMutationGuard,
} from "@/components/page";
import { normalizeBusinessImageSource } from "@/lib/businessImageSources";
import { durableFileReference, uploadDurableFile } from "@/lib/durableFileUpload";
import {
  ContractGraphicAsset,
  ContractGraphicAssetType,
  fetchContractGraphicAssetDelete,
  fetchContractGraphicAssetUpsert,
  fetchContractGraphicAssets,
  fetchProductCatalog,
  fetchProductCatalogCategories,
  graphicAssetProductBindingCount,
} from "@/lib/products";

const assetTypes: ContractGraphicAssetType[] = ["产品图", "商标图", "标签图", "纸盒图", "其它图"];
const graphicAssetCategoryOptionsId = "graphicAssetCategoryOptions";

type GraphicAssetDraft = {
  referenceName: string;
  displayName: string;
  assetType: ContractGraphicAssetType;
  categories: string;
  productIds: string;
  itemNos: string;
  customerKeys: string;
  notes: string;
  file: File | null;
};

type GraphicAssetModalMode = "edit" | "upload";
type MultiBindingDraftField = "categories" | "itemNos" | "customerKeys";

type GraphicAssetProductOption = {
  productId: string;
  itemNo: string;
  label: string;
  detail: string;
};

type MultiBindingOption = {
  value: string;
  label: string;
  detail?: string;
};

const emptyDraft: GraphicAssetDraft = {
  referenceName: "",
  displayName: "",
  assetType: "其它图",
  categories: "待分类",
  productIds: "",
  itemNos: "",
  customerKeys: "",
  notes: "",
  file: null,
};

export function ContractGraphicAssetSettingsConsole({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [selected, setSelected] = useState<string[]>([]);
  const [sharing, setSharing] = useState<string[]>([]);
  const canShare = usesStaffLogin() && staffCan("contract.write") && staffCan("contract.read");
  const [assets, setAssets] = useState<ContractGraphicAsset[]>([]);
  const [productCategoryOptions, setProductCategoryOptions] = useState<string[]>([]);
  const [productOptions, setProductOptions] = useState<GraphicAssetProductOption[]>([]);
  const [bindingSearchValues, setBindingSearchValues] = useState<Record<MultiBindingDraftField, string>>({
    categories: "",
    itemNos: "",
    customerKeys: "",
  });
  const [draft, setDraft] = useState<GraphicAssetDraft>(emptyDraft);
  const [modalMode, setModalMode] = useState<GraphicAssetModalMode | null>(null);
  const [editingAsset, setEditingAsset] = useState<ContractGraphicAsset | null>(null);
  const [assetQuery, setAssetQuery] = useState("");
  const [assetTypeFilter, setAssetTypeFilter] = useState<ContractGraphicAssetType | "">("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const businessNotice = useBusinessNotice({ status, error });
  const storageMutation = useFileMutationGuard();
  const graphicAssetDraftBaselineRef = useRef(graphicAssetDraftSignature(emptyDraft));
  const graphicAssetDraftRef = useRef(draft);
  const graphicAssetSavingRef = useRef(false);
  const activeGraphicAssetSaveRef = useRef<Promise<boolean> | null>(null);
  const { requestLeave } = useBusinessLeaveProtection();
  graphicAssetDraftRef.current = draft;

  useBusinessLeaveParticipant(modalMode ? {
    id: `graphic-asset:${editingAsset?.asset_id ?? "new"}`,
    label: `图形资产 ${draft.referenceName || "新上传"}`,
    isDirty: () => graphicAssetDraftSignature(graphicAssetDraftRef.current) !== graphicAssetDraftBaselineRef.current,
    isSaving: () => graphicAssetSavingRef.current,
    save: async () => {
      const saved = await persistGraphicAssetDraft(false);
      if (!saved) {
        throw new Error("图形资产仍未保存");
      }
    },
  } : null);

  function runGraphicAssetMutation<T>(input: {
    pendingTitle: string;
    successTitle: string;
    action: string;
    objectType: string;
    objectId?: string;
  }, request: () => Promise<T>): Promise<T> {
    if (!storageMutation.ensureWritable()) {
      return Promise.reject(new Error(storageMutation.reason || "系统当前为只读模式"));
    }
    return businessNotice.run({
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
  }

  const categoryOptions = useMemo(() => {
    return Array.from(new Set([...assets.flatMap((asset) => asset.categories), ...productCategoryOptions]))
      .filter(Boolean)
      .sort((left, right) => left.localeCompare(right, "zh-Hans-CN"));
  }, [assets, productCategoryOptions]);

  const categoryBindingOptions = useMemo<MultiBindingOption[]>(() => {
    return categoryOptions.map((category) => ({ value: category, label: category }));
  }, [categoryOptions]);

  const itemNoBindingOptions = useMemo<MultiBindingOption[]>(() => {
    return productOptions.map((product) => ({
      value: product.itemNo || product.productId,
      label: product.label,
      detail: product.detail,
    }));
  }, [productOptions]);

  const customerKeyBindingOptions = useMemo<MultiBindingOption[]>(() => {
    return Array.from(new Set(assets.flatMap((asset) => asset.customer_keys)))
      .filter(Boolean)
      .sort((left, right) => left.localeCompare(right, "zh-Hans-CN"))
      .map((customerKey) => ({ value: customerKey, label: customerKey }));
  }, [assets]);

  const visibleAssets = useMemo(() => {
    const query = assetQuery.trim().toLowerCase();
    return assets.filter((asset) => {
      if (assetTypeFilter && asset.asset_type !== assetTypeFilter) {
        return false;
      }
      if (categoryFilter && !asset.categories.includes(categoryFilter)) {
        return false;
      }
      if (!query) {
        return true;
      }
      return graphicAssetSearchText(asset).toLowerCase().includes(query);
    });
  }, [assetQuery, assetTypeFilter, assets, categoryFilter]);

  useEffect(() => { setSelected([]); }, [assetQuery, assetTypeFilter, categoryFilter, assets]);
  const selectedIds = visibleAssets.filter(asset => asset.share_count != null &&
    !asset.shared_read_only && selected.includes(asset.asset_id)).map(asset => asset.asset_id);

  useEffect(() => {
    void loadAssets();
    void loadProductCategoryOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl]);

  useEffect(() => {
    const query = lastBusinessListToken(bindingSearchValues.itemNos).trim();
    if (!query) {
      setProductOptions([]);
      return;
    }
    let cancelled = false;
    void loadProductBindingOptions(query, (options) => {
      if (!cancelled) {
        setProductOptions(options);
      }
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBaseUrl, bindingSearchValues.itemNos]);

  async function loadAssets() {
    setError(null);
    setBusy(true);
    try {
      const result = await fetchContractGraphicAssets({ apiBaseUrl });
      setAssets(result.assets);
      setStatus("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图形资产读取失败");
      setStatus("图形资产读取失败");
    } finally {
      setBusy(false);
    }
  }

  async function loadProductCategoryOptions() {
    try {
      const result = await fetchProductCatalogCategories({ apiBaseUrl });
      setProductCategoryOptions(result.categories);
    } catch {
      setProductCategoryOptions([]);
    }
  }

  async function loadProductBindingOptions(query: string, applyOptions: (options: GraphicAssetProductOption[]) => void) {
    try {
      const result = await fetchProductCatalog({
        apiBaseUrl,
        query,
        limit: 100,
        offset: 0,
      });
      applyOptions(result.products.map(toGraphicAssetProductOption).filter((product): product is GraphicAssetProductOption => product !== null));
    } catch {
      applyOptions([]);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await persistGraphicAssetDraft(true);
  }

  function persistGraphicAssetDraft(closeAfterSave: boolean): Promise<boolean> {
    if (activeGraphicAssetSaveRef.current) {
      return activeGraphicAssetSaveRef.current;
    }
    const operation = persistGraphicAssetDraftNow(closeAfterSave);
    activeGraphicAssetSaveRef.current = operation;
    void operation.then(
      () => { activeGraphicAssetSaveRef.current = null; },
      () => { activeGraphicAssetSaveRef.current = null; },
    );
    return operation;
  }

  async function persistGraphicAssetDraftNow(closeAfterSave: boolean): Promise<boolean> {
    const draftToSave = graphicAssetDraftRef.current;
    const draftToSaveSignature = graphicAssetDraftSignature(draftToSave);
    if (!draftToSave.referenceName.trim() || !draftToSave.categories.trim() || (modalMode === "upload" && !draftToSave.file)) {
      setError("请填写引用名和品类；新上传还需要选择图片文件");
      return false;
    }
    graphicAssetSavingRef.current = true;
    setError(null);
    setBusy(true);
    try {
      await runGraphicAssetMutation(
        {
          pendingTitle: "正在保存图形资产",
          successTitle: "图形资产已保存",
          action: "graphic-asset.save",
          objectType: "contract-graphic-asset",
          objectId: editingAsset?.asset_id ?? (draftToSave.referenceName.trim() || undefined),
        },
        async () => {
          const ownerId = editingAsset?.asset_id ?? draftToSave.referenceName.trim();
          const clientUploadId = `contract-graphic-${crypto.randomUUID()}`;
          const uploaded = draftToSave.file
            ? await uploadDurableFile({
                apiBaseUrl,
                actorId: "authenticated-operator",
                uploadKind: "contract_graphic",
                owner: {
                  objectType: "contract_graphic_asset",
                  objectId: ownerId,
                  role: "original",
                  linkKey: clientUploadId,
                },
                file: draftToSave.file,
                clientUploadId,
              })
            : null;
          return fetchContractGraphicAssetUpsert({
            apiBaseUrl,
            payload: {
              asset_id: editingAsset?.asset_id ?? null,
              reference_name: draftToSave.referenceName,
              display_name: draftToSave.displayName || draftToSave.referenceName,
              asset_type: draftToSave.assetType,
              categories: splitBusinessList(draftToSave.categories),
              product_ids: splitBusinessList(draftToSave.productIds),
              item_nos: splitBusinessList(draftToSave.itemNos),
              customer_keys: splitBusinessList(draftToSave.customerKeys),
              notes: draftToSave.notes,
              is_active: true,
              durable_file_ref: uploaded ? durableFileReference(uploaded) : null,
            },
          });
        },
      );
      const savedDraft = { ...draftToSave, file: null };
      const currentDraft = graphicAssetDraftRef.current;
      const currentDraftSignature = graphicAssetDraftSignature(currentDraft);
      const reconciledDraft = currentDraftSignature === draftToSaveSignature
        ? savedDraft
        : {
            ...currentDraft,
            file: currentDraft.file === draftToSave.file ? null : currentDraft.file,
          };
      graphicAssetDraftBaselineRef.current = graphicAssetDraftSignature(savedDraft);
      graphicAssetDraftRef.current = reconciledDraft;
      setDraft(reconciledDraft);
      if (closeAfterSave && currentDraftSignature === draftToSaveSignature) {
        closeModalNow();
      }
      setStatus(
        closeAfterSave && currentDraftSignature !== draftToSaveSignature
          ? "图形资产已保存；保存期间的新修改仍保留，请再次保存"
          : "图形资产已保存；同名引用会生成新版本",
      );
      await loadAssets();
      return true;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图形资产保存失败");
      setStatus("图形资产保存失败");
      return false;
    } finally {
      graphicAssetSavingRef.current = false;
      setBusy(false);
    }
  }

  async function handleDeleteAsset() {
    if (!editingAsset) {
      return;
    }
    const confirmed = await businessNotice.confirm({
      title: "删除图形引用？",
      summary: `确定删除 /${editingAsset.reference_name} 吗？删除后候选图库不再显示，历史文件引用不受影响。`,
      groups: [
        { label: "引用", items: [`/${editingAsset.reference_name}`] },
        { label: "保留内容", items: ["历史文件中的既有引用不受影响"] },
      ],
      confirmLabel: "删除引用",
      tone: "danger",
    });
    if (!confirmed) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await runGraphicAssetMutation(
        {
          pendingTitle: "正在删除图形资产",
          successTitle: "图形资产已删除",
          action: "graphic-asset.delete",
          objectType: "contract-graphic-asset",
          objectId: editingAsset.asset_id,
        },
        () => fetchContractGraphicAssetDelete({
          apiBaseUrl,
          assetId: editingAsset.asset_id,
        }),
      );
      closeModalNow();
      setStatus("图形资产已删除，历史文件引用不受影响");
      await loadAssets();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "图形资产删除失败");
      setStatus("图形资产删除失败");
    } finally {
      setBusy(false);
    }
  }

  function updateDraft(patch: Partial<GraphicAssetDraft>) {
    setDraft((current) => ({ ...current, ...patch }));
  }

  function toggleDraftListValue(field: MultiBindingDraftField, value: string, checked: boolean) {
    setDraft((current) => ({
      ...current,
      [field]: joinBusinessList(toggleBusinessListValue(current[field], value, checked)),
    }));
    setBindingSearchValues((current) => ({ ...current, [field]: "" }));
  }

  function toggleProductBinding(option: GraphicAssetProductOption, checked: boolean) {
    setDraft((current) => ({
      ...current,
      itemNos: option.itemNo ? joinBusinessList(toggleBusinessListValue(current.itemNos, option.itemNo, checked)) : current.itemNos,
      productIds: option.productId ? joinBusinessList(toggleBusinessListValue(current.productIds, option.productId, checked)) : current.productIds,
    }));
    setBindingSearchValues((current) => ({ ...current, itemNos: "" }));
  }

  function updateBindingSearchValue(field: MultiBindingDraftField, value: string) {
    setBindingSearchValues((current) => ({ ...current, [field]: value }));
  }

  function addManualBindingValues(field: MultiBindingDraftField) {
    const manualValues = splitBusinessList(bindingSearchValues[field]);
    if (!manualValues.length) {
      return;
    }
    setDraft((current) => ({
      ...current,
      [field]: joinBusinessList([...splitBusinessList(current[field]), ...manualValues]),
    }));
    setBindingSearchValues((current) => ({ ...current, [field]: "" }));
  }

  function openUploadDialog() {
    const nextDraft = { ...emptyDraft };
    setDraft(nextDraft);
    graphicAssetDraftRef.current = nextDraft;
    graphicAssetDraftBaselineRef.current = graphicAssetDraftSignature(nextDraft);
    setBindingSearchValues({ categories: "", itemNos: "", customerKeys: "" });
    setEditingAsset(null);
    setError(null);
    setModalMode("upload");
  }

  function editAsset(asset: ContractGraphicAsset) {
    const nextDraft: GraphicAssetDraft = {
      referenceName: asset.reference_name,
      displayName: asset.display_name,
      assetType: asset.asset_type,
      categories: asset.categories.join("/"),
      productIds: asset.product_ids.join("/"),
      itemNos: asset.item_nos.join("/"),
      customerKeys: asset.customer_keys.join("/"),
      notes: asset.notes ?? "",
      file: null,
    };
    setDraft(nextDraft);
    graphicAssetDraftRef.current = nextDraft;
    graphicAssetDraftBaselineRef.current = graphicAssetDraftSignature(nextDraft);
    setEditingAsset(asset);
    setBindingSearchValues({ categories: "", itemNos: "", customerKeys: "" });
    setError(null);
    setModalMode("edit");
    setStatus(`编辑 /${asset.reference_name}`);
  }

  function closeModal() {
    void requestLeave(closeModalNow).catch((caught) => {
      setError(caught instanceof Error ? caught.message : "图形资产维护无法关闭");
    });
  }

  function closeModalNow() {
    setDraft(emptyDraft);
    graphicAssetDraftRef.current = emptyDraft;
    graphicAssetDraftBaselineRef.current = graphicAssetDraftSignature(emptyDraft);
    setBindingSearchValues({ categories: "", itemNos: "", customerKeys: "" });
    setEditingAsset(null);
    setModalMode(null);
  }

  const saveDisabled = storageMutation.blocked || busy || !draft.referenceName.trim() || !draft.categories.trim() || (modalMode === "upload" && !draft.file);

  return (
    <section className="businessPanel settingsPanelBody" aria-label="图形资产维护">
      <div className="graphicAssetToolbar" aria-label="图形资产筛选">
        <input value={assetQuery} onChange={(event) => setAssetQuery(event.target.value)} placeholder="搜索文件名、引用名、品类、货号、客户" />
        <select value={assetTypeFilter} onChange={(event) => setAssetTypeFilter(event.target.value as ContractGraphicAssetType | "")}>
          <option value="">全部类型</option>
          {assetTypes.map((assetType) => (
            <option key={assetType} value={assetType}>{assetType}</option>
          ))}
        </select>
        <select value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)}>
          <option value="">全部品类</option>
          {categoryOptions.map((category) => (
            <option key={category} value={category}>{category}</option>
          ))}
        </select>
        <button className="secondaryButton denseTableButton" disabled={busy} type="button" onClick={() => void loadAssets()}>
          读取
        </button>
        <button
          className="denseTableButton"
          disabled={busy || storageMutation.blocked}
          title={storageMutation.blocked ? storageMutation.reason : "上传图形"}
          type="button"
          onClick={openUploadDialog}
        >
          上传图形
        </button>
        <span>{visibleAssets.length}/{assets.length} 张</span>
        {canShare && assets.some(asset => asset.share_count != null && !asset.shared_read_only) &&
          <button type="button" className="primaryButton graphicShareAction" disabled={busy || !selectedIds.length}
            onClick={() => setSharing(selectedIds)}>修改共享（已选 {selectedIds.length} 张）</button>}
      </div>
      {sharing.length > 0 && <GraphicShareDialog ids={sharing} base={apiBaseUrl}
        close={() => setSharing([])} refresh={loadAssets} />}
      <div className="graphicAssetGallery" aria-label="图形资产图库">
        {visibleAssets.map((asset) => {
          const previewUrl = normalizeBusinessImageSource(asset.active_version?.preview_storage_path ?? "", apiBaseUrl);
          return (
            <article className="graphicAssetCard" key={asset.asset_id}>
              {canShare && !asset.shared_read_only && asset.share_count != null &&
                <div className="graphicShareControl" data-shared={asset.share_count > 0}>
                  <label>
                    <input type="checkbox" aria-label={`选择图形 ${asset.reference_name}，已共享 ${asset.share_count} 人`}
                      checked={selectedIds.includes(asset.asset_id)}
                      disabled={selectedIds.length >= 500 && !selectedIds.includes(asset.asset_id)}
                      onChange={() => setSelected(ids => ids.includes(asset.asset_id)
                        ? ids.filter(id => id !== asset.asset_id) : [...ids, asset.asset_id])} />
                    {asset.share_count > 0 && <span>{asset.share_count} 人</span>}
                  </label>
                </div>}
              {!asset.shared_read_only && <button
                aria-label={`维护图形资产 ${asset.reference_name}`}
                className="iconButton graphicAssetCardAction"
                title="维护图形资产"
                type="button"
                onClick={() => editAsset(asset)}
              >
                <Settings aria-hidden="true" size={16} />
              </button>}
              <div className="graphicAssetThumb">
                {previewUrl ? <StorageAwareImage alt={asset.display_name} src={previewUrl} /> : <span>无预览</span>}
              </div>
              <div className="graphicAssetCardBody">
                <strong title={asset.display_name}>{asset.display_name}</strong>
                <code>/{asset.reference_name}</code>
                <div className="graphicAssetBadges">
                  <span>{asset.asset_type}</span>
                  <span>{asset.categories.join("/") || "未分品类"}</span>
                  <span>{asset.conversion_status === "placeholder" ? "占位预览" : "可预览"}</span>
                </div>
                {asset.shared_read_only ? <span>共享给我 · 只读</span> : <>
                  <p>{graphicAssetBindingSummary(asset)}</p>
                </>}
              </div>
            </article>
          );
        })}
        {!visibleAssets.length ? <div className="graphicAssetEmpty">暂无匹配图片资产</div> : null}
      </div>
      <datalist id={graphicAssetCategoryOptionsId}>
        {categoryOptions.map((category) => (
          <option key={category} value={category} />
        ))}
      </datalist>
      {modalMode ? (
        <BusinessDialog
          closeOnBackdrop={false}
          description="品类必填，可输入后从建议中选择，也可以保留新输入值。"
          headerAction={(
            <button aria-label="关闭图形资产维护" className="iconButton" type="button" onClick={closeModal}>
              <X aria-hidden="true" size={16} />
            </button>
          )}
          size="large"
          title={modalMode === "upload" ? "上传图形" : `维护 /${editingAsset?.reference_name ?? draft.referenceName}`}
          onCancel={closeModal}
        >
          <form className="graphicAssetModal" onSubmit={handleSubmit}>
            <div className="fieldGrid graphicAssetModalGrid">
              <label>
                <span>引用名</span>
                <input
                  readOnly={modalMode === "edit"}
                  value={draft.referenceName}
                  onChange={(event) => updateDraft({ referenceName: event.target.value })}
                  placeholder="例如：包装图A"
                />
                {modalMode === "edit" ? <small className="fieldHint">引用名用于合同附页 /命令，维护已有图片时不改。</small> : null}
              </label>
              <label>
                <span>显示名</span>
                <input value={draft.displayName} onChange={(event) => updateDraft({ displayName: event.target.value })} />
              </label>
              <label>
                <span>类型</span>
                <select value={draft.assetType} onChange={(event) => updateDraft({ assetType: event.target.value as ContractGraphicAssetType })}>
                  {assetTypes.map((assetType) => (
                    <option key={assetType} value={assetType}>{assetType}</option>
                  ))}
                </select>
              </label>
              <MultiBindingPicker
                inputListId={graphicAssetCategoryOptionsId}
                label="品类（必填，可多个）"
                options={categoryBindingOptions}
                placeholder="搜索或输入品类，多个可用 / 隔开"
                searchValue={bindingSearchValues.categories}
                value={draft.categories}
                onManualAdd={() => addManualBindingValues("categories")}
                onSearchChange={(value) => updateBindingSearchValue("categories", value)}
                onToggle={(value, checked) => toggleDraftListValue("categories", value, checked)}
              />
              <MultiBindingPicker
                label="关联货号（可多个）"
                options={itemNoBindingOptions}
                placeholder="搜索或输入货号，多个可用 / 隔开"
                searchValue={bindingSearchValues.itemNos}
                showOptionsWhenEmpty={false}
                emptyOptionsText="输入货号、品名或规格后显示候选"
                value={draft.itemNos}
                onManualAdd={() => addManualBindingValues("itemNos")}
                onSearchChange={(value) => updateBindingSearchValue("itemNos", value)}
                onToggle={(value, checked) => {
                  const option = productOptions.find((product) => product.itemNo === value || product.productId === value);
                  if (option) {
                    toggleProductBinding(option, checked);
                  } else {
                    toggleDraftListValue("itemNos", value, checked);
                  }
                }}
              />
              <MultiBindingPicker
                label="客户键（可多个）"
                options={customerKeyBindingOptions}
                placeholder="输入 customerId、ORDER NO 前缀或客户别名"
                searchValue={bindingSearchValues.customerKeys}
                value={draft.customerKeys}
                onManualAdd={() => addManualBindingValues("customerKeys")}
                onSearchChange={(value) => updateBindingSearchValue("customerKeys", value)}
                onToggle={(value, checked) => toggleDraftListValue("customerKeys", value, checked)}
              />
              <label>
                <span>上传/替换图片文件</span>
                <input accept=".png,.jpg,.jpeg,.webp,.svg,.pdf,image/*,application/pdf" disabled={storageMutation.blocked} title={storageMutation.blocked ? storageMutation.reason : undefined} type="file" onChange={(event) => updateDraft({ file: readFirstFile(event) })} />
                <small className="fieldHint">维护绑定时可不选；只有需要替换图片或新上传时才选择文件。</small>
              </label>
              <label className="wideField">
                <span>备注</span>
                <input value={draft.notes} onChange={(event) => updateDraft({ notes: event.target.value })} />
              </label>
            </div>
            <div className="compactActionLine graphicAssetModalActions">
              <button disabled={saveDisabled} title={storageMutation.blocked ? storageMutation.reason : undefined} type="submit">
                {busy ? "保存中" : "保存图形资产"}
              </button>
              {modalMode === "edit" ? (
                <button className="secondaryButton dangerButton" disabled={storageMutation.blocked || busy} title={storageMutation.blocked ? storageMutation.reason : undefined} type="button" onClick={() => void handleDeleteAsset()}>
                  删除图形资产
                </button>
              ) : null}
              <button className="secondaryButton denseTableButton" disabled={busy} type="button" onClick={closeModal}>
                取消
              </button>
            </div>
          </form>
        </BusinessDialog>
      ) : null}
    </section>
  );
}

function graphicAssetDraftSignature(draft: GraphicAssetDraft): string {
  return JSON.stringify({
    referenceName: draft.referenceName,
    displayName: draft.displayName,
    assetType: draft.assetType,
    categories: draft.categories,
    productIds: draft.productIds,
    itemNos: draft.itemNos,
    customerKeys: draft.customerKeys,
    notes: draft.notes,
    file: draft.file
      ? [draft.file.name, draft.file.size, draft.file.type, draft.file.lastModified]
      : null,
  });
}

function readFirstFile(event: ChangeEvent<HTMLInputElement>): File | null {
  return event.target.files?.[0] ?? null;
}

function MultiBindingPicker({
  inputListId,
  label,
  emptyOptionsText = "暂无可勾选项，可直接输入后保存",
  options,
  placeholder,
  searchValue,
  showOptionsWhenEmpty = true,
  value,
  onManualAdd,
  onSearchChange,
  onToggle,
}: {
  inputListId?: string;
  label: string;
  emptyOptionsText?: string;
  options: MultiBindingOption[];
  placeholder: string;
  searchValue: string;
  showOptionsWhenEmpty?: boolean;
  value: string;
  onManualAdd: () => void;
  onSearchChange: (value: string) => void;
  onToggle: (value: string, checked: boolean) => void;
}) {
  const selectedList = splitBusinessList(value);
  const selectedValues = new Set(selectedList);
  const query = lastBusinessListToken(searchValue).toLowerCase();
  const visibleOptions = !showOptionsWhenEmpty && !query
    ? []
    : options
        .filter((option) => {
          if (selectedValues.has(option.value)) {
            return true;
          }
          if (!query) {
            return true;
          }
          return `${option.label} ${option.detail ?? ""}`.toLowerCase().includes(query);
        })
        .slice(0, 120);

  return (
    <label className="wideField multiBindingPicker">
      <span>{label}</span>
      <div className="multiBindingSelectedTags">
        {selectedList.map((selectedValue) => (
          <button
            key={selectedValue}
            aria-label={`移除 ${selectedValue}`}
            title="移除"
            type="button"
            onClick={() => onToggle(selectedValue, false)}
          >
            {selectedValue}
            <X aria-hidden="true" size={12} />
          </button>
        ))}
        {!selectedList.length ? <small>暂未选择，可从下面勾选或手动添加</small> : null}
      </div>
      <div className="multiBindingManualRow">
        <input
          list={inputListId}
          value={searchValue}
          onChange={(event) => onSearchChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              onManualAdd();
            }
          }}
          placeholder={placeholder}
        />
        <button className="secondaryButton denseTableButton" type="button" onClick={onManualAdd}>
          添加
        </button>
      </div>
      <div className="multiBindingOptionList">
        {visibleOptions.map((option) => (
          <label className="multiBindingOption" key={option.value}>
            <input checked={selectedValues.has(option.value)} type="checkbox" onChange={(event) => onToggle(option.value, event.target.checked)} />
            <span>
              <strong>{option.label}</strong>
              {option.detail ? <small>{option.detail}</small> : null}
            </span>
          </label>
        ))}
        {!visibleOptions.length ? <span className="multiBindingEmpty">{emptyOptionsText}</span> : null}
      </div>
    </label>
  );
}

function toGraphicAssetProductOption(product: {
  product_id?: string | null;
  item_no?: string | null;
  display_name?: string | null;
  display_specification?: string | null;
  chinese_specification?: string | null;
  category?: string | null;
  product_type?: string | null;
}): GraphicAssetProductOption | null {
  const itemNo = product.item_no?.trim() ?? "";
  const productId = product.product_id?.trim() ?? "";
  const label = itemNo || productId;
  if (!label) {
    return null;
  }
  return {
    productId,
    itemNo,
    label,
    detail: [product.display_name, product.chinese_specification, product.category ?? product.product_type].filter(Boolean).join(" · "),
  };
}

function splitBusinessList(value: string): string[] {
  return value
    .split(/[\/,，\n\r]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function joinBusinessList(values: string[]): string {
  return Array.from(new Set(values.map((value) => value.trim()).filter(Boolean))).join("/");
}

function toggleBusinessListValue(value: string, target: string, checked: boolean): string[] {
  const normalizedTarget = target.trim();
  const values = splitBusinessList(value).filter((part) => part !== normalizedTarget);
  if (checked && normalizedTarget) {
    values.push(normalizedTarget);
  }
  return values;
}

function lastBusinessListToken(value: string): string {
  const tokens = value.split(/[\/,，\n\r]+/);
  return tokens[tokens.length - 1]?.trim() ?? "";
}

function graphicAssetSearchText(asset: ContractGraphicAsset): string {
  return [
    asset.display_name,
    asset.reference_name,
    asset.asset_type,
    asset.notes,
    ...asset.categories,
    ...asset.product_ids,
    ...asset.item_nos,
    ...asset.customer_keys,
  ].filter(Boolean).join(" ");
}

function graphicAssetBindingSummary(asset: ContractGraphicAsset): string {
  const productCount = graphicAssetProductBindingCount(asset);
  const customerCount = asset.customer_keys.length;
  const parts = [
    productCount ? `${productCount} 个产品/货号` : "未绑定产品",
    customerCount ? `${customerCount} 个客户` : "通用客户",
  ];
  return parts.join(" · ");
}
