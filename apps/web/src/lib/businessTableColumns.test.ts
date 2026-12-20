import assert from "node:assert/strict";
import test from "node:test";

import {
  businessTableColumnStorageKey,
  clampColumnWidth,
  columnWidthsToMap,
  computePinnedOffsets,
  fitColumnPinsToWidth,
  normalizeColumnWidths,
  parseColumnWidthMap,
  resolveColumnPins,
  sumColumnWidths,
  validatePinnedWidth,
  type BusinessTableColumn,
} from "./businessTableColumns.ts";

const columns: BusinessTableColumn[] = [
  { key: "name", label: "产品名称", width: 120, minWidth: 80, maxWidth: 220 },
  { key: "qty", label: "数量", width: 56, minWidth: 40, maxWidth: 90 },
];

test("business table column widths are clamped and restored by column key", () => {
  assert.deepEqual(normalizeColumnWidths(columns, { name: 300, qty: 20 }), [220, 40]);
  assert.deepEqual(normalizeColumnWidths(columns, { name: 160 }), [160, 56]);
  assert.equal(clampColumnWidth(columns[0], Number.NaN), 120);
  assert.deepEqual(columnWidthsToMap(columns, [160, 44]), { name: 160, qty: 44 });
  assert.equal(sumColumnWidths([160, 44]), 204);
});

test("ordinary columns can shrink to 24px while interactive columns keep explicit safe minimums", () => {
  const ordinary: BusinessTableColumn = { key: "note", label: "备注", width: 120 };
  const selection: BusinessTableColumn = { key: "select", label: "选择", width: 42, minWidth: 38 };
  const actions: BusinessTableColumn = { key: "actions", label: "操作", width: 112, minWidth: 106 };

  assert.equal(clampColumnWidth(ordinary, 1), 24);
  assert.equal(clampColumnWidth(selection, 1), 38);
  assert.equal(clampColumnWidth(actions, 1), 106);
});

test("business table column storage parsing ignores bad values", () => {
  assert.equal(businessTableColumnStorageKey("pi-lines"), "mu-contract.business-table-widths.pi-lines.v1");
  assert.deepEqual(parseColumnWidthMap('{"name":180,"bad":"wide"}'), { name: 180 });
  assert.equal(parseColumnWidthMap("not-json"), null);
  assert.equal(parseColumnWidthMap("[1,2]"), null);
});

test("explicit zero minimum removes business width limits without changing other tables", () => {
  const invoiceColumn = { key: "quantity", label: "数量", width: 94, minWidth: 0 };
  assert.equal(clampColumnWidth(invoiceColumn, 16), 16);
  assert.equal(clampColumnWidth(invoiceColumn, 0), 0);
  assert.equal(clampColumnWidth(invoiceColumn, -10), 0);
  assert.deepEqual(normalizeColumnWidths([invoiceColumn], { quantity: 12 }), [12]);
});

const pinnedColumns: BusinessTableColumn[] = [
  { key: "select", label: "选择", width: 48, locked: true, defaultPin: "left" },
  { key: "orderNo", label: "ORDER NO", width: 120, defaultPin: "left" },
  { key: "factory", label: "工厂", width: 180 },
  { key: "actions", label: "操作", width: 96, locked: true, defaultPin: "right" },
];

test("pinned columns resolve defaults, user overrides, and explicit unpinning", () => {
  assert.deepEqual(resolveColumnPins(pinnedColumns, { select: "right" }), {
    select: "right",
    orderNo: "left",
    actions: "right",
  });
  assert.deepEqual(resolveColumnPins(pinnedColumns, { orderNo: null, missing: "left" }), {
    select: "left",
    actions: "right",
  });
});

test("pinned offsets follow visible column order on both edges", () => {
  const pins = resolveColumnPins(pinnedColumns, { select: "right" });
  assert.deepEqual(computePinnedOffsets(pinnedColumns, [48, 120, 180, 96], pins), {
    left: { orderNo: 0 },
    right: { actions: 0, select: 96 },
    leftEdgeKey: "orderNo",
    rightEdgeKey: "select",
  });

  const visibleColumns = pinnedColumns.filter((column) => column.key !== "factory");
  assert.deepEqual(resolveColumnPins(visibleColumns, { factory: "left" }), {
    select: "left",
    orderNo: "left",
    actions: "right",
  });
});

test("pinned width cannot exceed sixty percent of the table viewport", () => {
  const pins = resolveColumnPins(pinnedColumns);
  assert.equal(validatePinnedWidth(pinnedColumns, [48, 120, 180, 96], pins, 500), true);
  assert.equal(
    validatePinnedWidth(
      pinnedColumns,
      [48, 120, 180, 96],
      { ...pins, factory: "left" },
      500,
    ),
    false,
  );
  assert.equal(validatePinnedWidth(pinnedColumns, [48, 120, 180, 96], pins, 0), false);
});

test("narrow viewports temporarily retain the safest pinned subset without changing requested pins", () => {
  const requestedPins = resolveColumnPins(pinnedColumns, { factory: "left" });
  const fitted = fitColumnPinsToWidth(pinnedColumns, [48, 120, 180, 96], requestedPins, 400);

  assert.deepEqual(fitted, { select: "left", actions: "right" });
  assert.deepEqual(requestedPins, {
    select: "left",
    orderNo: "left",
    factory: "left",
    actions: "right",
  });
  assert.deepEqual(fitColumnPinsToWidth(pinnedColumns, [48, 120, 180, 96], requestedPins, 0), requestedPins);
});

test("narrow table pin budget leaves 200px for horizontally scrollable columns", () => {
  const widths = [48, 120, 180, 96];
  const pins = { orderNo: "left" } as const;
  assert.equal(validatePinnedWidth(pinnedColumns, widths, pins, 320), true);
  assert.equal(validatePinnedWidth(pinnedColumns, widths, pins, 319), false);
  assert.deepEqual(fitColumnPinsToWidth(pinnedColumns, widths, pins, 200), {});
  assert.deepEqual(fitColumnPinsToWidth(pinnedColumns, widths, pins, 199), {});
  assert.deepEqual(fitColumnPinsToWidth(pinnedColumns, widths, pins, 320), pins);
});
