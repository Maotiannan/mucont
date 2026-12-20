export const SUCCESS_NOTICE_AUTO_HIDE_MS = 3000;
export const ERROR_NOTICE_AUTO_HIDE_MS = 5000;
export const BUSINESS_NOTICE_STACK_LIMIT = 5;

export type BusinessNoticeTone = "progress" | "info" | "success" | "warning" | "error";
export type BusinessNoticeSourceKind = "legacy" | "structured";

export type BusinessNoticeGroup = {
  label: string;
  items: string[];
};

export type BusinessNoticeOperation = {
  action: string;
  objectType: string;
  objectId?: string;
  actorAccountId?: string;
  metadata?: Record<string, unknown>;
};

export type BusinessNotice = {
  id: string;
  tone: BusinessNoticeTone;
  title: string;
  summary?: string;
  groups?: BusinessNoticeGroup[];
  persist?: boolean;
  operation?: BusinessNoticeOperation;
  sourceId?: string;
  sourceKind?: BusinessNoticeSourceKind;
};

export type LegacyNoticeInput = {
  status?: unknown;
  error?: unknown;
  tone?: "info" | "success" | "error" | "warning";
};

const IN_PROGRESS_MARKERS = [
  "正在",
  "保存中",
  "读取中",
  "加载中",
  "生成中",
  "删除中",
  "提交中",
  "同步中",
  "上传中",
  "下载中",
  "处理中",
  "刷新中",
  "预览中",
];

const ERROR_MARKERS = ["失败", "错误", "异常", "不可用", "未保存", "无法", "不能", "被拦截", "已过期"];
const WARNING_MARKERS = ["请先", "已取消", "暂无", "跳过", "部分", "待保存", "未匹配", "保持现有"];
const SUCCESS_MARKERS = [
  "成功",
  "已保存",
  "已生成",
  "已删除",
  "已读取",
  "已下载",
  "已打开",
  "已完成",
  "已更新",
  "已刷新",
  "已同步",
  "已创建",
  "已新增",
  "已复制",
  "已导入",
  "已匹配",
  "已恢复",
  "已回填",
  "已排入",
  "已置顶",
  "已上传",
  "已添加",
  "已加入",
];

export function businessNoticeAutoHideMs(notice: BusinessNotice): number | null {
  if (notice.tone === "progress" || notice.persist) {
    return null;
  }
  return notice.tone === "success" || notice.tone === "info"
    ? SUCCESS_NOTICE_AUTO_HIDE_MS
    : ERROR_NOTICE_AUTO_HIDE_MS;
}

export function upsertBusinessNotice(queue: BusinessNotice[], notice: BusinessNotice): BusinessNotice[] {
  const existingIndex = queue.findIndex((item) => item.id === notice.id);
  if (existingIndex < 0) {
    return [...queue, notice];
  }
  return queue.map((item, index) => (index === existingIndex ? notice : item));
}

export function upsertScopedBusinessNotice(
  queue: BusinessNotice[],
  sourceId: string,
  notice: BusinessNotice,
): BusinessNotice[] {
  const withoutLegacy = clearScopedLegacyNotice(queue, sourceId);
  return upsertBusinessNotice(withoutLegacy, {
    ...notice,
    sourceId,
    sourceKind: "structured",
  });
}

export function publishScopedLegacyNotice(
  queue: BusinessNotice[],
  sourceId: string,
  notice: BusinessNotice,
): BusinessNotice[] {
  if (queue.some((item) => item.sourceId === sourceId && item.sourceKind === "structured")) {
    return queue;
  }
  const next: BusinessNotice = {
    ...notice,
    id: scopedLegacyNoticeId(sourceId),
    sourceId,
    sourceKind: "legacy",
  };
  return upsertBusinessNotice(clearScopedLegacyNotice(queue, sourceId), next);
}

export function clearScopedLegacyNotice(queue: BusinessNotice[], sourceId: string): BusinessNotice[] {
  return queue.filter((notice) => !(notice.sourceId === sourceId && notice.sourceKind === "legacy"));
}

export function removeBusinessNotice(queue: BusinessNotice[], id: string): BusinessNotice[] {
  return queue.filter((notice) => notice.id !== id);
}

export function visibleBusinessNotices(
  notices: BusinessNotice[],
  limit = BUSINESS_NOTICE_STACK_LIMIT,
): { notices: BusinessNotice[]; hiddenCount: number } {
  const safeLimit = Math.max(1, Math.trunc(limit));
  const visible = notices.slice(-safeLimit);
  return {
    notices: visible,
    hiddenCount: Math.max(0, notices.length - visible.length),
  };
}

export function visibleBusinessNoticeGroups(
  notice: BusinessNotice,
  expanded: boolean,
  collapsedItemLimit = 3,
): { groups: BusinessNoticeGroup[]; hiddenCount: number } {
  const groups = (notice.groups ?? [])
    .map((group) => ({
      label: group.label.trim(),
      items: group.items.map((item) => item.trim()).filter(Boolean),
    }))
    .filter((group) => group.label && group.items.length > 0);
  const totalItems = groups.reduce((total, group) => total + group.items.length, 0);
  if (expanded || totalItems <= collapsedItemLimit) {
    return { groups, hiddenCount: 0 };
  }

  let remaining = collapsedItemLimit;
  const visibleGroups: BusinessNoticeGroup[] = [];
  for (const group of groups) {
    if (remaining <= 0) {
      break;
    }
    const items = group.items.slice(0, remaining);
    if (items.length > 0) {
      visibleGroups.push({ label: group.label, items });
      remaining -= items.length;
    }
  }
  return {
    groups: visibleGroups,
    hiddenCount: Math.max(0, totalItems - collapsedItemLimit),
  };
}

export function legacyNotice({ status, error, tone = "info" }: LegacyNoticeInput): BusinessNotice | null {
  const errorText = noticeText(error);
  if (errorText) {
    return {
      id: `legacy:error:${errorText}`,
      tone: "error",
      title: errorText,
    };
  }

  const statusText = noticeText(status);
  if (!statusText) {
    return null;
  }
  const mappedTone = legacyNoticeTone(statusText, tone);
  return {
    id: `legacy:status:${statusText}`,
    tone: mappedTone,
    title: statusText,
  };
}

function legacyNoticeTone(statusText: string, tone: LegacyNoticeInput["tone"]): BusinessNoticeTone {
  if (containsMarker(statusText, IN_PROGRESS_MARKERS)) {
    return "progress";
  }
  if (tone === "success" || tone === "warning" || tone === "error") {
    return tone;
  }
  if (containsMarker(statusText, ERROR_MARKERS)) {
    return "error";
  }
  if (containsMarker(statusText, WARNING_MARKERS)) {
    return "warning";
  }
  if (containsMarker(statusText, SUCCESS_MARKERS)) {
    return "success";
  }
  return "info";
}

function containsMarker(value: string, markers: string[]): boolean {
  return markers.some((marker) => value.includes(marker));
}

function scopedLegacyNoticeId(sourceId: string): string {
  return `legacy:${sourceId}`;
}

function noticeText(value: unknown): string {
  if (typeof value === "string") {
    return value.trim();
  }
  if (typeof value === "number" || typeof value === "bigint") {
    return String(value);
  }
  return "";
}
