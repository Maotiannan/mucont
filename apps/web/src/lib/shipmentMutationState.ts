import type { ShipmentLineSaveResult, ShipmentOrderDetail } from "./shipmentWorkflow.ts";

/** Merge against the latest state: different row requests can finish out of order. */
export function applyShipmentLineResult(current: ShipmentOrderDetail, saved: ShipmentLineSaveResult): ShipmentOrderDetail {
  if (current.shipment.id !== saved.shipment_id) return current;
  const { shipment_update, shipment_totals, ...line } = saved;
  const latestSummary = shipment_update && shipment_update.row_version >= current.shipment.row_version;
  return {
    ...current,
    shipment: latestSummary ? shipment_update : current.shipment,
    totals: latestSummary && shipment_totals ? shipment_totals : current.totals,
    lines: current.lines.map(existing => existing.shipment_line_id === line.shipment_line_id
      && line.row_version >= existing.row_version ? line : existing),
  };
}

export function mergeShipmentDetail(current: ShipmentOrderDetail | null, incoming: ShipmentOrderDetail): ShipmentOrderDetail {
  if (!current || current.shipment.id !== incoming.shipment.id) return incoming;
  const incomingIsLatest = incoming.shipment.row_version >= current.shipment.row_version;
  const baseline = incomingIsLatest ? incoming : current;
  const other = new Map((incomingIsLatest ? current.lines : incoming.lines).map(line => [line.shipment_line_id, line]));
  return { ...baseline, lines: baseline.lines.map(line => {
    const candidate = other.get(line.shipment_line_id);
    return candidate && candidate.row_version > line.row_version ? candidate : line;
  }) };
}
