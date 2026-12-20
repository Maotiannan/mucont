import type { BusinessPiLineDraft } from "./businessHandoff.ts";
import {
  boundImagePath,
  isBusinessProductPhotoSource,
  normalizeBusinessDisplayImageSource,
  normalizeBusinessImageSource,
} from "./businessImageSources.ts";

export type PiLineImageDisplayItem = {
  source: string;
  url: string;
};

export function piLineImageDisplayItems(line: BusinessPiLineDraft, apiBaseUrl: string): PiLineImageDisplayItem[] {
  const seen = new Set<string>();
  const items: PiLineImageDisplayItem[] = [];
  const photoUrls = [...(line.photoUrls ?? [])];
  const paired = new Set<number>();

  for (const rawSource of line.photos ?? []) {
    const source = rawSource.trim();
    if (!source) {
      continue;
    }
    const index = pairedPhotoIndex(source, photoUrls, paired, apiBaseUrl);
    if (index >= 0) paired.add(index);
    const displaySource = photoUrls[index] ?? source;
    const url = normalizeBusinessDisplayImageSource(displaySource, apiBaseUrl);
    if (!url || seen.has(url)) {
      continue;
    }
    seen.add(url);
    items.push({ source, url });
  }

  for (const [index, source] of photoUrls.entries()) {
    if (paired.has(index)) continue;
    const url = normalizeBusinessDisplayImageSource(source, apiBaseUrl);
    if (!url || seen.has(url)) {
      continue;
    }
    seen.add(url);
    items.push({ source, url });
  }

  return items;
}

export function removePiLineImageSource(
  line: BusinessPiLineDraft,
  source: string,
  apiBaseUrl = "",
): BusinessPiLineDraft {
  const sourceUrl = apiBaseUrl ? normalizeBusinessImageSource(source, apiBaseUrl) : null;
  const photoUrls = [...(line.photoUrls ?? [])];
  const paired = new Set<number>();
  let removedProductPhotoIndex = -1;
  const nextPhotos = (line.photos ?? []).filter((candidate) => {
    const index = pairedPhotoIndex(candidate, photoUrls, paired, apiBaseUrl);
    if (index >= 0) paired.add(index);
    if (candidate === source) {
      removedProductPhotoIndex = index;
      return false;
    }
    if (!sourceUrl || !apiBaseUrl) {
      return true;
    }
    return normalizeBusinessImageSource(candidate, apiBaseUrl) !== sourceUrl;
  });
  const nextPhotoUrls = photoUrls.filter((candidate, index) => {
    if (index === removedProductPhotoIndex) {
      return false;
    }
    return keepDisplaySource(candidate, source, sourceUrl, apiBaseUrl);
  });
  return {
    ...line,
    photos: nextPhotos,
    photoUrls: nextPhotoUrls,
  };
}

function keepDisplaySource(candidate: string, source: string, sourceUrl: string | null, apiBaseUrl: string): boolean {
  if (candidate === source) {
    return false;
  }
  if (!sourceUrl || !apiBaseUrl) {
    return true;
  }
  return normalizeBusinessImageSource(candidate, apiBaseUrl) !== sourceUrl;
}

// Path-bearing URLs must match the actual binding. Only legacy opaque photo
// IDs rely on the original positional relationship.
function pairedPhotoIndex(source: string, urls: string[], used: Set<number>, base: string): number {
  if (/[?&]v=sha256-/.test(source)) return -1;
  const path = boundImagePath(source, base);
  const exact = path ? urls.findIndex((url, i) => !used.has(i) && boundImagePath(url, base) === path) : -1;
  if (exact >= 0 || !isBusinessProductPhotoSource(source)) return exact;
  return urls.findIndex((url, i) => !used.has(i) && /\/products\/photos\//.test(url));
}
