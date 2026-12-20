export type PiPriceField = "unitPrice" | "purchaseUnitPrice";

export function piRecordHasModifiedPrices(record: {
  price_modified_after_handoff?: boolean;
  price_changed_since_generation?: boolean;
}): boolean {
  return record.price_modified_after_handoff === true || record.price_changed_since_generation === true;
}

export function piLinePriceKey(lineId: string, field: PiPriceField): string {
  return `${lineId}:${field}`;
}

export function normalizedPriceText(value: string | null | undefined): string {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) {
    return "";
  }
  const numeric = Number(trimmed);
  return Number.isFinite(numeric) ? String(numeric) : trimmed;
}

export function piLinePriceSuccessNotice(
  updatedCounts: Record<string, number>,
  preservedManualCounts: Record<string, number>,
) {
  const updatedItems = piPriceCountItems(updatedCounts);
  const preservedItems = piPriceCountItems(preservedManualCounts);
  return {
    title: "PI 价格已保存",
    summary: updatedItems.length ? `已同步 ${updatedItems.join("、")}` : "当前 PI 价格已更新",
    groups: preservedItems.length ? [{ label: "保持手工价格", items: preservedItems }] : undefined,
  };
}

function piPriceCountItems(counts: Record<string, number>): string[] {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([stage, count]) => `${stage}：${count} 行`);
}
