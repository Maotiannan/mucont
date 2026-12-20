import { durableFileContentUrl, type DurableFileDisposition } from "./durableFileUrl.ts";

export type DownloadableFileReference = {
  fileName: string;
  mimeType?: string | null;
  contentBase64?: string | null;
  storageObjectId?: string | null;
  versionId?: string | null;
};

export function fileDataUrl(
  mimeType: string | null | undefined,
  contentBase64: string | null | undefined,
): string | null {
  if (!mimeType || !contentBase64) {
    return null;
  }
  return `data:${mimeType};base64,${contentBase64}`;
}

export function fileContentUrl(
  file: Pick<DownloadableFileReference, "storageObjectId" | "versionId" | "mimeType" | "contentBase64">,
  apiBaseUrl?: string | null,
  disposition: DurableFileDisposition = "attachment",
): string | null {
  return durableFileContentUrl({
    apiBaseUrl,
    storageObjectId: file.storageObjectId,
    versionId: file.versionId,
    disposition,
  }) ?? fileDataUrl(file.mimeType, file.contentBase64);
}

export function triggerFileDownload(url: string | null | undefined, fileName: string): void {
  if (!url || typeof document === "undefined") {
    return;
  }
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export function triggerBase64FileDownload(
  fileName: string,
  mimeType: string,
  contentBase64: string,
): void {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  const binary = window.atob(contentBase64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  triggerBlobFileDownload(new Blob([bytes], { type: mimeType }), fileName);
}

export function triggerBlobFileDownload(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  try {
    triggerFileDownload(url, fileName);
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}
