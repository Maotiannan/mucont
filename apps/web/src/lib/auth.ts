import { resolveApiBaseUrl } from "./apiBase.ts";

type AuthRoute = "staff/login" | "staff/password" | "login" | "verify" | "logout";
type AuthFetcher = (url: string, init?: RequestInit) => Promise<Response>;

type AuthOptions = {
  apiBaseUrl?: string | null;
  fetcher?: AuthFetcher;
};

let accountLabel = "";
export function signedInAccount() { return accountLabel; }
let staffMode = false;
let storageAdmin = false;
let factoryAdmin = false;
export function canManageStorage() { return !staffMode || storageAdmin; }
export function canManageFactorySettings() { return !staffMode || factoryAdmin; }
let staffFeatures = new Set<string>();
export function staffCan(action: string) { return staffFeatures.has(action); }
let unavailable = false;
let activeStaffId = "";
let logoutBinding = "";
export function canLogoutOffline() { return Boolean(logoutBinding); }
export function workspaceContext() { return activeStaffId; }
export function workspaceKeyPrefix() { return activeStaffId ? activeStaffId + ":" : ""; }
export function usesStaffLogin() { return staffMode; }
export function authUnavailable() { return unavailable; }

type AuthResponse = {
  staff?: boolean;
  canManageStorage?: boolean;
  canManageFactorySettings?: boolean;
  workspaceContext?: string;
  features?: string[];
  directoryRevision?: string;
  authenticated?: boolean;
  account?: string;
  account_id?: string;
  token?: string;
  expires_at?: string;
};

// Browser decoded-image reuse may ignore Vary when the URL is identical.
// Scope only display requests, never persisted document fields or credentials.
let imagePartition = "";
async function rememberImagePartition(payload: AuthResponse) {
  const identity = payload.account_id || payload.account;
  if (identity && globalThis.crypto?.subtle) {
    const bytes = new TextEncoder().encode("mucont-images-v2:" + workspaceKeyPrefix() + identity);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    imagePartition = Array.from(new Uint8Array(digest).slice(0, 16), byte => byte.toString(16).padStart(2, "0")).join("");
  } else {
    imagePartition = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
  }
}

export function scopedProductImage(src: string | undefined): string | undefined {
  if (!src || !imagePartition || !/\/products\/(?:photos\/[^/?]+(?:\/thumbnail)?|photo-(?:thumbnail-)?file|contract-graphic-assets\/file|attachment-assets\/(?:thumbnail|file))\?/.test(src)) return src;
  const api = resolveApiBaseUrl(process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
  if (!src.startsWith(api + "/products/") && !src.startsWith("/products/")) return src;
  return src + "&scope=" + imagePartition;
}

export function authEndpoint(apiBaseUrl: string | null | undefined, route: AuthRoute): string {
  const baseUrl = resolveApiBaseUrl(apiBaseUrl ?? process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL);
  return `${baseUrl}/platform/auth/${route}`;
}

export async function isAccessGranted(options: AuthOptions = {}): Promise<boolean> {
  const fetcher = options.fetcher ?? fetch;
  try {
    const response = await fetcher(authEndpoint(options.apiBaseUrl, "verify"), {
      signal: AbortSignal.timeout(4500),
      method: "POST",
      credentials: "include",
    });
    if (response.headers?.get?.("X-MuCont-Auth") === "staff") staffMode = true;
    const binding = response.headers?.get?.("X-MuCont-Logout");
    if (binding && !logoutBinding) logoutBinding = binding;
    if (binding && logoutBinding !== binding) {
      unavailable = false;
      return false;
    }
    unavailable = ![401, 403].includes(response.status);
    if (!response.ok) {
      return false;
    }
    const payload = (await response.json()) as AuthResponse;
    if (payload.authenticated === true) {
      if (staffMode && payload.staff !== true) return false;
      staffMode = payload.staff === true;
      if (staffMode) {
        if (!payload.account_id) return false;
        const identity = payload.workspaceContext;
        if (!identity || !/^[a-f0-9]{64}$/.test(identity)) return false;
        if (activeStaffId && identity !== activeStaffId) {
          unavailable = false;
          return false;
        }
        activeStaffId = identity;
        storageAdmin = payload.canManageStorage === true;
        factoryAdmin = payload.canManageFactorySettings === true;
        staffFeatures = new Set(payload.features ?? []);
      }
      unavailable = false;
      accountLabel = payload.account?.trim() ?? "";
      await rememberImagePartition(payload);
      return true;
    }
    return false;
  } catch {
    unavailable = true;
    return false;
  }
}

export async function grantAccess(account: string, password: string, options: AuthOptions = {}): Promise<boolean> {
  const fetcher = options.fetcher ?? fetch;
  try {
    const response = await fetcher(authEndpoint(options.apiBaseUrl, "login"), {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account: account.trim(), password }),
    });
    if (!response.ok) {
      return false;
    }
    const payload = (await response.json()) as AuthResponse;
    if (payload.authenticated === true) {
      accountLabel = payload.account?.trim() ?? "";
      await rememberImagePartition(payload);
    }
    return payload.authenticated === true;
  } catch {
    return false;
  }
}

export class LogoutSessionChanged extends Error {}

export async function revokeAccess(options: AuthOptions = {}): Promise<void> {
  imagePartition = "";
  const fetcher = options.fetcher ?? fetch;
  try {
    const response = await fetcher(authEndpoint(options.apiBaseUrl, "logout"), {
      signal: AbortSignal.timeout(3500), redirect: "error", cache: "no-store",
      headers: {
        ...(activeStaffId ? { "X-MuCont-Workspace": activeStaffId } : {}),
        ...(logoutBinding ? { "X-MuCont-Logout": logoutBinding } : {}),
      },
      method: "POST",
      credentials: "include",
    });
    if (staffMode && response.status === 401) throw new LogoutSessionChanged();
    if (staffMode && (!response.ok || (await response.json()).authenticated !== false)) throw new Error();
    logoutBinding = "";
    activeStaffId = "";
    accountLabel = "";
    staffFeatures.clear();
    storageAdmin = factoryAdmin = false;
  } catch (error) {
    if (error instanceof LogoutSessionChanged) throw error;
    if (staffMode) throw new Error("未能确认退出，请刷新后重试");
  }
}

export async function staffCredentials(
  input: { email: string; password: string } | { oldPassword: string; newPassword: string },
  options: AuthOptions = {},
): Promise<string | null> {
  const login = "email" in input;
  const route = login ? "staff/login" : "staff/password";
  const headers = new Headers({ "Content-Type": "application/json" });
  const attempt = login ? crypto.randomUUID() : "";
  if (login) headers.set("X-MuCont-Login-Attempt", attempt);
  else headers.set("X-MuCont-Workspace", activeStaffId);
  try {
    const result = await (options.fetcher ?? fetch)(authEndpoint(options.apiBaseUrl, route), {
      method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store",
      headers, body: JSON.stringify(input), signal: AbortSignal.timeout(9000),
    });
    if (result.ok) {
      const data = await result.json();
      if ((login ? data.authenticated : data.success) === true) return null;
    }
    if (!login && [401, 403].includes(result.status)) window.dispatchEvent(new Event("mu-contract:session-expired"));
    switch (result.status) {
      case 400: return login ? "请核对邮箱和密码" : "原密码错误或新密码不符合要求";
      case 401: return login ? "邮箱或密码不正确" : "登录已失效，请重新登录";
      case 403: return "账号没有访问权限或请求来源无效";
      case 429: return "操作过于频繁，请稍后再试";
    }
  } catch {
    // Only show local, credential-free errors.
  }
  if (login) {
    try {
      const response = await (options.fetcher ?? fetch)(authEndpoint(options.apiBaseUrl, "verify"), {
        method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
        signal: AbortSignal.timeout(4500), headers: { "X-MuCont-Login-Attempt": attempt },
      });
      if (response.ok) {
        const data = await response.json();
        if (data.staff === true && data.authenticated === true && data.loginAttemptConfirmed === true) return null;
      }
    } catch { /* Never replay credentials. */ }
  }
  return login ? "登录服务暂时不可用，请稍后重试" : "未能确认改密结果，请重新登录后核实";
}

export function notifyWorkspaceChange() {
  if (typeof BroadcastChannel === "undefined") return;
  const channel = new BroadcastChannel("mucont-workspace");
  channel.postMessage("verify");
  channel.close();
}
