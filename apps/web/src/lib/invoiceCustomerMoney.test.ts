import assert from "node:assert/strict";
import test from "node:test";
import { invoiceFreightByOrder, prepaymentDisplayValue } from "./invoiceCustomerMoney.ts";

test("customer freight is counted once without regrouping interleaved orders", () => {
  const lines = [
    { order_no: "AB-01", customer_id: "a" }, { order_no: "CD-01", customer_id: "c" },
    { order_no: "AB-02", customer_id: "a" }, { order_no: "AB-02", customer_id: "a" },
  ];
  const summaries = [
    { customer_id: "a", customer_name: "A", freight_allocation: "100.00" },
    { customer_id: "c", customer_name: "C", freight_allocation: null },
  ];
  const result = invoiceFreightByOrder(lines, summaries);
  assert.deepEqual([...result.keys()], ["AB-01", "CD-01", "AB-02"]);
  assert.deepEqual(result.get("AB-01"), [{ customerId: "a", customerName: "A", firstOrder: "AB-01", amount: "100.00" }]);
  assert.deepEqual(result.get("AB-02"), [{ customerId: "a", customerName: "A", firstOrder: "AB-01", amount: null }]);
  assert.equal(result.get("CD-01")?.[0].amount, null);
  const reordered = invoiceFreightByOrder([lines[2], lines[1], lines[0]], summaries);
  assert.equal(reordered.get("AB-02")?.[0].amount, "100.00");
  assert.equal(reordered.get("AB-01")?.[0].amount, null);
  assert.equal(lines[0].order_no, "AB-01");
});

test("display defaults on only when absent and retains explicit false", () => {
  assert.equal(prepaymentDisplayValue(undefined), true);
  assert.equal(prepaymentDisplayValue("false"), false);
  assert.equal(prepaymentDisplayValue("true"), true);
});
