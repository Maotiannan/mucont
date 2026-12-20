export type LatestSaveQueue<TValue, TResult> = {
  request(value: TValue): Promise<TResult>;
  flush(): Promise<void>;
  hasPending(): boolean;
};

type Batch<TResult> = {
  resolve: (value: TResult) => void;
  reject: (reason?: unknown) => void;
};

type PendingSave<TValue, TResult> = {
  value: TValue;
  callers: Batch<TResult>[];
};

export function createLatestSaveQueue<TValue, TResult>(
  save: (value: TValue) => Promise<TResult>,
): LatestSaveQueue<TValue, TResult> {
  let active = false;
  let pending: PendingSave<TValue, TResult> | null = null;
  let idleWaiters: Array<() => void> = [];

  async function run(batch: PendingSave<TValue, TResult>): Promise<void> {
    try {
      const result = await save(batch.value);
      for (const caller of batch.callers) {
        caller.resolve(result);
      }
    } catch (error) {
      for (const caller of batch.callers) {
        caller.reject(error);
      }
    } finally {
      if (pending) {
        const next = pending;
        pending = null;
        void run(next);
        return;
      }
      active = false;
      const waiters = idleWaiters;
      idleWaiters = [];
      for (const resolve of waiters) {
        resolve();
      }
    }
  }

  return {
    request(value) {
      return new Promise<TResult>((resolve, reject) => {
        const caller = { resolve, reject };
        if (!active) {
          active = true;
          void run({ value, callers: [caller] });
          return;
        }
        if (pending) {
          pending.value = value;
          pending.callers.push(caller);
          return;
        }
        pending = { value, callers: [caller] };
      });
    },
    flush() {
      if (!active) {
        return Promise.resolve();
      }
      return new Promise<void>((resolve) => {
        idleWaiters.push(resolve);
      });
    },
    hasPending() {
      return active || pending !== null;
    },
  };
}
