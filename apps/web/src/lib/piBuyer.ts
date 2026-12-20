import type { CustomerText } from "./customers";

export const buyerLabels = { name: "客户名称", address: "客户地址", phone: "客户电话", consignee: "收货人" };
export type BuyerField = keyof typeof buyerLabels;
export const buyerFields = Object.keys(buyerLabels) as BuyerField[];

// Compare against the previous immutable read. Draft defaults include the user's own edits.
export function mergePiBuyer(current: CustomerText, previous: CustomerText | undefined, latest: CustomerText, changed: boolean) {
  const text = {...latest};
  const conflicts: BuyerField[] = [];
  if (!changed) {
    for (const key of buyerFields) {
      const value = current[key];
      const baseline = previous?.[key];
      const edited = baseline === undefined ? Boolean(value.trim()) : value !== baseline;
      if (edited && value !== latest[key]) {
        text[key] = value;
        conflicts.push(key);
      }
    }
  }
  return {text, conflicts};
}
