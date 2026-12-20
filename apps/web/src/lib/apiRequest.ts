import { resolveApiBaseUrl } from "./apiBase.ts";
import { workspaceContext } from "./auth.ts";

export type ApiFetcher = (
  input: RequestInfo | URL,
  init?: RequestInit,
) => Promise<Response>;

// These POSTs are read-only queries. Never replay a mutation or an upload.
const scopeReadPosts = new Set([
  "/orders/contract-attachments/directory/page",
  "/shipments/workflow/worklist/page",
  "/shipments/workflow/worklist/groups/page",
  "/shipments/workflow/worklist/groups/children",
  "/shipments/workflow/orders/page",
  "/shipments/workflow/orders/detail",
  "/shipments/workflow/invoice-batches/page",
  "/shipments/workflow/invoice-batches/detail",
  "/shipments/workflow/invoice-batches/files",
  "/inbound-orders/records/page",
]);

function canRetryScopeRead(input: RequestInfo | URL, init: RequestInit) {
  if (input instanceof Request || !globalThis.window) return false;
  const method = (init.method ?? "GET").toUpperCase();
  if (method === "GET") return true;
  if (method !== "POST" || typeof init.body !== "string") return false;
  const path = new URL(input, window.location.href).pathname.replace(/^\/api\//, "/");
  return scopeReadPosts.has(path);
}

export async function apiRequest(
  input: RequestInfo | URL,
  init: RequestInit = {},
  fetcher: ApiFetcher = fetch,
): Promise<Response> {
  const context = workspaceContext();
  if (context && globalThis.window) {
    const url = new URL(input instanceof Request ? input.url : String(input), window.location.href);
    const configured = process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL;
    const apiOrigin = new URL(resolveApiBaseUrl(configured), window.location.href).origin;
    if (url.origin === window.location.origin || url.origin === apiOrigin) {
      const headers = new Headers(init.headers ?? (input instanceof Request ? input.headers : undefined));
      headers.set("X-MuCont-Workspace", context);
      init = { ...init, headers };
    }
  }
  const send = () => fetcher(input, { ...init, credentials: "include" });
  let response = await send();
  if (response.status === 503 && response.headers.get("X-MuCont-Customer-Scope") === "unavailable"
      && canRetryScopeRead(input, init)) {
    init.signal?.throwIfAborted();
    await new Promise(resolve => setTimeout(resolve, 450));
    init.signal?.throwIfAborted();
    if (context !== workspaceContext()) throw new DOMException("Workspace changed", "AbortError");
    response = await send();
  }
  // Transport errors belong to the operation. Only an explicit identity
  // rejection can suspend the current workspace.
  // Next folds typeof window in client builds, including workers without a Window.
  if (typeof globalThis.window?.dispatchEvent === "function") {
    const auth = response.headers.get("X-MuCont-Auth") === "staff";
    if (response.status === 401 || (auth && response.status === 403)) {
      window.dispatchEvent(new Event("mu-contract:session-expired"));
    } else if (auth && response.status === 503) {
      window.dispatchEvent(new Event("mu-contract:session-unavailable"));
    }
  }
  return response;
}
