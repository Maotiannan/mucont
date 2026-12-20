import { arrangeShipmentGroups } from "./shipmentGroupOrder.ts";

type OrderedLine = { line_id: string; order_no?: string };

export function moveInvoiceGroup<T extends OrderedLine>(lines: readonly T[], groups: readonly string[]): T[] {
  return arrangeShipmentGroups(lines, groups, line => line.order_no?.trim() ?? "");
}

export function moveInvoiceLine<T extends OrderedLine>(lines: readonly T[], active: string, over: string): T[] {
  const from = lines.findIndex(line => line.line_id === active);
  const to = lines.findIndex(line => line.line_id === over);
  if (from < 0 || to < 0 || from === to || (lines[from].order_no?.trim() ?? "") !== (lines[to].order_no?.trim() ?? "")) return [...lines];
  const result = [...lines];
  result.splice(to, 0, result.splice(from, 1)[0]);
  return result;
}
