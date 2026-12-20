"use client";

import type { ReactNode } from "react";

// 统一业务页面内容外壳：页面大标题由 BusinessWorkflowWorkspace 统一渲染；
// 这里保留右上操作和内容区，状态提示由工作台唯一的通知中心负责。
export type WorkspaceStep = {
  /** 业务步骤号，从 1 起。 */
  index: number;
  /** 总步骤数。 */
  total: number;
  /** 步骤名，如「合同附页」。 */
  label?: string;
  /** 当前单据标识，如「BOD-09」。 */
  context?: string;
};

export function WorkspacePage({
  title,
  primaryActions,
  ariaLabel,
  children,
}: {
  title: ReactNode;
  /** 一句话说明：这一页在做什么 / 做完去哪（用用户语言，避免后端术语）。 */
  blurb?: ReactNode;
  step?: WorkspaceStep;
  primaryActions?: ReactNode;
  ariaLabel?: string;
  children: ReactNode;
}) {
  return (
    <section className="businessPanel workspacePage" aria-label={ariaLabel ?? (typeof title === "string" ? title : undefined)}>
      {primaryActions ? (
        <div className="workspacePageActionRow">
          <div className="actionBar compactActionBar workspacePageActions">{primaryActions}</div>
        </div>
      ) : null}
      <div className="workspacePageBody">{children}</div>
    </section>
  );
}
