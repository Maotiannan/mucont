import assert from "node:assert/strict";
import test from "node:test";
import { tableHeaderShift } from "./tableHeaderPosition.ts";

test("header follows the viewport, stacked content and local scroll clip", () => {
  assert.equal(tableHeaderShift(120, 1000, 40, 0, 900), 0);
  assert.equal(tableHeaderShift(-300, 1000, 40, 0, 900), 300);
  assert.equal(tableHeaderShift(-300, 1000, 40, 96, 900), 396);
  assert.equal(tableHeaderShift(-100, 1000, 40, 180, 500), 280);
});
test("header stops at the table end and stays dormant offscreen", () => {
  assert.equal(tableHeaderShift(-300, 20, 40, 0, 900), 280);
  assert.equal(tableHeaderShift(-600, -100, 40, 0, 900), 0);
  assert.equal(tableHeaderShift(1000, 1800, 40, 0, 900), 0);
  assert.equal(tableHeaderShift(-100, 500, 40, 700, 500), 0);
});
