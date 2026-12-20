import { fieldAuthority } from "./businessFieldAuthority.ts";

const CANDIDATE_PI_PRODUCT_FACT_KEYS = [
  "productName",
  "specification",
  "englishPacking",
  "outerCapacity",
  "cartonDimensions",
  "outerGrossWeight",
  "outerNetWeight",
  "moqRemark",
];

export const PI_PRODUCT_FACT_KEYS = CANDIDATE_PI_PRODUCT_FACT_KEYS.filter(
  (key) => fieldAuthority(key).home === "product",
);

export function piLineProductFactBaseline(line: Record<string, unknown>): Record<string, string> {
  return Object.fromEntries(PI_PRODUCT_FACT_KEYS.map((key) => [key, String(line[key] ?? "")]));
}

export function changedFactKeys(
  line: Record<string, unknown>,
  baseline: Record<string, unknown> | undefined,
): string[] {
  if (!baseline) {
    return [];
  }
  return PI_PRODUCT_FACT_KEYS.filter((key) => String(line[key] ?? "") !== String(baseline[key] ?? ""));
}
