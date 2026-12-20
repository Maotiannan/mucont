export function parseGridClipboardText(text: string): string[][] | null {
  if (!text.includes("\t")) return null;
  const grid = parseClipboardGrid(text);
  return grid?.some(row => row.length > 1) ? grid : null;
}

export function parseClipboardGrid(text: string): string[][] | null {
  const quotedField = /"((?:[^"]|"")*)"(?=[\t\r\n]|$)/y;
  const plainField = /[^\t\r\n]*/y;
  const rows: string[][] = [];
  let row: string[] = [];
  let index = 0;
  let rowStart = 0;
  let lastNonemptyRow = 0;

  while (true) {
    const quoted = text[index] === '"';
    const pattern = quoted ? quotedField : plainField;
    pattern.lastIndex = index;
    const field = pattern.exec(text);
    if (!field) return null;
    row.push(quoted ? field[1].replaceAll('""', '"') : field[0]);
    index = pattern.lastIndex;
    if (text[index] === "\t") {
      index += 1;
      continue;
    }
    rows.push(row);
    if (index !== rowStart) lastNonemptyRow = rows.length;
    if (index === text.length) break;
    index += text[index] === "\r" && text[index + 1] === "\n" ? 2 : 1;
    rowStart = index;
    row = [];
  }
  return rows.slice(0, lastNonemptyRow);
}

export function applyGridPaste<FieldKey extends string>(input: {
  grid: string[][];
  startFieldKey: FieldKey;
  fieldOrder: readonly (FieldKey | undefined)[];
  apply: (rowOffset: number, fieldKey: FieldKey, value: string) => void;
}): number {
  const startIndex = input.fieldOrder.indexOf(input.startFieldKey);
  if (startIndex < 0) {
    return 0;
  }
  let applied = 0;
  input.grid.forEach((cells, rowOffset) => {
    cells.forEach((value, columnOffset) => {
      const fieldKey = input.fieldOrder[startIndex + columnOffset];
      if (!fieldKey) {
        return;
      }
      input.apply(rowOffset, fieldKey, value);
      applied += 1;
    });
  });
  return applied;
}
