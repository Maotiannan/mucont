type Metrics = {
  actual_quantity: string;
  packages: string;
  gross_weight: string;
  net_weight: string;
  cbm: string;
};

type MetricSource = Partial<Metrics> & {
  packages_overridden?: boolean;
  gross_weight_overridden?: boolean;
  net_weight_overridden?: boolean;
  cbm_overridden?: boolean;
  source_snapshot?: Record<string, unknown>;
};

function nonNegative(value: unknown): number | null {
  if (value == null || String(value).trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

export function projectShipmentMetrics(line: MetricSource, draft: Metrics) {
  const value = (key: keyof Metrics) => nonNegative(draft[key]) ?? 0;
  const changed = (key: keyof Metrics) => value(key) !== (nonNegative(line[key]) ?? 0);
  const raw = line.source_snapshot?.calculation_factors;
  const factors = raw && typeof raw === "object" && !Array.isArray(raw) ? raw as Record<string, unknown> : {};
  const capacity = nonNegative(factors.outer_capacity);
  const quantityChanged = changed("actual_quantity");
  const packagesChanged = changed("packages");
  const packages = !line.packages_overridden && !packagesChanged && quantityChanged && capacity !== null && capacity > 0
    ? Math.ceil(value("actual_quantity") / capacity)
    : value("packages");
  const metric = (key: "gross_weight" | "net_weight" | "cbm", factorKey: string, overridden?: boolean) => {
    const factor = nonNegative(factors[factorKey]);
    // Opening a row or editing an unrelated cell must never recalculate stored actuals.
    if (overridden || changed(key) || (!quantityChanged && !packagesChanged) || factor === null) return value(key);
    return packages * factor;
  };
  return {
    packages,
    grossWeight: metric("gross_weight", "outer_gross_weight", line.gross_weight_overridden),
    netWeight: metric("net_weight", "outer_net_weight", line.net_weight_overridden),
    cbm: metric("cbm", "outer_volume", line.cbm_overridden),
  };
}
