"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  fetchFileServiceStatusSnapshot,
  fetchFileServiceCapabilitiesSnapshot,
  initialFileServiceState,
  reduceStatusResult,
  requestFileServiceStatusWithRetries,
  type FileServiceClientState,
  type FileServiceStatusResult,
} from "../../lib/fileServiceStatus";
import {
  createRuntimeStorageRequestCoordinator,
  runCoalescedRuntimeStorageRequest,
  runtimeStorageReplicaTransition,
} from "../../lib/runtimeStorage";
import { useBusinessNoticeService } from "./BusinessNoticeProvider";


type BlockedKind = "database_write" | "file_write" | "file_read";

type RuntimeStorageContextValue = {
  status: FileServiceClientState;
  ready: boolean;
  recheck: () => Promise<void>;
  notifyBlocked: (kind: BlockedKind) => void;
};

type PersistentNotice = {
  key: string;
  tone: "fail" | "info" | "warn";
  title: string;
  summary: string;
};

const RuntimeStorageContext = createContext<RuntimeStorageContextValue | null>(null);
const RuntimeStorageCapabilitiesContext = createContext<{
  ready: boolean; databaseWritable: boolean; fileWritable: boolean; fileReadable: boolean;
  summary: string; notifyBlocked: RuntimeStorageContextValue["notifyBlocked"];
} | null>(null);

export function RuntimeStorageProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<FileServiceClientState>(initialFileServiceState);
  const [ready, setReady] = useState(false);
  const sourceId = useId();
  const { fail, info, succeed, warn, clear } = useBusinessNoticeService();
  const activeNoticeKeyRef = useRef<string | null>(null);
  const wasDegradedRef = useRef(false);
  const reliableReplicaStatusRef = useRef<FileServiceClientState | null>(null);
  const mountedRef = useRef(true);
  const requestCoordinatorRef = useRef(createRuntimeStorageRequestCoordinator());

  const applyResult = useCallback((result: FileServiceStatusResult) => {
    if (!mountedRef.current) {
      return;
    }
    setStatus((previous) => reduceStatusResult(previous, result));
    setReady(true);
  }, []);

  const runStatusRequest = useCallback(async (method: "GET" | "POST") => {
    await runCoalescedRuntimeStorageRequest(
      requestCoordinatorRef.current,
      method,
      (signal) => requestFileServiceStatusWithRetries({
        request: async () => {
          if (method === "POST") {
            try { return await fetchFileServiceStatusSnapshot({ method, signal }); }
            catch { if (signal.aborted) throw new Error("cancelled"); }
          }
          return fetchFileServiceCapabilitiesSnapshot({ signal });
        },
        signal,
      }),
      applyResult,
    );
  }, [applyResult]);

  const loadStatus = useCallback(async () => {
    await runStatusRequest("GET");
  }, [runStatusRequest]);

  const recheck = useCallback(async () => {
    await runStatusRequest("POST");
  }, [runStatusRequest]);

  useEffect(() => {
    mountedRef.current = true;
    const refresh = () => {
      if (document.visibilityState === "visible") {
        void loadStatus();
      }
    };
    void loadStatus();
    const intervalId = window.setInterval(refresh, 15_000);
    window.addEventListener("focus", refresh);
    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      mountedRef.current = false;
      requestCoordinatorRef.current.cancel();
      window.clearInterval(intervalId);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("online", refresh);
      document.removeEventListener("visibilitychange", refresh);
      clear(sourceId);
    };
  }, [clear, loadStatus, sourceId]);

  useEffect(() => {
    if (!ready) {
      return;
    }
    const notice = persistentNoticeFor(status);
    if (notice) {
      wasDegradedRef.current = true;
      if (activeNoticeKeyRef.current === notice.key) {
        return;
      }
      activeNoticeKeyRef.current = notice.key;
      clear(sourceId, "runtime-storage-status");
      if (notice.tone === "fail") {
        fail(sourceId, "runtime-storage-status", notice);
      } else if (notice.tone === "warn") {
        warn(sourceId, "runtime-storage-status", notice);
      } else {
        info(sourceId, { id: "runtime-storage-status", ...notice });
      }
      return;
    }
    activeNoticeKeyRef.current = null;
    if (wasDegradedRef.current) {
      wasDegradedRef.current = false;
      clear(sourceId, "runtime-storage-status");
      succeed(sourceId, "runtime-storage-status", {
        title: "文件服务已恢复",
        summary: "服务器与文件副本状态已恢复，可以继续正常操作。",
      });
    }
  }, [clear, fail, info, ready, sourceId, status, succeed, warn]);

  useEffect(() => {
    if (!ready || status.apiConnectivity !== "online" || !status.hasReliableStatus) {
      return;
    }
    const transition = runtimeStorageReplicaTransition(reliableReplicaStatusRef.current, status);
    reliableReplicaStatusRef.current = status;
    if (transition === "r2_failed") {
      warn(sourceId, "runtime-storage-r2-transition", {
        title: "云端副本同步已暂停",
        summary: "NAS 仍可正常使用；云端副本状态变化可在设置中查看。",
      });
    } else if (transition === "r2_recovered") {
      succeed(sourceId, "runtime-storage-r2-transition", {
        title: "云端副本同步已恢复",
        summary: "NAS 与云端副本均已恢复正常。",
      });
    }
  }, [ready, sourceId, status, succeed, warn]);

  const notifyBlocked = useCallback((kind: BlockedKind) => {
    const title = kind === "file_read"
      ? "文件暂不可读取"
      : kind === "file_write"
        ? "文件操作暂不可用"
        : "系统维护中，暂不能保存";
    warn(sourceId, "runtime-storage-blocked", {
      title,
      summary: status.fileService.summary,
    });
  }, [sourceId, status.fileService.summary, warn]);

  const value = useMemo<RuntimeStorageContextValue>(
    () => ({ status, ready, recheck, notifyBlocked }),
    [notifyBlocked, ready, recheck, status],
  );
  const { databaseMutationsAvailable, mutationsAvailable, readsAvailable, summary } = status.fileService;
  const capabilities = useMemo(() => ({ ready, databaseWritable: databaseMutationsAvailable,
    fileWritable: mutationsAvailable, fileReadable: readsAvailable, summary, notifyBlocked }),
    [ready, databaseMutationsAvailable, mutationsAvailable, readsAvailable, summary, notifyBlocked]);
  return <RuntimeStorageContext.Provider value={value}>
    <RuntimeStorageCapabilitiesContext.Provider value={capabilities}>{children}</RuntimeStorageCapabilitiesContext.Provider>
  </RuntimeStorageContext.Provider>;
}

function useRuntimeStorageCapabilities() {
  const value = useContext(RuntimeStorageCapabilitiesContext);
  if (!value) throw new Error("useRuntimeStorageCapabilities must be used inside RuntimeStorageProvider");
  return value;
}

export function useRuntimeStorageReady(): boolean {
  return useRuntimeStorageCapabilities().ready;
}

export function useRuntimeStorage(): RuntimeStorageContextValue {
  const value = useContext(RuntimeStorageContext);
  if (!value) {
    throw new Error("useRuntimeStorage must be used inside RuntimeStorageProvider");
  }
  return value;
}

export function useDatabaseMutationGuard() {
  const { databaseWritable: available, summary, notifyBlocked } = useRuntimeStorageCapabilities();
  const ensureWritable = useCallback(() => {
    if (available) {
      return true;
    }
    notifyBlocked("database_write");
    return false;
  }, [available, notifyBlocked]);
  return {
    blocked: !available,
    reason: available ? undefined : summary,
    ensureWritable,
  };
}

export function useFileMutationGuard() {
  const { fileWritable: available, summary, notifyBlocked } = useRuntimeStorageCapabilities();
  const ensureWritable = useCallback(() => {
    if (available) {
      return true;
    }
    notifyBlocked("file_write");
    return false;
  }, [available, notifyBlocked]);
  return {
    blocked: !available,
    reason: available ? undefined : summary,
    ensureWritable,
  };
}

export function useFileReadGuard() {
  const { fileReadable: available, summary, notifyBlocked } = useRuntimeStorageCapabilities();
  const ensureReadable = useCallback(() => {
    if (available) {
      return true;
    }
    notifyBlocked("file_read");
    return false;
  }, [available, notifyBlocked]);
  return {
    blocked: !available,
    reason: available ? undefined : summary,
    ensureReadable,
  };
}

function persistentNoticeFor(status: FileServiceClientState): PersistentNotice | null {
  if (status.apiConnectivity === "unstable") {
    return {
      key: "api_unstable",
      tone: "warn",
      title: "服务器连接不稳定",
      summary: "暂时无法取得最新状态，页面保留上一次确认的文件副本状态并正在重试。",
    };
  }
  if (!status.hasReliableStatus) {
    return null;
  }
  if (status.fileService.maintenance) {
    return {
      key: status.fileService.reasonCode,
      tone: "info",
      title: status.fileService.reasonCode === "backup_running"
        ? "正在执行数据备份"
        : "正在切换文件存储",
      summary: status.fileService.summary,
    };
  }
  if (status.fileService.reasonCode === "replica_checking") {
    return {
      key: "replica_checking",
      tone: "info",
      title: "正在检查文件副本",
      summary: status.fileService.summary,
    };
  }
  if (!status.fileService.readsAvailable && !status.fileService.mutationsAvailable) {
    return {
      key: "file_replicas_unavailable",
      tone: "fail",
      title: "文件服务暂不可用",
      summary: status.fileService.summary,
    };
  }
  if (status.nas.state === "unavailable" && status.r2.state === "healthy") {
    return {
      key: "nas_unavailable",
      tone: "warn",
      title: "NAS 同步已暂停",
      summary: status.fileService.summary,
    };
  }
  return null;
}
