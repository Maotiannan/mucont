import { invoiceCarrierOptions, type InvoiceBatchHeaderPatch, type InvoiceLinePatch } from "./shipmentWorkflow.ts";

export type InvoiceHeaderDraft = {
  departure_date: string;
  estimated_arrival_date: string;
  release_date: string;
  [field: `order_fee:${string}`]: string;
  [field: `order_suffix:${string}`]: string;
  [field: `prepayment_display:${string}`]: string;
  invoice_number: string;
  invoice_date: string;
  carrier: string;
  container_no: string;
  bill_of_lading_no: string;
  consignee: string;
  total_freight: string;
};

export type InvoiceLineDraft = {
  customer_id: string;
  customer_name: string;
  order_no: string;
  product_name: string;
  specification: string;
  packing: string;
  quantity: string;
  unit: string;
  purchase_unit_price: string;
  sales_unit_price: string;
  packages: string;
  gross_weight: string;
  net_weight: string;
  cbm: string;
};

export type InvoiceHeaderField = keyof InvoiceHeaderDraft;
export type InvoiceLineField = keyof InvoiceLineDraft;

export const numericInvoiceLineFields = new Set<InvoiceLineField>([
  "quantity",
  "purchase_unit_price",
  "sales_unit_price",
  "packages",
  "gross_weight",
  "net_weight",
  "cbm",
]);

export function isOrderFeeField(field: string): field is `order_fee:${string}` {
  return field.startsWith("order_fee:");
}

export function isOrderSuffixField(field: string): field is `order_suffix:${string}` {
  return field.startsWith("order_suffix:");
}

export function orderFeeValidationMessage(value: string): string | null {
  const normalized = value.trim().replace(/,/g, "");
  if (!normalized) return null;
  if (!/^[+-]?\d+(?:\.\d{0,2})?$/.test(normalized)) return "费用请输入正数或负数，最多两位小数";
  if (!Number.isFinite(Number(normalized)) || Math.abs(Number(normalized)) > 999999999999.99) return "费用超出允许金额范围";
  return null;
}

export function normalizeHeaderPatch(patch: Partial<InvoiceHeaderDraft>): Partial<InvoiceBatchHeaderPatch> {
  const output: Partial<InvoiceBatchHeaderPatch> = {};
  for (const [key, value] of Object.entries(patch) as [InvoiceHeaderField, string][]) {
    if (isOrderSuffixField(key)) {
      const order = key.slice("order_suffix:".length);
      (output.order_display_numbers ??= {})[order] = order + value.trim().toUpperCase();
    } else if (isOrderFeeField(key)) {
      (output.order_fees ??= {})[key.slice("order_fee:".length)] = value.trim().replace(/,/g, "") || "0";
    } else if (isPrepaymentDisplayField(key)) {
      (output.prepayment_display ??= {})[key.slice("prepayment_display:".length)] = value === "true";
    } else if (key === "carrier") {
      output.carrier = invoiceCarrierOptions.find(option => option === value) ?? null;
    } else {
      output[key] = value.trim() ? value : null;
    }
  }
  return output;
}

function isPrepaymentDisplayField(field: string): field is `prepayment_display:${string}` {
  return field.startsWith("prepayment_display:");
}

export function normalizeLinePatch(patch: Partial<InvoiceLineDraft>): Partial<InvoiceLinePatch> {
  const output: Partial<InvoiceLinePatch> = {};
  for (const [key, value] of Object.entries(patch) as [InvoiceLineField, string][]) {
    output[key] = value;
  }
  return output;
}

export function sameInvoiceDraftValue(
  field: InvoiceHeaderField | InvoiceLineField,
  left: string,
  right: string,
): boolean {
  left ??= "";
  right ??= "";
  if (isOrderSuffixField(field)) return left.trim().toUpperCase() === right.trim().toUpperCase();
  const numericField = isOrderFeeField(field) || field === "total_freight" || numericInvoiceLineFields.has(field as InvoiceLineField);
  if (!numericField) {
    return left === right;
  }
  const leftNumber = Number(left.trim().replace(/,/g, ""));
  const rightNumber = Number(right.trim().replace(/,/g, ""));
  return Number.isFinite(leftNumber) && Number.isFinite(rightNumber)
    ? leftNumber === rightNumber
    : left === right;
}
