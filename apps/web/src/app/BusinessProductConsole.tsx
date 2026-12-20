"use client";

import { useEffect, useRef, useState } from "react";

import { KaiyueImport } from "@/components/KaiyueImport";
import { StaffShare } from "@/components/StaffShare";
import { ProductCatalogGallery } from "@/components/ProductCatalogGallery";
import { ProductMaintenanceModal } from "@/components/ProductMaintenanceModal";
import {
  useBusinessNotice,
  useBusinessScreenState,
  useDatabaseMutationGuard,
  useFileMutationGuard,
  WorkspacePage,
} from "@/components/page";
import { businessQueryCache } from "@/lib/businessQueryCache";
import { invalidateProductMaintenanceDetails, prefetchProductMaintenanceDetail } from "@/lib/productMaintenanceCache";
import type { ProductCatalogEntry, ProductMaintenanceDetail } from "@/lib/products";
import {
  fetchProductCreate,
  fetchProductCopy,
  fetchProductDeleteExecute,
  fetchProductDeletePreview,
  nextProductInVisibleQueue,
  resolveProductApiBaseUrl,
} from "@/lib/products";

const defaultApiBaseUrl = resolveProductApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);

type BusinessProductConsoleProps = {
  initialProductId?: string | null;
  onProductOpenChange?: (productId: string | null) => void;
};

export function BusinessProductConsole({ initialProductId, onProductOpenChange }: BusinessProductConsoleProps) {
  const {
    currentTabState,
    currentTabStateReady,
    listState,
    pruneIds,
    scrollContainerRef,
    setListState,
    setSelectedIds,
  } = useBusinessScreenState("products", "product-catalog");
  const [selectedProduct, setSelectedProduct] = useState<ProductCatalogEntry | null>(null);
  const [selectedProductsForCopy, setSelectedProductsForCopy] = useState<ProductCatalogEntry[]>([]);
  const [visibleMaintenanceProducts, setVisibleMaintenanceProducts] = useState<ProductCatalogEntry[]>([]);
  const [status, setStatus] = useState("");
  const [copyingProducts, setCopyingProducts] = useState(false);
  const [creatingProduct, setCreatingProduct] = useState(false);
  const [deletingProducts, setDeletingProducts] = useState(false);
  const [galleryReloadSignal, setGalleryReloadSignal] = useState(0);
  const restoredSelectionAppliedRef = useRef(false);
  const businessNotice = useBusinessNotice({ status });
  const storageMutation = useDatabaseMutationGuard();
  const fileMutation = useFileMutationGuard();

  function ensureProductMutationAllowed(): boolean {
    return storageMutation.ensureWritable();
  }

  useEffect(() => {
    if (!currentTabStateReady || restoredSelectionAppliedRef.current || !visibleMaintenanceProducts.length) {
      return;
    }
    const restored = pruneIds({
      validSelectedIds: visibleMaintenanceProducts.map((product) => product.product_id),
    });
    const restoredIds = new Set(restored.selectedIds);
    setSelectedProductsForCopy(
      visibleMaintenanceProducts.filter((product) => restoredIds.has(product.product_id)),
    );
    restoredSelectionAppliedRef.current = true;
  }, [currentTabState.selectedIds, currentTabStateReady, pruneIds, visibleMaintenanceProducts]);

  useEffect(() => {
    if (!restoredSelectionAppliedRef.current) {
      return;
    }
    setSelectedIds(selectedProductsForCopy.map((product) => product.product_id));
  }, [selectedProductsForCopy, setSelectedIds]);

  function handlePrefetchProduct(product: ProductCatalogEntry) {
    void prefetchProductMaintenanceDetail({
      apiBaseUrl: defaultApiBaseUrl,
      productId: product.product_id,
    }).catch(() => undefined);
  }

  function handleEditProduct(product: ProductCatalogEntry) {
    handlePrefetchProduct(product);
    setSelectedProduct(product);
    onProductOpenChange?.(product.product_id);
  }

  async function handleCopySelectedProducts() {
    if (!ensureProductMutationAllowed()) {
      return;
    }
    if (!selectedProductsForCopy.length) {
      setStatus("请先勾选要复制的产品");
      return;
    }
    setCopyingProducts(true);
    setStatus(`正在复制 ${selectedProductsForCopy.length} 个产品`);
    try {
      const copied = await businessNotice.run(
        {
          pending: {
            title: `正在复制 ${selectedProductsForCopy.length} 个产品`,
            operation: { action: "product.copy", objectType: "product", actorAccountId: "admin-1" },
          },
          success: (results) => ({
            title: `已复制 ${results.length} 个产品`,
            summary: "请先为新产品补充货号，再继续维护其他资料",
            groups: [{ label: "已复制", items: results.map((result) => result.product.display_name || "未命名产品") }],
          }),
          failure: (caught) => ({
            title: "产品复制失败",
            summary: caught instanceof Error ? caught.message : "请稍后重试",
          }),
        },
        async () => {
          const results = [];
          for (const product of selectedProductsForCopy) {
            results.push(await fetchProductCopy({ apiBaseUrl: defaultApiBaseUrl, productId: product.product_id }));
          }
          return results;
        },
      );
      setSelectedProductsForCopy([]);
      invalidateProductQueries(copied.map((result) => result.product.product_id));
      setGalleryReloadSignal((value) => value + 1);
      if (copied.length === 1) {
        setSelectedProduct(copied[0].product);
        onProductOpenChange?.(copied[0].product.product_id);
        setStatus("已复制产品：请先补充货号，再继续维护其他资料");
      } else {
        setStatus(`已复制 ${copied.length} 个产品，请在产品库中逐个补充货号`);
      }
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "产品复制失败");
    } finally {
      setCopyingProducts(false);
    }
  }

  async function handleCreateProduct() {
    if (!ensureProductMutationAllowed()) {
      return;
    }
    setCreatingProduct(true);
    setStatus("正在新建产品");
    try {
      const result = await businessNotice.run(
        {
          pending: {
            title: "正在新建产品",
            operation: { action: "product.create", objectType: "product", actorAccountId: "admin-1" },
          },
          success: { title: "产品已新建", summary: "请先补充货号，再继续维护其他资料" },
          failure: (caught) => ({
            title: "产品新建失败",
            summary: caught instanceof Error ? caught.message : "请稍后重试",
          }),
        },
        () => fetchProductCreate({ apiBaseUrl: defaultApiBaseUrl }),
      );
      setSelectedProductsForCopy([]);
      invalidateProductQueries([result.product.product_id]);
      setGalleryReloadSignal((value) => value + 1);
      setSelectedProduct(result.product);
      onProductOpenChange?.(result.product.product_id);
      setStatus("已新建产品：请先补充货号，再继续维护其他资料");
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "产品新建失败");
    } finally {
      setCreatingProduct(false);
    }
  }

  async function handleDeleteSelectedProducts() {
    if (!fileMutation.ensureWritable()) {
      return;
    }
    if (!selectedProductsForCopy.length) {
      setStatus("请先勾选要删除的产品");
      return;
    }
    const count = selectedProductsForCopy.length;
    const productIds = selectedProductsForCopy.map((product) => product.product_id);
    setDeletingProducts(true);
    setStatus(`正在检查 ${count} 个产品的删除影响`);
    try {
      const preview = await fetchProductDeletePreview({
        apiBaseUrl: defaultApiBaseUrl,
        productIds,
      });
      const confirmed = await businessNotice.confirm({
        title: `彻底删除 ${preview.impacts.length} 个产品？`,
        summary: "删除会释放货号并断开产品库关联，此操作不能直接撤销。",
        groups: [
          {
            label: "影响明细",
            items: preview.impacts.map(
              (impact) =>
                `${impact.item_no || "未填写货号"}：PI ${impact.pi_line_count} 行，采购明细 ${impact.purchase_line_count} 行，` +
                `合同附页 ${impact.attachment_file_count} 个，配货 ${impact.worklist_row_count} 行，` +
                `后续记录 ${impact.downstream_row_count} 条，历史图片 ${impact.historical_photo_count} 张`,
            ),
          },
          {
            label: "删除后",
            items: [
              "历史图片和已有业务数据保留，但不再连接产品库",
              "未完成的 PI 和采购明细需要删除后重新导入",
              "合同附页及后续流程继续使用现有快照，缺失的实际信息需手动补充",
            ],
          },
        ],
        confirmLabel: "彻底删除",
        tone: "danger",
      });
      if (!confirmed) {
        setStatus("已取消删除产品");
        return;
      }
      setStatus(`正在删除 ${count} 个产品`);
      const result = await businessNotice.run(
        {
          pending: {
            title: `正在删除 ${count} 个产品`,
            operation: { action: "product.delete", objectType: "product", actorAccountId: "admin-1" },
          },
          success: (output) => ({
            title: `已删除 ${output.deleted_product_ids.length} 个产品`,
            groups: [{ label: "已释放货号", items: output.released_item_nos.length ? output.released_item_nos : ["无货号"] }],
          }),
          failure: (caught) => ({
            title: "产品删除失败",
            summary: caught instanceof Error ? caught.message : "请稍后重试",
          }),
        },
        () => fetchProductDeleteExecute({ apiBaseUrl: defaultApiBaseUrl, productIds, requestedByAccountId: "admin-1" }),
      );
      if (selectedProduct && productIds.includes(selectedProduct.product_id)) {
        setSelectedProduct(null);
        onProductOpenChange?.(null);
      }
      invalidateProductQueries(productIds);
      setSelectedProductsForCopy([]);
      setGalleryReloadSignal((value) => value + 1);
      setStatus(
        `已删除 ${result.deleted_product_ids.length} 个产品并释放货号：${result.released_item_nos.join("、") || "无货号"}`,
      );
    } catch (caught) {
      setStatus(caught instanceof Error ? caught.message : "产品删除失败");
    } finally {
      setDeletingProducts(false);
    }
  }

  const nextMaintenanceProduct = selectedProduct
    ? nextProductInVisibleQueue(visibleMaintenanceProducts, selectedProduct.product_id)
    : null;
  const activeMaintenanceProductId = selectedProduct?.product_id ?? initialProductId?.trim() ?? "";

  return (
    <WorkspacePage
      title="产品库"
      blurb="维护产品主数据（图片、规格、包装、模板默认值）；可复制既有产品或新建后维护。"
      primaryActions={
        <>
          <KaiyueImport base={defaultApiBaseUrl} blocked={storageMutation.blocked || fileMutation.blocked || copyingProducts || creatingProduct || deletingProducts}
            onImported={() => {
              invalidateProductMaintenanceDetails();
              invalidateProductQueries([]);
              setGalleryReloadSignal(value => value + 1);
            }} />
          <StaffShare resource="product" base={defaultApiBaseUrl} ids={selectedProductsForCopy.map(p => p.product_id)} disabled={storageMutation.blocked} />
          {selectedProductsForCopy.length > 0 && (
            <button
              className="secondaryButton"
              disabled={storageMutation.blocked || copyingProducts || creatingProduct || deletingProducts || !selectedProductsForCopy.length}
              title={storageMutation.blocked ? storageMutation.reason : undefined}
              type="button"
              onClick={handleCopySelectedProducts}
            >
              {copyingProducts ? "复制中" : `复制所选产品（${selectedProductsForCopy.length}）`}
            </button>
          )}
          <button
            className="secondaryButton"
            disabled={storageMutation.blocked || copyingProducts || creatingProduct || deletingProducts}
            title={storageMutation.blocked ? storageMutation.reason : undefined}
            type="button"
            onClick={handleCreateProduct}
          >
            {creatingProduct ? "新建中" : "新建产品"}
          </button>
          {selectedProductsForCopy.length > 0 && (
            <button
              className="secondaryButton dangerButton"
              disabled={fileMutation.blocked || copyingProducts || creatingProduct || deletingProducts || !selectedProductsForCopy.length}
              title={fileMutation.blocked ? fileMutation.reason : undefined}
              type="button"
              onClick={handleDeleteSelectedProducts}
            >
              {deletingProducts ? "删除中" : `删除所选产品（${selectedProductsForCopy.length}）`}
            </button>
          )}
        </>
      }
    >
      {activeMaintenanceProductId ? (
        <ProductMaintenanceModal
          apiBaseUrl={defaultApiBaseUrl}
          productId={activeMaintenanceProductId}
          initialProduct={selectedProduct}
          bulkTargetProductIds={selectedProductsForCopy.map((product) => product.product_id)}
          nextProductId={nextMaintenanceProduct?.product_id ?? null}
          onClose={() => {
            setSelectedProduct(null);
            onProductOpenChange?.(null);
          }}
          onSaved={(productId, detail) => {
            invalidateProductQueries([productId]);
            setGalleryReloadSignal((value) => value + 1);
            setSelectedProduct((product) =>
              product && product.product_id === productId ? productFromMaintenanceDetail(product, detail) : product,
            );
          }}
          onOpenNext={(productId) => {
            const nextProduct = visibleMaintenanceProducts.find((product) => product.product_id === productId);
            if (nextProduct) {
              setSelectedProduct(nextProduct);
              onProductOpenChange?.(nextProduct.product_id);
              setStatus("已保存：已打开下一个产品的维护资料");
            } else {
              setStatus("已保存：当前页没有下一个待维护产品");
            }
          }}
        />
      ) : null}

      <ProductCatalogGallery
        apiBaseUrl={defaultApiBaseUrl}
        autoLoad={Boolean(listState.query || listState.statuses.length || listState.page > 1)}
        listState={listState}
        showCategoryFilter
        showMaintenanceFilters
        selectable
        selectedIds={selectedProductsForCopy.map((product) => product.product_id)}
        reloadSignal={galleryReloadSignal}
        scrollContainerRef={scrollContainerRef}
        onCatalogStateChange={(state) => setVisibleMaintenanceProducts(state.products)}
        onListStateChange={setListState}
        onSelectionChange={setSelectedProductsForCopy}
        onEditProduct={handleEditProduct}
        onPrefetchProduct={handlePrefetchProduct}
      />
    </WorkspacePage>
  );
}

function invalidateProductQueries(productIds: string[]) {
  businessQueryCache.invalidate(["products", "catalog"]);
  businessQueryCache.invalidate(["products", "summary"]);
  for (const productId of productIds) {
    businessQueryCache.invalidate(["products", "detail", productId]);
  }
}

function productFromMaintenanceDetail(product: ProductCatalogEntry, detail: ProductMaintenanceDetail): ProductCatalogEntry {
  return {
    ...product,
    item_no: detail.product.item_no ?? product.item_no,
    display_name: detail.business_defaults.display_name ?? product.display_name,
    chinese_name: detail.business_defaults.chinese_name ?? product.chinese_name,
    display_specification: detail.business_defaults.chinese_specification ?? product.chinese_specification,
    english_specification: detail.business_defaults.english_specification ?? product.english_specification,
    chinese_specification: detail.business_defaults.chinese_specification ?? product.chinese_specification,
    category: detail.business_defaults.category ?? product.category,
    default_factory: detail.business_defaults.default_factory ?? product.default_factory,
    default_purchase_unit_price: detail.business_defaults.default_purchase_unit_price ?? product.default_purchase_unit_price,
    purchase_unit: detail.business_defaults.purchase_unit ?? product.purchase_unit,
    english_unit: detail.business_defaults.english_unit ?? product.english_unit,
    unit: detail.business_defaults.english_unit ?? product.unit,
    purchase_currency: detail.business_defaults.purchase_currency ?? product.purchase_currency,
    default_quote_unit_price: detail.business_defaults.default_quote_unit_price ?? product.default_quote_unit_price,
    packing: detail.business_defaults.chinese_packing ?? product.chinese_packing,
    chinese_packing: detail.business_defaults.chinese_packing ?? product.chinese_packing,
    maintenance_status: detail.review.maintenance_status,
    maintenance_note: detail.review.maintenance_note ?? "",
    attachment_default_side_mark_text: detail.attachment_defaults.side_mark_text ?? "",
    attachment_default_mark_image_path: detail.attachment_defaults.mark_image_path ?? "",
  };
}
