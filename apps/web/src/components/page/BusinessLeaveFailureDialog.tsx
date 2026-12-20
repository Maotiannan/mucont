"use client";

import { useRef } from "react";

import type { BusinessLeaveFailureChoice } from "../../lib/businessLeaveProtection";

import { BusinessDialog } from "./BusinessDialog";

export type BusinessLeaveFailureRequest = {
  id: string;
  labels: string[];
  summary: string;
};

export function BusinessLeaveFailureDialog({
  request,
  onChoose,
}: {
  request: BusinessLeaveFailureRequest;
  onChoose: (choice: BusinessLeaveFailureChoice) => void;
}) {
  const stayButtonRef = useRef<HTMLButtonElement>(null);
  const onStay = () => onChoose("stay");

  return (
    <BusinessDialog
      key={request.id}
      closeOnBackdrop={false}
      description={request.summary}
      initialFocusRef={stayButtonRef}
      layer="confirmation"
      size="small"
      title="修改尚未保存"
      onCancel={onStay}
      footer={(
        <>
          <button ref={stayButtonRef} className="secondaryButton" type="button" onClick={onStay}>
            留在当前页面
          </button>
          <button className="dangerButton" type="button" onClick={() => onChoose("discard")}>
            放弃修改并离开
          </button>
          <button type="button" onClick={() => onChoose("retry")}>
            重试保存
          </button>
        </>
      )}
    >
      {request.labels.length ? (
        <div className="businessConfirmGroups">
          <section className="businessConfirmGroup">
            <strong>尚未保存的位置</strong>
            <ul>
              {request.labels.map((label) => <li key={label}>{label}</li>)}
            </ul>
          </section>
        </div>
      ) : null}
    </BusinessDialog>
  );
}
