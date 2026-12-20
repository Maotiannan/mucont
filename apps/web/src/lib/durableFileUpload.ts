import { apiRequest } from "./apiRequest.ts";
import { durableUploadQueue } from "./durableUploadQueue.ts";
import {
  durableUploadSessionKey,
  durableUploadStore,
  type DurableUploadCompletedPart,
  type DurableUploadStore,
} from "./durableUploadStore.ts";

export const DIRECT_UPLOAD_RETRY_DELAYS_MS = [500, 1_000, 2_000] as const;
const DIRECT_UPLOAD_IDLE_TIMEOUT_MS = 15_000;
const DIRECT_UPLOAD_RESPONSE_TIMEOUT_MS = 30_000;

class UploadStalledError extends Error {}

export type DurableUploadKind =
  | "pi_image"
  | "shipment_image"
  | "product_image"
  | "contract_attachment_image"
  | "contract_graphic"
  | "factory_attachment"
  | "inbound_source"
  | "packing_detail"
  | "signed_contract";

export type DurableFileOwner = {
  objectType: string;
  objectId: string;
  role: string;
  linkKey: string;
  linkKind?: "current" | "snapshot";
};

export type DurableUploadInput = {
  apiBaseUrl: string;
  actorId: string;
  uploadKind: DurableUploadKind;
  owner: DurableFileOwner;
  file: File;
  clientUploadId: string;
  signal?: AbortSignal;
  onProgress?: (progress: number) => void;
  onPhase?: (phase: DurableUploadPhase) => void;
  waitForSaveMs?: number;
  // Transfers are independent; only confirmation writes the owning business row.
  withOwnerMutation?: (confirm: () => Promise<ConfirmedDurableFile>) => Promise<ConfirmedDurableFile>;
};

export type DurableUploadPhase = "queued" | "hashing" | "authorizing" | "transferring" | "confirming" | "recovering" | "completed";

export type PresignedUpload = {
  method: "PUT";
  url: string;
  headers: Record<string, string>;
};

export type UploadSessionPart = {
  part_number: number;
  byte_size: number;
  state: string;
  etag: string | null;
  checksum_sha256: string | null;
};

export type UploadSessionView = {
  session_id: string;
  version_id: string;
  storage_object_id: string;
  logical_path: string;
  state: string;
  target_replica: "r2" | "nas";
  transfer_kind: "single" | "multipart" | "nas_proxy";
  r2_object_verified: boolean;
  parts: UploadSessionPart[];
  upload?: PresignedUpload;
};

export type ConfirmedDurableFile = {
  session_id: string;
  version_id: string;
  storage_object_id: string;
  logical_path: string;
  first_replica: "r2" | "nas";
  synchronization_state: string;
  owner_update?: { pi_id: string; line_id: string; previous_updated_at: string; updated_at: string };
};

export type DurableFileReference = {
  storage_object_id: string;
  version_id: string;
  logical_path: string;
};

export function durableFileReference(file: ConfirmedDurableFile): DurableFileReference {
  return {
    storage_object_id: file.storage_object_id,
    version_id: file.version_id,
    logical_path: file.logical_path,
  };
}

export type UploadTransferRequest = {
  upload: PresignedUpload;
  body: Blob;
  credentials: RequestCredentials;
  signal?: AbortSignal;
  partNumber?: number;
  onProgress?: (progress: number) => void;
};

export type UploadTransferResult = { etag: string };

export type UploadTimingReport = {
  byte_size: number;
  upload_kind: DurableUploadKind;
  result: "success" | "failure";
  cancelled: boolean;
  first_replica: "r2" | "nas" | null;
  transfer_attempts: number;
  total_ms: number;
  stages_ms: Record<string, number>;
};

export type DurableFileUploadDependencies = {
  reportTiming?: (report: UploadTimingReport) => void | Promise<void>;
  hashFile: (file: File) => Promise<{ sha256: string; contentMd5: string }>;
  store: DurableUploadStore;
  createOrResume: (
    input: DurableUploadInput,
    hashes: { sha256: string; contentMd5: string },
    storedSessionId: string | null,
  ) => Promise<UploadSessionView>;
  authorizePart: (
    partNumber: number,
    input: {
      sessionId: string;
      byteSize: number;
      checksumSha256: string;
      signal?: AbortSignal;
    },
  ) => Promise<{ part_number: number; upload: PresignedUpload }>;
  transfer: (request: UploadTransferRequest) => Promise<UploadTransferResult>;
  complete: (
    sessionId: string,
    parts: Array<{
      part_number: number;
      byte_size: number;
      checksum_sha256: string;
      etag: string;
    }>,
    signal?: AbortSignal,
  ) => Promise<ConfirmedDurableFile>;
  nasFallback: (
    sessionId: string,
    file: File,
    signal?: AbortSignal,
  ) => Promise<ConfirmedDurableFile>;
  cancel: (sessionId: string) => Promise<void>;
  wait: (delayMs: number, signal?: AbortSignal) => Promise<void>;
  partChecksum: (blob: Blob, partNumber: number) => Promise<string>;
};

class DirectUploadHttpError extends Error {
  readonly status: number;
  readonly retryAfterMs: number | null;

  constructor(
    message: string,
    status: number,
    retryAfterMs: number | null,
  ) {
    super(message);
    this.status = status;
    this.retryAfterMs = retryAfterMs;
  }
}

export function uploadDurableFile(
  input: DurableUploadInput,
  dependencies?: DurableFileUploadDependencies,
): Promise<ConfirmedDurableFile> {
  const queuedAt = performance.now();
  input.onPhase?.("queued");
  return durableUploadQueue.run(() => performDurableFileUpload(input, dependencies, queuedAt));
}

async function performDurableFileUpload(
  input: DurableUploadInput,
  dependencies?: DurableFileUploadDependencies,
  queuedAt = performance.now(),
): Promise<ConfirmedDurableFile> {
  const base = dependencies ?? createDefaultDependencies(input.apiBaseUrl);
  const report: UploadTimingReport = {
    byte_size: input.file.size, upload_kind: input.uploadKind, result: "failure",
    cancelled: false, first_replica: null, transfer_attempts: 0, total_ms: 0,
    stages_ms: { queue: performance.now() - queuedAt, wait_for_save: Number.isFinite(input.waitForSaveMs) ? Math.max(0, input.waitForSaveMs!) : 0 },
  };
  const timed = async <T>(stage: string, operation: () => Promise<T>): Promise<T> => {
    const start = performance.now();
    try { return await operation(); }
    finally { report.stages_ms[stage] = (report.stages_ms[stage] ?? 0) + performance.now() - start; }
  };
  const measured: DurableFileUploadDependencies = {
    ...base,
    hashFile: (...args) => timed("hash", () => base.hashFile(...args)),
    createOrResume: (...args) => timed("session", () => base.createOrResume(...args)),
    authorizePart: (...args) => timed("part_authorization", () => base.authorizePart(...args)),
    transfer: (...args) => {
      report.transfer_attempts += 1;
      return timed("transfer", () => base.transfer(...args));
    },
    complete: (...args) => timed("confirmation", () => input.withOwnerMutation
      ? input.withOwnerMutation(() => base.complete(...args)) : base.complete(...args)),
    nasFallback: (...args) => {
      input.onPhase?.("recovering");
      return timed("nas", () => input.withOwnerMutation
        ? input.withOwnerMutation(() => base.nasFallback(...args)) : base.nasFallback(...args));
    },
    wait: (...args) => timed("retry_wait", () => base.wait(...args)),
    partChecksum: (...args) => timed("part_hash", () => base.partChecksum(...args)),
  };
  try {
    const result = await runDurableFileUpload(input, measured);
    report.result = "success";
    report.first_replica = result.first_replica;
    return result;
  } finally {
    report.total_ms = performance.now() - queuedAt + report.stages_ms.wait_for_save;
    report.cancelled = input.signal?.aborted ?? false;
    for (const stage of Object.keys(report.stages_ms)) {
      report.stages_ms[stage] = Math.round(report.stages_ms[stage]);
    }
    report.total_ms = Math.round(report.total_ms);
    // Diagnostics must never hold the upload or turn a successful write into failure.
    try { void Promise.resolve(base.reportTiming?.(report)).catch(() => undefined); }
    catch { /* Reporting is best effort. */ }
  }
}

async function runDurableFileUpload(
  input: DurableUploadInput,
  resolvedDependencies: DurableFileUploadDependencies,
): Promise<ConfirmedDurableFile> {
  input.signal?.throwIfAborted();
  input.onPhase?.("hashing");
  const hashes = await resolvedDependencies.hashFile(input.file);
  const storeKey = durableUploadSessionKey({
    actorId: input.actorId,
    ownerType: input.owner.objectType,
    ownerId: input.owner.objectId,
    ownerRole: input.owner.role,
    fileName: input.file.name,
    byteSize: input.file.size,
    lastModified: input.file.lastModified,
    sha256: hashes.sha256,
  });
  const stored = await resolvedDependencies.store.get(storeKey);
  let session: UploadSessionView | null = null;
  try {
    input.signal?.throwIfAborted();
    input.onPhase?.("authorizing");
    session = await resolvedDependencies.createOrResume(input, hashes, stored?.sessionId ?? null);
    await resolvedDependencies.store.put(storeKey, {
      sessionId: session.session_id,
      versionId: session.version_id,
      updatedAt: new Date().toISOString(),
      completedParts: stored?.sessionId === session.session_id ? stored.completedParts : [],
    });

    let result: ConfirmedDurableFile;
    if (session.state === "confirmed" || session.r2_object_verified) {
      input.onPhase?.("confirming");
      result = await resolvedDependencies.complete(session.session_id, [], input.signal);
    } else if (session.target_replica === "nas" || session.transfer_kind === "nas_proxy") {
      result = await resolvedDependencies.nasFallback(session.session_id, input.file, input.signal);
    } else {
      try {
        result = session.transfer_kind === "multipart"
          ? await uploadMultipart(input, session, storeKey, stored?.completedParts ?? [], resolvedDependencies)
          : await uploadSingle(input, session, resolvedDependencies);
      } catch (error) {
        if (input.signal?.aborted || isAbortError(error)) {
          throw error;
        }
        result = await resolvedDependencies.nasFallback(session.session_id, input.file, input.signal);
      }
    }
    await resolvedDependencies.store.delete(storeKey);
    input.onProgress?.(1);
    input.onPhase?.("completed");
    return result;
  } catch (error) {
    if (input.signal?.aborted || isAbortError(error)) {
      if (session) {
        await resolvedDependencies.cancel(session.session_id).catch(() => undefined);
      }
      await resolvedDependencies.store.delete(storeKey);
    }
    throw error;
  }
}

async function uploadSingle(
  input: DurableUploadInput,
  session: UploadSessionView,
  dependencies: DurableFileUploadDependencies,
): Promise<ConfirmedDurableFile> {
  if (!session.upload) {
    throw new Error("single upload authorization is missing");
  }
  await retryDirectTransfer(async () => {
    await waitUntilOnline(input.signal);
    input.onPhase?.("transferring");
    return dependencies.transfer({
      upload: session.upload as PresignedUpload,
      body: input.file,
      credentials: "omit",
      signal: input.signal,
      onProgress: input.onProgress,
    });
  }, dependencies, input.signal);
  input.onPhase?.("confirming");
  return dependencies.complete(session.session_id, [], input.signal);
}

async function uploadMultipart(
  input: DurableUploadInput,
  session: UploadSessionView,
  storeKey: string,
  previouslyCompleted: DurableUploadCompletedPart[],
  dependencies: DurableFileUploadDependencies,
): Promise<ConfirmedDurableFile> {
  const completed = new Map(previouslyCompleted.map((part) => [part.partNumber, part]));
  let offset = 0;
  for (const part of session.parts) {
    const partStart = offset;
    const blob = input.file.slice(partStart, partStart + part.byte_size);
    offset += part.byte_size;
    const checksumSha256 = await dependencies.partChecksum(blob, part.part_number);
    const existing = completed.get(part.part_number);
    if (existing?.checksumSha256 === checksumSha256) {
      continue;
    }
    const transferred = await retryDirectTransfer(async () => {
      await waitUntilOnline(input.signal);
      input.onPhase?.("authorizing");
      const authorization = await dependencies.authorizePart(
        part.part_number,
        {
          sessionId: session.session_id,
          byteSize: part.byte_size,
          checksumSha256,
          signal: input.signal,
        },
      );
      input.onPhase?.("transferring");
      return dependencies.transfer({
        upload: authorization.upload,
        body: blob,
        credentials: "omit",
        signal: input.signal,
        partNumber: part.part_number,
        onProgress: (partProgress) => input.onProgress?.(
          Math.min(0.99, (partStart + part.byte_size * partProgress) / input.file.size),
        ),
      });
    }, dependencies, input.signal);
    completed.set(part.part_number, {
      partNumber: part.part_number,
      etag: transferred.etag,
      checksumSha256,
    });
    await dependencies.store.put(storeKey, {
      sessionId: session.session_id,
      versionId: session.version_id,
      updatedAt: new Date().toISOString(),
      completedParts: [...completed.values()].sort((left, right) => left.partNumber - right.partNumber),
    });
    input.onProgress?.(Math.min(0.99, offset / input.file.size));
  }
  const parts = session.parts.map((part) => {
    const value = completed.get(part.part_number);
    if (!value) {
      throw new Error(`multipart part ${part.part_number} is incomplete`);
    }
    return {
      part_number: part.part_number,
      byte_size: part.byte_size,
      checksum_sha256: value.checksumSha256,
      etag: value.etag,
    };
  });
  input.onPhase?.("confirming");
  return dependencies.complete(session.session_id, parts, input.signal);
}

async function retryDirectTransfer<T>(
  operation: () => Promise<T>,
  dependencies: DurableFileUploadDependencies,
  signal?: AbortSignal,
): Promise<T> {
  let lastError: unknown;
  for (let attempt = 0; attempt <= DIRECT_UPLOAD_RETRY_DELAYS_MS.length; attempt += 1) {
    signal?.throwIfAborted();
    try {
      return await operation();
    } catch (error) {
      if (isAbortError(error) || !isRetryable(error) || attempt === DIRECT_UPLOAD_RETRY_DELAYS_MS.length) {
        throw error;
      }
      lastError = error;
      const retryAfterMs = error instanceof DirectUploadHttpError ? error.retryAfterMs : null;
      await dependencies.wait(
        Math.max(DIRECT_UPLOAD_RETRY_DELAYS_MS[attempt], retryAfterMs ?? 0),
        signal,
      );
    }
  }
  throw lastError instanceof Error ? lastError : new Error("direct upload failed");
}

function isRetryable(error: unknown): boolean {
  if (error instanceof TypeError) {
    return true;
  }
  return error instanceof DirectUploadHttpError
    && (error.status === 408 || error.status === 425 || error.status === 429 || error.status >= 500);
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

async function hashFileInWorker(file: File): Promise<{ sha256: string; contentMd5: string }> {
  if (typeof Worker === "undefined") {
    const { hashFileIncrementally } = await import("../workers/fileHash.worker.ts");
    return hashFileIncrementally(file);
  }
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL("../workers/fileHash.worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (event: MessageEvent<{
      ok: boolean;
      hashes?: { sha256: string; contentMd5: string };
      error?: string;
    }>) => {
      worker.terminate();
      if (event.data.ok && event.data.hashes) {
        resolve(event.data.hashes);
      } else {
        reject(new Error(event.data.error ?? "file hashing failed"));
      }
    };
    worker.onerror = (event) => {
      worker.terminate();
      reject(new Error(event.message || "file hashing failed"));
    };
    worker.postMessage({ file });
  });
}

async function createOrResumeSession(
  input: DurableUploadInput,
  hashes: { sha256: string; contentMd5: string },
  storedSessionId: string | null,
): Promise<UploadSessionView> {
  const base = input.apiBaseUrl.replace(/\/$/, "");
  if (storedSessionId) {
    const response = await apiRequest(`${base}/files/upload-sessions/${encodeURIComponent(storedSessionId)}`, {
      signal: input.signal,
    });
    if (response.ok) {
      return response.json() as Promise<UploadSessionView>;
    }
    if (![404, 410].includes(response.status)) {
      throw await responseError(response, "cannot resume upload session");
    }
  }
  const response = await apiRequest(`${base}/files/upload-sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      upload_kind: input.uploadKind,
      owner: {
        object_type: input.owner.objectType,
        object_id: input.owner.objectId,
        role: input.owner.role,
        link_key: input.owner.linkKey,
        link_kind: input.owner.linkKind ?? "current",
      },
      file_name: input.file.name,
      content_type: input.file.type || "application/octet-stream",
      byte_size: input.file.size,
      sha256: hashes.sha256,
      content_md5: hashes.contentMd5,
      client_upload_id: input.clientUploadId,
    }),
    signal: input.signal,
  });
  if (!response.ok) {
    throw await responseError(response, "cannot create upload session");
  }
  return response.json() as Promise<UploadSessionView>;
}

async function authorizePart(
  apiBaseUrl: string,
  sessionId: string,
  partNumber: number,
  byteSize: number,
  checksumSha256: string,
  signal?: AbortSignal,
): Promise<{ part_number: number; upload: PresignedUpload }> {
  const response = await apiRequest(
    `${apiBaseUrl.replace(/\/$/, "")}/files/upload-sessions/${encodeURIComponent(sessionId)}/parts/${partNumber}/authorize`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ byte_size: byteSize, checksum_sha256: checksumSha256 }),
      signal,
    },
  );
  if (!response.ok) {
    throw await responseError(response, "cannot authorize upload part");
  }
  return response.json() as Promise<{ part_number: number; upload: PresignedUpload }>;
}

export async function transfer(request: UploadTransferRequest): Promise<UploadTransferResult> {
  request.signal?.throwIfAborted();
  if (typeof XMLHttpRequest !== "undefined") {
    return transferWithXhr(request);
  }
  const response = await fetch(request.upload.url, {
    method: request.upload.method,
    headers: request.upload.headers,
    body: request.body,
    credentials: request.credentials,
    signal: request.signal,
  });
  if (!response.ok) {
    throw new DirectUploadHttpError(
      `direct upload failed with ${response.status}`,
      response.status,
      parseRetryAfter(response.headers.get("Retry-After")),
    );
  }
  return { etag: response.headers.get("ETag")?.replaceAll('"', "") ?? "" };
}

function transferWithXhr(request: UploadTransferRequest): Promise<UploadTransferResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let settled = false;
    let loadedBytes = 0;
    let awaitingResponse = false;
    let watchdog: ReturnType<typeof setTimeout> | undefined;
    const cleanup = () => {
      clearTimeout(watchdog);
      request.signal?.removeEventListener("abort", abort);
    };
    const fail = (error: unknown, abortRequest = false) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(error);
      if (abortRequest) xhr.abort();
    };
    const abort = () => fail(
      request.signal?.reason ?? new DOMException("Upload cancelled", "AbortError"), true,
    );
    const armWatchdog = (response = false) => {
      clearTimeout(watchdog);
      watchdog = setTimeout(() => fail(new UploadStalledError(
        response ? "direct upload storage response stalled" : "direct upload made no progress",
      ), true), response ? DIRECT_UPLOAD_RESPONSE_TIMEOUT_MS : DIRECT_UPLOAD_IDLE_TIMEOUT_MS);
    };
    xhr.open(request.upload.method, request.upload.url, true);
    xhr.withCredentials = false;
    for (const [name, value] of Object.entries(request.upload.headers)) {
      xhr.setRequestHeader(name, value);
    }
    xhr.upload.onprogress = (event) => {
      if (settled) return;
      if (event.loaded > loadedBytes) {
        loadedBytes = event.loaded;
        awaitingResponse = event.lengthComputable && event.loaded >= event.total;
        armWatchdog(awaitingResponse);
      }
      if (event.lengthComputable && event.total > 0) {
        request.onProgress?.(Math.min(1, event.loaded / event.total));
      }
    };
    xhr.upload.onload = () => {
      if (!settled && !awaitingResponse) {
        awaitingResponse = true;
        armWatchdog(true);
      }
    };
    xhr.onload = () => {
      if (settled) return;
      if (xhr.status >= 200 && xhr.status < 300) {
        settled = true;
        cleanup();
        request.onProgress?.(1);
        resolve({ etag: (xhr.getResponseHeader("ETag") ?? "").replaceAll('"', "") });
        return;
      }
      fail(new DirectUploadHttpError(
        `direct upload failed with ${xhr.status}`,
        xhr.status,
        parseRetryAfter(xhr.getResponseHeader("Retry-After")),
      ));
    };
    xhr.onerror = () => {
      fail(new TypeError("direct upload network failure"));
    };
    xhr.ontimeout = () => {
      fail(new TypeError("direct upload timed out"));
    };
    xhr.onabort = () => {
      fail(request.signal?.reason ?? new DOMException("Upload cancelled", "AbortError"));
    };
    request.signal?.addEventListener("abort", abort, { once: true });
    if (request.signal?.aborted) {
      abort();
      return;
    }
    armWatchdog();
    try { xhr.send(request.body); }
    catch (error) { fail(error); }
  });
}

async function completeUpload(
  apiBaseUrl: string,
  sessionId: string,
  parts: Array<{
    part_number: number;
    byte_size: number;
    checksum_sha256: string;
    etag: string;
  }>,
  signal?: AbortSignal,
): Promise<ConfirmedDurableFile> {
  const response = await apiRequest(
    `${apiBaseUrl.replace(/\/$/, "")}/files/upload-sessions/${encodeURIComponent(sessionId)}/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ parts }),
      signal,
    },
  );
  if (!response.ok) {
    throw await responseError(response, "cannot confirm upload");
  }
  return response.json() as Promise<ConfirmedDurableFile>;
}

async function uploadNasFallback(
  apiBaseUrl: string,
  sessionId: string,
  file: File,
  signal?: AbortSignal,
): Promise<ConfirmedDurableFile> {
  const form = new FormData();
  form.append("file", file, file.name);
  const response = await apiRequest(
    `${apiBaseUrl.replace(/\/$/, "")}/files/upload-sessions/${encodeURIComponent(sessionId)}/nas-fallback`,
    { method: "POST", body: form, signal },
  );
  if (!response.ok) {
    throw await responseError(response, "cannot upload through NAS fallback");
  }
  return response.json() as Promise<ConfirmedDurableFile>;
}

async function cancelUpload(apiBaseUrl: string, sessionId: string): Promise<void> {
  await apiRequest(
    `${apiBaseUrl.replace(/\/$/, "")}/files/upload-sessions/${encodeURIComponent(sessionId)}/cancel`,
    { method: "POST" },
  );
}

async function responseError(response: Response, fallback: string): Promise<Error> {
  let detail = fallback;
  try {
    const payload = await response.json() as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      detail = payload.detail;
    }
  } catch {
    // Keep the stable local message when the response body is not JSON.
  }
  return new DirectUploadHttpError(detail, response.status, parseRetryAfter(response.headers.get("Retry-After")));
}

function parseRetryAfter(value: string | null): number | null {
  if (!value) {
    return null;
  }
  const seconds = Number(value);
  if (Number.isFinite(seconds) && seconds >= 0) {
    return seconds * 1_000;
  }
  const timestamp = Date.parse(value);
  return Number.isNaN(timestamp) ? null : Math.max(0, timestamp - Date.now());
}

function defaultWait(delayMs: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal?.reason ?? new DOMException("Upload cancelled", "AbortError"));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, delayMs);
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function waitUntilOnline(signal?: AbortSignal): Promise<void> {
  if (typeof navigator === "undefined" || navigator.onLine !== false) {
    return Promise.resolve();
  }
  return new Promise((resolve, reject) => {
    const onOnline = () => {
      cleanup();
      resolve();
    };
    const onAbort = () => {
      cleanup();
      reject(signal?.reason ?? new DOMException("Upload cancelled", "AbortError"));
    };
    const cleanup = () => {
      globalThis.removeEventListener("online", onOnline);
      signal?.removeEventListener("abort", onAbort);
    };
    globalThis.addEventListener("online", onOnline, { once: true });
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function partChecksum(blob: Blob): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  let binary = "";
  for (const byte of new Uint8Array(digest)) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary);
}

function createDefaultDependencies(apiBaseUrl: string): DurableFileUploadDependencies {
  return {
    reportTiming: async (report) => {
      await apiRequest(`${apiBaseUrl.replace(/\/$/, "")}/platform/operation-events`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "file.upload.timing", object_type: "file_transfer",
          result: report.result, title: "文件上传分段耗时", metadata: report,
        }),
      });
    },
    hashFile: hashFileInWorker,
    store: durableUploadStore,
    createOrResume: (input, hashes, storedSessionId) => createOrResumeSession(input, hashes, storedSessionId),
    authorizePart: (partNumber, input) => authorizePart(
      apiBaseUrl,
      input.sessionId,
      partNumber,
      input.byteSize,
      input.checksumSha256,
      input.signal,
    ),
    transfer,
    complete: (...args) => completeUpload(apiBaseUrl, ...args),
    nasFallback: (...args) => uploadNasFallback(apiBaseUrl, ...args),
    cancel: (sessionId) => cancelUpload(apiBaseUrl, sessionId),
    wait: defaultWait,
    partChecksum,
  };
}
