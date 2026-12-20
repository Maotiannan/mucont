import { apiRequest, type ApiFetcher } from "./apiRequest.ts";
import { workspaceContext } from "./auth.ts";

export type PreviewFailure = "denied" | "missing" | "invalid" | "storage" | "temporary" | "auth";
type Result = Blob | PreviewFailure;

const waiting: Array<() => void> = [];
let active = 0;

async function limited<T>(task: () => Promise<T>): Promise<T> {
  if (active >= 6) await new Promise<void>(resolve => waiting.push(resolve));
  else active++;
  try { return await task(); }
  finally {
    const next = waiting.shift();
    if (next) next();
    else active--;
  }
}

export async function loadGraphicPreview(
  src: string, signal: AbortSignal, fetcher?: ApiFetcher, delay = 400,
  attempts = { current: 0 },
): Promise<Result> {
  const context = workspaceContext();
  const limit = 3 - attempts.current;
  const current = () => !signal.aborted && context === workspaceContext();
  for (let attempt = 0; attempt < limit; attempt++) {
    const result = await limited<Result>(async () => {
      if (!current()) return "denied";
      try {
        attempts.current++;
        const response = await apiRequest(src, {
          method: "GET", cache: "no-store", redirect: "error",
          signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
        }, fetcher);
        if (!current()) return "denied";
        if (response.status === 401 || response.status === 403) return "denied";
        if (response.status === 404) return "missing";
        if (response.ok) {
          const blob = await response.blob();
          return current() && blob.type.startsWith("image/") ? blob : "invalid";
        }
        if (response.status === 503 && response.headers.get("X-MuCont-Auth") === "staff") return "auth";
        if (response.status === 503 && response.headers.has("X-MuCont-Storage")) return "storage";
        return [500, 502, 503, 504].includes(response.status) ? "temporary" : "invalid";
      } catch { return current() ? "temporary" : "denied"; }
    });
    if ((result !== "temporary" && result !== "storage") || attempt + 1 === limit || !current()) return result;
    await new Promise(resolve => setTimeout(resolve, delay * (2 ** attempt + Math.random())));
  }
  return "temporary";
}
