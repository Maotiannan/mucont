"use client";

import { useCallback, useRef } from "react";

export function tableCellHighlightTargets(
  table: HTMLTableElement,
  rowKey: string,
  columnKey: string,
  escape = CSS.escape,
) {
  const row = table.querySelector<HTMLTableRowElement>(`:scope > tbody > tr[data-row-key="${escape(rowKey)}"]`);
  const column = `[data-column-key="${escape(columnKey)}"]`;
  if (!row?.querySelector(`:scope > td${column}`)) return null;
  return {
    row: Array.from(row.cells),
    column: Array.from(table.querySelectorAll<HTMLElement>(
      `:scope > thead > tr > th${column}, :scope > tbody > tr[data-row-key] > td${column}`,
    )),
  };
}

/** Transient reading aid, bound to the mounted table without React state. */
export function useTableCellHighlight(enabled: boolean) {
  const detachRef = useRef<(() => void) | null>(null);
  return useCallback((table: HTMLTableElement | null) => {
    detachRef.current?.();
    detachRef.current = null;
    if (!enabled || !table) return;
    let selection: { row: string; column: string } | null = null;
    let marked: HTMLElement[] = [];
    let frame = 0;
    const clear = () => {
      for (const element of marked) {
        delete element.dataset.cellFocusRow;
        delete element.dataset.cellFocusColumn;
      }
      marked = [];
    };
    const paint = () => {
      clear();
      if (!selection) return;
      const targets = tableCellHighlightTargets(table, selection.row, selection.column);
      if (!targets) {
        selection = null;
        return;
      }
      for (const cell of targets.row) cell.dataset.cellFocusRow = "true";
      for (const cell of targets.column) cell.dataset.cellFocusColumn = "true";
      marked = [...targets.row, ...targets.column];
    };
    const select = (event: Event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const cell = target.closest<HTMLTableCellElement>("td[data-column-key]");
      const row = cell?.closest<HTMLTableRowElement>("tr[data-row-key]");
      if (cell?.closest("table") === table && row?.dataset.rowKey && cell.dataset.columnKey) {
        if (selection?.row === row.dataset.rowKey && selection.column === cell.dataset.columnKey) return;
        selection = { row: row.dataset.rowKey, column: cell.dataset.columnKey };
        paint();
      } else if (!table.contains(target)) {
        selection = null;
        clear();
      }
    };
    // React can reorder/recreate rows or hide columns; recover using business identities.
    const observer = new MutationObserver(() => {
      if (!selection || frame) return;
      frame = requestAnimationFrame(() => { frame = 0; paint(); });
    });
    observer.observe(table, { childList: true, subtree: true });
    document.addEventListener("pointerdown", select);
    document.addEventListener("focusin", select);
    detachRef.current = () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      document.removeEventListener("pointerdown", select);
      document.removeEventListener("focusin", select);
      clear();
    };
  }, [enabled]);
}
