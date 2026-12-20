import { resolveApiBaseUrl } from "./apiBase.ts";

export type DurableFileDisposition = "inline" | "attachment";

export function durableFileContentUrl({
  apiBaseUrl,
  storageObjectId,
  versionId,
  disposition = "inline",
  downloadName,
}: {
  apiBaseUrl?: string | null;
  storageObjectId?: string | null;
  versionId?: string | null;
  disposition?: DurableFileDisposition;
  downloadName?: string | null;
}): string | null {
  const objectId = storageObjectId?.trim() ?? "";
  const fileVersionId = versionId?.trim() ?? "";
  if (!objectId || !fileVersionId) {
    return null;
  }
  const baseUrl = resolveApiBaseUrl(apiBaseUrl);
  // Bypass the former one-hour cached R2 redirect while retaining stable URLs
  // for immutable file bytes. The API still selects the verified exact version.
  const alias = downloadName ? `&download_name=${encodeURIComponent(downloadName)}` : "";
  return `${baseUrl}/files/${encodeURIComponent(objectId)}/versions/${encodeURIComponent(fileVersionId)}/content?disposition=${disposition}&delivery=local${alias}`;
}
