export type WorklistGroupCacheRequest = {
  groupId: string;
  childMode: "all" | "matched";
  matchedChildIds: readonly string[];
  query: string | null;
  statuses: readonly string[];
};

type LoadPriority = "high" | "low";

type CacheEntry<T> = {
  value: T;
  accessedAt: number;
};

type LoadTask<T> = {
  key: string;
  request: WorklistGroupCacheRequest;
  priority: LoadPriority;
  promise: Promise<T>;
  resolve: (value: T) => void;
  reject: (error: unknown) => void;
  controller: AbortController | null;
  started: boolean;
};

export type WorklistGroupCache<T> = {
  get: (request: WorklistGroupCacheRequest) => T | undefined;
  load: (request: WorklistGroupCacheRequest, options?: { priority?: LoadPriority }) => Promise<T>;
  prefetch: (request: WorklistGroupCacheRequest) => void;
  promote: (request: WorklistGroupCacheRequest) => Promise<T>;
  invalidate: (groupId: string) => void;
  clear: () => void;
};

export function createWorklistGroupCache<T>({
  loader,
  maxConcurrentPrefetch = 2,
  maxEntries = 80,
}: {
  loader: (request: WorklistGroupCacheRequest, signal: AbortSignal) => Promise<T>;
  maxConcurrentPrefetch?: number;
  maxEntries?: number;
}): WorklistGroupCache<T> {
  const concurrency = Math.max(1, Math.floor(maxConcurrentPrefetch));
  const capacity = Math.max(1, Math.floor(maxEntries));
  const entries = new Map<string, CacheEntry<T>>();
  const tasks = new Map<string, LoadTask<T>>();
  const queue: LoadTask<T>[] = [];
  let activeCount = 0;
  let accessSequence = 0;

  function get(request: WorklistGroupCacheRequest): T | undefined {
    const key = cacheKey(request);
    const entry = entries.get(key);
    if (!entry) {
      return undefined;
    }
    entry.accessedAt = ++accessSequence;
    return entry.value;
  }

  function load(
    request: WorklistGroupCacheRequest,
    options: { priority?: LoadPriority } = {},
  ): Promise<T> {
    const cached = get(request);
    if (cached !== undefined) {
      return Promise.resolve(cached);
    }
    const key = cacheKey(request);
    const existing = tasks.get(key);
    const priority = options.priority ?? "high";
    if (existing) {
      if (!existing.started && priority === "high" && existing.priority === "low") {
        existing.priority = "high";
        moveTaskAheadOfLowPriority(existing);
      }
      return existing.promise;
    }

    let resolveTask!: (value: T) => void;
    let rejectTask!: (error: unknown) => void;
    const promise = new Promise<T>((resolve, reject) => {
      resolveTask = resolve;
      rejectTask = reject;
    });
    const task: LoadTask<T> = {
      key,
      request,
      priority,
      promise,
      resolve: resolveTask,
      reject: rejectTask,
      controller: null,
      started: false,
    };
    tasks.set(key, task);
    enqueue(task);
    pump();
    return promise;
  }

  function prefetch(request: WorklistGroupCacheRequest): void {
    void load(request, { priority: "low" }).catch(() => {
      // Prefetch is opportunistic. A click will surface a subsequent load error.
    });
  }

  function promote(request: WorklistGroupCacheRequest): Promise<T> {
    return load(request, { priority: "high" });
  }

  function invalidate(groupId: string): void {
    const normalizedGroupId = groupId.trim();
    for (const [key] of entries) {
      if (cacheGroupId(key) === normalizedGroupId) {
        entries.delete(key);
      }
    }
    for (const task of [...tasks.values()]) {
      if (task.request.groupId.trim() !== normalizedGroupId) {
        continue;
      }
      cancelTask(task);
    }
    pump();
  }

  function clear(): void {
    entries.clear();
    for (const task of [...tasks.values()]) {
      cancelTask(task);
    }
    queue.length = 0;
  }

  function enqueue(task: LoadTask<T>): void {
    if (task.priority === "high") {
      const firstLow = queue.findIndex((queued) => queued.priority === "low");
      if (firstLow >= 0) {
        queue.splice(firstLow, 0, task);
        return;
      }
    }
    queue.push(task);
  }

  function moveTaskAheadOfLowPriority(task: LoadTask<T>): void {
    const currentIndex = queue.indexOf(task);
    if (currentIndex < 0) {
      return;
    }
    queue.splice(currentIndex, 1);
    const firstLow = queue.findIndex((queued) => queued.priority === "low");
    queue.splice(firstLow < 0 ? queue.length : firstLow, 0, task);
  }

  function pump(): void {
    while (activeCount < concurrency && queue.length) {
      const task = queue.shift();
      if (!task || tasks.get(task.key) !== task) {
        continue;
      }
      startTask(task);
    }
  }

  function startTask(task: LoadTask<T>): void {
    task.started = true;
    task.controller = new AbortController();
    activeCount += 1;
    let loaded: Promise<T>;
    try {
      loaded = loader(task.request, task.controller.signal);
    } catch (error) {
      loaded = Promise.reject(error);
    }
    void loaded.then(
      (value) => {
        if (tasks.get(task.key) !== task) {
          return;
        }
        entries.set(task.key, { value, accessedAt: ++accessSequence });
        evictOldEntries();
        task.resolve(value);
      },
      (error) => {
        if (tasks.get(task.key) === task) {
          task.reject(error);
        }
      },
    ).finally(() => {
      activeCount = Math.max(0, activeCount - 1);
      if (tasks.get(task.key) === task) {
        tasks.delete(task.key);
      }
      pump();
    });
  }

  function cancelTask(task: LoadTask<T>): void {
    if (tasks.get(task.key) !== task) {
      return;
    }
    tasks.delete(task.key);
    if (task.started) {
      task.reject(abortError());
      task.controller?.abort();
      return;
    }
    const queueIndex = queue.indexOf(task);
    if (queueIndex >= 0) {
      queue.splice(queueIndex, 1);
    }
    task.reject(abortError());
  }

  function evictOldEntries(): void {
    while (entries.size > capacity) {
      let oldestKey: string | null = null;
      let oldestAccess = Number.POSITIVE_INFINITY;
      for (const [key, entry] of entries) {
        if (entry.accessedAt < oldestAccess) {
          oldestAccess = entry.accessedAt;
          oldestKey = key;
        }
      }
      if (oldestKey === null) {
        return;
      }
      entries.delete(oldestKey);
    }
  }

  return { get, load, prefetch, promote, invalidate, clear };
}

function cacheKey(request: WorklistGroupCacheRequest): string {
  return JSON.stringify({
    groupId: request.groupId.trim(),
    childMode: request.childMode,
    matchedChildIds: [...request.matchedChildIds].sort(),
    query: request.query?.trim().toLocaleLowerCase() ?? null,
    statuses: [...request.statuses].sort(),
  });
}

function cacheGroupId(key: string): string {
  try {
    return String((JSON.parse(key) as { groupId?: unknown }).groupId ?? "");
  } catch {
    return "";
  }
}

function abortError(): DOMException {
  return new DOMException("Worklist group load aborted", "AbortError");
}
