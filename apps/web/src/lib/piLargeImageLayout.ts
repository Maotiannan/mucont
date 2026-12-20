export function normalizePiLargeImageMode(value: unknown): boolean {
  return value === true;
}

export function togglePiLargeImageMode(value: unknown): boolean {
  return !normalizePiLargeImageMode(value);
}
