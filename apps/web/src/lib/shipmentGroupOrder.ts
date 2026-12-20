/** Group permutation only: rows within each group retain their existing order and identity. */
export function arrangeShipmentGroups<T>(rows: readonly T[], savedOrder: readonly string[] | undefined, groupKey: (row: T) => string): T[] {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const key = groupKey(row);
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  const result: T[] = [];
  for (const key of savedOrder ?? []) {
    const group = groups.get(key);
    if (group) { result.push(...group); groups.delete(key); }
  }
  for (const group of groups.values()) result.push(...group);
  return result;
}

export function moveShipmentGroup(groups: readonly string[], active: string, over: string): string[] {
  const result = [...groups];
  const from = result.indexOf(active);
  const to = result.indexOf(over);
  if (from < 0 || to < 0 || from === to) return result;
  result.splice(to, 0, result.splice(from, 1)[0]);
  return result;
}
