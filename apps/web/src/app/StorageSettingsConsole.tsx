"use client";

import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";

import { useRuntimeStorage } from "@/components/page";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import { fetchFileServiceStatusSnapshot, fileServiceDisplayMode, type FileServiceStatusSnapshot } from "@/lib/fileServiceStatus";
import {
  runtimeStorageBackupView,
  type RuntimeStorageBackupStatus,
} from "@/lib/runtimeStorage";
import { DeletedFilesPanel } from "./DeletedFilesPanel";

export function StorageSettingsConsole({ apiBaseUrl }: { apiBaseUrl: string }) {
  const { status, recheck } = useRuntimeStorage();
  const [checking, setChecking] = useState(false);
  const [statistics, setStatistics] = useState<FileServiceStatusSnapshot["sync"] | null>(null);
  const [statisticsError, setStatisticsError] = useState(false);
  const loadStatistics = useCallback(async (signal?: AbortSignal) => {
    try {
      const snapshot = await fetchFileServiceStatusSnapshot({ apiBaseUrl, signal });
      if (!signal?.aborted) { setStatistics(snapshot.sync); setStatisticsError(false); }
    } catch {
      if (!signal?.aborted) setStatisticsError(true);
    }
  }, [apiBaseUrl]);
  useEffect(() => {
    const controller = new AbortController();
    void loadStatistics(controller.signal);
    return () => controller.abort();
  }, [loadStatistics]);
  const backup = runtimeStorageBackupView(
    status.backup.latest as RuntimeStorageBackupStatus | null,
    status.backup.stale_hours,
  );

  async function handleRecheck() {
    if (checking) {
      return;
    }
    setChecking(true);
    try {
      await recheck();
      await loadStatistics();
    } finally {
      setChecking(false);
    }
  }

  return (
    <section className="businessPanel storageSettingsPanel">
      <header className="storageSettingsHeader">
        <div>
          <span className="storageSettingsEyebrow">当前状态</span>
          <strong className={`storageSettingsState storageSettingsState-${fileServiceDisplayMode(status)}`}>
            {fileServiceLabel(status)}
          </strong>
          <p>{status.fileService.summary}</p>
        </div>
        <button
          aria-label="重新检查存储"
          className="iconButton storageSettingsRefresh"
          disabled={checking}
          title="重新检查存储"
          type="button"
          onClick={() => void handleRecheck()}
        >
          <RefreshCw aria-hidden="true" className={checking ? "storageSettingsRefreshSpinning" : ""} size={17} />
        </button>
      </header>

      <dl className="storageSettingsFacts">
        <div>
          <dt>NAS</dt>
          <dd>{replicaLabel(status.nas.state)}</dd>
        </div>
        <div>
          <dt>R2 云端</dt>
          <dd>{replicaLabel(status.r2.state)}</dd>
        </div>
        <div>
          <dt>NAS 最近成功探测</dt>
          <dd>{formatBusinessDateTime(status.nas.last_success_at)}</dd>
        </div>
        <div>
          <dt>待同步文件</dt>
          <dd>{statistics?.pending_jobs ?? "暂不可用"}
            {statistics?.state === "stale" || statisticsError ? "（上次统计）" : ""}
          </dd>
        </div>
        <div>
          <dt>最近 R2 备份</dt>
          <dd>{formatBusinessDateTime(backup.completedAt)}</dd>
        </div>
        <div>
          <dt>最近完整性检查</dt>
          <dd>{formatBusinessDateTime(backup.latestCheckAt)}</dd>
        </div>
        <div>
          <dt>最近恢复演练</dt>
          <dd>{formatBusinessDateTime(backup.latestRestoreAt)}</dd>
        </div>
      </dl>

      {statisticsError || statistics?.state === "unavailable" || statistics?.state === "stale" ? (
        <p className="storageSettingsWarning" role="status">同步统计暂不可用，文件操作许可独立判断。
          {statistics?.checked_at ? ` 上次统计：${formatBusinessDateTime(statistics.checked_at)}` : ""}
        </p>
      ) : null}
      {backup.stale ? (
        <p className="storageSettingsWarning" role="alert">
          最近一次成功备份已超过 {backup.staleHours} 小时或尚无成功记录，请检查备份任务。
        </p>
      ) : null}
      {backup.error ? (
        <p className="storageSettingsError" role="alert">最近备份或维护错误：{backup.error}</p>
      ) : null}
      {backup.snapshotId ? (
        <p className="storageSettingsSnapshot">最近快照：{backup.snapshotId}</p>
      ) : null}
      <DeletedFilesPanel apiBaseUrl={apiBaseUrl} />
    </section>
  );
}

function fileServiceLabel(status: ReturnType<typeof useRuntimeStorage>["status"]): string {
  if (status.apiConnectivity === "unstable") {
    return "服务器连接不稳定";
  }
  if (status.fileService.maintenance) {
    return "维护中";
  }
  if (status.fileService.readsAvailable && status.fileService.mutationsAvailable) {
    return "运行正常";
  }
  return "文件服务受限";
}

function replicaLabel(state: "checking" | "healthy" | "unavailable" | "disabled"): string {
  if (state === "healthy") return "正常";
  if (state === "unavailable") return "暂不可用";
  if (state === "disabled") return "未启用";
  return "检查中";
}
