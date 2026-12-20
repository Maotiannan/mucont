import assert from "node:assert/strict";
import test from "node:test";

import {
  DEFAULT_GRID_LINE_COLOR,
  DISPLAY_PREFERENCES_STORAGE_KEY,
  GRID_LINE_COLOR_PRESETS,
  defaultDisplayPreferences,
  buildColumnFormatCss,
  formatColumnNumber,
  normalizeGridLineWidth,
  normalizeDisplayPreferences,
  resolveEffectiveTableDensity,
  resolveTableGridLineWidth,
  resolveColumnFormat,
  resolveColumnLayout,
  resolveColumnOrder,
  tableDensityCssVariables,
  readDisplayPreferences,
  writeDisplayPreferences,
} from "./displayPreferences.ts";
import { getTableFieldDefinition, getLayoutTableDefinition } from "./tableFieldRegistry.ts";

test("invoice formats target stable column keys and settings omit removed columns", () => {
  const preferences = normalizeDisplayPreferences({ columnFormats: { "invoice-lines": {
    quantity: { decimals: 2, thousands: true, align: "center", vAlign: "bottom", bold: true, italic: true },
  } } });
  const css = buildColumnFormatCss(preferences);
  assert.match(css, /\.invoiceLineTable th\[data-column-key="quantity"\],\.invoiceLineTable td\[data-column-key="quantity"\]\{text-align:center;/);
  assert.match(css, /td\[data-column-key="quantity"\]\{vertical-align:bottom;font-weight:700;font-style:italic;/);
  assert.doesNotMatch(css, /nth-child/);
  assert.equal(formatColumnNumber("1234.5678", preferences, "invoice-lines", "quantity"), "1,234.57");
  const columns = getLayoutTableDefinition("invoice-lines")!.columns;
  assert.ok(!columns.some(column => ["drag", "customer", "piSequence"].includes(column.key)));
  assert.equal(columns.find(column => column.key === "orderNo")!.locked, true);
});

const columns = [
  { key: "select", label: "选择" },
  { key: "orderNo", label: "ORDER NO" },
  { key: "factory", label: "工厂" },
  { key: "actions", label: "操作" },
];

test("resolveColumnOrder keeps unknown saved keys out and appends missing columns in registry order", () => {
  const preferences = normalizeDisplayPreferences({
    columnLayout: {
      "shipment-worklist": {
        order: ["factory", "missing", "select"],
        hidden: [],
      },
    },
  });

  assert.deepEqual(
    resolveColumnOrder(preferences, "shipment-worklist", columns).map((column) => column.key),
    ["factory", "select", "orderNo", "actions"],
  );
});

test("resolveColumnOrder inserts the new PI item number before actions in saved layouts", () => {
  const preferences = normalizeDisplayPreferences({
    columnLayout: {
      "pi-lines": {
        order: ["moqRemark", "englishName", "actions"],
        hidden: [],
      },
    },
  });
  const piColumns = [
    { key: "englishName", label: "英文品名" },
    { key: "moqRemark", label: "MOQ/备注" },
    { key: "itemNo", label: "货号" },
    { key: "actions", label: "操作" },
  ];

  assert.deepEqual(
    resolveColumnOrder(preferences, "pi-lines", piColumns).map((column) => column.key),
    ["moqRemark", "englishName", "itemNo", "actions"],
  );
});

test("legacy shipment layouts gain tracking columns after net weight without resetting saved order", () => {
  const preferences = normalizeDisplayPreferences({
    columnLayout: {
      "shipment-worklist": {
        order: ["select", "factory", "netWeight", "unitCbm", "actions"],
        hidden: ["factory"],
        pins: { select: "left", actions: "right" },
      },
    },
  });
  const shipmentColumns = [
    { key: "select", label: "选择" },
    { key: "factory", label: "工厂" },
    { key: "netWeight", label: "净重" },
    { key: "production", label: "生产" },
    { key: "inboundOperationNo", label: "进仓" },
    { key: "unitCbm", label: "单件体积" },
    { key: "actions", label: "操作" },
  ];

  assert.deepEqual(
    resolveColumnOrder(preferences, "shipment-worklist", shipmentColumns).map((column) => column.key),
    ["select", "factory", "netWeight", "production", "inboundOperationNo", "unitCbm", "actions"],
  );
  assert.deepEqual(preferences.columnLayout["shipment-worklist"], {
    order: ["select", "factory", "netWeight", "unitCbm", "actions"],
    hidden: ["factory"],
    pins: { select: "left", actions: "right" },
  });
});

test("resolveColumnLayout hides normal columns but keeps locked columns visible", () => {
  const preferences = normalizeDisplayPreferences({
    columnLayout: {
      "shipment-worklist": {
        order: ["factory", "orderNo", "select", "actions"],
        hidden: ["factory", "actions"],
      },
    },
  });

  assert.deepEqual(
    resolveColumnLayout(preferences, "shipment-worklist", columns, ["select", "actions"]).map((column) => column.key),
    ["orderNo", "select", "actions"],
  );
});

test("normalizeDisplayPreferences clamps unsafe values and preserves valid column format", () => {
  const preferences = normalizeDisplayPreferences({
    density: "relaxed",
    fontScale: 99,
    decimals: -2,
    gridLines: "strong",
    columnFormats: {
      "pi-line": {
        unitPrice: {
          decimals: 3,
          thousands: true,
          align: "center",
          vAlign: "top",
          bold: true,
          italic: false,
        },
      },
    },
  });

  assert.equal(preferences.fontScale, 1.25);
  assert.equal(preferences.decimals, 0);
  assert.equal(resolveColumnFormat(preferences, "pi-line", "unitPrice").decimals, 3);
  assert.equal(resolveColumnFormat(preferences, "pi-line", "unitPrice").align, "center");
});

test("grid line colors accept safe hex values and reject CSS injection", () => {
  assert.equal(normalizeDisplayPreferences({ gridLineColor: "#A1b2C3" }).gridLineColor, "#a1b2c3");
  assert.equal(normalizeDisplayPreferences({ gridLineColor: "url(javascript:alert(1))" }).gridLineColor, DEFAULT_GRID_LINE_COLOR);
  assert.equal(normalizeDisplayPreferences({ gridLineColor: "#12345" }).gridLineColor, DEFAULT_GRID_LINE_COLOR);
  assert.equal(normalizeDisplayPreferences({ gridLines: "strong" }).gridLineColor, "#cdd3db");
  assert.deepEqual(GRID_LINE_COLOR_PRESETS.map((preset) => preset.ariaLabel), [
    "浅色表格线",
    "中等表格线",
    "深色表格线",
  ]);
});

test("old and invalid table grid line widths fall back to one pixel", () => {
  const legacy = normalizeDisplayPreferences({ density: "ultraCompact" });
  const invalid = normalizeDisplayPreferences({
    tableGridLineWidths: {
      "shipment-worklist": 4,
      "pi-lines": "2",
    },
  } as never);

  assert.deepEqual(legacy.tableGridLineWidths, {});
  assert.equal(resolveTableGridLineWidth(legacy, "shipment-worklist"), 1);
  assert.deepEqual(invalid.tableGridLineWidths, {});
  assert.equal(normalizeGridLineWidth(0), 1);
  assert.equal(normalizeGridLineWidth(2), 2);
});

test("table grid line widths persist independently per table", () => {
  const preferences = normalizeDisplayPreferences({
    tableGridLineWidths: {
      "shipment-worklist": 2,
      "pi-lines": 3,
    },
  } as never);

  assert.equal(resolveTableGridLineWidth(preferences, "shipment-worklist"), 2);
  assert.equal(resolveTableGridLineWidth(preferences, "pi-lines"), 3);
  assert.equal(resolveTableGridLineWidth(preferences, "purchase-line-pool"), 1);
  assert.equal(tableDensityCssVariables(preferences, undefined, "shipment-worklist")["--table-border-width"], "2px");
  assert.equal(tableDensityCssVariables(preferences, undefined, "pi-lines")["--table-border-width"], "3px");
});

test("old display preferences migrate without losing widths or layout", () => {
  const normalized = normalizeDisplayPreferences({
    columnLayout: { sample: { hidden: ["note"], order: ["orderNo", "note"] } },
  });
  assert.deepEqual(normalized.columnLayout.sample, {
    hidden: ["note"],
    order: ["orderNo", "note"],
    pins: {},
  });
});

test("allocation can default to ultra compact until the operator explicitly chooses a density", () => {
  const legacy = normalizeDisplayPreferences({ density: "standard" });
  assert.equal(legacy.densityExplicitlySet, false);
  assert.equal(resolveEffectiveTableDensity(legacy, "ultraCompact"), "ultraCompact");
  assert.equal(resolveEffectiveTableDensity(legacy), "standard");

  const explicit = normalizeDisplayPreferences({
    density: "compact",
    densityExplicitlySet: true,
  });
  assert.equal(resolveEffectiveTableDensity(explicit, "ultraCompact"), "compact");
});

test("ultra compact is a valid persisted density", () => {
  const normalized = normalizeDisplayPreferences({
    density: "ultraCompact",
    densityExplicitlySet: true,
  });
  assert.equal(normalized.density, "ultraCompact");
  assert.equal(normalized.densityExplicitlySet, true);
  assert.equal(tableDensityCssVariables(normalized)["--table-cell-pad-y"], "2px");
  assert.equal(tableDensityCssVariables(normalized)["--table-border-width"], "1px");
});

test("pin preferences keep valid directions and explicit unpin overrides", () => {
  const normalized = normalizeDisplayPreferences({
    columnLayout: {
      sample: {
        hidden: [],
        order: [],
        pins: { orderNo: "left", actions: "right", select: null, bad: "center" },
      },
    },
  } as never);

  assert.deepEqual(normalized.columnLayout.sample?.pins, {
    orderNo: "left",
    actions: "right",
    select: null,
  });
});

test("PI carton capacity visibly retains up to four product decimals unless an operator chooses a precision", () => {
  const capacity = (value: string) => formatColumnNumber(value, defaultDisplayPreferences, "pi-line", "outerCapacity");
  assert.equal(capacity("0.3000"), "0.3");
  assert.equal(capacity("0.0625"), "0.0625");
  assert.equal(capacity("100.0000"), "100");
  const preferences = normalizeDisplayPreferences({ columnFormats: { "pi-line": { outerCapacity: JSON.parse('{"decimals":2}') } } });
  assert.equal(formatColumnNumber("2.5", preferences, "pi-line", "outerCapacity"), "2.50");
});

test("formatColumnNumber uses registry default decimals before global fallback", () => {
  assert.equal(formatColumnNumber("1234.5", defaultDisplayPreferences, "pi-line", "quantity"), "1235");
  assert.equal(formatColumnNumber("1234.5", defaultDisplayPreferences, "pi-line", "unitPrice"), "1234.50");
  assert.equal(formatColumnNumber("not-a-number", defaultDisplayPreferences, "pi-line", "unitPrice"), "not-a-number");
});

test("PI directory defaults amount to whole numbers and volume to two decimals", () => {
  assert.equal(getTableFieldDefinition("pi-record-directory", "totalAmount")?.defaultDecimals, 0);
  assert.equal(getTableFieldDefinition("pi-record-directory", "totalVolume")?.defaultDecimals, 2);
  assert.equal(formatColumnNumber("1234.56", defaultDisplayPreferences, "pi-record-directory", "totalAmount"), "1235");
  assert.equal(formatColumnNumber("12.3456", defaultDisplayPreferences, "pi-record-directory", "totalVolume"), "12.35");
});

test("legacy PI directory layouts insert total volume after total amount", () => {
  const preferences = normalizeDisplayPreferences({
    columnLayout: {
      "pi-record-directory": {
        order: ["orderNo", "purchaseContractNo", "totalAmount", "createdAt", "status", "actions", "remark"],
        hidden: [],
      },
    },
  });
  const piColumns = [
    { key: "orderNo", label: "ORDER NO" },
    { key: "purchaseContractNo", label: "采购合同号" },
    { key: "totalAmount", label: "总金额" },
    { key: "totalVolume", label: "总体积" },
    { key: "createdAt", label: "创建时间" },
    { key: "status", label: "当前状态" },
    { key: "actions", label: "操作" },
    { key: "remark", label: "信保抬头" },
  ];

  assert.deepEqual(
    resolveColumnOrder(preferences, "pi-record-directory", piColumns).map((column) => column.key),
    ["orderNo", "purchaseContractNo", "totalAmount", "totalVolume", "createdAt", "status", "actions", "remark"],
  );
});

test("table scrollbar preferences persist and default to hidden for older or invalid values", (t) => {
  const entries = new Map<string, string>();
  const windowDescriptor = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      localStorage: {
        getItem: (key: string) => entries.get(key) ?? null,
        setItem: (key: string, value: string) => entries.set(key, value),
      },
    },
  });
  t.after(() => {
    if (windowDescriptor) {
      Object.defineProperty(globalThis, "window", windowDescriptor);
    } else {
      Reflect.deleteProperty(globalThis, "window");
    }
  });

  assert.equal(readDisplayPreferences().tableScrollbar, "hidden");
  for (const legacy of [{ density: "compact" }, { density: "compact", tableScrollbar: "unknown" }]) {
    entries.set(DISPLAY_PREFERENCES_STORAGE_KEY, JSON.stringify(legacy));
    const preferences = readDisplayPreferences();
    assert.equal(preferences.tableScrollbar, "hidden");
    assert.equal(preferences.density, "compact");
  }
  for (const mode of ["hidden", "system", "thin"] as const) {
    writeDisplayPreferences({ ...defaultDisplayPreferences, tableScrollbar: mode });
    assert.equal(JSON.parse(entries.get(DISPLAY_PREFERENCES_STORAGE_KEY)!).tableScrollbar, mode);
    assert.equal(readDisplayPreferences().tableScrollbar, mode);
  }
});

test("changing only appearance preserves six-place volume and trimmed quantities after reload", () => {
  const table = "shipment-worklist";
  const defaults = normalizeDisplayPreferences({});
  const formats = Object.fromEntries(["cbm", "actualQuantity"].map(key =>
    [key, { ...resolveColumnFormat(defaults, table, key), bold: true, align: "center" as const }]));
  const reloaded = normalizeDisplayPreferences(JSON.parse(JSON.stringify({ columnFormats: { [table]: formats } })));
  assert.equal(formatColumnNumber("0.123456", reloaded, table, "cbm"), "0.123456");
  assert.equal(formatColumnNumber("12", reloaded, table, "actualQuantity"), "12");
  assert.equal(resolveColumnFormat(reloaded, table, "cbm").bold, true);
  const manual = normalizeDisplayPreferences({ columnFormats: { [table]: {
    actualQuantity: { ...formats.actualQuantity, decimals: 2, trimDefaultZeros: false },
    cbm: JSON.parse('{"decimals":10}'),
  } } });
  assert.equal(formatColumnNumber("12", manual, table, "actualQuantity"), "12.00");
  assert.equal(formatColumnNumber("12", manual, table, "cbm"), "12.000000");
});

test("factory selection stays first on legacy or reordered layouts and keeps unrelated preferences", () => {
  const columns = getLayoutTableDefinition("factory-settings")!.columns;
  for (const order of [["full_name","ownership","short_name"],["full_name","select","sharing","short_name"]]) {
    const prefs = normalizeDisplayPreferences({columnLayout:{"factory-settings":{order,hidden:["bank_name","select"]}}});
    const keys = resolveColumnLayout(prefs,"factory-settings",columns,["select"]).map(c=>c.key);
    assert.deepEqual(keys.slice(0,4),["select","full_name","sharing","short_name"]);
    assert.equal(keys.at(-1),"creator");
    assert.equal(keys.includes("bank_name"),false);
  }
});
