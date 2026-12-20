export type BusinessStatusTone = "danger" | "warning" | "progress" | "success" | "muted";

export type BusinessRowFilterOptions<T> = {
  query: string;
  selectedStatuses: ReadonlySet<string> | readonly string[];
  getStatus: (row: T) => string;
  getSearchText: (row: T) => string;
};

const dangerWords = ["错误", "异常", "失效", "失败", "不可", "锁定"];
const warningWords = ["待", "部分", "缺", "未生成", "待生成", "待确认"];
const progressWords = ["排入", "进行中", "编辑中", "维护中", "生成中", "保存中", "读取中", "草稿编辑"];
const successWords = ["已生成", "已完成", "已确认", "完成", "成功"];
const mutedWords = ["草稿", "未开始", "空"];

export function normalizeBusinessSearchText(value: unknown): string {
  return String(value ?? "")
    .trim()
    .toLocaleLowerCase("zh-Hans-CN");
}

export function statusTone(status: string): BusinessStatusTone {
  const normalized = normalizeBusinessSearchText(status);
  if (!normalized) {
    return "muted";
  }
  if (dangerWords.some((word) => normalized.includes(normalizeBusinessSearchText(word)))) {
    return "danger";
  }
  if (warningWords.some((word) => normalized.includes(normalizeBusinessSearchText(word)))) {
    return "warning";
  }
  if (progressWords.some((word) => normalized.includes(normalizeBusinessSearchText(word)))) {
    return "progress";
  }
  if (successWords.some((word) => normalized.includes(normalizeBusinessSearchText(word)))) {
    return "success";
  }
  if (mutedWords.some((word) => normalized.includes(normalizeBusinessSearchText(word)))) {
    return "muted";
  }
  return "muted";
}

export type DirectorySearch = { query: string; statuses: readonly string[] };

// The server can match child fields that do not appear in a directory row.
export function pendingDirectoryFilters(query: string, statuses: ReadonlySet<string>, loaded: DirectorySearch | null) {
  const sameQuery = loaded && normalizeBusinessSearchText(query) === normalizeBusinessSearchText(loaded.query);
  const sameStatuses = loaded && statuses.size === loaded.statuses.length && loaded.statuses.every(status => statuses.has(status));
  return { query: sameQuery ? "" : query, selectedStatuses: sameStatuses ? new Set<string>() : statuses };
}

export function filterBusinessRows<T>(rows: T[], options: BusinessRowFilterOptions<T>): T[] {
  const selectedStatuses = new Set(Array.from(options.selectedStatuses).map((status) => status.trim()).filter(Boolean));
  const tokens = normalizeBusinessSearchText(options.query).split(/\s+/).filter(Boolean);
  if (!selectedStatuses.size && !tokens.length) {
    return rows;
  }
  return rows.filter((row) => {
    const status = options.getStatus(row).trim();
    if (selectedStatuses.size && !selectedStatuses.has(status)) {
      return false;
    }
    if (!tokens.length) {
      return true;
    }
    const searchText = normalizeBusinessSearchText(options.getSearchText(row));
    return tokens.every((token) => searchText.includes(token));
  });
}

export function uniqueBusinessStatuses<T>(rows: T[], getStatus: (row: T) => string): string[] {
  const statuses: string[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    const status = getStatus(row).trim();
    if (!status || seen.has(status)) {
      continue;
    }
    seen.add(status);
    statuses.push(status);
  }
  return statuses;
}

export function toggleStatusSelection(current: Set<string>, status: string): Set<string> {
  const next = new Set(current);
  if (next.has(status)) {
    next.delete(status);
  } else {
    next.add(status);
  }
  return next;
}
