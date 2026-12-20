"use client";

import { useEffect, useRef, useState } from "react";
import { workspaceKeyPrefix } from "../../lib/auth.ts";
import { EDITOR_RECOVERY_PREFIX, parseEditorRecovery } from "../../lib/editorRecovery";
import { useBusinessNotice } from "./useBusinessNotice";

/** Per-tab safety copy, separate from persisted business facts and binary uploads. */
export function useEditorRecovery<T>(options: {
  id: string | null;
  ready: boolean;
  label: string;
  dirty: () => boolean;
  capture: () => T;
  restore: (value: T) => Promise<void> | void;
}) {
  const latest = useRef(options);
  latest.current = options;
  const notice = useBusinessNotice();
  const noticeRef = useRef(notice);
  noticeRef.current = notice;
  const [checkedId, setCheckedId] = useState<string | null>(null);
  const checkingId = useRef<string | null>(null);
  const warned = useRef(false);
  const write = () => {
    const current = latest.current;
    if (!current.id || checkedId !== current.id || !current.ready) return;
    try {
      const key = workspaceKeyPrefix() + EDITOR_RECOVERY_PREFIX + current.id;
      if (current.dirty()) sessionStorage.setItem(key, JSON.stringify({ schema: 1, savedAt: Date.now(), value: current.capture() }));
      else sessionStorage.removeItem(key);
    } catch {
      if (!warned.current) {
        warned.current = true;
        noticeRef.current.info({ title: "本标签页恢复草稿暂不可用", summary: "服务器保存仍会继续；关闭页面前请确认显示已保存" });
      }
    }
  };
  const writeRef = useRef(write);
  writeRef.current = write;

  useEffect(() => {
    const { id, ready } = latest.current;
    if (!id || !ready || checkedId === id || checkingId.current === id) return;
    checkingId.current = id;
    let cancelled = false;
    void (async () => {
      try {
        // Expire old active and conflict copies across this tab's editors.
        for (const key of Object.keys(sessionStorage)) {
          if (key.startsWith(workspaceKeyPrefix() + EDITOR_RECOVERY_PREFIX) && !parseEditorRecovery(sessionStorage.getItem(key))) sessionStorage.removeItem(key);
        }
        const key = workspaceKeyPrefix() + EDITOR_RECOVERY_PREFIX + id;
        const stored = parseEditorRecovery<T>(sessionStorage.getItem(key));
        if (stored) {
          const confirmed = await noticeRef.current.confirm({ title: "发现未保存的恢复草稿",
            summary: `${latest.current.label} 在本标签页留有尚未确认保存的内容，是否恢复并继续保存？`,
            confirmLabel: "恢复草稿", cancelLabel: "使用服务器内容" });
          if (cancelled) return;
          if (confirmed) {
            try { await latest.current.restore(stored.value); }
            catch (error) {
              const download = await noticeRef.current.confirm({ title: "恢复草稿需要核对",
                summary: `${error instanceof Error ? error.message : "恢复失败"}。可以下载本地恢复副本交由 agent 核对；服务器内容保持。`,
                confirmLabel: "下载恢复副本", cancelLabel: "暂时保留" });
              if (cancelled) return;
              if (download) {
                const url = URL.createObjectURL(new Blob([JSON.stringify(stored, null, 2)], { type: "application/json" }));
                const anchor = document.createElement("a"); anchor.href = url; anchor.download = "MU-Contract-未保存草稿.json";
                anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
              }
              // Preserve the original evidence before the active editor creates another snapshot.
              sessionStorage.setItem(key + ":conflict", JSON.stringify(stored));
            }
          } else sessionStorage.removeItem(key);
        } else sessionStorage.removeItem(key);
      } catch {
        // Browser storage can be disabled; server saving and leave protection remain available.
      } finally { if (!cancelled) setCheckedId(id); }
    })();
    return () => { cancelled = true; checkingId.current = null; };
  }, [options.id, options.ready, checkedId]);

  // Navigation can unmount in the same batch as the save acknowledgement.
  // Check the refs once more so a stale recovery copy does not prompt on reopen.
  useEffect(() => {
    const id = options.id;
    return () => {
      if (latest.current.id === id) writeRef.current();
      else if (id && !latest.current.dirty()) {
        try { sessionStorage.removeItem(workspaceKeyPrefix() + EDITOR_RECOVERY_PREFIX + id); } catch { /* optional copy */ }
      }
    };
  }, [options.id]);

  // Coalesce synchronous storage writes; leave/refresh takes a final immediate copy.
  useEffect(() => {
    const timer = setTimeout(() => writeRef.current(), 200);
    return () => clearTimeout(timer);
  });
  useEffect(() => {
    const checkpoint = () => writeRef.current();
    window.addEventListener("beforeunload", checkpoint);
    window.addEventListener("pagehide", checkpoint);
    return () => { window.removeEventListener("beforeunload", checkpoint); window.removeEventListener("pagehide", checkpoint); };
  }, []);
}
