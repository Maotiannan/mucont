/** Presentation only; persisted shipment values keep their full precision. */
export function shipmentSummaryNumber(value: string | number | null, volume = false): string {
  const number = Number(value) || 0;
  return (volume ? number : Math.trunc(number) || 0).toLocaleString("zh-CN", {
    minimumFractionDigits: volume ? 2 : 0,
    maximumFractionDigits: volume ? 2 : 0,
    useGrouping: false,
  });
}
