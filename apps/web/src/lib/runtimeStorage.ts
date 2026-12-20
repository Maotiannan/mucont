import type { FileServiceClientState } from "./fileServiceStatus.ts";


export type RuntimeStorageBackupStatus = {
  schema?: string;
  status?: string;
  error?: string;
  error_code?: string;
  last_success?: RuntimeStorageBackupRecord;
  last_attempt?: RuntimeStorageBackupRecord;
  last_check?: RuntimeStorageBackupRecord;
  last_restore_rehearsal?: RuntimeStorageBackupRecord;
  last_retention?: RuntimeStorageBackupRecord;
};

type RuntimeStorageBackupRecord = {
  status?: string;
  completed_at?: string;
  checked_at?: string;
  snapshot_id?: string;
  error?: string;
  error_code?: string;
};

export type RuntimeStorageBackupView = {
  completedAt: string | null;
  snapshotId: string | null;
  latestCheckAt: string | null;
  latestRestoreAt: string | null;
  error: string | null;
  stale: boolean;
  staleHours: number;
};

export type RuntimeStorageRequestCoordinator = {
  generation: number;
  controller: AbortController | null;
  cancel: () => void;
  sharedRequest: Promise<unknown> | null;
};

export type RuntimeStorageReplicaTransition = "r2_failed" | "r2_recovered" | null;

export function runtimeStorageFilesRecovered(previous: boolean, current: boolean): boolean {
  return !previous && current;
}

export function runtimeStorageReplicaTransition(
  previous: FileServiceClientState | null,
  current: FileServiceClientState,
): RuntimeStorageReplicaTransition {
  if (
    !previous
    || previous.apiConnectivity !== "online"
    || current.apiConnectivity !== "online"
    || !previous.hasReliableStatus
    || !current.hasReliableStatus
  ) {
    return null;
  }
  const previousR2OnlyFailure = previous.nas.state === "healthy" && previous.r2.state === "unavailable";
  const currentR2OnlyFailure = current.nas.state === "healthy" && current.r2.state === "unavailable";
  if (previous.r2.state === "healthy" && currentR2OnlyFailure) {
    return "r2_failed";
  }
  if (previousR2OnlyFailure && current.nas.state === "healthy" && current.r2.state === "healthy") {
    return "r2_recovered";
  }
  return null;
}

export function runtimeStorageBackupView(
  latestBackup: RuntimeStorageBackupStatus | null,
  staleHours: number,
  nowMs = Date.now(),
): RuntimeStorageBackupView {
  const normalizedStaleHours = Number.isFinite(staleHours) && staleHours > 0
    ? staleHours
    : 36;
  const completedAt = optionalString(latestBackup?.last_success?.completed_at);
  const completedAtMs = completedAt ? Date.parse(completedAt) : Number.NaN;
  return {
    completedAt,
    snapshotId: optionalString(latestBackup?.last_success?.snapshot_id),
    latestCheckAt: optionalString(latestBackup?.last_check?.checked_at),
    latestRestoreAt: optionalString(
      latestBackup?.last_restore_rehearsal?.completed_at
        ?? latestBackup?.last_restore_rehearsal?.checked_at,
    ),
    error: runtimeStorageMaintenanceError(latestBackup),
    stale: !Number.isFinite(completedAtMs)
      || nowMs - completedAtMs > normalizedStaleHours * 60 * 60 * 1_000,
    staleHours: normalizedStaleHours,
  };
}

export function createRuntimeStorageRequestCoordinator(): RuntimeStorageRequestCoordinator {
  const coordinator: RuntimeStorageRequestCoordinator = {
    generation: 0,
    controller: null,
    sharedRequest: null,
    cancel: () => {
      coordinator.generation += 1;
      coordinator.controller?.abort();
      coordinator.controller = null;
      coordinator.sharedRequest = null;
    },
  };
  return coordinator;
}

/** GET events share ongoing work; an explicit POST recheck supersedes it. */
export function runCoalescedRuntimeStorageRequest<T>(
  coordinator: RuntimeStorageRequestCoordinator,
  method: "GET" | "POST",
  request: (signal: AbortSignal) => Promise<T>,
  apply: (value: T) => void,
): Promise<T> {
  if (method === "GET" && coordinator.sharedRequest) return coordinator.sharedRequest as Promise<T>;
  const pending = runLatestRuntimeStorageRequest(coordinator, request, apply);
  coordinator.sharedRequest = pending;
  const clear = () => { if (coordinator.sharedRequest === pending) coordinator.sharedRequest = null; };
  void pending.then(clear, clear);
  return pending;
}

export async function runLatestRuntimeStorageRequest<T>(
  coordinator: RuntimeStorageRequestCoordinator,
  request: (signal: AbortSignal) => Promise<T>,
  apply: (value: T) => void,
): Promise<T> {
  coordinator.controller?.abort();
  const controller = new AbortController();
  const generation = coordinator.generation + 1;
  coordinator.generation = generation;
  coordinator.controller = controller;
  try {
    const value = await request(controller.signal);
    if (coordinator.generation === generation && !controller.signal.aborted) {
      apply(value);
    }
    return value;
  } finally {
    if (coordinator.generation === generation && coordinator.controller === controller) {
      coordinator.controller = null;
    }
  }
}

function runtimeStorageMaintenanceError(
  latestBackup: RuntimeStorageBackupStatus | null,
): string | null {
  if (latestBackup?.status === "failed") {
    return optionalString(latestBackup.error) ?? optionalString(latestBackup.error_code);
  }
  const candidates: Array<{
    record: RuntimeStorageBackupRecord | undefined;
    label: string | null;
  }> = [
    { record: latestBackup?.last_attempt, label: null },
    { record: latestBackup?.last_retention, label: "保留策略失败" },
    { record: latestBackup?.last_check, label: "完整性检查失败" },
    { record: latestBackup?.last_restore_rehearsal, label: "恢复演练失败" },
  ];
  for (const { record, label } of candidates) {
    if (record?.status !== "failed") {
      continue;
    }
    const detail = optionalString(record.error) ?? optionalString(record.error_code);
    if (!label) {
      return detail;
    }
    return detail ? `${label}：${detail}` : label;
  }
  return null;
}

function optionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}
