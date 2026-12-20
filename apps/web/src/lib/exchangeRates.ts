import { resolveApiBaseUrl } from "./apiBase.ts";
import { apiRequest } from "./apiRequest.ts";
import { translateSystemError } from "./userFacingErrors.ts";

export type UsdCnyExchangeRate = {
  pair: "USD/CNY";
  beijing_date: string;
  requested_date: string;
  effective_date: string;
  is_fallback: boolean;
  rate: string;
  source: string;
  manual: boolean;
  fetched_at: string;
};

export type FetchExchangeRateInput = {
  apiBaseUrl?: string | null;
  beijingDate?: string | null;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
};

export type SaveExchangeRateInput = FetchExchangeRateInput & {
  rate: string;
};

export async function fetchUsdCnyExchangeRate(input: FetchExchangeRateInput): Promise<UsdCnyExchangeRate> {
  const params = new URLSearchParams();
  const beijingDate = input.beijingDate?.trim();
  if (beijingDate) {
    params.set("beijing_date", beijingDate);
  }
  return fetchExchangeRateJson({
    url: `${resolveApiBaseUrl(input.apiBaseUrl)}/platform/exchange-rates/usd-cny${params.toString() ? `?${params}` : ""}`,
    method: "GET",
    fetcher: input.fetcher,
  });
}

export async function saveUsdCnyExchangeRate(input: SaveExchangeRateInput): Promise<UsdCnyExchangeRate> {
  return fetchExchangeRateJson({
    url: `${resolveApiBaseUrl(input.apiBaseUrl)}/platform/exchange-rates/usd-cny`,
    method: "PUT",
    body: {
      beijing_date: input.beijingDate?.trim() || undefined,
      rate: input.rate,
      source: "manual",
    },
    fetcher: input.fetcher,
  });
}

export async function refreshUsdCnyExchangeRate(input: FetchExchangeRateInput): Promise<UsdCnyExchangeRate> {
  return fetchExchangeRateJson({
    url: `${resolveApiBaseUrl(input.apiBaseUrl)}/platform/exchange-rates/usd-cny/refresh`,
    method: "POST",
    body: {
      beijing_date: input.beijingDate?.trim() || undefined,
    },
    fetcher: input.fetcher,
  });
}

async function fetchExchangeRateJson<T>(input: {
  url: string;
  method: "GET" | "POST" | "PUT";
  body?: unknown;
  fetcher?: (url: string, init: RequestInit) => Promise<Response>;
}): Promise<T> {
  const fetcher = input.fetcher ?? ((requestUrl: string, init: RequestInit) => apiRequest(requestUrl, init));
  const headers: Record<string, string> = { accept: "application/json" };
  if (input.body !== undefined) {
    headers["content-type"] = "application/json";
  }
  const response = await fetcher(input.url, {
    method: input.method,
    headers,
    body: input.body === undefined ? undefined : JSON.stringify(input.body),
  });
  if (!response.ok) {
    throw new Error(await readError(response));
  }
  return (await response.json()) as T;
}

async function readError(response: Response): Promise<string> {
  try {
    const payload = await response.json();
    return translateSystemError(typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload));
  } catch {
    return translateSystemError(`Request failed with ${response.status}`);
  }
}
