type MoneyLine = { order_no?: string; customer_id?: string };
type Freight = { customer_id: string; customer_name: string; freight_allocation?: string | null };
export type OrderFreight = { customerId: string; customerName: string; firstOrder: string; amount: string | null };

/** Keep the operator's row order; each customer's freight has exactly one numeric cell. */
export function invoiceFreightByOrder(lines: MoneyLine[], summaries: Freight[]): Map<string, OrderFreight[]> {
  const customers = new Map(summaries.map(row => [row.customer_id, row]));
  const firstOrders = new Map<string, string>();
  const result = new Map<string, OrderFreight[]>();
  for (const line of lines) {
    const order = line.order_no?.trim();
    if (!line.customer_id) continue;
    const customer = customers.get(line.customer_id);
    if (!order || !customer) continue;
    const cells = result.get(order) ?? [];
    if (cells.some(cell => cell.customerId === line.customer_id)) continue;
    const firstOrder = firstOrders.get(line.customer_id) ?? order;
    firstOrders.set(line.customer_id, firstOrder);
    cells.push({ customerId: line.customer_id, customerName: customer.customer_name, firstOrder,
      amount: firstOrder === order ? customer.freight_allocation ?? null : null });
    result.set(order, cells);
  }
  return result;
}

export function prepaymentDisplayValue(value: string | undefined): boolean {
  return value === undefined || value === "true";
}
