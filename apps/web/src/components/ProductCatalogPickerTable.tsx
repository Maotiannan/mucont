"use client";

import { BusinessDataTable } from "@/components/BusinessDataTable";
import type { BusinessDataTableColumn } from "@/components/BusinessDataTable";
import type { ProductCatalogListItem } from "@/lib/products";

type ProductCatalogPickerTableProps = {
  products: ProductCatalogListItem[];
  selectedProductId?: string | null;
  loading?: boolean;
  tableKey: string;
  onSelectProduct: (product: ProductCatalogListItem) => void;
};

const productPickerColumns: Array<BusinessDataTableColumn<ProductCatalogListItem>> = [
  pickerColumn("itemNo", "货号", 92, (product) => product.item_no),
  pickerColumn("englishName", "英文名称", 170, (product) => product.display_name),
  pickerColumn("englishSpec", "英文规格", 140, (product) => product.english_specification || ""),
  pickerColumn("englishPacking", "英文包装", 132, (product) => product.english_packing || ""),
  pickerColumn("salesPrice", "售价", 82, (product) => product.customer_quote_unit_price || product.default_quote_unit_price || ""),
  pickerColumn("purchasePrice", "采购价", 82, (product) => product.default_purchase_unit_price || ""),
  pickerColumn("chineseName", "中文名称", 132, (product) => product.chinese_name || ""),
  pickerColumn("chineseSpec", "中文规格", 120, (product) => product.chinese_specification || ""),
  pickerColumn("chinesePacking", "中文包装", 120, (product) => product.chinese_packing || ""),
];

export function ProductCatalogPickerTable({
  products,
  selectedProductId,
  loading = false,
  tableKey,
  onSelectProduct,
}: ProductCatalogPickerTableProps) {
  const columns = productPickerColumns.map((column) => ({
    ...column,
    className: (product: ProductCatalogListItem) =>
      selectedProductId === product.product_id ? "selectedProductRow" : "",
    style: (product: ProductCatalogListItem) =>
      selectedProductId === product.product_id ? { background: "rgba(40, 111, 255, 0.12)" } : undefined,
  }));

  return (
    <BusinessDataTable
      ariaLabel="产品选择表"
      className="allocationManualProductTableWrap"
      emptyText="暂无产品结果"
      getRowKey={(product) => product.product_id}
      loading={loading}
      rows={products}
      skeletonRows={5}
      tableClassName="allocationManualProductTable"
      tableKey={tableKey}
      columns={columns}
      rowClassName={(product) => (selectedProductId === product.product_id ? "selectedProductRow" : "")}
      rowRole={() => "button"}
      rowTabIndex={() => 0}
      onRowClick={(product) => onSelectProduct(product)}
      onRowKeyDown={(product, _rowIndex, event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onSelectProduct(product);
        }
      }}
    />
  );
}

function pickerColumn(
  key: string,
  label: string,
  width: number,
  value: (product: ProductCatalogListItem) => string,
): BusinessDataTableColumn<ProductCatalogListItem> {
  return {
    key,
    label,
    width,
    minWidth: Math.max(64, width - 24),
    maxWidth: width + 80,
    cell: value,
  };
}
