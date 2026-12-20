import { workspaceKeyPrefix } from "./auth.ts";
import type { BusinessScreenId } from "./businessWorkflow";

export const BUSINESS_WORKSPACE_STATE_VERSION = 1 as const;
const BUSINESS_WORKSPACE_STATE_KEY_PREFIX = "mu-contract-business-screen-state-v1";

export type BusinessWorkspaceState = {
  version: typeof BUSINESS_WORKSPACE_STATE_VERSION;
  scrollTop: number;
  scrollLeft: number;
  expandedIds: string[];
  selectedIds: string[];
};

export type BusinessWorkspaceStateValidIds = {
  validExpandedIds?: Iterable<string>;
  validSelectedIds?: Iterable<string>;
};

export function emptyBusinessWorkspaceState(): BusinessWorkspaceState {
  return {
    version: BUSINESS_WORKSPACE_STATE_VERSION,
    scrollTop: 0,
    scrollLeft: 0,
    expandedIds: [],
    selectedIds: [],
  };
}

export function businessWorkspaceStateStorageKey(screenId: BusinessScreenId, tableKey: string): string {
  return `${workspaceKeyPrefix()}${BUSINESS_WORKSPACE_STATE_KEY_PREFIX}:${encodeURIComponent(screenId)}:${encodeURIComponent(tableKey)}`;
}

export function parseBusinessWorkspaceState(raw: string | null | undefined): BusinessWorkspaceState {
  if (!raw) {
    return emptyBusinessWorkspaceState();
  }
  try {
    const parsed = JSON.parse(raw) as Partial<BusinessWorkspaceState> | null;
    if (!parsed || parsed.version !== BUSINESS_WORKSPACE_STATE_VERSION) {
      return emptyBusinessWorkspaceState();
    }
    return normalizeBusinessWorkspaceState(parsed);
  } catch {
    return emptyBusinessWorkspaceState();
  }
}

export function serializeBusinessWorkspaceState(state: BusinessWorkspaceState): string {
  return JSON.stringify(normalizeBusinessWorkspaceState(state));
}

export function pruneBusinessWorkspaceStateIds(
  state: BusinessWorkspaceState,
  validIds: BusinessWorkspaceStateValidIds,
): BusinessWorkspaceState {
  const expanded = validIds.validExpandedIds === undefined
    ? state.expandedIds
    : filterValidIds(state.expandedIds, validIds.validExpandedIds);
  const selected = validIds.validSelectedIds === undefined
    ? state.selectedIds
    : filterValidIds(state.selectedIds, validIds.validSelectedIds);
  if (sameIds(expanded, state.expandedIds) && sameIds(selected, state.selectedIds)) {
    return state;
  }
  return { ...state, expandedIds: expanded, selectedIds: selected };
}

export function readBusinessWorkspaceState(
  storage: Pick<Storage, "getItem">,
  screenId: BusinessScreenId,
  tableKey: string,
): BusinessWorkspaceState {
  try {
    return parseBusinessWorkspaceState(storage.getItem(businessWorkspaceStateStorageKey(screenId, tableKey)));
  } catch {
    return emptyBusinessWorkspaceState();
  }
}

export function writeBusinessWorkspaceState(
  storage: Pick<Storage, "setItem">,
  screenId: BusinessScreenId,
  tableKey: string,
  state: BusinessWorkspaceState,
): void {
  try {
    storage.setItem(
      businessWorkspaceStateStorageKey(screenId, tableKey),
      serializeBusinessWorkspaceState(state),
    );
  } catch {
    // Browsers may block storage; state restoration is best effort.
  }
}

function normalizeBusinessWorkspaceState(value: Partial<BusinessWorkspaceState>): BusinessWorkspaceState {
  return {
    version: BUSINESS_WORKSPACE_STATE_VERSION,
    scrollTop: nonNegativeNumber(value.scrollTop),
    scrollLeft: nonNegativeNumber(value.scrollLeft),
    expandedIds: uniqueIds(value.expandedIds),
    selectedIds: uniqueIds(value.selectedIds),
  };
}

function nonNegativeNumber(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

function uniqueIds(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return Array.from(
    new Set(
      value
        .filter((entry): entry is string => typeof entry === "string")
        .map((entry) => entry.trim())
        .filter(Boolean),
    ),
  );
}

function filterValidIds(ids: string[], validIds: Iterable<string>): string[] {
  const valid = new Set(Array.from(validIds, (id) => id.trim()).filter(Boolean));
  return ids.filter((id) => valid.has(id));
}

function sameIds(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}
