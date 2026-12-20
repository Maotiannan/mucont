"use client";

import { useCallback, useState } from "react";

// 统一业务页面的视图状态机：把各 Console 自定义的 showDetail / selectedFileDetail+preview
// / mode / activeSection 等收敛成一个 list | detail | edit 三态机。
// 「选中哪条记录」仍由各页自己的 selectedId state 持有，本 hook 只统一切换语义与返回逻辑。
export type WorkspaceViewMode = "list" | "detail" | "edit";

export type WorkspaceView = {
  mode: WorkspaceViewMode;
  isList: boolean;
  isDetail: boolean;
  isEdit: boolean;
  showList: () => void;
  showDetail: () => void;
  showEdit: () => void;
  /** edit→detail，detail→list；最外层 list 保持不变。 */
  back: () => void;
  set: (mode: WorkspaceViewMode) => void;
};

export function useWorkspaceView(initial: WorkspaceViewMode = "list"): WorkspaceView {
  const [mode, setMode] = useState<WorkspaceViewMode>(initial);
  const showList = useCallback(() => setMode("list"), []);
  const showDetail = useCallback(() => setMode("detail"), []);
  const showEdit = useCallback(() => setMode("edit"), []);
  const back = useCallback(
    () => setMode((current) => (current === "edit" ? "detail" : "list")),
    [],
  );
  const set = useCallback((next: WorkspaceViewMode) => setMode(next), []);
  return {
    mode,
    isList: mode === "list",
    isDetail: mode === "detail",
    isEdit: mode === "edit",
    showList,
    showDetail,
    showEdit,
    back,
    set,
  };
}
