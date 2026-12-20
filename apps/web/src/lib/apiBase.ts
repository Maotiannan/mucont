/** All browser traffic uses the deployment's own gateway, including file URLs. */
export function resolveApiBaseUrl(value?: string | null): string {
  const base = (value?.trim() || process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL || "/api").replace(/\/+$/, "");
  if (base.startsWith("/") && typeof window !== "undefined") return window.location.origin + base;
  return base;
}
