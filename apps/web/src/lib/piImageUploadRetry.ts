import { ProductApiError } from "./products.ts";

export const PI_IMAGE_UPLOAD_RETRY_DELAYS_MS = [500, 1000, 2000] as const;

type PiImageUploadRetryInput<Result> = {
  action: (attempt: number) => Promise<Result>;
  signal?: AbortSignal;
  retryDelaysMs?: readonly number[];
  wait?: (delayMs: number, signal?: AbortSignal) => Promise<void>;
  onRetry?: (input: { attempt: number; nextAttempt: number; delayMs: number; error: unknown }) => void;
};

export function isRetryablePiImageUploadError(error: unknown): boolean {
  if (error instanceof Error && error.name === "AbortError") {
    return false;
  }
  if (error instanceof ProductApiError) {
    return (
      error.status === null
      || error.status === 408
      || error.status === 425
      || error.status === 429
      || error.status >= 500
    );
  }
  return error instanceof TypeError;
}

export async function runPiImageUploadWithRetry<Result>(
  input: PiImageUploadRetryInput<Result>,
): Promise<Result> {
  const retryDelays = input.retryDelaysMs ?? PI_IMAGE_UPLOAD_RETRY_DELAYS_MS;
  const wait = input.wait ?? waitForPiImageUploadRetry;
  let attempt = 1;

  while (true) {
    if (input.signal?.aborted) {
      throw new DOMException("图片上传已取消", "AbortError");
    }
    try {
      return await input.action(attempt);
    } catch (error) {
      const delayMs = retryDelays[attempt - 1];
      if (delayMs === undefined || !isRetryablePiImageUploadError(error)) {
        throw error;
      }
      input.onRetry?.({ attempt, nextAttempt: attempt + 1, delayMs, error });
      await wait(delayMs, input.signal);
      attempt += 1;
    }
  }
}

function waitForPiImageUploadRetry(delayMs: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) {
    return Promise.reject(new DOMException("图片上传已取消", "AbortError"));
  }
  return new Promise((resolve, reject) => {
    const timeoutId = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, Math.max(0, delayMs));
    const abort = () => {
      clearTimeout(timeoutId);
      reject(new DOMException("图片上传已取消", "AbortError"));
    };
    signal?.addEventListener("abort", abort, { once: true });
  });
}
