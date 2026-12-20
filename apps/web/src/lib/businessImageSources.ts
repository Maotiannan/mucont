import { usesStaffLogin } from "./auth.ts";
import { generatedVersion } from "./generatedVersion.ts";

export function normalizeBusinessImageSource(value: string, apiBaseUrl: string): string | null {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  if (/^(https?:|data:|blob:)/.test(trimmed)) {
    return trimmed;
  }
  const baseUrl = apiBaseUrl.replace(/\/+$/, "");
  // Staff requests regenerate marks from the visible document text. A legacy
  // storage path is never proof of permission to read the original image.
  if (usesStaffLogin() && /^(?:generated\/marks\/|\/marks\/file(?:\?|$))/.test(trimmed)) {
    return null;
  }
  if (trimmed.startsWith("/")) {
    return `${baseUrl}${trimmed}`;
  }
  if (trimmed.startsWith("generated/product-attachment-assets/")) {
    return `${baseUrl}/products/attachment-assets/file?storage_path=${encodeURIComponent(trimmed)}`;
  }
  if (trimmed.startsWith("generated/contract-graphic-assets/")) {
    return `${baseUrl}/products/contract-graphic-assets/file?storage_path=${encodeURIComponent(trimmed)}`;
  }
  if (trimmed.startsWith("generated/marks/")) {
    return `${baseUrl}/marks/file?storage_path=${encodeURIComponent(trimmed)}`;
  }
  if (trimmed.startsWith("PRODUCTS/")) {
    return `${baseUrl}/products/photo-file?storage_path=${encodeURIComponent(trimmed)}`;
  }
  return `${baseUrl}/products/photo-file?storage_path=${encodeURIComponent(trimmed)}`;
}

export function isBusinessProductPhotoSource(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed || /^(https?:|data:|blob:)/.test(trimmed)) {
    return false;
  }
  return trimmed.startsWith("/products/photos/") || trimmed.startsWith("PRODUCTS/") || (!trimmed.startsWith("/") && !trimmed.startsWith("generated/"));
}

export function normalizeProductThumbnailSource(
  value: string,
  apiBaseUrl: string,
  options: { width?: number; height?: number } = {},
): string | null {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  if (/^(data:|blob:)/.test(trimmed)) {
    return trimmed;
  }
  const baseUrl = apiBaseUrl.replace(/\/+$/, "");
  const width = Math.max(80, Math.min(1200, Math.round(options.width ?? 320)));
  const height = Math.max(80, Math.min(1200, Math.round(options.height ?? 320)));
  const local = baseUrl && trimmed.startsWith(baseUrl + "/") ? trimmed.slice(baseUrl.length) : trimmed;
  if (/^https?:/.test(local)) return trimmed;
  const [path, query] = local.split("?", 2);
  const params = new URLSearchParams(query);
  const version = params.get("v");
  // thumb=2 separates these entries from legacy seven-day responses.
  const rendition = "&thumb=2" + (version ? "&v=" + encodeURIComponent(version) : "");
  const attachment = uploadedAttachmentStoragePath(local, apiBaseUrl);
  if (attachment) {
    return `${baseUrl}/products/attachment-assets/thumbnail?storage_path=${encodeURIComponent(attachment)}&width=${Math.min(width, 960)}&height=${Math.min(height, 960)}${rendition}`;
  }
  const photo = path.match(/^\/products\/photos\/([^/]+)(?:\/thumbnail)?$/);
  if (photo) {
    return `${baseUrl}/products/photos/${photo[1]}/thumbnail?width=${width}&height=${height}${rendition}`;
  }
  if (path === "/products/photo-file" || path === "/products/photo-thumbnail-file") {
    const storagePath = params.get("storage_path");
    if (storagePath?.startsWith("PRODUCTS/")) {
      return `${baseUrl}/products/photo-thumbnail-file?storage_path=${encodeURIComponent(storagePath)}&width=${width}&height=${height}${rendition}`;
    }
  }
  if (trimmed.startsWith("/")) {
    return `${baseUrl}${trimmed}`;
  }
  if (trimmed.startsWith("PRODUCTS/") || !trimmed.startsWith("generated/")) {
    return `${baseUrl}/products/photo-thumbnail-file?storage_path=${encodeURIComponent(trimmed)}&width=${width}&height=${height}&thumb=2`;
  }
  return normalizeBusinessImageSource(trimmed, apiBaseUrl);
}

export function normalizeBusinessDisplayImageSource(
  value: string,
  apiBaseUrl: string,
  options: { width?: number; height?: number } = {},
): string | null {
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  const base = apiBaseUrl.replace(/\/+$/, "");
  const local = base && trimmed.startsWith(base + "/") ? trimmed.slice(base.length) : trimmed;
  if (isBusinessProductPhotoSource(local) || uploadedAttachmentStoragePath(local, apiBaseUrl)
    || /^\/products\/photo-(?:thumbnail-)?file\?/.test(local)) {
    return normalizeProductThumbnailSource(trimmed, apiBaseUrl, options);
  }
  return normalizeBusinessImageSource(trimmed, apiBaseUrl);
}

function uploadedAttachmentStoragePath(value: string, apiBaseUrl: string): string | null {
  if (value.startsWith("generated/product-attachment-assets/")) {
    return value;
  }
  if (/^(data:|blob:)/.test(value)) {
    return null;
  }
  try {
    const normalizedBaseUrl = apiBaseUrl.replace(/\/+$/, "");
    const parsingBaseUrl = /^https?:/.test(normalizedBaseUrl)
      ? `${normalizedBaseUrl}/`
      : "http://business-image.local/";
    const parsed = new URL(value, parsingBaseUrl);
    if (!parsed.pathname.endsWith("/products/attachment-assets/file") &&
        !parsed.pathname.endsWith("/products/attachment-assets/thumbnail")) {
      return null;
    }
    const storagePath = parsed.searchParams.get("storage_path")?.trim() ?? "";
    return storagePath.startsWith("generated/product-attachment-assets/") ? storagePath : null;
  } catch {
    return null;
  }
}

export function generatedBusinessMarkImageSource(mark: string, apiBaseUrl: string): string | null {
  const markText = mark.trim();
  if (!markText) {
    return null;
  }
  return `${apiBaseUrl.replace(/\/+$/, "")}/marks/image?text=${encodeURIComponent(markText)}&v=${encodeURIComponent(generatedVersion)}`;
}

export function nextBusinessMarkImageFallback(
  currentSource: string,
  generatedSource: string | null,
  placeholderSource: string,
): string | null {
  if (generatedSource && currentSource !== generatedSource) {
    return generatedSource;
  }
  if (currentSource !== placeholderSource) {
    return placeholderSource;
  }
  return null;
}

export function uniqueBusinessImageSources(values: string[], apiBaseUrl: string): string[] {
  const seen = new Set<string>();
  const sources: string[] = [];
  for (const value of values) {
    const source = normalizeBusinessImageSource(value, apiBaseUrl);
    if (!source || seen.has(source)) {
      continue;
    }
    seen.add(source);
    sources.push(source);
  }
  return sources;
}

export type BusinessImageSourceItem = {
  source: string;
  url: string;
  alt: string;
};

// A frozen URL and its persisted path are two representations of one photo.
export function boundImagePath(source: string, apiBaseUrl: string): string | null {
  const url = normalizeBusinessImageSource(source, apiBaseUrl);
  const base = apiBaseUrl.replace(/\/+$/, "");
  if (!url?.startsWith(base + "/products/")) return null;
  const [path, query] = url.slice(base.length).split("?", 2);
  if (path !== "/products/photo-file" && path !== "/products/attachment-assets/file") return null;
  return new URLSearchParams(query).get("storage_path");
}

export function businessImageItemsFromSources(
  values: readonly string[] | undefined,
  apiBaseUrl: string,
  alt: string,
): BusinessImageSourceItem[] {
  const seen = new Set<string>();
  const items: BusinessImageSourceItem[] = [];
  const bound = new Set((values ?? []).filter(value => /[?&]v=sha256-/.test(value))
    .map(value => boundImagePath(value, apiBaseUrl)).filter(Boolean));
  for (const value of values ?? []) {
    const path = boundImagePath(value, apiBaseUrl);
    if (path && bound.has(path) && !/[?&]v=sha256-/.test(value)) continue;
    const source = value.trim();
    const url = normalizeBusinessDisplayImageSource(source, apiBaseUrl);
    if (!source || !url || seen.has(url)) {
      continue;
    }
    seen.add(url);
    items.push({ source, url, alt });
  }
  return items;
}

export function removeBusinessImageSource(values: readonly string[], source: string, apiBaseUrl: string): string[] {
  const sourceUrl = normalizeBusinessImageSource(source, apiBaseUrl);
  const path = boundImagePath(source, apiBaseUrl);
  return values.filter((value) => {
    if (path && boundImagePath(value, apiBaseUrl) === path && !/[?&]v=/.test(value)) return false;
    const candidate = value.trim();
    if (!candidate || candidate === source) {
      return false;
    }
    return sourceUrl ? normalizeBusinessImageSource(candidate, apiBaseUrl) !== sourceUrl : true;
  });
}
