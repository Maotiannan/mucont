/** Debounce independent records. Callers retain failed patches and own validation. */
export function createAutosaveScheduler(
  save: (key: string) => Promise<unknown>,
  onError: (error: unknown) => void,
  delayMs = 800,
) {
  const timers = new Map<string, ReturnType<typeof setTimeout>>();
  function cancel(key: string) {
    const timer = timers.get(key);
    if (timer !== undefined) clearTimeout(timer);
    timers.delete(key);
  }
  return {
    schedule(key: string, waitMs = delayMs) {
      cancel(key);
      timers.set(key, setTimeout(() => {
        timers.delete(key);
        void (async () => save(key))().catch(onError);
      }, waitMs));
    },
    pendingKeys: () => [...timers.keys()],
    cancel,
    clear() {
      for (const key of timers.keys()) cancel(key);
    },
  };
}

/** Only mutations of one editor share this queue; reads/transfers stay independent. */
export function createSerialMutationQueue() {
  let tail: Promise<unknown> = Promise.resolve();
  return {
    run<T>(operation: () => Promise<T>): Promise<T> {
      const next = tail.then(operation, operation);
      tail = next.catch(() => undefined);
      return next;
    },
    flush: async () => { await tail; },
  };
}
