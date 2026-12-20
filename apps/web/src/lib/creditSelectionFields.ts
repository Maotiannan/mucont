export type CreditFields = {
  orderName: string | null;
  creditAmount: string | null;
  companyName: string | null;
  address: string | null;
  phone: string | null;
  customerCode: string | null;
  creditCode: string | null;
};

// Send only edited facts. In particular, an unchanged CREDIT or absent legacy
// code must not turn a phone/address edit into a credit-maintenance operation.
export function changedCreditFields(original: CreditFields, edited: CreditFields): Partial<CreditFields> {
  const changed: Partial<CreditFields> = {};
  for (const key of Object.keys(edited) as Array<keyof CreditFields>) {
    if ((edited[key] ?? "") !== (original[key] ?? "")) changed[key] = edited[key];
  }
  return changed;
}
