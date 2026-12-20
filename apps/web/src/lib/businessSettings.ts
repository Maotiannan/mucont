export type BusinessSettings = {
  default_customer_address: string;
  attachment_header_template: string;
  attachment_header_font: string;
  attachment_header_size_pt: number;
  attachment_header_bold: boolean;
  attachment_footer_text: string;
  attachment_footer_font: string;
  attachment_footer_size_pt: number;
  attachment_footer_bold: boolean;
  attachment_footer_show_page_number: boolean;
  attachment_color_unit_replacements: Record<string, string>;
  pi_document_image_quality: number;
  attachment_document_image_quality: number;
  inbound_order_salesperson: string;
  inbound_order_contact_phone: string;
  inbound_order_template_id: "warehouse-2026" | "legacy-2026";
};

export function businessSettingsEndpoint(apiBaseUrl: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}/platform/business-settings`;
}

export function operationEventsEndpoint(apiBaseUrl?: string | null): string {
  return `${resolveApiBaseUrl(apiBaseUrl ?? process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL)}/platform/operation-events`;
}

export async function recordBusinessOperation(input: {
  apiBaseUrl?: string | null;
  actorAccountId?: string;
  action: string;
  objectType: string;
  objectId?: string;
  result: OperationEventResult;
  title: string;
  summary?: string;
  groups?: OperationEventGroup[];
  metadata?: Record<string, unknown>;
}): Promise<void> {
  const response = await apiRequest(operationEventsEndpoint(input.apiBaseUrl), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      actor_account_id: input.actorAccountId,
      action: input.action,
      object_type: input.objectType,
      object_id: input.objectId,
      result: input.result,
      title: input.title,
      summary: input.summary,
      groups: input.groups ?? [],
      metadata: input.metadata ?? {},
    }),
  });
  if (!response.ok) {
    throw new Error("操作记录写入失败");
  }
}

export async function fetchOperationEvents(input: {
  apiBaseUrl?: string | null;
  days?: number;
  action?: string;
  result?: OperationEventResult | "";
  page?: number;
  pageSize?: number;
  signal?: AbortSignal;
}): Promise<OperationEventPage> {
  const query = new URLSearchParams({
    days: String(input.days ?? 30),
    page: String(input.page ?? 1),
    page_size: String(input.pageSize ?? 20),
  });
  if (input.action?.trim()) {
    query.set("action", input.action.trim());
  }
  if (input.result) {
    query.set("result", input.result);
  }
  const response = await apiRequest(`${operationEventsEndpoint(input.apiBaseUrl)}?${query.toString()}`, {
    signal: input.signal,
  });
  if (!response.ok) {
    throw new Error("操作记录读取失败");
  }
  return (await response.json()) as OperationEventPage;
}

export async function fetchBusinessSettings(input: { apiBaseUrl: string }): Promise<BusinessSettings> {
  const response = await apiRequest(businessSettingsEndpoint(input.apiBaseUrl));
  if (!response.ok) {
    throw new Error("业务设置读取失败");
  }
  return (await response.json()) as BusinessSettings;
}

export async function saveBusinessSettings(input: {
  apiBaseUrl: string;
  attachmentHeaderTemplate: string;
  attachmentHeaderFont: string;
  attachmentHeaderSizePt: number;
  attachmentHeaderBold: boolean;
  attachmentFooterText: string;
  attachmentFooterFont: string;
  attachmentFooterSizePt: number;
  attachmentFooterBold: boolean;
  attachmentFooterShowPageNumber: boolean;
  attachmentColorUnitReplacements: Record<string, string>;
  piDocumentImageQuality: number;
  attachmentDocumentImageQuality: number;
  contactOnly?: boolean;
  inboundOrderSalesperson: string;
  inboundOrderContactPhone: string;
  inboundOrderTemplateId?: BusinessSettings["inbound_order_template_id"];
}): Promise<BusinessSettings> {
  const response = await apiRequest(businessSettingsEndpoint(input.apiBaseUrl), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input.contactOnly ? {
      inbound_order_salesperson: input.inboundOrderSalesperson,
      inbound_order_contact_phone: input.inboundOrderContactPhone,
    } : {
      attachment_header_template: input.attachmentHeaderTemplate,
      attachment_header_font: input.attachmentHeaderFont,
      attachment_header_size_pt: input.attachmentHeaderSizePt,
      attachment_header_bold: input.attachmentHeaderBold,
      attachment_footer_text: input.attachmentFooterText,
      attachment_footer_font: input.attachmentFooterFont,
      attachment_footer_size_pt: input.attachmentFooterSizePt,
      attachment_footer_bold: input.attachmentFooterBold,
      attachment_footer_show_page_number: input.attachmentFooterShowPageNumber,
      attachment_color_unit_replacements: input.attachmentColorUnitReplacements,
      pi_document_image_quality: input.piDocumentImageQuality,
      attachment_document_image_quality: input.attachmentDocumentImageQuality,
      inbound_order_salesperson: input.inboundOrderSalesperson,
      inbound_order_contact_phone: input.inboundOrderContactPhone,
      inbound_order_template_id: input.inboundOrderTemplateId,
    }),
  });
  if (!response.ok) {
    throw new Error("业务设置保存失败");
  }
  return (await response.json()) as BusinessSettings;
}
import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";

export type OperationEventResult = "success" | "failure" | "warning" | "partial";

export type OperationEventGroup = {
  label: string;
  items: string[];
};

export type OperationEvent = {
  id: string;
  actor_account_id?: string;
  action: string;
  object_type: string;
  object_id?: string;
  result: OperationEventResult;
  title: string;
  summary?: string;
  groups: OperationEventGroup[];
  metadata: Record<string, unknown>;
  correlation_id: string;
  created_at: string;
};

export type OperationEventPage = {
  items: OperationEvent[];
  total: number;
  page: number;
  page_size: number;
  days: number;
};
