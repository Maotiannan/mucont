export type BatchOperationProgress = {
  completed: number;
  total: number;
  failed: number;
};

export type BatchOperationSuccess<Item, Value> = {
  key: string;
  item: Item;
  value: Value;
};

export type BatchOperationFailure<Item> = {
  key: string;
  item: Item;
  error: Error;
};

export type BatchOperationResult<Item, Value> = {
  successes: Array<BatchOperationSuccess<Item, Value>>;
  failures: Array<BatchOperationFailure<Item>>;
  failedKeys: string[];
};

export async function runControlledBatch<Item, Value>({
  items,
  keyOf,
  concurrency,
  run,
  onProgress,
}: {
  items: readonly Item[];
  keyOf: (item: Item, index: number) => string;
  concurrency: number;
  run: (item: Item, index: number) => Promise<Value>;
  onProgress?: (progress: BatchOperationProgress) => void;
}): Promise<BatchOperationResult<Item, Value>> {
  const total = items.length;
  const successes: Array<BatchOperationSuccess<Item, Value> | undefined> = new Array(total);
  const failures: Array<BatchOperationFailure<Item> | undefined> = new Array(total);
  let nextIndex = 0;
  let completed = 0;
  let failed = 0;
  onProgress?.({ completed, total, failed });

  const workerCount = Math.min(total, Math.max(1, Math.floor(concurrency) || 1));
  await Promise.all(
    Array.from({ length: workerCount }, async () => {
      while (nextIndex < total) {
        const index = nextIndex;
        nextIndex += 1;
        const item = items[index];
        const key = keyOf(item, index);
        try {
          const value = await run(item, index);
          successes[index] = { key, item, value };
        } catch (caught) {
          failed += 1;
          failures[index] = {
            key,
            item,
            error: caught instanceof Error ? caught : new Error(String(caught || "批量操作失败")),
          };
        } finally {
          completed += 1;
          onProgress?.({ completed, total, failed });
        }
      }
    }),
  );

  const orderedSuccesses = successes.filter(
    (item): item is BatchOperationSuccess<Item, Value> => item !== undefined,
  );
  const orderedFailures = failures.filter(
    (item): item is BatchOperationFailure<Item> => item !== undefined,
  );
  return {
    successes: orderedSuccesses,
    failures: orderedFailures,
    failedKeys: orderedFailures.map((item) => item.key),
  };
}
