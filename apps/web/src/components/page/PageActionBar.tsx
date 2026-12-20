"use client";

import type { ReactNode } from "react";

// 统一主操作栏：约定主操作恒在右侧，取代各页散落的 actionBar / compactActionBar 拼装。
// 复用既有 .actionBar 视觉，仅统一对齐与间距约定。
export function PageActionBar({
  children,
  align = "end",
  compact = true,
}: {
  children: ReactNode;
  align?: "start" | "end";
  compact?: boolean;
}) {
  const classNames = [
    "actionBar",
    compact ? "compactActionBar" : "",
    "pageActionBar",
    align === "start" ? "pageActionBarStart" : "pageActionBarEnd",
  ]
    .filter(Boolean)
    .join(" ");
  return <div className={classNames}>{children}</div>;
}
