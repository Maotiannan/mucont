// Registry of business tables and their formattable columns. The display-
// preferences UI builds its "table → field" sub-menu from this; number
// formatting is applied in each console via formatColumnNumber, while cell
// appearance (alignment / weight / style) is applied globally as injected CSS
// keyed by the same column identifiers as the business tables.

import type { BusinessColumnPin } from "./businessTableColumns.ts";

export type TableFieldKind = "currency" | "quantity" | "percent" | "measure";

export type TableFieldDefinition = {
  key: string;
  label: string;
  kind: TableFieldKind;
  defaultDecimals: number;
  trimDefaultZeros?: boolean;
};

export type TableDefinition = {
  key: string;
  preferenceTableKey?: string;
  label: string;
  tableClassName: string; // CSS class on the <table>, for injected per-column styles
  fields: TableFieldDefinition[];
};

export const TABLE_FIELD_REGISTRY: TableDefinition[] = [
  {
    key: "pi-line",
    preferenceTableKey: "pi-lines",
    label: "报价与 PI · 明细",
    tableClassName: "piLineTable",
    fields: [
      { key: "quantity", label: "下单数量", kind: "quantity", defaultDecimals: 0 },
      { key: "unitPrice", label: "单价", kind: "currency", defaultDecimals: 2 },
      { key: "purchaseUnitPrice", label: "采购单价", kind: "currency", defaultDecimals: 2 },
      { key: "margin", label: "毛利率", kind: "percent", defaultDecimals: 2 },
      { key: "amount", label: "总价", kind: "currency", defaultDecimals: 2 },
      { key: "packages", label: "外箱数", kind: "quantity", defaultDecimals: 0 },
      { key: "outerCapacity", label: "外箱装量", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "outerVolume", label: "单箱体积", kind: "measure", defaultDecimals: 4 },
      { key: "outerGrossWeight", label: "单箱毛重", kind: "measure", defaultDecimals: 2 },
      { key: "outerNetWeight", label: "单箱净重", kind: "measure", defaultDecimals: 2 },
      { key: "volume", label: "体积", kind: "measure", defaultDecimals: 2 },
      { key: "grossWeight", label: "毛重", kind: "measure", defaultDecimals: 2 },
      { key: "netWeight", label: "净重", kind: "measure", defaultDecimals: 2 },
    ],
  },
  {
    key: "pi-record-directory",
    label: "报价与 PI · 目录",
    tableClassName: "piRecordTable",
    fields: [
      { key: "totalAmount", label: "总金额", kind: "currency", defaultDecimals: 0 },
      { key: "totalVolume", label: "总体积", kind: "measure", defaultDecimals: 2 },
    ],
  },
  {
    key: "shipment-worklist",
    label: "配货 · 配货清单",
    tableClassName: "shipmentWorklistTable",
    fields: [
      { key: "piQuantity", label: "PI 数量", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "actualQuantity", label: "实际数量", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "remainingQuantity", label: "剩余数量", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "packages", label: "外箱数", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "unitGrossWeight", label: "单件毛重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "grossWeight", label: "毛重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "unitNetWeight", label: "单件净重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "netWeight", label: "净重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "unitCbm", label: "单件体积", kind: "measure", defaultDecimals: 6, trimDefaultZeros: true },
      { key: "cbm", label: "体积", kind: "measure", defaultDecimals: 6, trimDefaultZeros: true },
      { key: "purchasePrice", label: "采购单价（RMB）", kind: "currency", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "purchaseTotal", label: "采购总价（RMB）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "salesPrice", label: "销售单价（USD）", kind: "currency", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "salesTotal", label: "销售总价（USD）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
    ],
  },
  {
    key: "shipment-orders",
    label: "出货 · 出货单目录",
    tableClassName: "shipmentOrderHomeTable",
    fields: [
      { key: "salesTotal", label: "销售总金额（USD）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "grossWeight", label: "总毛重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "netWeight", label: "总净重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "cbm", label: "总体积", kind: "measure", defaultDecimals: 6, trimDefaultZeros: true },
    ],
  },
  {
    key: "shipment-order-lines",
    label: "出货 · 出货明细",
    tableClassName: "shipmentOrderLineTable",
    fields: [
      { key: "actualQuantity", label: "本次出货数量", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "purchasePrice", label: "采购单价（RMB）", kind: "currency", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "purchaseTotal", label: "采购总价（RMB）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "salesPrice", label: "销售单价（USD）", kind: "currency", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "salesTotal", label: "销售总价（USD）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "packages", label: "外箱数", kind: "quantity", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "grossWeight", label: "毛重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "netWeight", label: "净重", kind: "measure", defaultDecimals: 4, trimDefaultZeros: true },
      { key: "cbm", label: "体积", kind: "measure", defaultDecimals: 6, trimDefaultZeros: true },
    ],
  },
  {
    key: "invoice-lines",
    label: "发票 · 发票明细",
    tableClassName: "invoiceLineTable",
    fields: [
      { key: "quantity", label: "实际出货数量", kind: "quantity", defaultDecimals: 4 },
      { key: "purchasePrice", label: "采购单价（RMB）", kind: "currency", defaultDecimals: 4 },
      { key: "purchaseTotal", label: "总采购价（RMB）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "salesPrice", label: "销售单价（USD）", kind: "currency", defaultDecimals: 4 },
      { key: "salesTotal", label: "总销售额（USD）", kind: "currency", defaultDecimals: 2, trimDefaultZeros: true },
      { key: "packages", label: "外箱数", kind: "quantity", defaultDecimals: 4 },
      { key: "grossWeight", label: "毛重", kind: "measure", defaultDecimals: 4 },
      { key: "netWeight", label: "净重", kind: "measure", defaultDecimals: 4 },
      { key: "cbm", label: "体积", kind: "measure", defaultDecimals: 6 },
    ],
  },
];

export function getTableDefinition(tableKey: string): TableDefinition | undefined {
  return TABLE_FIELD_REGISTRY.find((table) => table.key === tableKey);
}

export function getTableFieldDefinition(
  tableKey: string,
  fieldKey: string,
): TableFieldDefinition | undefined {
  return getTableDefinition(tableKey)?.fields.find((field) => field.key === fieldKey);
}

// Column show/hide/reorder registry. Keyed by the table's persistent-columns
// key (the first arg to usePersistentBusinessTableColumns). `locked` columns are
// always visible (e.g. row selection / actions) but may still be reordered.
// Column keys must match the console's BusinessTableColumn[] keys exactly.
export type LayoutColumn = {
  key: string;
  label: string;
  locked?: boolean;
  width?: number;
  defaultPin?: BusinessColumnPin;
};
export type LayoutTableDefinition = { tableKey: string; label: string; columns: LayoutColumn[] };

const PRODUCT_PICKER_LAYOUT_COLUMNS: LayoutColumn[] = [
  { key: "itemNo", label: "货号", width: 92, defaultPin: "left" },
  { key: "englishName", label: "英文名称", width: 170 },
  { key: "englishSpec", label: "英文规格", width: 140 },
  { key: "englishPacking", label: "英文包装", width: 132 },
  { key: "salesPrice", label: "售价", width: 82 },
  { key: "purchasePrice", label: "采购价", width: 82 },
  { key: "chineseName", label: "中文名称", width: 132 },
  { key: "chineseSpec", label: "中文规格", width: 120 },
  { key: "chinesePacking", label: "中文包装", width: 120 },
];

export const TABLE_LAYOUT_REGISTRY: LayoutTableDefinition[] = [
  {
    tableKey: "pi-record-directory",
    label: "报价与 PI · 目录",
    columns: [
      { key: "orderNo", label: "ORDER NO", width: 130, defaultPin: "left" },
      { key: "purchaseContractNo", label: "采购合同号", width: 150 },
      { key: "totalAmount", label: "总金额", width: 90 },
      { key: "totalVolume", label: "总体积", width: 90 },
      { key: "createdAt", label: "创建时间", width: 150 },
      { key: "status", label: "当前状态", width: 150 },
      { key: "actions", label: "操作", width: 130, locked: true, defaultPin: "right" },
      { key: "remark", label: "备注", width: 180 },
    ],
  },
  {
    tableKey: "pi-lines",
    label: "报价与 PI · 明细",
    columns: [
      { key: "syncToProduct", label: "选择", width: 34, locked: true, defaultPin: "left" },
      { key: "seq", label: "序号", width: 38, locked: true, defaultPin: "left" },
      { key: "englishName", label: "英文品名", width: 96 },
      { key: "specification", label: "规格", width: 84 },
      { key: "englishPacking", label: "英文包装", width: 92 },
      { key: "images", label: "产品图片", width: 86 },
      { key: "colorDetail", label: "颜色明细", width: 124 },
      { key: "quantity", label: "下单数量", width: 64 },
      { key: "unit", label: "单位", width: 42 },
      { key: "unitPrice", label: "单价", width: 58 },
      { key: "purchaseUnitPrice", label: "采购单价", width: 58 },
      { key: "margin", label: "毛利率", width: 54 },
      { key: "amount", label: "总价", width: 72 },
      { key: "packages", label: "外箱数", width: 44 },
      { key: "outerCapacity", label: "外箱装量", width: 48 },
      { key: "dimensions", label: "箱规", width: 82 },
      { key: "outerVolume", label: "单箱体积", width: 50 },
      { key: "outerGrossWeight", label: "单箱毛重", width: 50 },
      { key: "outerNetWeight", label: "单箱净重", width: 50 },
      { key: "volume", label: "体积", width: 48 },
      { key: "grossWeight", label: "毛重", width: 48 },
      { key: "netWeight", label: "净重", width: 48 },
      { key: "moqRemark", label: "MOQ/备注", width: 70 },
      { key: "itemNo", label: "货号", width: 86 },
      { key: "actions", label: "操作", width: 108, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "purchase-line-pool",
    label: "采购订单 · 采购明细池",
    columns: [
      { key: "select", label: "选择", width: 40, locked: true, defaultPin: "left" },
      { key: "orderNo", label: "客户 ORDER NO", width: 110, defaultPin: "left" },
      { key: "lineCreatedAt", label: "生成时间", width: 92 },
      { key: "englishProductName", label: "英文名称", width: 170 },
      { key: "chineseProductName", label: "中文名称", width: 150 },
      { key: "factory", label: "生产工厂", width: 110 },
      { key: "specification", label: "规格", width: 130 },
      { key: "quantity", label: "数量", width: 70 },
      { key: "unit", label: "单位", width: 52 },
      { key: "purchaseUnitPrice", label: "采购单价", width: 70 },
      { key: "purchaseTotal", label: "采购总价", width: 80 },
      { key: "colorDetail", label: "颜色明细", width: 150 },
      { key: "product_requirement", label: "产品要求", width: 150 },
      { key: "mark", label: "唛头", width: 60 },
      { key: "status", label: "状态", width: 100 },
      { key: "actions", label: "操作", width: 220, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "contract-attachment-directory",
    label: "合同附页 · 目录",
    columns: [
      { key: "select", label: "选择", width: 44, locked: true, defaultPin: "left" },
      { key: "orderNo", label: "ORDER NO", width: 140, defaultPin: "left" },
      { key: "factory", label: "工厂", width: 120 },
      { key: "productCategory", label: "品类", width: 110 },
      { key: "lineCount", label: "明细行", width: 70 },
      { key: "purchaseContractNo", label: "采购合同号", width: 150 },
      { key: "attachmentCount", label: "附页数", width: 70 },
      { key: "mark", label: "唛头", width: 90 },
      { key: "status", label: "状态", width: 84 },
      { key: "actions", label: "操作", width: 280, locked: true, defaultPin: "right" },
      { key: "lastSavedAt", label: "最后保存时间", width: 150 },
      { key: "generatedAt", label: "生成时间", width: 110 },
    ],
  },
  {
    tableKey: "shipment-worklist",
    label: "配货 · 配货清单",
    columns: [
      { key: "select", label: "选择", width: 42, locked: true, defaultPin: "left" },
      { key: "orderNo", label: "ORDER NO", width: 96, defaultPin: "left" },
      { key: "purchaseContractNo", label: "采购合同号", width: 126 },
      { key: "productName", label: "品名", width: 142 },
      { key: "itemNo", label: "货号", width: 92 },
      { key: "piQuantity", label: "PI 数量", width: 76 },
      { key: "actualQuantity", label: "实际数量", width: 92 },
      { key: "remainingQuantity", label: "剩余数量", width: 82 },
      { key: "unit", label: "单位", width: 54 },
      { key: "factory", label: "工厂名称", width: 110 },
      { key: "packages", label: "外箱数", width: 82 },
      { key: "unitGrossWeight", label: "单件毛重", width: 82 },
      { key: "grossWeight", label: "毛重", width: 82 },
      { key: "unitNetWeight", label: "单件净重", width: 82 },
      { key: "netWeight", label: "净重", width: 82 },
      { key: "production", label: "生产", width: 54 },
      { key: "inboundOperationNo", label: "进仓", width: 126 },
      { key: "unitCbm", label: "单件体积", width: 82 },
      { key: "cbm", label: "体积", width: 82 },
      { key: "purchasePrice", label: "采购单价（RMB）", width: 104 },
      { key: "purchaseTotal", label: "采购总价（RMB）", width: 112 },
      { key: "salesPrice", label: "销售单价（USD）", width: 104 },
      { key: "salesTotal", label: "销售总价（USD）", width: 112 },
      { key: "status", label: "状态", width: 104 },
      { key: "actions", label: "操作", width: 112, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "shipment-orders",
    label: "出货 · 出货单目录",
    columns: [
      { key: "invoiceNo", label: "发票号", width: 132, defaultPin: "left" },
      { key: "containerNo", label: "集装箱号", width: 120 },
      { key: "billOfLadingNo", label: "提单号", width: 120 },
      { key: "salesTotal", label: "销售总金额（USD）", width: 120 },
      { key: "grossWeight", label: "总毛重", width: 90 },
      { key: "netWeight", label: "总净重", width: 90 },
      { key: "cbm", label: "总体积", width: 90 },
      { key: "createdAt", label: "创建时间", width: 142 },
      { key: "status", label: "状态", width: 96 },
      { key: "actions", label: "操作", width: 92, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "shipment-order-lines",
    label: "出货 · 出货明细",
    columns: [
      { key: "orderNo", label: "ORDER NO", width: 96, defaultPin: "left" },
      { key: "productName", label: "产品英文名称", width: 150 },
      { key: "actualQuantity", label: "本次出货数量", width: 96 },
      { key: "unit", label: "单位", width: 58 },
      { key: "factory", label: "工厂", width: 110 },
      { key: "purchasePrice", label: "采购单价（RMB）", width: 104 },
      { key: "purchaseTotal", label: "采购总价（RMB）", width: 110 },
      { key: "salesPrice", label: "销售单价（USD）", width: 104 },
      { key: "salesTotal", label: "销售总价（USD）", width: 110 },
      { key: "packages", label: "外箱数", width: 80 },
      { key: "grossWeight", label: "毛重", width: 80 },
      { key: "netWeight", label: "净重", width: 80 },
      { key: "cbm", label: "体积", width: 84 },
      { key: "status", label: "状态", width: 94 },
      { key: "actions", label: "操作", width: 96, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "invoice-batches",
    label: "发票 · 发票目录",
    columns: [
      { key: "expand", label: "展开", width: 42, locked: true, defaultPin: "left" },
      { key: "invoiceNo", label: "Invoice No", width: 126, defaultPin: "left" },
      { key: "containerNo", label: "集装箱号", width: 120 },
      { key: "billOfLadingNo", label: "提单号", width: 120 },
      { key: "departure_date", label: "开船日期", width: 138 },
      { key: "estimated_arrival_date", label: "预计到港日期", width: 138 },
      { key: "release_date", label: "放单日期", width: 138 },
      { key: "creditInsurance", label: "信保抬头", width: 180 },
      { key: "status", label: "状态", width: 96 },
      { key: "editState", label: "版本状态", width: 102 },
      { key: "actions", label: "操作", width: 104, locked: true, defaultPin: "right" },
      { key: "billOfLadingFile", label: "B/L", width: 76, locked: true, defaultPin: "right" },
    ],
  },
  {
    tableKey: "invoice-lines",
    label: "发票 · 发票明细",
    columns: [
      { key: "orderNo", label: "ORDER NO", width: 158, locked: true, defaultPin: "left" },
      { key: "itemNo", label: "货号", width: 92 },
      { key: "productName", label: "产品英文名称", width: 150 },
      { key: "specification", label: "规格", width: 130 },
      { key: "packing", label: "包装", width: 150 },
      { key: "quantity", label: "实际出货数量", width: 94 },
      { key: "unit", label: "单位", width: 58 },
      { key: "purchasePrice", label: "采购单价（RMB）", width: 104 },
      { key: "purchaseTotal", label: "总采购价（RMB）", width: 112 },
      { key: "salesPrice", label: "销售单价（USD）", width: 104 },
      { key: "salesTotal", label: "总销售额（USD）", width: 112 },
      { key: "packages", label: "外箱数", width: 78 },
      { key: "grossWeight", label: "毛重", width: 78 },
      { key: "netWeight", label: "净重", width: 78 },
      { key: "cbm", label: "体积", width: 82 },
    ],
  },
  {
    tableKey: "factory-settings",
    label: "设置 · 厂商信息维护",
    columns: [
      { key: "select", label: "选择", width: 42, locked: true },
      { key: "short_name", label: "厂商简称", width: 110, defaultPin: "left" },
      { key: "full_name", label: "厂商全称", width: 180 },
      { key: "production_address", label: "生产地址", width: 220 },
      { key: "unified_social_credit_code", label: "社会统一信用代码", width: 170 },
      { key: "payment_name", label: "收款名称", width: 170 },
      { key: "bank_account", label: "银行账号", width: 160 },
      { key: "bank_name", label: "开户银行", width: 180 },
      { key: "invoice_product_name", label: "开票品名", width: 140 },
      { key: "invoice_address", label: "开票地址", width: 220 },
      { key: "invoice_unit", label: "开票单位", width: 180 },
      { key: "attachments", label: "附件", width: 260 },
      { key: "sharing", label: "共享", width: 170 },
      { key: "actions", label: "操作", width: 164, locked: true, defaultPin: "right" },
      { key: "creator", label: "创建人", width: 100 },
    ],
  },
  {
    tableKey: "shipment-manual-product-picker",
    label: "配货 · 新增配货行产品选择",
    columns: PRODUCT_PICKER_LAYOUT_COLUMNS,
  },
];

export function getLayoutTableDefinition(tableKey: string): LayoutTableDefinition | undefined {
  return TABLE_LAYOUT_REGISTRY.find((table) => table.tableKey === tableKey);
}

export function layoutLockedKeys(tableKey: string): string[] {
  return (getLayoutTableDefinition(tableKey)?.columns ?? [])
    .filter((column) => column.locked)
    .map((column) => column.key);
}
