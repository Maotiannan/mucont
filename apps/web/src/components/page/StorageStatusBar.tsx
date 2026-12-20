"use client";

import { useRuntimeStorage } from "./RuntimeStorageProvider";


export function StorageStatusBar() {
  const { status, ready } = useRuntimeStorage();
  if (!ready) {
    return null;
  }

  if (status.apiConnectivity === "unstable") {
    return (
      <StatusBar
        kind="maintenance"
        message="暂时无法取得最新状态，页面保留上一次确认的 R2/NAS 状态并正在重试。"
        title="服务器连接不稳定"
      />
    );
  }
  if (!status.hasReliableStatus) {
    return null;
  }
  if (status.fileService.maintenance) {
    return (
      <StatusBar
        kind="maintenance"
        message={status.fileService.summary}
        title="系统维护中"
      />
    );
  }
  if (status.fileService.reasonCode === "replica_checking") {
    return (
      <StatusBar
        kind="maintenance"
        message={status.fileService.summary}
        title="正在检查文件副本"
      />
    );
  }
  if (!status.fileService.readsAvailable && !status.fileService.mutationsAvailable) {
    return (
      <StatusBar
        kind="outage"
        message={status.fileService.summary}
        title="文件服务暂不可用"
      />
    );
  }
  if (status.nas.state === "unavailable" && status.r2.state === "healthy") {
    return (
      <StatusBar
        kind="maintenance"
        message={status.fileService.summary}
        title="NAS 同步已暂停"
      />
    );
  }
  return null;
}

function StatusBar({
  kind,
  message,
  title,
}: {
  kind: "maintenance" | "outage";
  message: string;
  title: string;
}) {
  const outage = kind === "outage";
  return (
    <div
      className={`storageStatusBar ${outage ? "storageStatusBarOutage" : "storageStatusBarMaintenance"}`}
      role={outage ? "alert" : "status"}
    >
      <strong>{title}</strong>
      <span>{message}</span>
    </div>
  );
}
