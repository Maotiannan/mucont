type CacheEntry<T> = {
  value: T;
  expiresAt: number;
};

const DEFAULT_CACHE_TTL_MS = 60_000;
const cacheEntries = new Map<string, CacheEntry<unknown>>();
const inFlightControllers = new Map<string, AbortController>();

export function businessQueryKey(parts: readonly unknown[]): string {
  return JSON.stringify(normalizeQueryKeyPart(parts));
}

export const businessQueryCache = {
  get<T>(key: string): T | undefined {
    const entry = cacheEntries.get(key) as CacheEntry<T> | undefined;
    if (!entry) {
      return undefined;
    }
    if (entry.expiresAt <= Date.now()) {
      cacheEntries.delete(key);
      return undefined;
    }
    return entry.value;
  },

  set<T>(key: string, value: T, options: { ttlMs?: number } = {}): void {
    const ttlMs = options.ttlMs ?? DEFAULT_CACHE_TTL_MS;
    cacheEntries.set(key, { value, expiresAt: Date.now() + Math.max(0, ttlMs) });
  },

  invalidate(prefix: readonly unknown[] | string): void {
    const prefixKey = typeof prefix === "string" ? prefix : businessQueryKey(prefix);
    const prefixStart = prefixKey.endsWith("]") ? `${prefixKey.slice(0, -1)},` : prefixKey;
    for (const key of [...cacheEntries.keys()]) {
      if (key === prefixKey || key.startsWith(prefixStart) || key.startsWith(prefixKey)) {
        cacheEntries.delete(key);
      }
    }
  },

  clear(): void {
    cacheEntries.clear();
    for (const controller of inFlightControllers.values()) {
      controller.abort();
    }
    inFlightControllers.clear();
  },
};

export async function createAbortableBusinessRequest<T>(
  key: string,
  runner: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const previous = inFlightControllers.get(key);
  if (previous) {
    previous.abort();
  }
  const controller = new AbortController();
  inFlightControllers.set(key, controller);
  try {
    return await runner(controller.signal);
  } finally {
    if (inFlightControllers.get(key) === controller) {
      inFlightControllers.delete(key);
    }
  }
}

export function isBusinessRequestAbort(error: unknown): boolean {
  if (error instanceof DOMException && error.name === "AbortError") {
    return true;
  }
  if (error instanceof Error) {
    return error.name === "AbortError" || /signal is aborted|aborted without reason|operation was aborted/i.test(error.message);
  }
  return false;
}

function normalizeQueryKeyPart(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => normalizeQueryKeyPart(item));
  }
  if (value && typeof value === "object") {
    const output: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
      const child = (value as Record<string, unknown>)[key];
      output[key] = child === undefined ? null : normalizeQueryKeyPart(child);
    }
    return output;
  }
  return value === undefined ? null : value;
}
