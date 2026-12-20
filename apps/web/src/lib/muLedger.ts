import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";

export type MuLedgerPaidInfo = {
  amount: string;
  currency: string;
  raw_payload?: Record<string, unknown> | null;
};

export type MuLedgerOrderProfile = {
  order_no: string;
  customer_id?: string | null;
  muledger_customer_id?: string | null;
  customer_merge_key?: string | null;
  customer_name?: string | null;
  customer_address?: string | null;
  customer_phone?: string | null;
  consignee?: string | null;
  mark_text?: string | null;
  mark_image_url?: string | null;
  trade_terms?: string | null;
  payment_terms?: string | null;
  pi_number?: string | null;
  delivery_days?: number | null;
  shipment?: string | null;
  destination_port?: string | null;
  paid?: MuLedgerPaidInfo | null;
  source_payload?: Record<string, unknown>;
};

export type MuLedgerOrderProfilePreview = {
  found: boolean;
  source: "mu-ledger" | "local-payload" | "manual" | string;
  message: string;
  profile: MuLedgerOrderProfile | null;
  editable_fields: string[];
};

export type MuLedgerOrderCustomerMatch = MuLedgerOrderProfilePreview & {
  customer_id?: string | null;
  muledger_customer_id?: string | null;
  customer_name?: string | null;
};

export type MuLedgerOrderConsigneeWriteResult = {
  written: boolean;
  source: "mu-ledger" | "manual" | string;
  message: string;
  profile: {
    order_no: string;
    consignee: string;
    source_payload?: Record<string, unknown>;
  };
};

export function resolveMuLedgerApiBaseUrl(value: string | undefined): string {
  return resolveApiBaseUrl(value);
}

export async function fetchMuLedgerOrderProfilePreview({
  apiBaseUrl,
  orderNo,
}: {
  apiBaseUrl: string;
  orderNo: string;
}): Promise<MuLedgerOrderProfilePreview> {
  const response = await apiRequest(`${resolveMuLedgerApiBaseUrl(apiBaseUrl)}${muLedgerOrderProfileEndpoint()}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_no: orderNo }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchMuLedgerOrderProfileMatch({
  apiBaseUrl,
  orderNo,
  fetcher = apiRequest,
}: {
  apiBaseUrl: string | undefined;
  orderNo: string;
  fetcher?: typeof fetch;
}): Promise<MuLedgerOrderCustomerMatch> {
  const response = await fetcher(`${resolveMuLedgerApiBaseUrl(apiBaseUrl)}/customers/order-profile/match`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_no: orderNo }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export async function fetchMuLedgerOrderConsigneeWrite({
  apiBaseUrl,
  orderNo,
  consignee,
}: {
  apiBaseUrl: string;
  orderNo: string;
  consignee: string;
}): Promise<MuLedgerOrderConsigneeWriteResult> {
  const response = await apiRequest(`${resolveMuLedgerApiBaseUrl(apiBaseUrl)}${muLedgerOrderConsigneeWriteEndpoint()}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order_no: orderNo, consignee }),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return response.json();
}

export function muLedgerOrderProfileEndpoint(): string {
  return "/customers/order-profile/preview";
}

export function muLedgerOrderConsigneeWriteEndpoint(): string {
  return "/customers/order-consignee/write";
}

async function readError(response: Response): Promise<string> {
  try {
    const payload = await response.json();
    return typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload);
  } catch {
    return `Request failed with ${response.status}`;
  }
}
