const GROUP_SOURCE_KEYS = [
  "packing_text",
  "quality_text",
  "side_mark_text",
  "other_requirements",
] as const;

const LINE_SOURCE_KEYS = ["specification", "chinese_packing", "requirements"] as const;

export const ATTACHMENT_RESTORABLE_TEXT_KEYS = [
  ...GROUP_SOURCE_KEYS,
  "line.specification",
  "line.chinese_packing",
  "line.requirements",
] as const;

export type AttachmentRestoreSummary<T> = {
  restored: T;
  updatedKeys: string[];
  preservedKeys: string[];
};

export type AttachmentFieldSource = {
  source: string;
  source_id?: string | null;
  source_updated_at?: string | null;
  sources?: AttachmentFieldSource[];
};

export function attachmentFieldSources(group: Record<string, unknown>): Record<string, AttachmentFieldSource> {
  const baseline = recordValue(group.source_baseline);
  const rawSources = recordValue(baseline?.field_sources);
  if (!rawSources) {
    return {};
  }
  return Object.fromEntries(
    Object.entries(rawSources).flatMap(([field, value]) => {
      const source = recordValue(value);
      if (!source || typeof source.source !== "string") {
        return [];
      }
      return [[field, cloneStructuredValue(source) as AttachmentFieldSource]];
    }),
  );
}

export function overriddenAttachmentKeys(
  draftGroup: Record<string, unknown>,
  defaultGroup: Record<string, unknown>,
): string[] {
  const overridden: string[] = GROUP_SOURCE_KEYS.filter(
    (key) => normalizeTextValue(draftGroup[key]) !== normalizeTextValue(defaultGroup[key]),
  );
  for (const key of LINE_SOURCE_KEYS) {
    if (lineFieldSignature(draftGroup, key) !== lineFieldSignature(defaultGroup, key)) {
      overridden.push(`line.${key}`);
    }
  }
  return overridden;
}

export function restoreAttachmentDefaults<T extends Record<string, unknown>>(
  draftGroup: T,
  defaultGroup: Record<string, unknown>,
): T {
  return restoreAttachmentDefaultsWithSummary(draftGroup, defaultGroup).restored;
}

export function restoreAttachmentDefaultsWithSummary<T extends Record<string, unknown>>(
  draftGroup: T,
  defaultGroup: Record<string, unknown>,
): AttachmentRestoreSummary<T> {
  const next: Record<string, unknown> = { ...draftGroup };
  const updatedKeys: string[] = [];
  const preservedKeys: string[] = [];
  const draftBaseline = recordValue(draftGroup.source_baseline);

  for (const key of GROUP_SOURCE_KEYS) {
    const currentValue = draftGroup[key];
    const defaultValue = defaultGroup[key];
    const differsFromDefault = normalizeTextValue(currentValue) !== normalizeTextValue(defaultValue);
    const maintained = fieldIsEdited(draftGroup.edited_fields, key)
      || baselineFieldWasChanged(draftBaseline, key, currentValue);
    if (maintained) {
      if (differsFromDefault) {
        addUnique(preservedKeys, key);
      }
      continue;
    }
    next[key] = cloneRestorableValue(defaultValue);
    if (differsFromDefault) {
      addUnique(updatedKeys, key);
    }
  }
  if ("source_baseline" in defaultGroup) {
    next.source_baseline = cloneStructuredValue(defaultGroup.source_baseline);
  }

  const defaultLinesByKey = new Map(lineRecords(defaultGroup).map((candidate) => [candidate.key, candidate.line]));
  next.lines = lineRecords(draftGroup).map(({ key: lineId, line }) => {
    const defaultLine = defaultLinesByKey.get(lineId);
    if (!defaultLine) {
      return line;
    }
    const lineUpdates: Record<string, unknown> = { ...line };
    for (const key of LINE_SOURCE_KEYS) {
      const summaryKey = `line.${key}`;
      const currentValue = line[key];
      const defaultValue = defaultLine[key];
      const differsFromDefault = normalizeTextValue(currentValue) !== normalizeTextValue(defaultValue);
      const maintained = fieldIsEdited(line.edited_fields, key)
        || lineBaselineFieldWasChanged(draftBaseline, lineId, key, currentValue);
      if (maintained) {
        if (differsFromDefault) {
          addUnique(preservedKeys, summaryKey);
        }
        continue;
      }
      lineUpdates[key] = cloneRestorableValue(defaultValue);
      if (differsFromDefault) {
        addUnique(updatedKeys, summaryKey);
      }
    }
    return lineUpdates;
  });

  return {
    restored: next as T,
    updatedKeys,
    preservedKeys,
  };
}

function fieldIsEdited(value: unknown, key: string): boolean {
  return Array.isArray(value) && value.some((field) => String(field ?? "").trim() === key);
}

function baselineFieldWasChanged(
  baseline: Record<string, unknown> | null,
  key: string,
  currentValue: unknown,
): boolean {
  return Boolean(
    baseline
    && Object.prototype.hasOwnProperty.call(baseline, key)
    && normalizeTextValue(currentValue) !== normalizeTextValue(baseline[key]),
  );
}

function lineBaselineFieldWasChanged(
  baseline: Record<string, unknown> | null,
  lineId: string,
  key: (typeof LINE_SOURCE_KEYS)[number],
  currentValue: unknown,
): boolean {
  if (!baseline || key !== "requirements") {
    return false;
  }
  const requirementsByLine = recordValue(baseline["line.requirements"]);
  return Boolean(
    requirementsByLine
    && Object.prototype.hasOwnProperty.call(requirementsByLine, lineId)
    && normalizeTextValue(currentValue) !== normalizeTextValue(requirementsByLine[lineId]),
  );
}

function normalizeTextValue(value: unknown): string {
  if (Array.isArray(value)) {
    return value.map((item) => normalizeRequirementRowText(item)).join("\n");
  }
  return String(value ?? "");
}

function normalizeRequirementRowText(value: unknown): string {
  if (value && typeof value === "object" && "text" in value) {
    return String((value as { text?: unknown }).text ?? "");
  }
  return String(value ?? "");
}

function lineFieldSignature(
  group: Record<string, unknown>,
  field: (typeof LINE_SOURCE_KEYS)[number],
): string {
  return lineRecords(group)
    .map(({ key, line }) => `${key}:${normalizeTextValue(line[field])}`)
    .join("\n");
}

function lineRecords(group: Record<string, unknown>): Array<{ key: string; line: Record<string, unknown> }> {
  const lines = Array.isArray(group.lines) ? group.lines : [];
  return lines
    .filter((line): line is Record<string, unknown> => Boolean(line) && typeof line === "object")
    .map((line, index) => ({
      key: String(line.line_id ?? index),
      line,
    }));
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function addUnique(values: string[], value: string): void {
  if (!values.includes(value)) {
    values.push(value);
  }
}

function cloneRestorableValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => (item && typeof item === "object" ? { ...(item as Record<string, unknown>) } : item));
  }
  return String(value ?? "");
}

function cloneStructuredValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => cloneStructuredValue(item));
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value as Record<string, unknown>).map(([key, item]) => [key, cloneStructuredValue(item)]),
    );
  }
  return value;
}
