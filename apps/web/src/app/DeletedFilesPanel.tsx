"use client";

import { useEffect, useState } from "react";
import { RefreshCw, RotateCcw } from "lucide-react";

import { useBusinessNotice, useFileMutationGuard } from "@/components/page";
import { apiRequest } from "@/lib/apiRequest";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { formatBusinessDateTime } from "@/lib/businessDateTime";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";

type DeletedFileItem = {
  storage_object_id: string;
  link_id: string;
  version_id: string;
  file_name: string;
  owner_label: string;
  deleted_at: string;
  recovery_until: string;
  nas_available: boolean;
  r2_available: boolean;
};

const DELETED_FILES_RETRY_DELAYS_MS = [150, 400] as const;

class DeletedFilesHttpError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function DeletedFilesPanel({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [items, setItems] = useState<DeletedFileItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const businessNotice = useBusinessNotice();
  const fileMutation = useFileMutationGuard();

  useEffect(() => {
    const controller = new AbortController();
    void loadDeletedFiles(apiBaseUrl, controller.signal)
      .then(setItems)
      .catch((caught) => {
        if (!controller.signal.aborted) {
          setError(userFacingErrorMessage(caught, { action: "读取已删除文件" }));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [apiBaseUrl]);

  async function reload() {
    if (loading) return;
    setLoading(true);
    setError(null);
    try {
      setItems(await loadDeletedFiles(apiBaseUrl));
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "读取已删除文件" }));
    } finally {
      setLoading(false);
    }
  }

  async function restore(item: DeletedFileItem) {
    if (restoringId || !fileMutation.ensureWritable()) return;
    const confirmed = await businessNotice.confirm({
      title: "恢复已删除文件",
      summary: `确认恢复“${item.file_name}”？`,
      groups: [
        {
          label: "文件信息",
          items: [item.owner_label, `恢复期限：${formatBusinessDateTime(item.recovery_until)}`],
        },
      ],
      confirmLabel: "恢复文件",
    });
    if (!confirmed) return;

    setRestoringId(item.link_id);
    setError(null);
    try {
      await businessNotice.run(
        {
          pending: {
            title: "正在恢复文件",
            summary: item.file_name,
            operation: {
              action: "file.restore",
              objectType: "storage-object",
              objectId: item.storage_object_id,
              actorAccountId: "admin-1",
            },
          },
          success: {
            title: "文件已恢复",
            summary: item.file_name,
          },
        },
        async () => {
          const response = await apiRequest(
            `${resolveApiBaseUrl(apiBaseUrl)}/files/${encodeURIComponent(item.storage_object_id)}/restore`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                link_id: item.link_id,
                version_id: item.version_id,
              }),
            },
          );
          if (!response.ok) {
            throw await responseError(response, "文件恢复失败");
          }
        },
      );
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "恢复文件" }));
      setRestoringId(null);
      return;
    }
    try {
      setItems(await loadDeletedFiles(apiBaseUrl));
    } catch (caught) {
      setError(userFacingErrorMessage(caught, { action: "刷新已删除文件" }));
    } finally {
      setRestoringId(null);
    }
  }

  return (
    <section className="deletedFilesPanel" aria-label="已删除文件">
      <header className="deletedFilesHeader">
        <div>
          <h3>已删除文件</h3>
          <span>{items.length ? `${items.length} 个文件仍在恢复期` : "30 天内可恢复"}</span>
        </div>
        <button
          aria-label="刷新已删除文件"
          className="iconButton deletedFilesRefresh"
          disabled={loading}
          title="刷新已删除文件"
          type="button"
          onClick={() => void reload()}
        >
          <RefreshCw aria-hidden="true" className={loading ? "storageSettingsRefreshSpinning" : ""} size={16} />
        </button>
      </header>

      {error ? <p className="deletedFilesError" role="alert">{error}</p> : null}
      {loading && !items.length ? <p className="deletedFilesEmpty">正在读取已删除文件</p> : null}
      {!loading && !items.length ? <p className="deletedFilesEmpty">当前没有可恢复的已删除文件</p> : null}

      {items.length ? (
        <div className="deletedFilesTable" role="table" aria-label="可恢复文件列表">
          <div className="deletedFilesRow deletedFilesRowHeader" role="row">
            <span role="columnheader">文件</span>
            <span role="columnheader">删除与恢复期限</span>
            <span role="columnheader">副本</span>
            <span role="columnheader">操作</span>
          </div>
          {items.map((item) => (
            <div className="deletedFilesRow" role="row" key={item.link_id}>
              <div className="deletedFilesIdentity" role="cell">
                <strong>{item.file_name}</strong>
                <span>{item.owner_label}</span>
              </div>
              <div className="deletedFilesDates" role="cell">
                <span>删除：{formatBusinessDateTime(item.deleted_at)}</span>
                <span>恢复期限：{formatBusinessDateTime(item.recovery_until)}</span>
              </div>
              <div className="deletedFilesReplicas" role="cell">
                <span className={item.nas_available ? "isAvailable" : "isUnavailable"}>
                  NAS {item.nas_available ? "可用" : "无副本"}
                </span>
                <span className={item.r2_available ? "isAvailable" : "isUnavailable"}>
                  R2 {item.r2_available ? "可用" : "无副本"}
                </span>
              </div>
              <div className="deletedFilesAction" role="cell">
                <button
                  className="secondaryButton deletedFilesRestoreButton"
                  disabled={Boolean(restoringId) || fileMutation.blocked}
                  title={fileMutation.blocked ? fileMutation.reason : `恢复 ${item.file_name}`}
                  type="button"
                  onClick={() => void restore(item)}
                >
                  <RotateCcw aria-hidden="true" size={15} />
                  <span>{restoringId === item.link_id ? "恢复中" : "恢复"}</span>
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}

async function loadDeletedFiles(apiBaseUrl: string, signal?: AbortSignal): Promise<DeletedFileItem[]> {
  for (let attempt = 0; attempt <= DELETED_FILES_RETRY_DELAYS_MS.length; attempt += 1) {
    try {
      const response = await apiRequest(`${resolveApiBaseUrl(apiBaseUrl)}/files/deleted`, { signal });
      if (!response.ok) {
        throw await responseError(response, "已删除文件读取失败");
      }
      const payload = await response.json() as { items?: unknown };
      if (!Array.isArray(payload.items) || !payload.items.every(isDeletedFileItem)) {
        throw new Error("已删除文件响应格式错误");
      }
      return payload.items;
    } catch (caught) {
      const retryable = caught instanceof TypeError
        || (caught instanceof DeletedFilesHttpError && caught.status >= 500);
      if (!retryable || signal?.aborted || attempt === DELETED_FILES_RETRY_DELAYS_MS.length) {
        throw caught;
      }
      await new Promise((resolve) => setTimeout(resolve, DELETED_FILES_RETRY_DELAYS_MS[attempt]));
    }
  }
  throw new Error("已删除文件读取失败");
}

function isDeletedFileItem(value: unknown): value is DeletedFileItem {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const item = value as Record<string, unknown>;
  return [
    "storage_object_id",
    "link_id",
    "version_id",
    "file_name",
    "owner_label",
    "deleted_at",
    "recovery_until",
  ].every((key) => typeof item[key] === "string")
    && typeof item.nas_available === "boolean"
    && typeof item.r2_available === "boolean";
}

async function responseError(response: Response, fallback: string): Promise<DeletedFilesHttpError> {
  try {
    const payload = await response.json() as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return new DeletedFilesHttpError(payload.detail, response.status);
    }
  } catch {
    // The stable fallback avoids showing raw server responses in the settings UI.
  }
  return new DeletedFilesHttpError(`${fallback}（${response.status}）`, response.status);
}
