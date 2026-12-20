"use client";

import { useCallback, useEffect, useId, useMemo } from "react";

import type { BusinessConfirmOptions } from "./BusinessConfirmDialog";
import type { BusinessNoticeGroup, BusinessNoticeOperation, LegacyNoticeInput } from "./businessNotice";
import { useBusinessNoticeService } from "./BusinessNoticeProvider";

export type BusinessNoticeContent = {
  title: string;
  summary?: string;
  groups?: BusinessNoticeGroup[];
  persist?: boolean;
  operation?: BusinessNoticeOperation;
};

export type BusinessNoticeRunOptions<T> = {
  /** Background edits keep audit/failure feedback without progress/success toasts. */
  background?: boolean;
  id?: string;
  pending: BusinessNoticeContent;
  success: BusinessNoticeContent | ((result: T) => BusinessNoticeContent);
  /** A queue acknowledgement is informational. The task observer reports the outcome. */
  queued?: (result: T) => boolean;
  successResult?: "success" | "partial" | "warning" | ((result: T) => "success" | "partial" | "warning");
  failure?: BusinessNoticeContent | ((error: unknown) => BusinessNoticeContent);
};

export type BusinessNoticeRecordInput = BusinessNoticeOperation & {
  result: "success" | "partial" | "warning" | "failure";
  title: string;
  summary?: string;
  groups?: BusinessNoticeGroup[];
};

function errorMessage(error: unknown): string {
  return error instanceof Error && error.message.trim() ? error.message : "操作失败，请稍后重试";
}

export function useBusinessNotice(legacyInput?: LegacyNoticeInput) {
  const service = useBusinessNoticeService();
  const sourceId = useId();
  const {
    notices,
    start: startNotice,
    info: publishInfo,
    succeed: publishSuccess,
    fail: publishFailure,
    warn: publishWarning,
    clear: clearNotice,
    publishLegacy: publishLegacyNotice,
    clearLegacyScope,
    record,
    confirm: confirmBusinessAction,
  } = service;

  const start = useCallback(
    (input: BusinessNoticeContent & { id?: string }) => startNotice(sourceId, input),
    [sourceId, startNotice],
  );
  const info = useCallback(
    (input: BusinessNoticeContent & { id?: string }) => publishInfo(sourceId, input),
    [publishInfo, sourceId],
  );
  const succeed = useCallback(
    (id: string, input: BusinessNoticeContent) => publishSuccess(sourceId, id, input),
    [publishSuccess, sourceId],
  );
  const fail = useCallback(
    (id: string, input: BusinessNoticeContent) => publishFailure(sourceId, id, input),
    [publishFailure, sourceId],
  );
  const warn = useCallback(
    (id: string, input: BusinessNoticeContent) => publishWarning(sourceId, id, input),
    [publishWarning, sourceId],
  );

  const clear = useCallback((id?: string) => clearNotice(sourceId, id), [clearNotice, sourceId]);

  const confirm = useCallback(
    (input: BusinessConfirmOptions) => confirmBusinessAction(input),
    [confirmBusinessAction],
  );

  const publishLegacy = useCallback(
    (input: LegacyNoticeInput) => publishLegacyNotice(sourceId, input),
    [publishLegacyNotice, sourceId],
  );

  useEffect(() => {
    if (legacyInput) {
      publishLegacy(legacyInput);
    }
  }, [legacyInput?.error, legacyInput?.status, legacyInput?.tone, publishLegacy]);

  useEffect(() => () => clearLegacyScope(sourceId), [clearLegacyScope, sourceId]);

  const run = useCallback(
    async <T,>(options: BusinessNoticeRunOptions<T>, action: () => Promise<T>): Promise<T> => {
      const startedAt = performance.now();
      const id = options.background ? (options.id ?? "background-save") : start({ ...options.pending, id: options.id });
      try {
        const result = await action();
        const content = typeof options.success === "function" ? options.success(result) : options.success;
        const finalContent = { ...content, operation: content.operation ?? options.pending.operation };
        if (options.queued?.(result)) {
          info({ ...finalContent, id });
          if (finalContent.operation) {
            void record({ ...finalContent.operation, action: finalContent.operation.action + ".submit",
              result: "success", title: finalContent.title, summary: finalContent.summary });
          }
          return result;
        }
        const operationResult =
          typeof options.successResult === "function"
            ? options.successResult(result)
            : options.successResult ?? "success";
        if (options.background && operationResult === "success") {
          // The editor owns transient save feedback.
        } else if (operationResult === "partial" || operationResult === "warning") {
          warn(id, finalContent);
        } else {
          succeed(id, finalContent);
        }
        if (finalContent.operation) {
          void record({
            ...finalContent.operation,
            metadata: { ...finalContent.operation.metadata, duration_ms: Math.round(performance.now() - startedAt), background: !!options.background },
            result: operationResult,
            title: finalContent.title,
            summary: finalContent.summary,
            groups: finalContent.groups,
          });
        }
        return result;
      } catch (caught) {
        const content =
          typeof options.failure === "function"
            ? options.failure(caught)
            : options.failure ?? { title: "操作失败", summary: errorMessage(caught) };
        const finalContent = { ...content, operation: content.operation ?? options.pending.operation };
        fail(id, finalContent);
        if (finalContent.operation) {
          void record({
            ...finalContent.operation,
            metadata: { ...finalContent.operation.metadata, duration_ms: Math.round(performance.now() - startedAt), background: !!options.background },
            result: "failure",
            title: finalContent.title,
            summary: finalContent.summary,
            groups: finalContent.groups,
          });
        }
        throw caught;
      }
    },
    [fail, info, record, start, succeed, warn],
  );

  const notice = notices.at(-1) ?? null;
  return useMemo(
    () => ({ notice, notices, start, info, succeed, fail, warn, clear, confirm, publishLegacy, record, run }),
    [clear, confirm, fail, info, notice, notices, publishLegacy, record, run, start, succeed, warn],
  );
}
