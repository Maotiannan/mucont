export function mergeInvoiceDirectoryPage<T extends { id: string; row_version: number }>(
  current: T[], incoming: T[], append: boolean,
): T[] {
  const previous = new Map(current.map(row => [row.id, row]));
  const resolved = incoming.map(row => {
    const old = previous.get(row.id);
    return old && old.row_version > row.row_version ? old : row;
  });
  if (!append) return resolved; // Keep server ordering, membership and filters.
  const rows = new Map(current.map(row => [row.id, row]));
  for (const row of resolved) rows.set(row.id, row);
  return [...rows.values()];
}

export function metadataFieldsUnchanged<T extends string>(
  fields: T[], base: Partial<Record<T, string | null>>, latest: Partial<Record<T, string | null>>,
) {
  return fields.every(field => (base[field] || "") === (latest[field] || ""));
}
