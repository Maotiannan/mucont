import type { BusinessPiLineDraft } from "./businessHandoff";

export type PiLineChangedField = keyof BusinessPiLineDraft | "cartonDimensions";

export const PURCHASE_TAX_INCLUDED_FACTOR = 1.13;

function positiveDecimal(value: string | undefined) {
  const text = value?.trim() ?? "";
  const numericValue = Number(text);
  if (!Number.isFinite(numericValue) || numericValue <= 0) return null;
  const match = /^\+?(\d*\.\d+|\d+\.?)(?:e([+-]?\d+))?$/i.exec(text);
  if (!match) return null;
  const [whole, fraction = ""] = match[1].split(".");
  return { units: BigInt(whole + fraction), scale: fraction.length - Number(match[2] ?? 0) };
}

function automaticCartons(quantity: string, outerCapacity: string | undefined): string | null {
  const capacity = positiveDecimal(outerCapacity);
  if (!capacity) return null;
  const ordered = positiveDecimal(quantity);
  if (!ordered) return "0";
  // Divide in a common decimal unit so that an exact multiple never gains a carton.
  const scale = Math.max(ordered.scale, capacity.scale);
  const total = ordered.units * 10n ** BigInt(scale - ordered.scale);
  const perCarton = capacity.units * 10n ** BigInt(scale - capacity.scale);
  return ((total + perCarton - 1n) / perCarton).toString();
}

export function volumeFromDimensionsText(value: string): {
  outerLength: string;
  outerWidth: string;
  outerHeight: string;
  outerVolume: string;
} | null {
  const parts = value
    .split(/[*xX×]/)
    .map((part) => Number(part.trim()))
    .filter((part) => Number.isFinite(part) && part > 0);
  if (parts.length !== 3) {
    return null;
  }
  const [length, width, height] = parts;
  return {
    outerLength: numberText(length),
    outerWidth: numberText(width),
    outerHeight: numberText(height),
    outerVolume: numberText((length * width * height) / 1_000_000, 6),
  };
}

export function recalculatePiLine(line: BusinessPiLineDraft, changedField?: PiLineChangedField): BusinessPiLineDraft {
  const dimensionResult = changedField === "cartonDimensions" ? volumeFromDimensionsText(line.cartonDimensions ?? "") : null;
  const withDimensions = dimensionResult ? { ...line, ...dimensionResult } : line;
  const outerVolume = numeric(withDimensions.outerVolume);
  const outerGrossWeight = numeric(withDimensions.outerGrossWeight);
  const outerNetWeight = numeric(withDimensions.outerNetWeight);
  const calculated = changedField === "quantity" || changedField === "outerCapacity"
    ? automaticCartons(withDimensions.quantity, withDimensions.outerCapacity)
    : null;
  const packages = Math.max(0, numeric(calculated ?? withDimensions.packages));
  const recomputeVolume = ["quantity", "outerCapacity", "packages", "outerVolume", "cartonDimensions"].includes(
    String(changedField),
  );
  const recomputeGrossWeight = ["quantity", "outerCapacity", "packages", "outerGrossWeight"].includes(String(changedField));
  const recomputeNetWeight = ["quantity", "outerCapacity", "packages", "outerNetWeight"].includes(String(changedField));
  const nextVolume =
    recomputeVolume && outerVolume > 0
      ? numberText(packages * outerVolume, 2)
      : normalizeDecimalText(withDimensions.volume, 2);
  const nextGrossWeight =
    recomputeGrossWeight && outerGrossWeight > 0
      ? numberText(packages * outerGrossWeight, 2)
      : normalizeDecimalText(withDimensions.grossWeight, 2);
  const nextNetWeight =
    recomputeNetWeight && outerNetWeight > 0
      ? numberText(packages * outerNetWeight, 2)
      : normalizeDecimalText(withDimensions.netWeight, 2);

  return {
    ...withDimensions,
    packages: calculated ?? numberText(packages, 2),
    volume: nextVolume,
    grossWeight: nextGrossWeight,
    netWeight: nextNetWeight,
  };
}

export function recalculatePiPastedLine(
  line: BusinessPiLineDraft,
  updates: Partial<Record<PiLineChangedField, string>>,
  recalculationOrder: readonly PiLineChangedField[],
): BusinessPiLineDraft {
  return recalculationOrder.reduce((next, field) => {
    const value = updates[field];
    return value === undefined ? next : recalculatePiLine({ ...next, [field]: value }, field);
  }, line);
}

export function grossMarginPercent(input: {
  purchaseUnitPrice?: string | null;
  exchangeRate?: string | null;
  unitPrice?: string | null;
}): string {
  const purchaseUnitPrice = numeric(input.purchaseUnitPrice);
  const exchangeRate = numeric(input.exchangeRate);
  const unitPrice = numeric(input.unitPrice);
  if (purchaseUnitPrice <= 0 || exchangeRate <= 0 || unitPrice <= 0) {
    return "";
  }
  return `${((1 - purchaseUnitPrice / PURCHASE_TAX_INCLUDED_FACTOR / exchangeRate / unitPrice) * 100).toFixed(2)}%`;
}

export function numberText(value: number, fractionDigits = 4): string {
  if (!Number.isFinite(value)) {
    return "0";
  }
  if (fractionDigits === 0) {
    return value.toFixed(0);
  }
  return value.toFixed(fractionDigits).replace(/\.?0+$/, "");
}

function numeric(value: string | number | null | undefined): number {
  const parsed = Number(value ?? "0");
  return Number.isFinite(parsed) ? parsed : 0;
}

function normalizeDecimalText(value: string | number | null | undefined, fractionDigits: number): string {
  if (value === null || value === undefined || String(value).trim() === "") {
    return "";
  }
  return numberText(numeric(value), fractionDigits);
}
