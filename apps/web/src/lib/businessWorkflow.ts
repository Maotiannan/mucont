export type BusinessStepId =
  | "products"
  | "pi"
  | "purchase-order"
  | "contract-attachment"
  | "allocation"
  | "shipment"
  | "commercial-invoice";

export type BusinessScreenId = BusinessStepId | "settings";

export type BusinessListUrlState = {
  query: string;
  statuses: string[];
  page: number;
};

export type BusinessWorkspaceFocusKind =
  | "pi"
  | "purchase-order"
  | "attachment-draft"
  | "attachment-file"
  | "shipment-order"
  | "invoice-batch"
  | "product";

export type BusinessWorkspaceLocation = {
  step: BusinessScreenId;
  list: BusinessListUrlState;
  focus?: {
    kind: BusinessWorkspaceFocusKind;
    id: string;
  };
};

export const BUSINESS_WORKSPACE_STEP_STORAGE_KEY = "mu-contract-business-workspace-step-v1";

export const defaultBusinessListUrlState: BusinessListUrlState = {
  query: "",
  statuses: [],
  page: 1,
};

export type BusinessStepStatus = "not-started" | "draft" | "needs-review" | "ready" | "saved" | "blocked";

export type BusinessWorkflowStep = {
  id: BusinessStepId;
  label: string;
  shortLabel: string;
  purpose: string;
  primaryOutput: string;
  manualReviewPoint: string;
};

export const businessWorkflowSteps: BusinessWorkflowStep[] = [
  {
    id: "pi",
    label: "报价与 PI",
    shortLabel: "PI",
    purpose: "选择客户和产品，填写数量、价格、贸易条款，生成 PI 草稿。",
    primaryOutput: "客户可见 PI 文件和报价快照",
    manualReviewPoint: "PI 排版、价格、条款和客户可见文字必须确认。",
  },
  {
    id: "purchase-order",
    label: "采购订单",
    shortLabel: "采购",
    purpose: "客户确认 PI 后，将 PI 转成内部采购订单。",
    primaryOutput: "锁定客户、产品、数量、价格和交期的采购订单",
    manualReviewPoint: "订单从 PI 继承的产品、数量、价格、交期需要确认。",
  },
  {
    id: "contract-attachment",
    label: "合同附页",
    shortLabel: "合同",
    purpose: "根据采购订单和产品模板生成供应商合同附页。",
    primaryOutput: "可下载、可追溯的合同附页文件",
    manualReviewPoint: "特殊条款、附页内容和版式需要人工调整确认。",
  },
  {
    id: "allocation",
    label: "配货",
    shortLabel: "配货",
    purpose: "管理已生成合同附页但未完全出货的订单行，勾选后生成新的出货草稿。",
    primaryOutput: "未完全配货清单和待出货行",
    manualReviewPoint: "实际件数、体积、码单和状态会影响后续出货批次。",
  },
  {
    id: "shipment",
    label: "出货",
    shortLabel: "出货",
    purpose: "维护本批 INVOICE NO、柜号、运费和 CONSIGNEE，保存出货详情。",
    primaryOutput: "本批出货详情和客户唛头上下文",
    manualReviewPoint: "CONSIGNEE、运费和本批出货范围会影响商业发票。",
  },
  {
    id: "commercial-invoice",
    label: "发票生成",
    shortLabel: "发票",
    purpose: "根据 PI 价格和实际出货生成商业发票，按体积分摊运费，并生成最终交付包。",
    primaryOutput: "商业发票、装箱数据、运费分摊和最终交付包",
    manualReviewPoint: "发票金额、运费分摊和最终客户文件必须确认。",
  },
  {
    id: "products",
    label: "产品库",
    shortLabel: "产品",
    purpose: "以展品展览方式查看本地真实产品，维护类别、图片、包装和可复用业务默认值。",
    primaryOutput: "本地产品展览和默认信息维护",
    manualReviewPoint: "产品类别、图片、包装、默认工厂和默认采购价影响后续文件时需要确认。",
  },
];

export const businessWorkflowNavigationSteps = businessWorkflowSteps.filter((step) => step.id !== "products");
export const businessBaseDataSteps = businessWorkflowSteps.filter((step) => step.id === "products");

export function businessStepLabel(id: BusinessStepId): string {
  return businessWorkflowSteps.find((step) => step.id === id)?.label ?? id;
}

export function normalizeBusinessWorkflowStepId(value: unknown): BusinessStepId | undefined {
  if (typeof value !== "string") {
    return undefined;
  }
  return businessWorkflowSteps.some((step) => step.id === value) ? (value as BusinessStepId) : undefined;
}

export function normalizeBusinessListUrlState(
  value: Partial<BusinessListUrlState> | null | undefined,
): BusinessListUrlState {
  const query = typeof value?.query === "string" ? value.query.trim() : "";
  const statuses = uniqueNonEmptyStrings(value?.statuses);
  const pageValue = typeof value?.page === "number" ? value.page : Number(value?.page);
  const page = Number.isInteger(pageValue) && pageValue >= 1 ? pageValue : 1;
  return { query, statuses, page };
}

export function nextBusinessListUrlState(
  current: BusinessListUrlState,
  patch: Partial<BusinessListUrlState>,
): BusinessListUrlState {
  const normalizedCurrent = normalizeBusinessListUrlState(current);
  const next = normalizeBusinessListUrlState({ ...normalizedCurrent, ...patch });
  const filtersChanged =
    next.query !== normalizedCurrent.query
    || !sameStringList(next.statuses, normalizedCurrent.statuses);
  return filtersChanged ? { ...next, page: 1 } : next;
}

export function parseBusinessWorkspaceLocation(
  search: string,
  storedStep?: string | null,
): BusinessWorkspaceLocation {
  const params = new URLSearchParams(search);
  const requestedStep = params.get("step");
  const retiredInboundPage = requestedStep === "inbound-order"
    || (!normalizeBusinessScreenId(requestedStep) && storedStep === "inbound-order");
  const step =
    (retiredInboundPage ? "allocation" : normalizeBusinessScreenId(requestedStep))
    ?? normalizeBusinessWorkflowStepId(storedStep)
    ?? "pi";
  const list = normalizeBusinessListUrlState({
    query: params.get("q") ?? "",
    statuses: retiredInboundPage ? [] : params.getAll("status"),
    page: retiredInboundPage ? 1 : Number(params.get("page") ?? 1),
  });
  const focusKind = normalizeBusinessWorkspaceFocusKind(params.get("focus"));
  const focusId = params.get("focusId")?.trim() ?? "";
  if (focusKind && focusId && focusBelongsToStep(focusKind, step)) {
    return { step, list, focus: { kind: focusKind, id: focusId } };
  }
  return { step, list };
}

export function buildBusinessWorkspaceSearch(location: BusinessWorkspaceLocation): string {
  const params = new URLSearchParams({ step: location.step });
  const list = normalizeBusinessListUrlState(location.list);
  if (list.query) {
    params.set("q", list.query);
  }
  for (const status of list.statuses) {
    params.append("status", status);
  }
  if (list.page > 1) {
    params.set("page", String(list.page));
  }
  if (location.focus && focusBelongsToStep(location.focus.kind, location.step) && location.focus.id.trim()) {
    params.set("focus", location.focus.kind);
    params.set("focusId", location.focus.id.trim());
  }
  return `?${params.toString()}`;
}

function normalizeBusinessScreenId(value: unknown): BusinessScreenId | undefined {
  if (value === "settings") {
    return "settings";
  }
  return normalizeBusinessWorkflowStepId(value);
}

function normalizeBusinessWorkspaceFocusKind(value: unknown): BusinessWorkspaceFocusKind | undefined {
  const kinds: BusinessWorkspaceFocusKind[] = [
    "pi",
    "purchase-order",
    "attachment-draft",
    "attachment-file",
    "shipment-order",
    "invoice-batch",
    "product",
  ];
  return typeof value === "string" && kinds.includes(value as BusinessWorkspaceFocusKind)
    ? (value as BusinessWorkspaceFocusKind)
    : undefined;
}

function focusBelongsToStep(kind: BusinessWorkspaceFocusKind, step: BusinessScreenId): boolean {
  if (kind === "pi") {
    return step === "pi";
  }
  if (kind === "purchase-order") {
    return step === "purchase-order";
  }
  if (kind === "attachment-draft" || kind === "attachment-file") {
    return step === "contract-attachment";
  }
  if (kind === "shipment-order") {
    return step === "shipment";
  }
  if (kind === "invoice-batch") {
    return step === "commercial-invoice";
  }
  return kind === "product" && step === "products";
}

function uniqueNonEmptyStrings(values: unknown): string[] {
  if (!Array.isArray(values)) {
    return [];
  }
  return Array.from(
    new Set(
      values
        .filter((value): value is string => typeof value === "string")
        .map((value) => value.trim())
        .filter(Boolean),
    ),
  );
}

function sameStringList(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

export function businessStepStatusLabel(status: BusinessStepStatus): string {
  const labels: Record<BusinessStepStatus, string> = {
    "not-started": "未开始",
    draft: "草稿",
    "needs-review": "需要复核",
    ready: "可执行",
    saved: "已保存",
    blocked: "有问题",
  };
  return labels[status];
}
