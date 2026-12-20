export type PiOrderableLine = {
  lineId?: string;
  locked?: boolean;
};

export function piLineSortableIds(lines: PiOrderableLine[]): string[] {
  return lines.map((line) => line.lineId?.trim() ?? "").filter(Boolean);
}

export function reorderPiLinesWithinLockBoundaries<T extends PiOrderableLine>(
  lines: T[],
  activeLineId: string,
  overLineId: string,
): T[] {
  const activeId = activeLineId.trim();
  const overId = overLineId.trim();
  if (!activeId || !overId || activeId === overId) {
    return lines;
  }
  const activeIndex = lines.findIndex((line) => line.lineId?.trim() === activeId);
  const overIndex = lines.findIndex((line) => line.lineId?.trim() === overId);
  if (activeIndex < 0 || overIndex < 0) {
    return lines;
  }
  const start = Math.min(activeIndex, overIndex);
  const end = Math.max(activeIndex, overIndex);
  if (lines.slice(start, end + 1).some((line) => line.locked === true)) {
    return lines;
  }
  const reordered = [...lines];
  const [activeLine] = reordered.splice(activeIndex, 1);
  if (!activeLine) {
    return lines;
  }
  reordered.splice(overIndex, 0, activeLine);
  return reordered;
}

export function updatePiLineById<T extends PiOrderableLine>(
  lines: T[],
  lineId: string,
  updater: (line: T) => T,
): T[] {
  const normalizedLineId = lineId.trim();
  const index = lines.findIndex((line) => line.lineId?.trim() === normalizedLineId);
  if (index < 0) {
    return lines;
  }
  const currentLine = lines[index];
  if (!currentLine) {
    return lines;
  }
  const updatedLine = updater(currentLine);
  if (updatedLine === currentLine) {
    return lines;
  }
  const updated = [...lines];
  updated[index] = updatedLine;
  return updated;
}

export function restorePiLineOrderById<T extends PiOrderableLine>(
  lines: T[],
  orderedLineIds: string[],
): T[] {
  const currentById = new Map(
    lines
      .map((line) => [line.lineId?.trim() ?? "", line] as const)
      .filter(([lineId]) => Boolean(lineId)),
  );
  const seen = new Set<string>();
  const orderedLines = orderedLineIds
    .map((lineId) => lineId.trim())
    .filter((lineId) => {
      if (!lineId || seen.has(lineId)) {
        return false;
      }
      seen.add(lineId);
      return currentById.has(lineId);
    })
    .map((lineId) => currentById.get(lineId) as T);
  if (orderedLines.length < 2) {
    return lines;
  }

  let orderedIndex = 0;
  let changed = false;
  const restored = lines.map((line) => {
    const lineId = line.lineId?.trim() ?? "";
    if (!seen.has(lineId)) {
      return line;
    }
    const restoredLine = orderedLines[orderedIndex] ?? line;
    orderedIndex += 1;
    changed ||= restoredLine !== line;
    return restoredLine;
  });
  return changed ? restored : lines;
}
