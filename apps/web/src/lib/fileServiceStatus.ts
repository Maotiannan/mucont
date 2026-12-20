import { apiRequest } from "./apiRequest.ts";
import { resolveApiBaseUrl } from "./apiBase.ts";


export const STATUS_RETRY_DELAYS_MS = [1_000, 3_000] as const;

export type ApiConnectivity = "checking" | "online" | "unstable";
export type ReplicaState = "checking" | "healthy" | "unavailable" | "disabled";

export type ReplicaStatus = {
  state: ReplicaState;
  reason_code: string;
  checked_at: string | null;
  last_success_at: string | null;
};

export type FileServiceStatusSnapshot = {
  nas: ReplicaStatus;
  r2: ReplicaStatus;
  file_service: {
    reads_available: boolean;
    mutations_available: boolean;
    database_mutations_available: boolean;
    maintenance: boolean;
    reason_code: string;
    summary: string;
    active_mutation_count: number;
  };
  sync: {
    state?: "fresh" | "stale" | "unavailable";
    checked_at?: string | null;
    reason_code?: string;
    pending_jobs: number | null;
    failed_jobs: number | null;
    oldest_pending_at: string | null;
  };
  backup: {
    latest: Record<string, unknown> | null;
    stale_hours: number;
  };
};

export type FileServiceCapabilitiesSnapshot = Omit<FileServiceStatusSnapshot, "sync">;

export type FileServiceClientState = {
  apiConnectivity: ApiConnectivity;
  hasReliableStatus: boolean;
  nas: ReplicaStatus;
  r2: ReplicaStatus;
  fileService: {
    readsAvailable: boolean;
    mutationsAvailable: boolean;
    databaseMutationsAvailable: boolean;
    maintenance: boolean;
    reasonCode: string;
    summary: string;
    activeMutationCount: number;
  };
  sync: FileServiceStatusSnapshot["sync"];
  backup: FileServiceStatusSnapshot["backup"];
};

export type FileServiceStatusResult =
  | { kind: "status"; snapshot: FileServiceCapabilitiesSnapshot | FileServiceStatusSnapshot }
  | { kind: "connectivity_error" };

export type FileServiceDisplayMode = "healthy" | "read_only" | "recovering";

type RetryInput = {
  request: () => Promise<FileServiceCapabilitiesSnapshot | FileServiceStatusSnapshot>;
  signal?: AbortSignal;
  sleep?: (delayMs: number) => Promise<void>;
};

type StatusRequestInput = {
  apiBaseUrl?: string | null;
  method?: "GET" | "POST";
  signal?: AbortSignal;
  timeoutMs?: number;
};

const CHECKING_REPLICA: ReplicaStatus = {
  state: "checking",
  reason_code: "not_checked",
  checked_at: null,
  last_success_at: null,
};

export function initialFileServiceState(): FileServiceClientState {
  return {
    apiConnectivity: "checking",
    hasReliableStatus: false,
    nas: { ...CHECKING_REPLICA },
    r2: { ...CHECKING_REPLICA },
    fileService: {
      readsAvailable: false,
      mutationsAvailable: false,
      databaseMutationsAvailable: false,
      maintenance: false,
      reasonCode: "not_checked",
      summary: "正在检查文件服务状态。",
      activeMutationCount: 0,
    },
    sync: {
      state: "unavailable",
      checked_at: null,
      reason_code: "not_checked",
      pending_jobs: null,
      failed_jobs: null,
      oldest_pending_at: null,
    },
    backup: {
      latest: null,
      stale_hours: 36,
    },
  };
}

export function reduceStatusResult(
  previous: FileServiceClientState,
  result: FileServiceStatusResult,
): FileServiceClientState {
  if (result.kind === "connectivity_error") {
    return {
      ...previous,
      apiConnectivity: "unstable",
    };
  }
  const { snapshot } = result;
  return {
    apiConnectivity: "online",
    hasReliableStatus: true,
    nas: { ...snapshot.nas },
    r2: { ...snapshot.r2 },
    fileService: {
      readsAvailable: snapshot.file_service.reads_available,
      mutationsAvailable: snapshot.file_service.mutations_available,
      databaseMutationsAvailable: snapshot.file_service.database_mutations_available,
      maintenance: snapshot.file_service.maintenance,
      reasonCode: snapshot.file_service.reason_code,
      summary: snapshot.file_service.summary,
      activeMutationCount: snapshot.file_service.active_mutation_count,
    },
    sync: "sync" in snapshot ? { ...snapshot.sync } : previous.sync,
    backup: { ...snapshot.backup },
  };
}

export function fileServiceDisplayMode(
  state: FileServiceClientState,
): FileServiceDisplayMode {
  if (
    state.apiConnectivity !== "online"
    || !state.hasReliableStatus
    || state.fileService.maintenance
    || state.fileService.reasonCode === "replica_checking"
  ) {
    return "recovering";
  }
  if (state.fileService.readsAvailable && state.fileService.mutationsAvailable) {
    return "healthy";
  }
  return "read_only";
}

export async function requestFileServiceStatusWithRetries(
  input: RetryInput,
): Promise<FileServiceStatusResult> {
  const sleep = input.sleep ?? defaultSleep;
  for (let attempt = 0; attempt <= STATUS_RETRY_DELAYS_MS.length; attempt += 1) {
    try {
      return { kind: "status", snapshot: await input.request() };
    } catch {
      if (input.signal?.aborted || attempt === STATUS_RETRY_DELAYS_MS.length) {
        return { kind: "connectivity_error" };
      }
      await sleep(STATUS_RETRY_DELAYS_MS[attempt]);
    }
  }
  return { kind: "connectivity_error" };
}

export function fileServiceStatusEndpoint(apiBaseUrl?: string | null): string {
  return `${resolveApiBaseUrl(apiBaseUrl ?? process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL)}/platform/storage/status`;
}

export function fileServiceRecheckEndpoint(apiBaseUrl?: string | null): string {
  return `${resolveApiBaseUrl(apiBaseUrl ?? process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL)}/platform/storage/recheck`;
}

export function fileServiceCapabilitiesEndpoint(apiBaseUrl?: string | null): string {
  return `${resolveApiBaseUrl(apiBaseUrl ?? process.env.NEXT_PUBLIC_MU_CONTRACT_API_BASE_URL)}/platform/storage/capabilities`;
}

export async function fetchFileServiceCapabilitiesSnapshot(
  input: StatusRequestInput = {},
): Promise<FileServiceCapabilitiesSnapshot> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), input.timeoutMs ?? 5_000);
  const abortFromCaller = () => controller.abort();
  input.signal?.addEventListener("abort", abortFromCaller, { once: true });
  if (input.signal?.aborted) controller.abort();
  try {
    const response = await apiRequest(fileServiceCapabilitiesEndpoint(input.apiBaseUrl), {
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`file capability request failed with ${response.status}`);
    return parseFileServiceCapabilitiesSnapshot(await response.json());
  } finally {
    clearTimeout(timeoutId);
    input.signal?.removeEventListener("abort", abortFromCaller);
  }
}

export async function fetchFileServiceStatusSnapshot(
  input: StatusRequestInput = {},
): Promise<FileServiceStatusSnapshot> {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), input.timeoutMs ?? (input.method === "POST" ? 20_000 : 12_000));
  const abortFromCaller = () => controller.abort();
  input.signal?.addEventListener("abort", abortFromCaller, { once: true });
  if (input.signal?.aborted) controller.abort();
  try {
    const endpoint = input.method === "POST"
      ? fileServiceRecheckEndpoint(input.apiBaseUrl)
      : fileServiceStatusEndpoint(input.apiBaseUrl);
    const response = await apiRequest(endpoint, {
      method: input.method ?? "GET",
      signal: controller.signal,
    });
    if (!response.ok) {
      throw new Error(`file service status request failed with ${response.status}`);
    }
    return parseFileServiceStatusSnapshot(await response.json());
  } finally {
    clearTimeout(timeoutId);
    input.signal?.removeEventListener("abort", abortFromCaller);
  }
}

export function parseFileServiceCapabilitiesSnapshot(value: unknown): FileServiceCapabilitiesSnapshot {
  if (!isRecord(value) || !isReplica(value.nas) || !isReplica(value.r2)
      || !isRecord(value.file_service) || !isRecord(value.backup)) {
    throw new Error("文件服务状态响应格式错误");
  }
  const service = value.file_service;
  if (typeof service.reads_available !== "boolean" || typeof service.mutations_available !== "boolean"
      || typeof service.database_mutations_available !== "boolean" || typeof service.maintenance !== "boolean"
      || typeof service.reason_code !== "string" || typeof service.summary !== "string"
      || !isFiniteNumber(service.active_mutation_count) || !isFiniteNumber(value.backup.stale_hours)
      || (value.backup.latest !== null && !isRecord(value.backup.latest))) {
    throw new Error("文件服务状态响应格式错误");
  }
  return {
    nas: normalizeReplica(value.nas), r2: normalizeReplica(value.r2),
    file_service: {
      reads_available: service.reads_available, mutations_available: service.mutations_available,
      database_mutations_available: service.database_mutations_available, maintenance: service.maintenance,
      reason_code: service.reason_code, summary: service.summary, active_mutation_count: service.active_mutation_count,
    },
    backup: { latest: value.backup.latest, stale_hours: value.backup.stale_hours },
  };
}

export function parseFileServiceStatusSnapshot(value: unknown): FileServiceStatusSnapshot {
  const capabilities = parseFileServiceCapabilitiesSnapshot(value);
  if (!isRecord(value) || !isRecord(value.sync)) throw new Error("文件服务状态响应格式错误");
  const sync = value.sync;
  const unavailable = sync.state === "unavailable";
  if ((!isFiniteNumber(sync.pending_jobs) && !(unavailable && sync.pending_jobs === null))
      || (!isFiniteNumber(sync.failed_jobs) && !(unavailable && sync.failed_jobs === null))
      || (sync.state !== undefined && !["fresh", "stale", "unavailable"].includes(String(sync.state)))
      || (sync.checked_at !== undefined && !isNullableString(sync.checked_at))) {
    throw new Error("文件服务状态响应格式错误");
  }
  return { ...capabilities, sync: {
    pending_jobs: sync.pending_jobs as number | null,
    failed_jobs: sync.failed_jobs as number | null,
    oldest_pending_at: nullableString(sync.oldest_pending_at),
    ...(sync.state === undefined ? {} : {
      state: sync.state as "fresh" | "stale" | "unavailable",
      checked_at: nullableString(sync.checked_at),
      reason_code: typeof sync.reason_code === "string" ? sync.reason_code : "unknown",
    }),
  } };
}

function isReplica(value: unknown): value is Record<string, unknown> {
  if (!isRecord(value)) {
    return false;
  }
  return (
    ["checking", "healthy", "unavailable", "disabled"].includes(String(value.state))
    && typeof value.reason_code === "string"
    && isNullableString(value.checked_at)
    && isNullableString(value.last_success_at)
  );
}

function normalizeReplica(value: Record<string, unknown>): ReplicaStatus {
  return {
    state: value.state as ReplicaState,
    reason_code: value.reason_code as string,
    checked_at: nullableString(value.checked_at),
    last_success_at: nullableString(value.last_success_at),
  };
}

function defaultSleep(delayMs: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, delayMs));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNullableString(value: unknown): boolean {
  return value === null || typeof value === "string";
}

function nullableString(value: unknown): string | null {
  if (value === null) {
    return null;
  }
  if (typeof value !== "string") {
    throw new Error("文件服务状态响应格式错误");
  }
  return value;
}
