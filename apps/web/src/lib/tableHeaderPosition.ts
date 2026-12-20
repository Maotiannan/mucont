/** Translate the real header without changing table layout or horizontal scroll. */
export function tableHeaderShift(normalTop: number, tableBottom: number, height: number, visibleTop: number, visibleBottom: number): number {
  if (height <= 0 || visibleTop >= visibleBottom || tableBottom <= visibleTop || normalTop >= visibleBottom) return 0;
  return Math.max(0, Math.min(visibleTop - normalTop, tableBottom - height - normalTop));
}
