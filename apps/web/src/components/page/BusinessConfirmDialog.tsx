"use client";

import { useRef } from "react";

import { BusinessDialog } from "./BusinessDialog";
import type { BusinessNoticeGroup } from "./businessNotice";

export type BusinessConfirmOptions = {
  title: string;
  summary?: string;
  groups?: BusinessNoticeGroup[];
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "default" | "danger";
};

export type BusinessConfirmRequest = BusinessConfirmOptions & {
  id: string;
};

export function BusinessConfirmDialog({
  request,
  onCancel,
  onConfirm,
}: {
  request: BusinessConfirmRequest;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const cancelButtonRef = useRef<HTMLButtonElement>(null);

  return (
    <BusinessDialog
      key={request.id}
      className="businessConfirmDialog"
      description={request.summary}
      initialFocusRef={cancelButtonRef}
      layer="confirmation"
      size="small"
      title={request.title}
      onCancel={onCancel}
      footer={
        <>
          <button ref={cancelButtonRef} className="secondaryButton" type="button" onClick={onCancel}>
            {request.cancelLabel ?? "取消"}
          </button>
          <button
            className={request.tone === "danger" ? "dangerButton" : undefined}
            type="button"
            onClick={onConfirm}
          >
            {request.confirmLabel ?? "确认"}
          </button>
        </>
      }
    >
        {request.groups?.length ? (
          <div className="businessConfirmGroups">
            {request.groups.map((group) =>
              group.items.length ? (
                <section className="businessConfirmGroup" key={group.label}>
                  <strong>{group.label}</strong>
                  <ul>
                    {group.items.map((item, index) => (
                      <li key={`${group.label}-${index}`}>{item}</li>
                    ))}
                  </ul>
                </section>
              ) : null,
            )}
          </div>
        ) : null}
    </BusinessDialog>
  );
}
