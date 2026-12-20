// Display preferences are presentation-only. They never change stored drafts,
// field values, calculations, or generated documents — they only drive how the
// dense tables and numbers are rendered on screen, via CSS custom properties
// and a shared number formatter. Persisted to localStorage so a workstation
// keeps its operator's preferred density/precision across sessions.

import type { BusinessColumnPinOverrides } from "./businessTableColumns.ts";
import { TABLE_FIELD_REGISTRY, getTableDefinition, getTableFieldDefinition } from "./tableFieldRegistry.ts";

export type TableDensity = "ultraCompact" | "compact" | "standard" | "relaxed";
export type TableScrollbar = "hidden" | "system" | "thin";
export type GridLineStrength = "soft" | "standard" | "strong";
export type GridLineWidth = 1 | 2 | 3;
export type CellAlign = "left" | "center" | "right";
export type CellVAlign = "top" | "middle" | "bottom";
export type TableGridLineWidthMap = Record<string, GridLineWidth>;

// Per-field cell format (Excel-like): number precision + appearance. A field
// with no entry falls back to sensible per-kind defaults.
export type ColumnFormat = {
  // Explicit decimal choices (including older saved formats) keep fixed precision.
  trimDefaultZeros?: boolean;
  decimals: number;
  thousands: boolean;
  align: CellAlign;
  vAlign: CellVAlign;
  bold: boolean;
  italic: boolean;
};
export type ColumnFormatMap = Record<string, Record<string, ColumnFormat>>;

// Per-table column visibility, order, and pin overrides. `hidden` lists hidden column keys;
// `order` is the desired left-to-right key order (keys missing from `order`
// keep their registry order, appended after the listed ones). `pins` stores
// explicit left/right choices and null when a default-pinned column is unpinned.
export type ColumnLayout = { hidden: string[]; order: string[]; pins?: BusinessColumnPinOverrides };
export type ColumnLayoutMap = Record<string, ColumnLayout>;

export type DisplayPreferences = {
  density: TableDensity;
  densityExplicitlySet: boolean;
  tableScrollbar: TableScrollbar;
  fontScale: number; // 0.85 – 1.25 multiplier on the table font size
  zebra: boolean;
  gridLines: GridLineStrength;
  gridLineColor: string;
  tableGridLineWidths: TableGridLineWidthMap;
  decimals: number; // global fallback decimals for fields without a specific rule
  thousandsSeparator: boolean;
  columnFormats: ColumnFormatMap; // columnFormats[tableKey][fieldKey]
  columnLayout: ColumnLayoutMap; // columnLayout[tableKey] = { hidden, order }
};

export const DISPLAY_PREFERENCES_STORAGE_KEY = "mu-contract-display-preferences-v1";
export const DEFAULT_GRID_LINE_COLOR = "#e3e7ec";

export const GRID_LINE_COLOR_PRESETS = [
  { strength: "soft", label: "浅", ariaLabel: "浅色表格线", value: "#f1f3f6" },
  { strength: "standard", label: "中", ariaLabel: "中等表格线", value: DEFAULT_GRID_LINE_COLOR },
  { strength: "strong", label: "深", ariaLabel: "深色表格线", value: "#cdd3db" },
] as const satisfies ReadonlyArray<{
  strength: GridLineStrength;
  label: string;
  ariaLabel: string;
  value: string;
}>;

export const defaultDisplayPreferences: DisplayPreferences = {
  density: "standard",
  densityExplicitlySet: false,
  tableScrollbar: "hidden",
  fontScale: 1,
  zebra: true,
  gridLines: "standard",
  gridLineColor: DEFAULT_GRID_LINE_COLOR,
  tableGridLineWidths: {},
  decimals: 2,
  thousandsSeparator: false,
  columnFormats: {},
  columnLayout: {},
};

const DENSITY_TOKENS: Record<TableDensity, {
  fontPx: number;
  padY: number;
  padX: number;
  controlH: number;
  rowMin: number;
}> = {
  ultraCompact: { fontPx: 10, padY: 2, padX: 3, controlH: 20, rowMin: 18 },
  compact: { fontPx: 10.5, padY: 2, padX: 5, controlH: 26, rowMin: 22 },
  standard: { fontPx: 11.5, padY: 4, padX: 6, controlH: 32, rowMin: 26 },
  relaxed: { fontPx: 13, padY: 7, padX: 9, controlH: 38, rowMin: 32 },
};

const GRID_LINE_COLORS: Record<GridLineStrength, string> = {
  soft: GRID_LINE_COLOR_PRESETS[0].value,
  standard: GRID_LINE_COLOR_PRESETS[1].value,
  strong: GRID_LINE_COLOR_PRESETS[2].value,
};

const SAFE_HEX_COLOR_PATTERN = /^#[0-9a-f]{6}$/i;

export function normalizeGridLineColor(value: unknown, fallback = DEFAULT_GRID_LINE_COLOR): string {
  if (typeof value === "string" && SAFE_HEX_COLOR_PATTERN.test(value.trim())) {
    return value.trim().toLowerCase();
  }
  return fallback;
}

export function normalizeGridLineWidth(value: unknown, fallback: GridLineWidth = 1): GridLineWidth {
  return value === 1 || value === 2 || value === 3 ? value : fallback;
}

function normalizeTableGridLineWidths(value: unknown): TableGridLineWidthMap {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return {};
  }
  const result: TableGridLineWidthMap = {};
  for (const [tableKey, width] of Object.entries(value as Record<string, unknown>)) {
    if (width === 1 || width === 2 || width === 3) {
      result[tableKey] = width;
    }
  }
  return result;
}

export function clampFontScale(value: number): number {
  if (!Number.isFinite(value)) {
    return 1;
  }
  return Math.min(1.25, Math.max(0.85, Math.round(value * 100) / 100));
}

export function columnDecimalLimit(tableKey: string, fieldKey: string): number {
  return Math.max(4, getTableFieldDefinition(tableKey, fieldKey)?.defaultDecimals ?? 0);
}

export function clampDecimals(value: number, limit = 4): number {
  if (!Number.isFinite(value)) {
    return 2;
  }
  return Math.min(limit, Math.max(0, Math.round(value)));
}

export function normalizeDisplayPreferences(value: Partial<DisplayPreferences> | null | undefined): DisplayPreferences {
  const source = value ?? {};
  const density: TableDensity = source.density === "ultraCompact"
    || source.density === "compact"
    || source.density === "relaxed"
    ? source.density
    : "standard";
  const gridLines: GridLineStrength =
    source.gridLines === "soft" || source.gridLines === "strong" ? source.gridLines : "standard";
  const gridLineColor = Object.prototype.hasOwnProperty.call(source, "gridLineColor")
    ? normalizeGridLineColor(source.gridLineColor)
    : GRID_LINE_COLORS[gridLines];
  return {
    density,
    densityExplicitlySet: source.densityExplicitlySet === true,
    tableScrollbar: source.tableScrollbar === "system" || source.tableScrollbar === "thin"
      ? source.tableScrollbar
      : "hidden",
    gridLines,
    gridLineColor,
    tableGridLineWidths: normalizeTableGridLineWidths(source.tableGridLineWidths),
    fontScale: clampFontScale(typeof source.fontScale === "number" ? source.fontScale : 1),
    zebra: typeof source.zebra === "boolean" ? source.zebra : true,
    decimals: clampDecimals(typeof source.decimals === "number" ? source.decimals : 2),
    thousandsSeparator: Boolean(source.thousandsSeparator),
    columnFormats: normalizeColumnFormats(source.columnFormats),
    columnLayout: normalizeColumnLayout(source.columnLayout),
  };
}

export function resolveEffectiveTableDensity(
  preferences: DisplayPreferences,
  defaultDensity?: TableDensity,
): TableDensity {
  if (preferences.densityExplicitlySet || !defaultDensity) {
    return preferences.density;
  }
  return defaultDensity;
}

export function resolveTableGridLineWidth(
  preferences: DisplayPreferences,
  tableKey?: string,
): GridLineWidth {
  if (!tableKey) {
    return 1;
  }
  return normalizeGridLineWidth(preferences.tableGridLineWidths?.[tableKey]);
}

export function tableDensityCssVariables(
  preferences: DisplayPreferences,
  defaultDensity?: TableDensity,
  tableKey?: string,
): Record<string, string> {
  const density = resolveEffectiveTableDensity(preferences, defaultDensity);
  const tokens = DENSITY_TOKENS[density];
  const fontPx = Math.round(tokens.fontPx * preferences.fontScale * 100) / 100;
  return {
    "--table-font-size": `${fontPx}px`,
    "--table-cell-pad-y": `${tokens.padY}px`,
    "--table-cell-pad-x": `${tokens.padX}px`,
    "--table-row-min": `${tokens.rowMin}px`,
    "--table-control-height": `${tokens.controlH}px`,
    "--table-border-width": `${resolveTableGridLineWidth(preferences, tableKey)}px`,
    "--business-grid-line-color": normalizeGridLineColor(preferences.gridLineColor),
  };
}

function normalizeColumnLayout(value: unknown): ColumnLayoutMap {
  if (!value || typeof value !== "object") {
    return {};
  }
  const result: ColumnLayoutMap = {};
  for (const [tableKey, layout] of Object.entries(value as Record<string, unknown>)) {
    if (!layout || typeof layout !== "object") {
      continue;
    }
    const raw = layout as { hidden?: unknown; order?: unknown; pins?: unknown };
    const hidden = Array.isArray(raw.hidden) ? raw.hidden.filter((key): key is string => typeof key === "string") : [];
    const order = Array.isArray(raw.order) ? raw.order.filter((key): key is string => typeof key === "string") : [];
    const pins: BusinessColumnPinOverrides = {};
    if (raw.pins && typeof raw.pins === "object" && !Array.isArray(raw.pins)) {
      for (const [columnKey, direction] of Object.entries(raw.pins as Record<string, unknown>)) {
        if (direction === "left" || direction === "right" || direction === null) {
          pins[columnKey] = direction;
        }
      }
    }
    result[tableKey] = { hidden, order, pins };
  }
  return result;
}

type ColumnOrderInsertion = { key: string; before?: string; after?: string };

const COLUMN_ORDER_INSERTIONS: Record<string, readonly ColumnOrderInsertion[]> = {
  "pi-lines": [{ key: "itemNo", before: "actions" }],
  "pi-record-directory": [{ key: "totalVolume", after: "totalAmount", before: "createdAt" }],
  "shipment-worklist": [
    { key: "purchaseContractNo", before: "productName" },
    { key: "production", after: "netWeight", before: "unitCbm" },
    { key: "inboundOperationNo", after: "production", before: "unitCbm" },
  ],
};

function migrateSavedColumnOrder(tableKey: string, order: readonly string[]): string[] {
  if (tableKey === "factory-settings") {
    return ["select", ...order.filter(key => key !== "select").map(key => key === "ownership" ? "sharing" : key)];
  }
  const migrated = [...order];
  for (const insertion of COLUMN_ORDER_INSERTIONS[tableKey] ?? []) {
    if (migrated.includes(insertion.key)) {
      continue;
    }
    const afterIndex = insertion.after ? migrated.indexOf(insertion.after) : -1;
    if (afterIndex >= 0) {
      migrated.splice(afterIndex + 1, 0, insertion.key);
      continue;
    }
    const beforeIndex = insertion.before ? migrated.indexOf(insertion.before) : -1;
    if (beforeIndex >= 0) {
      migrated.splice(beforeIndex, 0, insertion.key);
    }
  }
  return migrated;
}

// Resolve the effective columns for a table: applies the operator's order, then
// drops hidden columns. Locked keys (e.g. selection / row actions) are never
// hidden and never reordered out. Columns not mentioned in the saved order keep
// their registry order, appended after the ordered ones.
// Columns in the operator's saved order (hidden ones still included). Keys not
// in the saved order keep their registry order, appended after the ordered ones.
export function resolveColumnOrder<T extends { key: string }>(
  preferences: DisplayPreferences,
  tableKey: string,
  allColumns: T[],
): T[] {
  const layout = preferences.columnLayout?.[tableKey];
  const byKey = new Map(allColumns.map((column) => [column.key, column]));
  const ordered: T[] = [];
  const seen = new Set<string>();
  for (const key of migrateSavedColumnOrder(tableKey, layout?.order ?? [])) {
    const column = byKey.get(key);
    if (column && !seen.has(key)) {
      ordered.push(column);
      seen.add(key);
    }
  }
  for (const column of allColumns) {
    if (!seen.has(column.key)) {
      ordered.push(column);
      seen.add(column.key);
    }
  }
  return ordered;
}

// Effective columns: ordered, then hidden columns dropped. Locked keys are never
// hidden.
export function resolveColumnLayout<T extends { key: string }>(
  preferences: DisplayPreferences,
  tableKey: string,
  allColumns: T[],
  lockedKeys: string[] = [],
): T[] {
  const hidden = new Set(preferences.columnLayout?.[tableKey]?.hidden ?? []);
  const locked = new Set(lockedKeys);
  return resolveColumnOrder(preferences, tableKey, allColumns).filter(
    (column) => locked.has(column.key) || !hidden.has(column.key),
  );
}

export function isColumnHidden(preferences: DisplayPreferences, tableKey: string, columnKey: string): boolean {
  return (preferences.columnLayout?.[tableKey]?.hidden ?? []).includes(columnKey);
}

function normalizeColumnFormats(value: unknown): ColumnFormatMap {
  if (!value || typeof value !== "object") {
    return {};
  }
  const result: ColumnFormatMap = {};
  for (const [tableKey, fields] of Object.entries(value as Record<string, unknown>)) {
    if (!fields || typeof fields !== "object") {
      continue;
    }
    const tableEntry: Record<string, ColumnFormat> = {};
    for (const [fieldKey, format] of Object.entries(fields as Record<string, unknown>)) {
      if (!format || typeof format !== "object") {
        continue;
      }
      const raw = format as {
        trimDefaultZeros?: unknown;
        decimals?: unknown;
        thousands?: unknown;
        align?: unknown;
        vAlign?: unknown;
        bold?: unknown;
        italic?: unknown;
      };
      tableEntry[fieldKey] = {
        decimals: clampDecimals(typeof raw.decimals === "number" ? raw.decimals : 2, columnDecimalLimit(tableKey, fieldKey)),
        ...(raw.trimDefaultZeros === true && getTableFieldDefinition(tableKey, fieldKey)?.trimDefaultZeros ? { trimDefaultZeros: true } : {}),
        thousands: Boolean(raw.thousands),
        align: raw.align === "left" || raw.align === "center" || raw.align === "right" ? raw.align : "right",
        vAlign: raw.vAlign === "top" || raw.vAlign === "bottom" || raw.vAlign === "middle" ? raw.vAlign : "middle",
        bold: Boolean(raw.bold),
        italic: Boolean(raw.italic),
      };
    }
    if (Object.keys(tableEntry).length > 0) {
      result[tableKey] = tableEntry;
    }
  }
  return result;
}

// Effective format for a registered numeric column: explicit per-field override
// → the field's registry default decimals → the global fallback. Thousands falls
// back to the global separator setting.
export function resolveColumnFormat(
  preferences: DisplayPreferences,
  tableKey: string,
  fieldKey: string,
): ColumnFormat {
  const override = preferences.columnFormats?.[tableKey]?.[fieldKey];
  if (override) {
    return override;
  }
  const definition = getTableFieldDefinition(tableKey, fieldKey);
  return {
    decimals: definition ? definition.defaultDecimals : preferences.decimals,
    ...(definition?.trimDefaultZeros ? { trimDefaultZeros: true } : {}),
    thousands: preferences.thousandsSeparator,
    align: "right",
    vAlign: "middle",
    bold: false,
    italic: false,
  };
}

// Injected stylesheet that applies per-field alignment / weight / style to every
// matching column cell across the app, keyed by the business column identifier.
// Number precision is handled separately (formatColumnNumber); this is the CSS
// half of the per-cell format and needs no per-cell wiring.
export function buildColumnFormatCss(preferences: DisplayPreferences): string {
  const rules: string[] = [];
  for (const table of TABLE_FIELD_REGISTRY) {
    const overrides = preferences.columnFormats?.[table.key];
    if (!overrides) {
      continue;
    }
    for (const field of table.fields) {
      const format = overrides[field.key];
      if (!format) {
        continue;
      }
      const selectorBase = `.${table.tableClassName}`;
      const th = `${selectorBase} th[data-column-key="${field.key}"]`;
      const td = `${selectorBase} td[data-column-key="${field.key}"]`;
      rules.push(
        `${th},${td}{text-align:${format.align};}`,
      );
      const tdDecls = [`vertical-align:${format.vAlign}`];
      if (format.bold) {
        tdDecls.push("font-weight:700");
      }
      if (format.italic) {
        tdDecls.push("font-style:italic");
      }
      rules.push(`${td}{${tdDecls.join(";")};}`);
      rules.push(`${td} input,${td} textarea,${td} .denseEditableCellReadButton{text-align:inherit;font-weight:inherit;font-style:inherit;}`);
    }
  }
  return rules.join("\n");
}

export function readDisplayPreferences(): DisplayPreferences {
  if (typeof window === "undefined") {
    return { ...defaultDisplayPreferences };
  }
  try {
    const raw = window.localStorage.getItem(DISPLAY_PREFERENCES_STORAGE_KEY);
    if (!raw) {
      return { ...defaultDisplayPreferences };
    }
    return normalizeDisplayPreferences(JSON.parse(raw) as Partial<DisplayPreferences>);
  } catch {
    return { ...defaultDisplayPreferences };
  }
}

export function writeDisplayPreferences(preferences: DisplayPreferences): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(DISPLAY_PREFERENCES_STORAGE_KEY, JSON.stringify(preferences));
  } catch {
    // Ignore storage failures (private mode / quota); preferences still apply in-memory.
  }
}

// Pushes preferences onto the document root as CSS custom properties + a couple
// of state classes. Tables read these variables, so changes are instant and global.
export function applyDisplayPreferences(preferences: DisplayPreferences): void {
  if (typeof document === "undefined") {
    return;
  }
  const tokens = DENSITY_TOKENS[preferences.density];
  const root = document.documentElement;
  for (const [name, value] of Object.entries(tableDensityCssVariables(preferences))) {
    root.style.setProperty(name, value);
  }
  root.style.setProperty("--control-h", `${tokens.controlH}px`);
  const gridLineColor = normalizeGridLineColor(preferences.gridLineColor, GRID_LINE_COLORS[preferences.gridLines]);
  root.style.setProperty("--business-grid-line-color", gridLineColor);
  root.style.setProperty("--table-line", gridLineColor);
  root.style.setProperty("--table-zebra", preferences.zebra ? "#f7f9fb" : "transparent");
  root.dataset.tableDensity = preferences.density;
  root.dataset.tableScrollbar = preferences.tableScrollbar;
  root.dataset.tableZebra = preferences.zebra ? "on" : "off";

  const styleId = "mu-column-format-styles";
  let styleEl = document.getElementById(styleId) as HTMLStyleElement | null;
  if (!styleEl) {
    styleEl = document.createElement("style");
    styleEl.id = styleId;
    document.head.appendChild(styleEl);
  }
  styleEl.textContent = buildColumnFormatCss(preferences);
}

const DISPLAY_PREFERENCES_EVENT = "mu-contract-display-preferences-change";

// Persist + apply + broadcast in one call so every open table reacts live.
export function publishDisplayPreferences(preferences: DisplayPreferences): void {
  writeDisplayPreferences(preferences);
  applyDisplayPreferences(preferences);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(DISPLAY_PREFERENCES_EVENT, { detail: preferences }));
  }
}

// Subscribe to preference changes (same tab via CustomEvent, other tabs via the
// storage event). Returns an unsubscribe function.
export function subscribeDisplayPreferences(callback: (preferences: DisplayPreferences) => void): () => void {
  if (typeof window === "undefined") {
    return () => {};
  }
  const onCustom = (event: Event) => {
    const detail = (event as CustomEvent<DisplayPreferences>).detail;
    callback(detail ? normalizeDisplayPreferences(detail) : readDisplayPreferences());
  };
  const onStorage = (event: StorageEvent) => {
    if (event.key === DISPLAY_PREFERENCES_STORAGE_KEY) {
      callback(readDisplayPreferences());
    }
  };
  window.addEventListener(DISPLAY_PREFERENCES_EVENT, onCustom);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(DISPLAY_PREFERENCES_EVENT, onCustom);
    window.removeEventListener("storage", onStorage);
  };
}

// Shared display formatter for computed/derived numbers shown as text in dense
// tables. Editable inputs keep the operator's raw precision; this only reskins
// values the system computes for display.
export function formatDisplayNumber(
  value: number | string | null | undefined,
  format: ColumnFormat,
  minimumDecimals = format.decimals,
): string {
  if (value === null || value === undefined || value === "") {
    return "";
  }
  const numeric = typeof value === "number" ? value : Number(String(value).replace(/,/g, ""));
  if (!Number.isFinite(numeric)) {
    return typeof value === "string" ? value : "";
  }
  return numeric.toLocaleString("en-US", {
    minimumFractionDigits: minimumDecimals,
    maximumFractionDigits: format.decimals,
    useGrouping: format.thousands,
  });
}

// Format a registered table column's value using its resolved per-field rule.
export function formatColumnNumber(
  value: number | string | null | undefined,
  preferences: DisplayPreferences,
  tableKey: string,
  fieldKey: string,
): string {
  const format = resolveColumnFormat(preferences, tableKey, fieldKey);
  return formatDisplayNumber(value, format, format.trimDefaultZeros ? 0 : format.decimals);
}
