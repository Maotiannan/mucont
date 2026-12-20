import { apiRequest } from "./apiRequest.ts";

export async function collaborationRequest<T>(apiBaseUrl: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await apiRequest(`${apiBaseUrl.replace(/\/$/, "")}${path}`, {
    method: body === undefined ? "GET" : "POST", signal,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  const result = await response.json();
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : result.detail?.message ?? "操作失败，请重新读取后重试");
  }
  return result as T;
}
