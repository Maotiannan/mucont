export const DIRECT_UPLOAD_CONCURRENCY = 3;

type QueueEntry<T> = {
  operation: () => Promise<T>;
  resolve: (value: T | PromiseLike<T>) => void;
  reject: (reason?: unknown) => void;
};

export class DurableUploadQueue {
  private active = 0;
  private readonly pending: QueueEntry<unknown>[] = [];
  private readonly concurrency: number;

  constructor(concurrency = DIRECT_UPLOAD_CONCURRENCY) {
    if (!Number.isInteger(concurrency) || concurrency < 1) {
      throw new RangeError("upload concurrency must be a positive integer");
    }
    this.concurrency = concurrency;
  }

  run<T>(operation: () => Promise<T>): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      this.pending.push({
        operation,
        resolve: resolve as QueueEntry<unknown>["resolve"],
        reject,
      });
      this.startNext();
    });
  }

  private startNext(): void {
    while (this.active < this.concurrency) {
      const entry = this.pending.shift();
      if (!entry) {
        return;
      }
      this.active += 1;
      void entry.operation().then(entry.resolve, entry.reject).finally(() => {
        this.active -= 1;
        this.startNext();
      });
    }
  }
}

export const durableUploadQueue = new DurableUploadQueue();
