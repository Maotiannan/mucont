/** Rebase queued whole-PI snapshots over newer image associations/removals. */
export function createPiImageEditLog() {
  let revision = 0;
  const edits = new Map<string, { revision: number; lineId: string; path: string; present: boolean }>();
  return {
    get revision() { return revision; },
    record(lineId: string, path: string, present: boolean) {
      edits.set(JSON.stringify([lineId, path]), { revision: ++revision, lineId, path, present });
    },
    apply<T extends { lineId?: string; photos?: string[] }>(lines: T[], after: number): T[] {
      return lines.map(line => {
        const changes = [...edits.values()].filter(edit => edit.lineId === line.lineId && edit.revision > after);
        if (!changes.length) return line;
        const photos = new Set(line.photos ?? []);
        for (const edit of changes) { if (edit.present) photos.add(edit.path); else photos.delete(edit.path); }
        return { ...line, photos: [...photos] };
      });
    },
    clear() { edits.clear(); revision = 0; },
  };
}

/** Price endpoint commits may finish after a whole-draft snapshot was captured. */
export function createPiPriceEditLog() {
  let revision = 0;
  const edits = new Map<string, { revision: number; lineId: string; field: "unitPrice" | "purchaseUnitPrice"; value: string }>();
  return {
    get revision() { return revision; },
    record(lineId: string, field: "unitPrice" | "purchaseUnitPrice", value: string) {
      edits.set(JSON.stringify([lineId, field]), { revision: ++revision, lineId, field, value });
    },
    apply<T extends { lineId?: string; unitPrice?: string; purchaseUnitPrice?: string }>(lines: T[], after: number): T[] {
      return lines.map(line => {
        let result = line;
        for (const edit of edits.values()) if (edit.lineId === line.lineId && edit.revision > after) {
          result = { ...result, [edit.field]: edit.value };
        }
        return result;
      });
    },
    clear() { edits.clear(); revision = 0; },
  };
}
