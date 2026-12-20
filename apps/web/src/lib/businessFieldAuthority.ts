export type FieldHome = "product" | "pi" | "purchase" | "attachment";

export type FieldWriteback =
  | "none"
  | "auto-on-purchase-save"
  | "explicit-sync"
  | "attachment-override";

export type FieldAuthorityEntry = {
  home: FieldHome;
  writeback: FieldWriteback;
  label: string;
};

const REGISTRY: Record<string, FieldAuthorityEntry> = {
  productName: { home: "product", writeback: "explicit-sync", label: "英文品名" },
  englishProductName: { home: "product", writeback: "explicit-sync", label: "英文品名" },
  chineseName: { home: "product", writeback: "auto-on-purchase-save", label: "中文品名" },
  chineseProductName: { home: "product", writeback: "auto-on-purchase-save", label: "中文品名" },
  englishSpecification: { home: "product", writeback: "explicit-sync", label: "英文规格" },
  specification: { home: "product", writeback: "explicit-sync", label: "规格" },
  englishPacking: { home: "product", writeback: "explicit-sync", label: "英文包装" },
  cartonCapacity: { home: "product", writeback: "explicit-sync", label: "外箱装量" },
  cartonDimensions: { home: "product", writeback: "explicit-sync", label: "长/宽/高" },
  cartonGrossWeight: { home: "product", writeback: "explicit-sync", label: "单箱毛重" },
  cartonNetWeight: { home: "product", writeback: "explicit-sync", label: "单箱净重" },
  moqRemark: { home: "product", writeback: "explicit-sync", label: "MOQ/备注" },
  factory: { home: "product", writeback: "auto-on-purchase-save", label: "默认工厂" },
  purchaseUnitPrice: { home: "product", writeback: "auto-on-purchase-save", label: "采购单价" },
  quantity: { home: "pi", writeback: "none", label: "数量" },
  unitPrice: { home: "pi", writeback: "none", label: "单价" },
  colorDetail: { home: "pi", writeback: "none", label: "颜色明细" },
  mark: { home: "pi", writeback: "none", label: "唛头" },
  packingText: { home: "attachment", writeback: "attachment-override", label: "包装" },
  qualityText: { home: "attachment", writeback: "attachment-override", label: "品质" },
  sideMarkText: { home: "attachment", writeback: "attachment-override", label: "侧唛" },
  productRequirement: { home: "attachment", writeback: "attachment-override", label: "产品要求" },
  otherRequirements: { home: "attachment", writeback: "attachment-override", label: "七 其他要求" },
};

const FALLBACK: FieldAuthorityEntry = { home: "pi", writeback: "none", label: "" };

export function fieldAuthority(fieldKey: string): FieldAuthorityEntry {
  return REGISTRY[fieldKey] ?? FALLBACK;
}

export function writebackHint(fieldKey: string): string {
  const entry = fieldAuthority(fieldKey);
  switch (entry.writeback) {
    case "auto-on-purchase-save":
      return `${entry.label}：保存采购明细时会自动记住到产品库，下次同产品默认带出`;
    case "explicit-sync":
      return `${entry.label}：默认只改本单；勾选行后点「同步回产品」才会回写产品库`;
    case "attachment-override":
      return `${entry.label}：只改本附页，不回写产品库；要改长期默认值请到产品维护`;
    case "none":
    default:
      return `${entry.label}：只属于本单，不回写产品库`;
  }
}
