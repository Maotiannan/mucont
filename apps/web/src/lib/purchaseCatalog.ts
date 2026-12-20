import type { PurchaseOrderLinePoolRow, PurchaseOrderLinePoolOrderSummary } from "./purchaseOrders";

export function uniqueText(values: Array<string | null | undefined>): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    const text = (value ?? "").trim();
    if (!text || seen.has(text)) {
      continue;
    }
    seen.add(text);
    result.push(text);
  }
  return result;
}

export type PurchaseLinePoolGroup = {
  orderNo: string;
  rows: PurchaseOrderLinePoolRow[];
  summary: PurchaseOrderLinePoolOrderSummary;
};

export function groupPurchaseLinePoolRows(
  rows: PurchaseOrderLinePoolRow[],
  summariesByOrderNo: Map<string, PurchaseOrderLinePoolOrderSummary>,
): PurchaseLinePoolGroup[] {
  const groups = new Map<string, PurchaseOrderLinePoolRow[]>();
  for (const row of rows) {
    const orderNo = row.order_no || "未维护 ORDER NO";
    groups.set(orderNo, [...(groups.get(orderNo) ?? []), row]);
  }
  const summaryGroups = [...summariesByOrderNo.entries()].map(([orderNo, summary]) => ({
    orderNo,
    rows: groups.get(orderNo) ?? [],
    summary,
  }));
  const fallbackGroups = [...groups.entries()]
    .filter(([orderNo]) => !summariesByOrderNo.has(orderNo))
    .map(([orderNo, groupRows]) => ({
      orderNo,
      rows: groupRows,
      summary: purchaseLinePoolFallbackSummary(orderNo, groupRows),
    }));
  return [...summaryGroups, ...fallbackGroups];
}

export function purchaseLinePoolFallbackSummary(
  orderNo: string,
  rows: PurchaseOrderLinePoolRow[],
): PurchaseOrderLinePoolOrderSummary {
  const earliest = rows.reduce((current, row) => {
    if (!current) {
      return row.line_created_at;
    }
    return timestampValue(row.line_created_at) < timestampValue(current) ? row.line_created_at : current;
  }, "");
  const total = rows.reduce((sum, row) => sum + Number(row.purchase_total || 0), 0);
  const marks = uniqueText(rows.map((row) => row.mark));
  const markImages = uniqueText(rows.map((row) => row.mark_image_path));
  const markInconsistent = marks.length > 1 || markImages.length > 1;
  const status = purchaseLinePoolSummaryStatus(rows);
  return {
    order_no: orderNo,
    earliest_line_created_at: earliest,
    line_count: rows.length,
    purchase_total: Number.isFinite(total) ? total.toFixed(2) : "0.00",
    mark: markInconsistent ? "多个" : (marks[0] ?? ""),
    mark_image_path: markInconsistent ? "" : (markImages[0] ?? ""),
    mark_inconsistent: markInconsistent,
    status,
    status_rank: purchaseLinePoolStatusRank(status),
    missing_line_count: rows.filter(row => row.missing_fields?.length).length,
    selectable_count: rows.filter((row) => isPurchaseLineSelectable(row)).length,
  };
}

export function purchaseLinePoolSummaryStatus(rows: PurchaseOrderLinePoolRow[]): string {
  const ranks = rows.map((row) => purchaseLinePoolStatusRank(row.status));
  const highest = ranks.length ? Math.max(...ranks) : 0;
  if (highest <= 0) {
    return "待生成合同附页";
  }
  if (highest === 1) {
    return ranks.every((rank) => rank >= 1) ? "已排入附页目录" : "部分排入附页目录";
  }
  return ranks.every((rank) => rank >= 2) ? "已生成合同附页" : "部分生成合同附页";
}

export function purchaseLinePoolStatusRank(status: string): number {
  if (status === "待生成合同附页") {
    return 0;
  }
  if (status === "已排入附页目录" || status === "部分排入附页目录") {
    return 1;
  }
  return 2;
}


export function timestampValue(value: string): number {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? 0 : parsed.getTime();
}

export function isPurchaseLineSelectable(row: PurchaseOrderLinePoolRow): boolean {
  return (
    row.status === "待生成合同附页"
    && row.source_pi_exists !== false
    && row.ready_for_attachment === true
  );
}
