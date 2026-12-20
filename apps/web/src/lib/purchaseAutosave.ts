import type { PurchaseOrderLinePoolRow, PurchaseOrderLineUpdatePayload } from "./purchaseOrders";

export const purchaseEditKeys = ["product_name", "chinese_product_name", "factory", "specification",
  "quantity", "purchase_unit_price", "color_detail", "product_requirement", "mark"] as const;

export function purchaseEditValue(key: typeof purchaseEditKeys[number], value: unknown): string {
  if ((key === "quantity" || key === "purchase_unit_price") && value !== null && value !== undefined && value !== "") {
    // Compare decimal text without converting arbitrary precision prices to Number.
    const text = String(value).trim();
    if (/^\+?\d+(\.\d+)?$/.test(text)) {
      const [integer, fraction = ""] = text.replace(/^\+/, "").split(".");
      const digits = fraction.replace(/0+$/, "");
      return (integer.replace(/^0+(?=\d)/, "") || "0") + (digits ? `.${digits}` : "");
    }
  }
  return String(value ?? "").trim();
}

export function linePoolRowToUpdatePayload(row: PurchaseOrderLinePoolRow | undefined): PurchaseOrderLineUpdatePayload {
  if (!row) return {};
  return {
    product_name: row.english_product_name || row.product_name,
    chinese_product_name: row.chinese_product_name || row.product_name,
    factory: row.factory, specification: row.specification, quantity: row.quantity,
    purchase_unit_price: row.purchase_unit_price, color_detail: row.color_detail,
    product_requirement: row.product_requirement ?? "", mark: row.mark,
  };
}

export function purchaseSavePatch(row: PurchaseOrderLinePoolRow, draft: PurchaseOrderLineUpdatePayload): PurchaseOrderLineUpdatePayload {
  const baseline = linePoolRowToUpdatePayload(row);
  const patch: PurchaseOrderLineUpdatePayload = { expected_version: row.row_version, edit_baseline: row.edit_baseline };
  for (const key of purchaseEditKeys) {
    if (purchaseEditValue(key, draft[key]) !== purchaseEditValue(key, baseline[key])) {
      Object.assign(patch, { [key]: draft[key] });
    }
  }
  return patch;
}

/** Reapply only input made AFTER the request, on top of the merged server result. */
export function rebasePurchaseDraft(sent: PurchaseOrderLineUpdatePayload, current: PurchaseOrderLineUpdatePayload,
  authoritative: PurchaseOrderLineUpdatePayload): PurchaseOrderLineUpdatePayload {
  const next = { ...authoritative };
  for (const key of purchaseEditKeys) {
    if (purchaseEditValue(key, sent[key]) !== purchaseEditValue(key, current[key])) {
      Object.assign(next, { [key]: current[key] });
    }
  }
  return next;
}

/** A reload must never attach a fresh signed baseline to a dirty old draft. */
export function reconcilePurchaseReload(baseline: PurchaseOrderLinePoolRow | undefined,
  draft: PurchaseOrderLineUpdatePayload | undefined, incoming: PurchaseOrderLinePoolRow,
  saving = false): { baseline: PurchaseOrderLinePoolRow; draft: PurchaseOrderLineUpdatePayload } {
  if (baseline && draft) {
    const old = linePoolRowToUpdatePayload(baseline);
    const fresh = linePoolRowToUpdatePayload(incoming);
    const dirty = purchaseEditKeys.some(key => purchaseEditValue(key, draft[key]) !== purchaseEditValue(key, old[key]));
    const contextChanged = baseline.edit_context && incoming.edit_context
      ? baseline.edit_context !== incoming.edit_context
      : ["line_id", "purchase_order_id", "source_pi_id", "product_id", "unit"].some(key =>
        baseline[key as keyof PurchaseOrderLinePoolRow] !== incoming[key as keyof PurchaseOrderLinePoolRow]);
    const collision = purchaseEditKeys.some(key => purchaseEditValue(key, draft[key]) !== purchaseEditValue(key, old[key])
      && purchaseEditValue(key, fresh[key]) !== purchaseEditValue(key, old[key])
      && purchaseEditValue(key, fresh[key]) !== purchaseEditValue(key, draft[key]));
    if (saving || collision || (dirty && contextChanged)) return { baseline, draft };
    return { baseline: incoming, draft: rebasePurchaseDraft(old, draft, fresh) };
  }
  return { baseline: incoming, draft: linePoolRowToUpdatePayload(incoming) };
}
