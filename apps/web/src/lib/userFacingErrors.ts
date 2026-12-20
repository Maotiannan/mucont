export type UserFacingErrorOptions = {
  action?: string;
};

const NETWORK_MESSAGES = [
  "failed to fetch",
  "load failed",
  "networkerror when attempting to fetch resource",
  "network request failed",
];

const VALIDATION_FIELD_LABELS: Record<string, string> = {
  order_quantity: "下单数量",
  unit_price: "单价",
  purchase_unit_price: "采购单价",
  product_name: "产品名称",
  item_no: "货号",
  unit: "单位",
  order_no: "ORDER NO",
  customer: "客户信息",
};

export function userFacingErrorMessage(error: unknown, options: UserFacingErrorOptions = {}): string {
  const rawMessage = error instanceof Error ? error.message : String(error || "");
  const translated = translateSystemError(rawMessage);
  const prefix = options.action?.trim() ? `${options.action.trim()}失败：` : "";
  return `${prefix}${translated}`;
}

export function translateSystemError(message: string): string {
  const trimmed = message.trim();
  if (!trimmed) {
    return "操作失败，请稍后重试。";
  }
  const normalized = trimmed.toLowerCase();
  if (NETWORK_MESSAGES.some((candidate) => normalized.includes(candidate))) {
    return "无法连接后端服务，请确认 API 服务已启动、地址正确，并刷新后重试。";
  }
  if (normalized.includes("aborterror") || normalized.includes("timeout") || normalized.includes("timed out")) {
    return "请求超时，请稍后重试；如果连续出现，请确认网络和后端服务状态。";
  }
  const statusMatch = normalized.match(/request failed with\s+(\d{3})/);
  if (statusMatch) {
    return `后端服务返回 ${statusMatch[1]}，请稍后重试；如果连续出现，请把当前页面和操作步骤发给维护人员。`;
  }
  const validationMessage = translateValidationErrorPayload(trimmed);
  if (validationMessage) {
    return validationMessage;
  }
  if (/[\u4e00-\u9fff]/.test(trimmed)) {
    return trimmed;
  }
  return `系统返回英文错误：${trimmed}`;
}

function translateValidationErrorPayload(message: string): string | null {
  const payload = parseJsonObject(message);
  if (!payload || !Array.isArray(payload.detail)) {
    return null;
  }
  const translated = payload.detail
    .map((issue) => translateValidationIssue(issue))
    .filter((issue): issue is string => Boolean(issue));
  return translated.length > 0 ? translated.join("；") : null;
}

function translateValidationIssue(issue: unknown): string | null {
  if (!issue || typeof issue !== "object") {
    return null;
  }
  const record = issue as Record<string, unknown>;
  const loc = Array.isArray(record.loc) ? record.loc : [];
  const fieldKey = findValidationFieldKey(loc);
  const fieldLabel = VALIDATION_FIELD_LABELS[fieldKey] ?? fieldKey ?? "字段";
  const rowPrefix = validationRowPrefix(loc);
  const type = typeof record.type === "string" ? record.type : "";
  const ctx = record.ctx && typeof record.ctx === "object" ? (record.ctx as Record<string, unknown>) : {};

  if (type === "greater_than" && ctx.gt !== undefined) {
    return `${rowPrefix}${fieldLabel}必须大于 ${String(ctx.gt)}。`;
  }
  if (type === "greater_than_equal" && ctx.ge !== undefined) {
    return `${rowPrefix}${fieldLabel}必须大于或等于 ${String(ctx.ge)}。`;
  }
  if (type === "missing") {
    return `${rowPrefix}${fieldLabel}不能为空。`;
  }
  return `${rowPrefix}${fieldLabel}填写不正确。`;
}

function findValidationFieldKey(loc: unknown[]): string {
  for (let index = loc.length - 1; index >= 0; index -= 1) {
    const value = loc[index];
    if (typeof value === "string" && !["body", "pi", "lines"].includes(value)) {
      return value;
    }
  }
  return "";
}

function validationRowPrefix(loc: unknown[]): string {
  const linesIndex = loc.findIndex((value) => value === "lines");
  const rowIndex = linesIndex >= 0 ? loc[linesIndex + 1] : null;
  return typeof rowIndex === "number" ? `第 ${rowIndex + 1} 行` : "";
}

function parseJsonObject(message: string): Record<string, unknown> | null {
  try {
    const payload = JSON.parse(message) as unknown;
    return payload && typeof payload === "object" && !Array.isArray(payload)
      ? (payload as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}
