import type { BusinessPiLineDraft } from "./businessHandoff";
import type { ProductBusinessDefaultsPayload } from "./products";

export function selectedPiProductDefaults(lines: readonly BusinessPiLineDraft[]) {
  const byProduct = new Map<string, ProductBusinessDefaultsPayload>();
  for (const line of lines) {
    if (!line.syncToProduct || line.locked || !line.productId) continue;
    const fields = {
      english_specification: line.englishSpecification || line.specification,
      category: line.productCategory,
      default_factory: line.factory,
      default_purchase_unit_price: Number(line.purchaseUnitPrice) > 0 ? line.purchaseUnitPrice : undefined,
      purchase_unit: line.purchaseUnit,
      english_unit: line.unit || line.englishUnit,
      purchase_currency: "CNY",
      default_quote_unit_price: line.unitPrice,
      english_packing: line.englishPacking,
      moq_remark: line.moqRemark,
      outer_capacity: line.outerCapacity,
      outer_length: line.outerLength,
      outer_width: line.outerWidth,
      outer_height: line.outerHeight,
      outer_volume: line.outerVolume,
      outer_gross_weight: line.outerGrossWeight,
      outer_net_weight: line.outerNetWeight,
    } satisfies ProductBusinessDefaultsPayload;
    const filled = Object.fromEntries(Object.entries(fields).filter(([, value]) => value?.trim()));
    byProduct.set(line.productId, { ...byProduct.get(line.productId), ...filled });
  }
  return byProduct;
}
