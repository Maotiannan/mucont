import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";

export type CustomerOption = { customerId: string; mark: string | null; name: string | null; companyName: string | null; orderNames?: string[] };
export type CustomerOptionsPage = { items: CustomerOption[]; nextCursor: string | null; hasMore: boolean };
export type CustomerText = { name: string; address: string; phone: string; mark: string; consignee: string };
export type CustomerReadTarget = {
  target_kind: "pi" | "manual_worklist" | "invoice_line" | "invoice";
  target_id: string;
  expected_version?: string | number | null;
  allow_rebind?: boolean;
};
export type CustomerProfileRead = CustomerReadTarget & {
  read_id: string; customer_id: string; muledger_customer_id: string;
  purpose: "INITIAL" | "INVOICE"; captured_at: string;
  profile: { name: string | null; companyName: string | null; companyAddress: string | null;
    phone: string | null; city: string | null; mark: string | null; orderNames: string[];
    consignee: string | null; consignees: string[] };
  customer_text: CustomerText;
};

async function customerResponse<T>(response: Response): Promise<T> {
  const payload = await response.json();
  if (!response.ok) {
    const error = payload.error ?? payload.detail?.error ?? payload.detail;
    throw new Error(typeof error === "string" ? error : error?.message ?? `客户资料请求失败（${response.status}）`);
  }
  return payload;
}

export async function fetchCustomerOptions({apiBaseUrl, q = "", cursor, signal}: {
  apiBaseUrl?: string; q?: string; cursor?: string | null; signal?: AbortSignal;
}): Promise<CustomerOptionsPage> {
  const params = new URLSearchParams({ q, limit: "20" });
  if (cursor) params.set("cursor", cursor);
  return customerResponse(await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/customers/options?${params}`, {signal}));
}

export async function captureCustomerProfile({apiBaseUrl, customerId, requestId, target}: {
  apiBaseUrl?: string; customerId: string; requestId: string; target: CustomerReadTarget;
}): Promise<CustomerProfileRead> {
  return customerResponse(await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/customers/profile-reads`, {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({...target, customer_id: customerId, request_id: requestId, purpose: ["invoice", "invoice_line"].includes(target.target_kind) ? "INVOICE" : "INITIAL"}),
  }));
}

export async function prepareInvoiceCustomerProfiles<T>({apiBaseUrl, ...payload}: {
  apiBaseUrl?: string; invoice_batch_id: string; expected_version: number; request_id: string;
  refresh?: boolean; apply?: boolean; fields?: Array<keyof CustomerText>; actor_account_id?: string;
}): Promise<{detail?: T; preview: Array<{customer_id: string; current: Partial<CustomerText>; latest: CustomerText; selected: CustomerText}>}> {
  return customerResponse(await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/shipments/workflow/invoice-batches/customers/prepare`, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  }));
}

export async function saveInvoiceCustomerText<T>({apiBaseUrl, ...payload}: {
  apiBaseUrl?: string; invoice_batch_id: string; expected_version: number;
  customers: Array<{customer_id: string; read_id: string; text: CustomerText}>; actor_account_id?: string;
}): Promise<T> {
  return customerResponse(await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/shipments/workflow/invoice-batches/customers/text`, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  }));
}

export type CustomerMasterRow = {
  has_formal_ledger_code: boolean;
  customer_id: string;
  muledger_customer_id: string;
  customer_code?: string | null;
  display_name: string;
  legal_name: string;
  phone?: string | null;
  billing_address?: string | null;
  shipping_address?: string | null;
  source_updated_at?: string | null;
  is_active: boolean;
  order_names: string[];
  marks?: string[];
};

export type CustomerMasterDataPage = {
  items: CustomerMasterRow[];
  nextCursor: string | null;
  hasMore: boolean;
};

export async function fetchCustomerMasterDataPage({
  apiBaseUrl,
  query,
  pageSize = 100,
  cursor,
  signal,
}: {
  apiBaseUrl: string | undefined;
  query?: string | null;
  pageSize?: number;
  cursor?: string | null;
  signal?: AbortSignal;
}): Promise<CustomerMasterDataPage> {
  const params = new URLSearchParams();
  if (query?.trim()) {
    params.set("query", query.trim());
  }
  params.set("page_size", String(pageSize));
  if (cursor) params.set("cursor", cursor);
  const response = await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/customers/master-data?${params.toString()}`, { signal });
  if ([502, 503, 504].includes(response.status)) {
    throw new Error("客户权限服务暂时不可用，请稍后重新查询");
  }
  return customerResponse<CustomerMasterDataPage>(response);
}
