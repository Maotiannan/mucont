import type { WorklistRow } from "./shipmentWorkflow.ts";

export type WorklistSelectionEntry = {
  rowId: string;
  shipmentRow?: WorklistRow;
  groupId: string;
  rowVersion: number;
  forceCompleted: boolean;
  status: string;
  label: string;
  managementEligible: boolean;
  shipmentEligible: boolean;
  shipmentIneligibleReason: string | null;
  packages: string;
  grossWeight: string;
  netWeight: string;
  cbm: string;
};

export type WorklistShipmentSummary = {
  selectedCount: number;
  shippableCount: number;
  packages: string;
  grossWeight: string;
  netWeight: string;
  cbm: string;
};

export function worklistSelectionEntryFromRow(
  row: WorklistRow,
  groupId: string,
): WorklistSelectionEntry {
  const reason = shipmentIneligibleReason(row);
  const productLabel = row.chinese_product_name?.trim() || row.product_name?.trim() || "未填写品名";
  const itemNo = row.item_no?.trim();
  return {
    rowId: row.row_id,
    shipmentRow: row,
    groupId,
    rowVersion: row.row_version,
    forceCompleted: Boolean(row.force_completed),
    status: row.status ?? "待出货",
    label: `${row.order_no?.trim() || "未填写 ORDER NO"} ${productLabel}${itemNo ? ` / ${itemNo}` : ""}`,
    managementEligible: true,
    shipmentEligible: reason === null,
    shipmentIneligibleReason: reason,
    packages: row.remaining_packages ?? "0",
    grossWeight: row.remaining_gross_weight ?? "0",
    netWeight: row.remaining_net_weight ?? "0",
    cbm: row.remaining_cbm ?? "0",
  };
}

export function applyResolvedWorklistSelection(
  selected: ReadonlyMap<string, WorklistSelectionEntry>,
  entries: Iterable<WorklistSelectionEntry>,
  resolvedRowIds: Iterable<string>,
  checked: boolean,
): Map<string, WorklistSelectionEntry> {
  const next = new Map(selected);
  if (checked) {
    for (const entry of entries) {
      next.set(entry.rowId, entry);
    }
    return next;
  }
  for (const rowId of resolvedRowIds) {
    next.delete(rowId);
  }
  return next;
}

export function mergeSelectionFacts(
  selected: ReadonlyMap<string, WorklistSelectionEntry>,
  latestFacts: Iterable<WorklistSelectionEntry>,
): Map<string, WorklistSelectionEntry> {
  const next = new Map(selected);
  for (const entry of latestFacts) {
    if (next.has(entry.rowId)) {
      next.set(entry.rowId, entry);
    }
  }
  return next;
}

export function toggleSelectionEntries(
  selected: ReadonlyMap<string, WorklistSelectionEntry>,
  entries: Iterable<WorklistSelectionEntry>,
): Map<string, WorklistSelectionEntry> {
  const eligibleById = new Map<string, WorklistSelectionEntry>();
  for (const entry of entries) {
    if (entry.managementEligible) {
      eligibleById.set(entry.rowId, entry);
    }
  }

  const next = new Map(selected);
  const remove = eligibleById.size > 0 && [...eligibleById.keys()].every((rowId) => next.has(rowId));
  for (const [rowId, entry] of eligibleById) {
    if (remove) {
      next.delete(rowId);
    } else {
      next.set(rowId, entry);
    }
  }
  return next;
}

export function pruneDeletedSelectionEntries(
  selected: ReadonlyMap<string, WorklistSelectionEntry>,
  deletedRowIds: Iterable<string>,
): Map<string, WorklistSelectionEntry> {
  const next = new Map(selected);
  for (const rowId of deletedRowIds) {
    next.delete(rowId);
  }
  return next;
}

export function selectedShipmentSummary(
  selected: ReadonlyMap<string, WorklistSelectionEntry>,
): WorklistShipmentSummary {
  const shippable = [...selected.values()].filter((entry) => entry.shipmentEligible);
  return {
    selectedCount: selected.size,
    shippableCount: shippable.length,
    packages: sumDecimalStrings(shippable.map((entry) => entry.packages)),
    grossWeight: sumDecimalStrings(shippable.map((entry) => entry.grossWeight)),
    netWeight: sumDecimalStrings(shippable.map((entry) => entry.netWeight)),
    cbm: sumDecimalStrings(shippable.map((entry) => entry.cbm)),
  };
}

type DecimalParts = {
  coefficient: bigint;
  scale: number;
};

function sumDecimalStrings(values: Iterable<string>): string {
  const parts = [...values].map(decimalParts);
  const scale = parts.reduce((maximum, value) => Math.max(maximum, value.scale), 0);
  const coefficient = parts.reduce(
    (total, value) => total + value.coefficient * 10n ** BigInt(scale - value.scale),
    0n,
  );
  return formatDecimalParts({ coefficient, scale });
}

function decimalParts(value: string): DecimalParts {
  const normalized = value.trim().replace(/,/g, "");
  const match = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(normalized);
  if (!match || (!match[2] && !match[3])) {
    return { coefficient: 0n, scale: 0 };
  }
  const fraction = match[3] ?? "";
  const sign = match[1] === "-" ? -1n : 1n;
  return {
    coefficient: sign * BigInt(`${match[2] || "0"}${fraction}`),
    scale: fraction.length,
  };
}

function formatDecimalParts({ coefficient, scale }: DecimalParts): string {
  if (coefficient === 0n) {
    return "0";
  }
  const sign = coefficient < 0n ? "-" : "";
  const digits = (coefficient < 0n ? -coefficient : coefficient).toString().padStart(scale + 1, "0");
  if (scale === 0) {
    return `${sign}${digits}`;
  }
  const integer = digits.slice(0, -scale) || "0";
  const fraction = digits.slice(-scale).replace(/0+$/, "");
  return fraction ? `${sign}${integer}.${fraction}` : `${sign}${integer}`;
}

function shipmentIneligibleReason(row: WorklistRow): string | null {
  if (row.force_completed) {
    return "已强制完成";
  }
  if (numericValue(row.remaining_quantity) <= 0) {
    return "剩余出货数量为 0";
  }
  if (numericValue(row.remaining_packages) <= 0) {
    return "剩余外箱数为 0";
  }
  if (row.status === "已出货" || row.status === "全部生成发票") {
    return `当前状态为${row.status}`;
  }
  return null;
}

function numericValue(value: string | null | undefined): number {
  const parsed = Number(String(value ?? "0").replace(/,/g, ""));
  return Number.isFinite(parsed) ? parsed : 0;
}
