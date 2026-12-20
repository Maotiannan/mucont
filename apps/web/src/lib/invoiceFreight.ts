type FreightDetail = {
  batch: { total_freight?: string | null };
  customer_summaries: Array<{ customer_id: string; cbm?: string; freight_allocation?: string | null }>;
};

export function buildFreightDrafts(detail: FreightDetail, recalculate = false): Record<string, string> {
  const customers = detail.customer_summaries;
  if (!recalculate && customers.every((row) => row.freight_allocation != null)) {
    return Object.fromEntries(customers.map((row) => [row.customer_id, row.freight_allocation!]));
  }
  const totalCents = Math.round(Number(detail.batch.total_freight || 0) * 100);
  const volumes = customers.map((row) => Math.max(0, Number(row.cbm || 0)));
  const totalCbm = volumes.reduce((sum, value) => sum + value, 0);
  let allocated = 0;
  return Object.fromEntries(customers.map((row, index) => {
    const cents = totalCbm <= 0 ? 0 : index === customers.length - 1
      ? totalCents - allocated : Math.floor(totalCents * volumes[index] / totalCbm);
    allocated += cents;
    return [row.customer_id, (cents / 100).toFixed(2)];
  }));
}
