export type BusinessColumnPin = "left" | "right" | null;

export type BusinessTableColumn = {
  key: string;
  label: string;
  width: number;
  minWidth?: number;
  maxWidth?: number;
  locked?: boolean;
  defaultPin?: BusinessColumnPin;
};

export type BusinessTableColumnWidthMap = Record<string, number>;
export type BusinessColumnPinOverrides = Record<string, BusinessColumnPin>;
export type ResolvedBusinessColumnPins = Record<string, Exclude<BusinessColumnPin, null>>;

export type BusinessPinnedOffsets = {
  left: Record<string, number>;
  right: Record<string, number>;
  leftEdgeKey: string | null;
  rightEdgeKey: string | null;
};

const defaultMinWidth = 24;
const defaultMaxWidth = 420;
const minimumScrollableWidth = 200;

export function businessTableColumnStorageKey(tableKey: string): string {
  return `mu-contract.business-table-widths.${tableKey}.v1`;
}

export function clampColumnWidth(column: BusinessTableColumn, width: number): number {
  const minWidth = column.minWidth ?? defaultMinWidth;
  const maxWidth = column.maxWidth ?? defaultMaxWidth;
  if (!Number.isFinite(width)) {
    return column.width;
  }
  return Math.min(maxWidth, Math.max(minWidth, Math.round(width)));
}

export function normalizeColumnWidths(
  columns: BusinessTableColumn[],
  stored?: BusinessTableColumnWidthMap | null,
): number[] {
  return columns.map((column) => clampColumnWidth(column, stored?.[column.key] ?? column.width));
}

export function columnWidthsToMap(columns: BusinessTableColumn[], widths: number[]): BusinessTableColumnWidthMap {
  return Object.fromEntries(columns.map((column, index) => [column.key, clampColumnWidth(column, widths[index] ?? column.width)]));
}

export function parseColumnWidthMap(value: string | null): BusinessTableColumnWidthMap | null {
  if (!value) {
    return null;
  }
  try {
    const parsed = JSON.parse(value) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return null;
    }
    const entries = Object.entries(parsed)
      .filter(([, width]) => typeof width === "number" && Number.isFinite(width))
      .map(([key, width]) => [key, width as number]);
    return Object.fromEntries(entries);
  } catch {
    return null;
  }
}

export function sumColumnWidths(widths: number[]): number {
  return widths.reduce((total, width) => total + width, 0);
}

export function resolveColumnPins<T extends Pick<BusinessTableColumn, "key" | "defaultPin">>(
  columns: T[],
  overrides?: Partial<Record<string, BusinessColumnPin | unknown>> | null,
): ResolvedBusinessColumnPins {
  const pins: ResolvedBusinessColumnPins = {};
  for (const column of columns) {
    const hasOverride = Boolean(overrides && Object.prototype.hasOwnProperty.call(overrides, column.key));
    const override = hasOverride ? overrides?.[column.key] : undefined;
    const pin = override === "left" || override === "right" || override === null ? override : column.defaultPin;
    if (pin === "left" || pin === "right") {
      pins[column.key] = pin;
    }
  }
  return pins;
}

export function computePinnedOffsets(
  columns: BusinessTableColumn[],
  widths: number[],
  pins: ResolvedBusinessColumnPins,
): BusinessPinnedOffsets {
  const normalizedWidths = normalizeColumnWidths(columns, columnWidthsToMap(columns, widths));
  const left: Record<string, number> = {};
  const right: Record<string, number> = {};
  let leftOffset = 0;
  let rightOffset = 0;
  let leftEdgeKey: string | null = null;
  let rightEdgeKey: string | null = null;

  columns.forEach((column, index) => {
    if (pins[column.key] !== "left") {
      return;
    }
    left[column.key] = leftOffset;
    leftOffset += normalizedWidths[index] ?? 0;
    leftEdgeKey = column.key;
  });

  for (let index = columns.length - 1; index >= 0; index -= 1) {
    const column = columns[index];
    if (pins[column.key] !== "right") {
      continue;
    }
    right[column.key] = rightOffset;
    rightOffset += normalizedWidths[index] ?? 0;
    rightEdgeKey = column.key;
  }

  return { left, right, leftEdgeKey, rightEdgeKey };
}

export function validatePinnedWidth(
  columns: BusinessTableColumn[],
  widths: number[],
  pins: ResolvedBusinessColumnPins,
  viewportWidth: number,
  maxRatio = 0.6,
): boolean {
  if (!Number.isFinite(viewportWidth) || viewportWidth <= 0 || !Number.isFinite(maxRatio) || maxRatio <= 0) {
    return false;
  }
  const normalizedWidths = normalizeColumnWidths(columns, columnWidthsToMap(columns, widths));
  const pinnedWidth = columns.reduce(
    (total, column, index) => total + (pins[column.key] ? (normalizedWidths[index] ?? 0) : 0),
    0,
  );
  const pinBudget = Math.min(
    viewportWidth * Math.min(1, maxRatio),
    Math.max(0, viewportWidth - minimumScrollableWidth),
  );
  return pinnedWidth <= pinBudget;
}

export function fitColumnPinsToWidth(
  columns: BusinessTableColumn[],
  widths: number[],
  requestedPins: ResolvedBusinessColumnPins,
  viewportWidth: number,
  maxRatio = 0.6,
): ResolvedBusinessColumnPins {
  if (viewportWidth <= 0 || validatePinnedWidth(columns, widths, requestedPins, viewportWidth, maxRatio)) {
    return { ...requestedPins };
  }

  const requestedColumns = columns.filter((column) => requestedPins[column.key]);
  const locked = requestedColumns.filter((column) => column.locked);
  const normal = requestedColumns.filter((column) => !column.locked);
  const candidates = [...locked, ...normal];
  const fitted: ResolvedBusinessColumnPins = {};

  for (const column of candidates) {
    const candidatePins = { ...fitted, [column.key]: requestedPins[column.key] };
    if (validatePinnedWidth(columns, widths, candidatePins, viewportWidth, maxRatio)) {
      fitted[column.key] = requestedPins[column.key];
    }
  }
  return fitted;
}
