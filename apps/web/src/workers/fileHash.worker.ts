import { createMD5, createSHA256 } from "hash-wasm";

export type FileHashes = {
  sha256: string;
  contentMd5: string;
};

export async function hashFileIncrementally(file: Blob): Promise<FileHashes> {
  const [md5, sha256] = await Promise.all([createMD5(), createSHA256()]);
  md5.init();
  sha256.init();
  const reader = file.stream().getReader();
  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    md5.update(value);
    sha256.update(value);
  }
  return {
    sha256: sha256.digest("hex"),
    contentMd5: md5.digest("hex"),
  };
}

type HashWorkerScope = {
  onmessage: ((event: MessageEvent<{ file: Blob }>) => void) | null;
  postMessage: (message: unknown) => void;
};

if (typeof document === "undefined" && typeof globalThis.postMessage === "function") {
  const workerScope = globalThis as unknown as HashWorkerScope;
  workerScope.onmessage = (event: MessageEvent<{ file: Blob }>) => {
    void hashFileIncrementally(event.data.file).then(
      (hashes) => workerScope.postMessage({ ok: true, hashes }),
      (error: unknown) => workerScope.postMessage({
        ok: false,
        error: error instanceof Error ? error.message : "file hashing failed",
      }),
    );
  };
}
