type SlashCommandQuery = {
  command: "/" | "//" | "///";
  query: string;
};

type SlashReferenceToken = {
  referenceName: string;
  start: number;
  end: number;
};

export function slashReferenceQuery(value: string, cursorIndex: number): SlashCommandQuery | null {
  const beforeCursor = value.slice(0, Math.max(0, Math.min(cursorIndex, value.length)));
  const match = beforeCursor.match(/(?:^|\s)(\/{1,3})([^\s/]*)$/);
  if (!match) {
    return null;
  }
  const command = match[1] as "/" | "//" | "///";
  return { command, query: match[2].trim().toLowerCase() };
}

export function replaceSlashReferenceToken(value: string, cursorIndex: number, referenceName: string): string {
  const reference = `/${referenceName}`;
  const normalizedCursor = Math.max(0, Math.min(cursorIndex, value.length));
  const beforeCursor = value.slice(0, normalizedCursor);
  const afterCursor = value.slice(normalizedCursor);
  if (/(?:^|\s)\/{1,3}([^\s/]*)$/.test(beforeCursor)) {
    return `${beforeCursor.replace(/(^|\s)\/{1,3}([^\s/]*)$/, (match, prefix: string) => `${prefix}${reference}`)}${afterCursor}`;
  }
  return appendSlashReference(value, referenceName);
}

export function extractSlashReferenceTokens(value: string): SlashReferenceToken[] {
  const result: SlashReferenceToken[] = [];
  const pattern = /(^|\s)\/([A-Za-z0-9_\-\u4e00-\u9fff]+)/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(value)) !== null) {
    const start = match.index + match[1].length;
    result.push({
      referenceName: match[2],
      start,
      end: start + match[2].length + 1,
    });
  }
  return result;
}

export function removeSlashReferenceToken(value: string, token: SlashReferenceToken): string {
  return `${value.slice(0, token.start)}${value.slice(token.end)}`;
}

export function removeTextRangeWithWholeSlashTokens(
  value: string,
  rangeStart: number,
  rangeEnd: number,
): { changed: boolean; cursorIndex: number; value: string } {
  const normalizedStart = Math.max(0, Math.min(rangeStart, rangeEnd, value.length));
  const normalizedEnd = Math.max(normalizedStart, Math.min(Math.max(rangeStart, rangeEnd), value.length));
  if (normalizedStart === normalizedEnd) {
    return { changed: false, cursorIndex: normalizedStart, value };
  }
  let removalStart = normalizedStart;
  let removalEnd = normalizedEnd;
  let touchedToken = false;
  for (const token of extractSlashReferenceTokens(value)) {
    if (rangesOverlap(removalStart, removalEnd, token.start, token.end)) {
      removalStart = Math.min(removalStart, token.start);
      removalEnd = Math.max(removalEnd, token.end);
      touchedToken = true;
    }
  }
  if (!touchedToken) {
    return { changed: false, cursorIndex: normalizedStart, value };
  }
  return {
    changed: true,
    cursorIndex: removalStart,
    value: `${value.slice(0, removalStart)}${value.slice(removalEnd)}`,
  };
}

function rangesOverlap(firstStart: number, firstEnd: number, secondStart: number, secondEnd: number): boolean {
  return firstStart < secondEnd && secondStart < firstEnd;
}

function appendSlashReference(value: string, referenceName: string): string {
  const reference = `/${referenceName}`;
  const text = value.trimEnd();
  if (!text) {
    return reference;
  }
  return `${text}\n${reference}`;
}
