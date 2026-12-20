import { durableUploadQueue } from "./durableUploadQueue.ts";

export const PI_IMAGE_UPLOAD_CONCURRENCY = 3;

export type BoundedTaskQueue = {
  run<Result>(task: () => Promise<Result>): Promise<Result>;
  onIdle(): Promise<void>;
};

export function createBoundedTaskQueue(_concurrency: number): BoundedTaskQueue {
  const pending = new Set<Promise<unknown>>();
  const idleResolvers: Array<() => void> = [];

  const resolveIdle = () => {
    if (pending.size) {
      return;
    }
    for (const resolve of idleResolvers.splice(0)) {
      resolve();
    }
  };

  return {
    run<Result>(task: () => Promise<Result>): Promise<Result> {
      const operation = durableUploadQueue.run(task);
      pending.add(operation);
      const cleanup = () => {
        pending.delete(operation);
        resolveIdle();
      };
      void operation.then(cleanup, cleanup);
      return operation;
    },
    onIdle(): Promise<void> {
      if (!pending.size) {
        return Promise.resolve();
      }
      return new Promise((resolve) => {
        idleResolvers.push(resolve);
      });
    },
  };
}

export async function runWithConcurrency<Item, Result>(
  items: readonly Item[],
  _concurrency: number,
  worker: (item: Item, index: number) => Promise<Result>,
): Promise<Array<PromiseSettledResult<Result>>> {
  if (!items.length) {
    return [];
  }
  return Promise.allSettled(
    items.map((item, index) => durableUploadQueue.run(() => worker(item, index))),
  );
}
