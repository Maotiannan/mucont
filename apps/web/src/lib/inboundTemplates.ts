import { apiRequest } from "./apiRequest.ts";
import type { BusinessSettings } from "./businessSettings.ts";

export type InboundTemplate = {
  id: BusinessSettings["inbound_order_template_id"];
  name: string;
  added_on: string;
  archived_on: string;
  differences: string[];
  preview_url: string;
  pdf_url: string;
};

export function inboundTemplateAssetUrl(apiBaseUrl: string, path: string): string {
  return `${apiBaseUrl.replace(/\/$/, "")}${path}`;
}

export async function fetchInboundTemplates(apiBaseUrl: string, signal?: AbortSignal): Promise<InboundTemplate[]> {
  const response = await apiRequest(inboundTemplateAssetUrl(apiBaseUrl, "/inbound-orders/templates"), { signal });
  if (!response.ok) throw new Error("进仓单模板读取失败");
  return (await response.json() as { items: InboundTemplate[] }).items;
}
