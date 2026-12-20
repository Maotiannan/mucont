import type { WorklistRow } from "./shipmentWorkflow.ts";
import type { WorklistSelectionEntry } from "./worklistSelection.ts";
import type { InboundOrderTarget } from "./inboundOrders.ts";
import { inboundOrderStateKey } from "./inboundOrderState.ts";

export function worklistGroupKeyForRow(row: WorklistRow): string {
  return row.order_no ? `order:${row.order_no}` : row.purchase_order_id ? `po:${row.purchase_order_id}` : "";
}

export function inboundOrderTargetsForRows(rows: WorklistRow[]): InboundOrderTarget[] {
  return mergeInboundOrderTargets(
    rows.map((row) => ({ trigger_kind: "child", trigger_id: row.row_id })),
    rows
      .map((row) => worklistGroupKeyForRow(row))
      .filter(Boolean)
      .map((groupId) => ({ trigger_kind: "parent", trigger_id: groupId })),
  );
}

export function inboundOrderTargetsForSelectionEntries(entries: WorklistSelectionEntry[]): InboundOrderTarget[] {
  return mergeInboundOrderTargets(
    entries.map((entry) => ({ trigger_kind: "child", trigger_id: entry.rowId })),
    entries.map((entry) => ({ trigger_kind: "parent", trigger_id: entry.groupId })),
  );
}

export function mergeInboundOrderTargets(...groups: InboundOrderTarget[][]): InboundOrderTarget[] {
  const targets = new Map<string, InboundOrderTarget>();
  for (const target of groups.flat()) {
    targets.set(inboundOrderStateKey(target.trigger_kind, target.trigger_id), target);
  }
  return [...targets.values()];
}
