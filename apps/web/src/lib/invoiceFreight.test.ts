import assert from "node:assert/strict";
import test from "node:test";
import { buildFreightDrafts } from "./invoiceFreight.ts";

test("explicit freight recalculation replaces previous amounts using current volumes", () => {
  const detail = { batch: { total_freight: "100" }, customer_summaries: [
    {customer_id: "a", cbm: "3", freight_allocation: "50"},
    {customer_id: "b", cbm: "1", freight_allocation: "50"},
  ] };
  assert.deepEqual(buildFreightDrafts(detail, true), {a: "75.00", b: "25.00"});
  assert.deepEqual(buildFreightDrafts(detail), {a: "50", b: "50"});
});
test("freight cents remain nonnegative and sum exactly with many customers", () => {
  const values = Object.values(buildFreightDrafts({batch: {total_freight: "0.02"}, customer_summaries:
    Array.from({length: 6}, (_, i) => ({customer_id: String(i), cbm: "1"}))}, true));
  assert.equal(values.reduce((sum, value) => sum + Math.round(Number(value) * 100), 0), 2);
  assert.ok(values.every((value) => Number(value) >= 0));
});
test("zero volume does not silently allocate all freight to the final customer", () => {
  assert.deepEqual(buildFreightDrafts({batch: {total_freight: "100"}, customer_summaries: [{customer_id: "a", cbm: "0"}]}, true), {a: "0.00"});
});
