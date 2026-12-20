import {
  normalizeColumnWidths,
  resolveColumnPins,
  validatePinnedWidth,
  type BusinessColumnPin,
  type BusinessTableColumn,
  type BusinessTableColumnWidthMap,
} from "./businessTableColumns.ts";
import { resolveColumnLayout, type ColumnLayout, type DisplayPreferences } from "./displayPreferences.ts";

export type BusinessTableLayoutGeometry = {
  tableKey: string;
  label: string;
  columns: BusinessTableColumn[];
  widths: BusinessTableColumnWidthMap;
  viewportWidth: number;
};

export type BusinessTableLayoutChange =
  | { kind: "visibility"; key: string }
  | { kind: "pin"; key: string; pin: BusinessColumnPin }
  | { kind: "reset" };

/** A null result means the requested fixed width exceeds the viewport budget. */
export function changeBusinessTableLayout(
  preferences: DisplayPreferences,
  geometry: BusinessTableLayoutGeometry,
  change: BusinessTableLayoutChange,
): DisplayPreferences | null {
  const { tableKey, columns, widths, viewportWidth } = geometry;
  const columnLayout = { ...preferences.columnLayout };
  const existing = columnLayout[tableKey];
  if (change.kind === "reset") {
    if (!existing) return preferences;
    delete columnLayout[tableKey];
    return { ...preferences, columnLayout };
  }

  const column = columns.find(candidate => candidate.key === change.key);
  if (!column) return preferences;
  const current: ColumnLayout = existing ?? { hidden: [], order: [] };
  if (change.kind === "visibility") {
    if (column.locked) return preferences;
    columnLayout[tableKey] = { ...current, hidden: current.hidden.includes(column.key)
      ? current.hidden.filter(key => key !== column.key)
      : [...current.hidden, column.key] };
  } else {
    const { pin } = change;
    const previous = resolveColumnPins([column], current.pins)[column.key] ?? null;
    if (pin === previous || (pin && current.hidden.includes(column.key) && !column.locked)) return preferences;
    const pins = { ...current.pins };
    if ((column.defaultPin ?? null) === pin) delete pins[column.key];
    else pins[column.key] = pin;

    if (pin && !previous) {
      const visible = resolveColumnLayout(preferences, tableKey, columns,
        columns.filter(candidate => candidate.locked).map(candidate => candidate.key));
      if (!validatePinnedWidth(visible, normalizeColumnWidths(visible, widths), resolveColumnPins(visible, pins), viewportWidth)) {
        return null;
      }
    }
    columnLayout[tableKey] = { ...current, pins };
  }
  return { ...preferences, columnLayout };
}
