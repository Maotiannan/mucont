"use client";

import type { ReactNode } from "react";

import type { WorkspaceView } from "./useWorkspaceView";

// 统一的「列表 / 详情 / 编辑」容器：统一返回按钮的位置、文案与空态，
// 取代各页各自的 showDetail ? <Detail/> : <List/> 拼装。
export function ListDetailEditor({
  view,
  list,
  detail,
  editor,
  onBack,
  backLabel = "返回",
  detailBarExtra,
  editBarExtra,
}: {
  view: WorkspaceView;
  list: ReactNode;
  detail?: ReactNode;
  editor?: ReactNode;
  onBack?: () => void;
  backLabel?: string;
  /** 详情态返回栏右侧可放额外操作。 */
  detailBarExtra?: ReactNode;
  /** 编辑态返回栏右侧可放额外操作（如保存）。 */
  editBarExtra?: ReactNode;
}) {
  const back = onBack ?? view.back;

  if (view.isEdit && editor) {
    return (
      <div className="listDetailEditor">
        <div className="listDetailEditorBar">
          <button className="secondaryButton" type="button" onClick={back}>
            {backLabel}
          </button>
          {editBarExtra ? <div className="listDetailEditorBarExtra">{editBarExtra}</div> : null}
        </div>
        {editor}
      </div>
    );
  }

  if (view.isDetail && detail) {
    return (
      <div className="listDetailEditor">
        <div className="listDetailEditorBar">
          <button className="secondaryButton" type="button" onClick={back}>
            {backLabel}
          </button>
          {detailBarExtra ? <div className="listDetailEditorBarExtra">{detailBarExtra}</div> : null}
        </div>
        {detail}
      </div>
    );
  }

  return <div className="listDetailEditor">{list}</div>;
}
