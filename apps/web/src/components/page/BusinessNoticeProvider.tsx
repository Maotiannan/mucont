"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { recordBusinessOperation } from "../../lib/businessSettings";

import {
  BusinessConfirmDialog,
  type BusinessConfirmOptions,
  type BusinessConfirmRequest,
} from "./BusinessConfirmDialog";
import {
  businessNoticeAutoHideMs,
  clearScopedLegacyNotice,
  legacyNotice,
  publishScopedLegacyNotice,
  removeBusinessNotice,
  upsertScopedBusinessNotice,
  type BusinessNotice,
  type BusinessNoticeTone,
  type LegacyNoticeInput,
} from "./businessNotice";
import type { BusinessNoticeContent, BusinessNoticeRecordInput } from "./useBusinessNotice";
import { StatusBanner } from "./StatusBanner";

type NoticeUpdate = BusinessNoticeContent & { id: string };

export type BusinessNoticeService = {
  notices: BusinessNotice[];
  start: (sourceId: string, input: BusinessNoticeContent & { id?: string }) => string;
  info: (sourceId: string, input: BusinessNoticeContent & { id?: string }) => string;
  succeed: (sourceId: string, id: string, input: BusinessNoticeContent) => string;
  warn: (sourceId: string, id: string, input: BusinessNoticeContent) => string;
  fail: (sourceId: string, id: string, input: BusinessNoticeContent) => string;
  clear: (sourceId: string, id?: string) => void;
  publishLegacy: (sourceId: string, input: LegacyNoticeInput) => void;
  clearLegacyScope: (sourceId: string) => void;
  record: (input: BusinessNoticeRecordInput) => Promise<void>;
  confirm: (input: BusinessConfirmOptions) => Promise<boolean>;
};

const BusinessNoticeContext = createContext<BusinessNoticeService | null>(null);

export function BusinessNoticeProvider({ children }: { children: ReactNode }) {
  const [notices, setNotices] = useState<BusinessNotice[]>([]);
  const [confirmation, setConfirmation] = useState<BusinessConfirmRequest | null>(null);
  const noticesRef = useRef<BusinessNotice[]>([]);
  const hideTimersRef = useRef<Map<string, number>>(new Map());
  const confirmationResolverRef = useRef<((confirmed: boolean) => void) | null>(null);

  const commitNotices = useCallback((update: (current: BusinessNotice[]) => BusinessNotice[]) => {
    setNotices((current) => {
      const next = update(current);
      noticesRef.current = next;
      return next;
    });
  }, []);

  const clearTimer = useCallback((id: string) => {
    const timerId = hideTimersRef.current.get(id);
    if (timerId === undefined) {
      return;
    }
    window.clearTimeout(timerId);
    hideTimersRef.current.delete(id);
  }, []);

  const scheduleClear = useCallback(
    (notice: BusinessNotice) => {
      clearTimer(notice.id);
      const autoHideMs = businessNoticeAutoHideMs(notice);
      if (autoHideMs === null) {
        return;
      }
      const timerId = window.setTimeout(() => {
        hideTimersRef.current.delete(notice.id);
        commitNotices((current) => removeBusinessNotice(current, notice.id));
      }, autoHideMs);
      hideTimersRef.current.set(notice.id, timerId);
    },
    [clearTimer, commitNotices],
  );

  const update = useCallback(
    (sourceId: string, tone: BusinessNoticeTone, input: NoticeUpdate) => {
      const next: BusinessNotice = { ...input, tone };
      clearTimer(`legacy:${sourceId}`);
      commitNotices((current) => upsertScopedBusinessNotice(current, sourceId, next));
      scheduleClear({ ...next, sourceId, sourceKind: "structured" });
      return input.id;
    },
    [clearTimer, commitNotices, scheduleClear],
  );

  const start = useCallback(
    (sourceId: string, input: BusinessNoticeContent & { id?: string }) => {
      const id = input.id ?? operationId();
      return update(sourceId, "progress", { ...input, id });
    },
    [update],
  );

  const info = useCallback(
    (sourceId: string, input: BusinessNoticeContent & { id?: string }) => {
      const id = input.id ?? operationId();
      return update(sourceId, "info", { ...input, id });
    },
    [update],
  );

  const succeed = useCallback(
    (sourceId: string, id: string, input: BusinessNoticeContent) => update(sourceId, "success", { ...input, id }),
    [update],
  );
  const warn = useCallback(
    (sourceId: string, id: string, input: BusinessNoticeContent) => update(sourceId, "warning", { ...input, id }),
    [update],
  );
  const fail = useCallback(
    (sourceId: string, id: string, input: BusinessNoticeContent) => update(sourceId, "error", { ...input, id }),
    [update],
  );

  const clear = useCallback(
    (sourceId: string, id?: string) => {
      const ids = id
        ? [id]
        : noticesRef.current.filter((notice) => notice.sourceId === sourceId).map((notice) => notice.id);
      for (const noticeId of ids) {
        clearTimer(noticeId);
      }
      commitNotices((current) =>
        id ? removeBusinessNotice(current, id) : current.filter((notice) => notice.sourceId !== sourceId),
      );
    },
    [clearTimer, commitNotices],
  );

  const clearLegacyScope = useCallback(
    (sourceId: string) => {
      const legacyIds = noticesRef.current
        .filter((notice) => notice.sourceId === sourceId && notice.sourceKind === "legacy")
        .map((notice) => notice.id);
      for (const noticeId of legacyIds) {
        clearTimer(noticeId);
      }
      commitNotices((current) => clearScopedLegacyNotice(current, sourceId));
    },
    [clearTimer, commitNotices],
  );

  const clearNotice = useCallback(
    (id: string) => {
      clearTimer(id);
      commitNotices((current) => removeBusinessNotice(current, id));
    },
    [clearTimer, commitNotices],
  );

  const publishLegacy = useCallback(
    (sourceId: string, input: LegacyNoticeInput) => {
      const adapted = legacyNotice(input);
      if (!adapted) {
        clearLegacyScope(sourceId);
        return;
      }
      if (noticesRef.current.some((notice) => notice.sourceId === sourceId && notice.sourceKind === "structured")) {
        return;
      }
      const scopedNotice: BusinessNotice = {
        ...adapted,
        id: `legacy:${sourceId}`,
        sourceId,
        sourceKind: "legacy",
      };
      commitNotices((current) => publishScopedLegacyNotice(current, sourceId, scopedNotice));
      scheduleClear(scopedNotice);
    },
    [clearLegacyScope, commitNotices, scheduleClear],
  );

  const record = useCallback((input: BusinessNoticeRecordInput): Promise<void> => {
    return recordBusinessOperation({
      actorAccountId: input.actorAccountId ?? "admin-1",
      action: input.action,
      objectType: input.objectType,
      objectId: input.objectId,
      result: input.result,
      title: input.title,
      summary: input.summary,
      groups: input.groups,
      metadata: input.metadata,
    })
      .then(() => undefined)
      .catch(() => undefined);
  }, []);

  const confirm = useCallback((input: BusinessConfirmOptions): Promise<boolean> => {
    confirmationResolverRef.current?.(false);
    return new Promise<boolean>((resolve) => {
      confirmationResolverRef.current = resolve;
      setConfirmation({ ...input, id: operationId() });
    });
  }, []);

  const resolveConfirmation = useCallback((confirmed: boolean) => {
    const resolve = confirmationResolverRef.current;
    confirmationResolverRef.current = null;
    setConfirmation(null);
    resolve?.(confirmed);
  }, []);
  const cancelConfirmation = useCallback(() => resolveConfirmation(false), [resolveConfirmation]);
  const acceptConfirmation = useCallback(() => resolveConfirmation(true), [resolveConfirmation]);

  useEffect(
    () => () => {
      for (const timerId of hideTimersRef.current.values()) {
        window.clearTimeout(timerId);
      }
      hideTimersRef.current.clear();
      confirmationResolverRef.current?.(false);
      confirmationResolverRef.current = null;
    },
    [],
  );

  const service = useMemo<BusinessNoticeService>(
    () => ({
      notices,
      start,
      info,
      succeed,
      warn,
      fail,
      clear,
      publishLegacy,
      clearLegacyScope,
      record,
      confirm,
    }),
    [clear, clearLegacyScope, confirm, fail, info, notices, publishLegacy, record, start, succeed, warn],
  );

  return (
    <BusinessNoticeContext.Provider value={service}>
      {children}
      <StatusBanner notices={notices} onDismiss={clearNotice} />
      {confirmation ? (
        <BusinessConfirmDialog
          request={confirmation}
          onCancel={cancelConfirmation}
          onConfirm={acceptConfirmation}
        />
      ) : null}
    </BusinessNoticeContext.Provider>
  );
}

export function useBusinessNoticeService(): BusinessNoticeService {
  const service = useContext(BusinessNoticeContext);
  if (!service) {
    throw new Error("useBusinessNotice must be used inside BusinessNoticeProvider");
  }
  return service;
}

function operationId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `operation-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}
