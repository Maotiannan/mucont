import assert from "node:assert/strict";
import test from "node:test";

import { findSameColumnCellInput, readCellInputValue, type CellInputElement } from "./gridNavigation.ts";

function gridRow(cells: Array<[string, Partial<CellInputElement>?]>, skip = false) {
  const row = {
    cells: [] as unknown[],
    parentElement: { tagName: "TBODY" },
    matches: () => skip,
    hasAttribute: () => !skip,
    previousElementSibling: null as unknown,
    nextElementSibling: null as unknown,
  };
  const inputs = cells.map(([key, data], cellIndex) => {
    const cell = {
      dataset: { columnKey: key },
      cellIndex,
      closest: () => row,
      querySelector: (selector: string) => data?.disabled || (data?.readOnly && selector.includes("[readonly]")) ? null : input,
    };
    row.cells.push(cell);
    const input = data ? { ...data, closest: (selector: string) => selector === "td" ? cell : row } : null;
    return input as CellInputElement | null;
  });
  return { row, inputs };
}

function linkRows(...rows: Array<ReturnType<typeof gridRow>>) {
  rows.forEach(({ row }, index) => {
    row.previousElementSibling = rows[index - 1]?.row ?? null;
    row.nextElementSibling = rows[index + 1]?.row ?? null;
  });
}

test("Ctrl+D keeps raw precision and an explicitly empty raw draft", () => {
  assert.equal(readCellInputValue({ dataset: { rawValue: "1.2345" }, value: "1.23" }), "1.2345");
  assert.equal(readCellInputValue({ dataset: { rawValue: "" }, value: "0.00" }), "");
  assert.equal(readCellInputValue({ dataset: {}, value: "PI note" }), "PI note");
});

test("copy crosses headings by column key but stops at the immediately preceding real row", () => {
  const first = gridRow([["qty", { value: "50" }], ["price", { value: "1.23" }]]);
  const subtotal = gridRow([["price", { value: "999" }]], true);
  const blocked = gridRow([["", { value: "unused" }]]);
  const current = gridRow([["price", { value: "2" }]]);
  linkRows(first, subtotal, current);
  assert.equal(findSameColumnCellInput(current.inputs[0]!, "up", "copy"), first.inputs[1]);
  linkRows(first, blocked, subtotal, current);
  assert.equal(findSameColumnCellInput(current.inputs[0]!, "up", "copy"), null);
  const disabled = gridRow([["price", { value: "2", disabled: true }]]);
  linkRows(first, disabled, current);
  assert.equal(findSameColumnCellInput(current.inputs[0]!, "up", "copy"), null);
  assert.equal(findSameColumnCellInput(current.inputs[0]!, "up"), first.inputs[1]);
  assert.equal(findSameColumnCellInput(first.inputs[1]!, "up"), null);
});
