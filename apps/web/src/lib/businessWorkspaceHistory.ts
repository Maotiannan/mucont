const BUSINESS_WORKSPACE_HISTORY_INDEX_KEY = "__muContractWorkspaceIndex";

export function readBusinessWorkspaceHistoryIndex(state: unknown): number | null {
  if (!state || typeof state !== "object" || Array.isArray(state)) {
    return null;
  }
  const value = (state as Record<string, unknown>)[BUSINESS_WORKSPACE_HISTORY_INDEX_KEY];
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : null;
}

export function mergeBusinessWorkspaceHistoryState(
  state: unknown,
  index: number,
): Record<string, unknown> {
  const current = state && typeof state === "object" && !Array.isArray(state)
    ? state as Record<string, unknown>
    : {};
  return { ...current, [BUSINESS_WORKSPACE_HISTORY_INDEX_KEY]: Math.max(0, Math.trunc(index)) };
}

export function nextBusinessWorkspaceHistoryIndex(currentIndex: number | null): number {
  return Math.max(0, currentIndex ?? 0) + 1;
}

export function restoreBusinessWorkspaceHistoryDelta({
  activeIndex,
  targetIndex,
}: {
  activeIndex: number;
  targetIndex: number;
}): number {
  return activeIndex - targetIndex;
}
