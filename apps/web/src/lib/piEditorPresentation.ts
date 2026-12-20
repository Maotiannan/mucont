import type { BusinessPiLineDraft } from "./businessHandoff.ts";

export type PiEditorTotals = {
  productAmount: number;
  discountAmount: number;
  amount: number;
  packages: number;
  volume: number;
  grossWeight: number;
  netWeight: number;
};

export type PiStickySummaryValues = {
  amount: string;
  packages: string;
  volume: string;
  grossWeight: string;
  netWeight: string;
};

export function activePiLineSequence(
  lines: readonly BusinessPiLineDraft[],
  lineId: string | null | undefined,
): number | null {
  const targetLineId = lineId?.trim();
  if (!targetLineId) {
    return null;
  }
  let sequence = 0;
  for (const line of lines) {
    if (line.enabled !== false) {
      sequence += 1;
    }
    if (line.lineId?.trim() === targetLineId) {
      return line.enabled === false ? null : sequence;
    }
  }
  return null;
}

export function summarizePiLines(
  lines: readonly BusinessPiLineDraft[],
  discountAmount: string | number | null | undefined,
): PiEditorTotals {
  const enabledTotals = lines.reduce(
    (summary, line) => {
      if (line.enabled === false) {
        return summary;
      }
      summary.productAmount += finiteNumber(line.quantity) * finiteNumber(line.unitPrice);
      summary.packages += finiteNumber(line.packages);
      summary.volume += finiteNumber(line.volume);
      summary.grossWeight += finiteNumber(line.grossWeight);
      summary.netWeight += finiteNumber(line.netWeight);
      return summary;
    },
    {
      productAmount: 0,
      packages: 0,
      volume: 0,
      grossWeight: 0,
      netWeight: 0,
    },
  );
  const normalizedDiscount = finiteNumber(discountAmount);
  return {
    ...enabledTotals,
    discountAmount: normalizedDiscount,
    amount: enabledTotals.productAmount - normalizedDiscount,
  };
}

export function piDiscountValidationError(
  lines: readonly BusinessPiLineDraft[],
  discountAmount: string | number | null | undefined,
): string | null {
  const rawValue = String(discountAmount ?? "").replaceAll(",", "").trim();
  if (!rawValue) {
    return null;
  }
  const discount = Number(rawValue);
  if (!Number.isFinite(discount)) {
    return "请输入有效的折扣金额";
  }
  const productAmount = summarizePiLines(lines, 0).productAmount;
  return discount > productAmount ? "折扣不能超过 PI 商品总额" : null;
}

export function formatPiDiscountAmount(discountAmount: string | number | null | undefined): string {
  const value = finiteNumber(discountAmount);
  const amount = new Intl.NumberFormat("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Math.abs(value));
  if (value > 0) {
    return `-US$${amount}`;
  }
  if (value < 0) {
    return `+US$${amount}`;
  }
  return `US$${amount}`;
}

export function formatPiStickySummary(values: PiStickySummaryValues): string {
  return [
    `总金额 US$${values.amount}`,
    `外箱 ${values.packages} packages`,
    `体积 ${values.volume} CBM`,
    `毛重 ${values.grossWeight} KGS`,
    `净重 ${values.netWeight} KGS`,
  ].join("; ");
}

function finiteNumber(value: string | number | null | undefined): number {
  const parsed = typeof value === "number" ? value : Number(String(value ?? "").replaceAll(",", "").trim());
  return Number.isFinite(parsed) ? parsed : 0;
}
