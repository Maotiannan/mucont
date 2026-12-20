/** Display-only: never use this value as a grouping, fee, match or write key. */
export function invoiceOrderLabel(order: string | undefined, labels?: Record<string, string>): string {
  if (!order) return "";
  return labels?.[order.trim().toUpperCase()] ?? order;
}

export function invoiceOrderSuffix(order: string, labels?: Record<string, string>): string {
  const base = order.trim().toUpperCase();
  const display = invoiceOrderLabel(base, labels);
  return display.startsWith(base) ? display.slice(base.length) : "";
}

export function invoiceSuffixValidationMessage(value: string): string | null {
  const suffix = value.trim().toUpperCase();
  if (!suffix) return null;
  if (!/^[A-Z]{1,7}$/.test(suffix) || suffix === "A") return "后缀请输入B、C…Z、AA…；首批请留空";
  let ordinal = 0;
  for (const char of suffix) ordinal = ordinal * 26 + char.charCodeAt(0) - 64;
  return ordinal > 2147483647 ? "出运后缀超出允许范围" : null;
}
