import type { WorklistGroupSummary, WorklistRow } from "@/lib/shipmentWorkflow";

export type InboundOperationPatch = {
  inbound_operation_no: string | null;
};

type WorklistGroupStatusScope = Pick<
  WorklistGroupSummary,
  "child_count" | "completed" | "status_counts"
>;

type WorklistProductionScope = Pick<WorklistRow, "production_completed">;

type WorklistRowStatusScope = Pick<WorklistRow, "status">;

export function normalizeInboundOperationNo(value: string | null | undefined): string | null {
  const normalized = value?.trim() ?? "";
  return normalized || null;
}

export function commitInboundDraft(
  baseline: string | null | undefined,
  draft: string,
): InboundOperationPatch | null {
  const normalizedBaseline = normalizeInboundOperationNo(baseline);
  const normalizedDraft = normalizeInboundOperationNo(draft);
  return normalizedBaseline === normalizedDraft
    ? null
    : { inbound_operation_no: normalizedDraft };
}

export function worklistGroupProductionCompleted(rows: readonly WorklistProductionScope[]): boolean {
  return rows.length > 0 && rows.every((row) => Boolean(row.production_completed));
}

export function worklistGroupManagementCount(
  group: WorklistGroupStatusScope,
  statuses: readonly string[],
): number {
  if (!statuses.length || completedFilterCoversGroup(group, statuses)) {
    return group.child_count;
  }
  return statuses.reduce(
    (total, status) => total + Math.max(0, group.status_counts[status] ?? 0),
    0,
  );
}

export function filterWorklistRowsByStatusScope<T extends WorklistRowStatusScope>(
  group: WorklistGroupStatusScope,
  rows: readonly T[],
  statuses: readonly string[],
): T[] {
  return rows.filter((row) => worklistRowMatchesStatusScope(group, row.status, statuses));
}

export function worklistRowMatchesStatusScope(
  group: WorklistGroupStatusScope,
  status: string | null | undefined,
  statuses: readonly string[],
): boolean {
  return (
    !statuses.length
    || completedFilterCoversGroup(group, statuses)
    || statuses.includes(status ?? "待出货")
  );
}

function completedFilterCoversGroup(
  group: WorklistGroupStatusScope,
  statuses: readonly string[],
): boolean {
  return Boolean(group.completed) && statuses.includes("已出货");
}
