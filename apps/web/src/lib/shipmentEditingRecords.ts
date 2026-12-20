import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";

export type ShipmentEditingStage = "shipment" | "invoice";

export type ShipmentEditingRecord<TPayload extends Record<string, unknown> = Record<string, unknown>> = {
  shipment_id: string;
  shipment_no: string;
  stage: ShipmentEditingStage;
  status: string;
  payload: TPayload;
  updated_at: string;
};

type ShipmentEditingRecordResponse<TPayload extends Record<string, unknown>> = {
  record: ShipmentEditingRecord<TPayload> | null;
};

type ShipmentEditingRecordFetchInput = {
  apiBaseUrl?: string | null;
  stage: ShipmentEditingStage;
  fetcher?: (url: string, init?: RequestInit) => Promise<Response>;
};

type SaveShipmentEditingRecordInput<TPayload extends Record<string, unknown>> =
  ShipmentEditingRecordFetchInput & {
    shipmentId: string;
    shipmentNo: string;
    payload: TPayload;
  };

export function shipmentEditingRecordEndpoint(
  apiBaseUrl: string | null | undefined,
  stage: ShipmentEditingStage,
  shipmentId?: string,
): string {
  const baseUrl = resolveApiBaseUrl(apiBaseUrl);
  const suffix = shipmentId ? encodeURIComponent(shipmentId) : "latest";
  return `${baseUrl}/shipments/editing-records/${stage}/${suffix}`;
}

export async function saveShipmentEditingRecord<TPayload extends Record<string, unknown>>(
  input: SaveShipmentEditingRecordInput<TPayload>,
): Promise<ShipmentEditingRecord<TPayload>> {
  const response = await fetchShipmentEditingRecordJson<ShipmentEditingRecordResponse<TPayload>>(
    shipmentEditingRecordEndpoint(input.apiBaseUrl, input.stage, input.shipmentId),
    {
      method: "PUT",
      headers: {
        accept: "application/json",
        "content-type": "application/json",
      },
      body: JSON.stringify({
        shipment_no: input.shipmentNo,
        payload: input.payload,
      }),
    },
    input.fetcher,
  );
  if (!response.record) {
    throw new Error("正式编辑记录保存后没有返回内容");
  }
  return response.record;
}

export async function fetchLatestShipmentEditingRecord<TPayload extends Record<string, unknown>>(
  input: ShipmentEditingRecordFetchInput,
): Promise<ShipmentEditingRecord<TPayload> | null> {
  const response = await fetchShipmentEditingRecordJson<ShipmentEditingRecordResponse<TPayload>>(
    shipmentEditingRecordEndpoint(input.apiBaseUrl, input.stage),
    { method: "GET", headers: { accept: "application/json" } },
    input.fetcher,
  );
  return response.record;
}

async function fetchShipmentEditingRecordJson<TResult>(
  url: string,
  init: RequestInit,
  fetcher?: (url: string, init?: RequestInit) => Promise<Response>,
): Promise<TResult> {
  const request = fetcher ?? ((requestUrl: string, requestInit?: RequestInit) => apiRequest(requestUrl, requestInit));
  let response: Response;
  try {
    response = await request(url, init);
  } catch (error) {
    throw new Error(error instanceof Error ? error.message : "正式编辑记录请求失败");
  }
  if (!response.ok) {
    throw new Error(await responseErrorMessage(response));
  }
  return (await response.json()) as TResult;
}

async function responseErrorMessage(response: Response): Promise<string> {
  try {
    const payload = (await response.json()) as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
  } catch {
    // Fall through to HTTP status.
  }
  return response.statusText || `正式编辑记录请求失败（HTTP ${response.status}）`;
}
