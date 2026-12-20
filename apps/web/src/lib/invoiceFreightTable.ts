import type { InvoiceBatchDetail } from "./shipmentWorkflow";
import { invoiceOrderLabel } from "./invoiceOrderLabel";

export type InvoiceFreightTableRow = { customer_id: string; freight_allocation: string; volume: string; packages: string };
const number = (value: string | undefined) => Number.isFinite(Number(value)) ? Number(value) : 0;

export function buildInvoiceFreightAllocationRows(detail: InvoiceBatchDetail) {
  const groups = new Map<string, { orders: string[]; volume: number; packages: number }>();
  for (const line of detail.lines) {
    const customerId = line.customer_id ?? "";
    const group = groups.get(customerId) ?? { orders: [], volume: 0, packages: 0 };
    if (line.order_no && !group.orders.includes(line.order_no)) group.orders.push(line.order_no);
    group.volume += number(line.cbm); group.packages += number(line.packages);
    groups.set(customerId, group);
  }
  return detail.customer_summaries.map(customer => {
    const group = groups.get(customer.customer_id) ?? { orders: [], volume: 0, packages: 0 };
    const override = detail.batch.freight_summary_overrides?.[customer.customer_id];
    return { customer_id: customer.customer_id,
      orderText: group.orders.map(order => invoiceOrderLabel(order, detail.batch.order_display_numbers)).join(" / "),
      freight_allocation: customer.freight_allocation ?? "0", hasFreight: customer.freight_allocation != null,
      volume: override?.volume ?? String(group.volume), packages: override?.packages ?? String(group.packages) };
  });
}

export function freightTableTotals(rows: InvoiceFreightTableRow[]) {
  return rows.reduce((sum, row) => ({ freight: sum.freight + number(row.freight_allocation),
    volume: sum.volume + number(row.volume), packages: sum.packages + number(row.packages) }),
  { freight: 0, volume: 0, packages: 0 });
}

export function freightTableValid(rows: InvoiceFreightTableRow[]) {
  return rows.length > 0 && rows.every(row => (["freight_allocation", "volume", "packages"] as const).every(key => {
    const value = row[key].trim();
    const decimals = { freight_allocation: 2, volume: 6, packages: 4 }[key];
    const limit = { freight_allocation: 9999999999.99, volume: 99999999.999999, packages: 9999999999.9999 }[key];
    return /^\d+(\.\d+)?$/.test(value) && (value.split(".")[1]?.length ?? 0) <= decimals
      && Number.isFinite(Number(value)) && Number(value) <= limit;
  }));
}
