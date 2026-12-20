"use client";

import { Children, Fragment, cloneElement, isValidElement, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  ComponentPropsWithoutRef,
  CSSProperties,
  PointerEvent,
  ReactElement,
  ReactNode,
} from "react";

import {
  businessTableColumnStorageKey,
  clampColumnWidth,
  columnWidthsToMap,
  computePinnedOffsets,
  fitColumnPinsToWidth,
  normalizeColumnWidths,
  parseColumnWidthMap,
  resolveColumnPins,
  sumColumnWidths,
  type BusinessTableColumn,
} from "@/lib/businessTableColumns";
import { resolveColumnLayout, resolveColumnOrder, readDisplayPreferences, publishDisplayPreferences } from "@/lib/displayPreferences";
import { moveTableColumn } from "@/lib/tableLayoutInteraction";
import { getLayoutTableDefinition, layoutLockedKeys } from "@/lib/tableFieldRegistry";
import { useDisplayPreferences } from "./useDisplayPreferences";
import { TableColumnSettings, type TableColumnSettingsControls } from "./TableColumnSettings";

export function usePersistentBusinessTableColumns(
  tableKey: string,
  columns: BusinessTableColumn[],
) {
  const preferences = useDisplayPreferences();
  // Keep layout identity independent of cell/header closures from parent renders.
  const layoutSignature = JSON.stringify(columns.map(({ key, label, width, minWidth, maxWidth, locked, defaultPin }) =>
    ({ key, label, width, minWidth, maxWidth, locked, defaultPin })));
  const layoutColumns = useMemo<BusinessTableColumn[]>(() => JSON.parse(layoutSignature), [layoutSignature]);
  const storedWidthsRef = useRef(new Map<string, Record<string, number>>());
  const persistedWidthsRef = useRef(new Map<string, string>());
  const definition = getLayoutTableDefinition(tableKey);
  const registeredColumns = useMemo(() => {
    const registered = new Map((definition?.columns ?? []).map(column => [column.key, column]));
    return layoutColumns.map((column) => {
      const metadata = registered.get(column.key);
      return metadata
        ? {
            ...column,
            locked: column.locked ?? metadata.locked,
            defaultPin: column.defaultPin === undefined ? metadata.defaultPin : column.defaultPin,
          }
        : column;
    });
  }, [definition, layoutColumns]);
  // Effective columns = operator's saved show/hide + order applied to the
  // registered columns. Tables without a layout entry pass through unchanged, so
  // consoles that don't opt in keep their original column order/visibility.
  const effectiveColumns = useMemo(
    () => resolveColumnLayout(preferences, tableKey, registeredColumns, layoutLockedKeys(tableKey)),
    [preferences.columnLayout, registeredColumns, tableKey],
  );
  const [widths, setWidths] = useState(() => normalizeColumnWidths(effectiveColumns));
  const storageKey = useMemo(() => businessTableColumnStorageKey(tableKey), [tableKey]);
  const hydrationKey = useMemo(
    () => `${storageKey}:${JSON.stringify(effectiveColumns)}`,
    [effectiveColumns, storageKey],
  );
  const [hydratedKey, setHydratedKey] = useState("");
  const endResizeRef = useRef<((commit: boolean) => void) | null>(null);
  const [viewportWidth, setViewportWidth] = useState(0);
  const [container, attachScrollContainer] = useState<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!container) return;
    const header = (event: Event) => (event.target as Element)?.closest<HTMLElement>("th[data-column-key]");
    const start = (event: DragEvent) => {
      const th = header(event);
      if (!th) return;
      if (th.dataset.columnLocked === "true" || (event.target as Element).closest("button,input,select")) { event.preventDefault(); return; }
      event.dataTransfer?.setData("application/x-mu-table-column", `${tableKey}:${th.dataset.columnKey}`);
      if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
    };
    const over = (event: DragEvent) => { if (header(event)?.dataset.columnLocked !== "true" && event.dataTransfer?.types.includes("application/x-mu-table-column")) event.preventDefault(); };
    const drop = (event: DragEvent) => {
      const target = header(event)?.dataset.columnKey;
      const raw = event.dataTransfer?.getData("application/x-mu-table-column") ?? "";
      if (!target || !raw.startsWith(`${tableKey}:`)) return;
      event.preventDefault();
      const current = readDisplayPreferences();
      const all = resolveColumnOrder(current, tableKey, registeredColumns).map(c => c.key);
      const order = moveTableColumn(all, raw.slice(tableKey.length + 1), target, registeredColumns.filter(c => c.locked).map(c => c.key));
      publishDisplayPreferences({...current, columnLayout: {...current.columnLayout, [tableKey]: {...current.columnLayout?.[tableKey], order, hidden: current.columnLayout?.[tableKey]?.hidden ?? []}}});
    };
    container.addEventListener("dragstart", start);
    container.addEventListener("dragover", over);
    container.addEventListener("drop", drop);
    return () => {
      container.removeEventListener("dragstart", start);
      container.removeEventListener("dragover", over);
      container.removeEventListener("drop", drop);
    };
  }, [container, tableKey, registeredColumns]);

  useEffect(() => {
    let stored = null;
    try { stored = parseColumnWidthMap(window.localStorage.getItem(storageKey)); } catch { /* Use default widths. */ }
    storedWidthsRef.current.set(storageKey, stored ?? {});
    persistedWidthsRef.current.set(storageKey, JSON.stringify(stored ?? {}));
    const next = normalizeColumnWidths(effectiveColumns, stored);
    setWidths((current) => current.length === next.length && current.every((width, index) => width === next[index]) ? current : next);
    setHydratedKey(hydrationKey);
    return () => endResizeRef.current?.(true);
  }, [effectiveColumns, hydrationKey, storageKey]);

  function persistWidths(nextWidths: number[]) {
    // Preserve widths of temporarily hidden columns without extra storage reads.
    const next = { ...storedWidthsRef.current.get(storageKey), ...columnWidthsToMap(effectiveColumns, nextWidths) };
    const serialized = JSON.stringify(next);
    if (persistedWidthsRef.current.get(storageKey) === serialized) return;
    try { window.localStorage.setItem(storageKey, serialized); } catch { /* Keep in memory only. */ }
    storedWidthsRef.current.set(storageKey, next);
    persistedWidthsRef.current.set(storageKey, serialized);
  }

  useEffect(() => {
    if (!container) {
      setViewportWidth(0);
      return;
    }
    const updateWidth = () => setViewportWidth(container.clientWidth);
    updateWidth();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateWidth);
      return () => window.removeEventListener("resize", updateWidth);
    }
    const observer = new ResizeObserver(updateWidth);
    observer.observe(container);
    return () => observer.disconnect();
  }, [container]);

  const requestedPins = useMemo(
    () => resolveColumnPins(effectiveColumns, preferences.columnLayout?.[tableKey]?.pins),
    [effectiveColumns, preferences.columnLayout, tableKey],
  );
  const pins = useMemo(
    () => fitColumnPinsToWidth(effectiveColumns, widths, requestedPins, viewportWidth),
    [effectiveColumns, requestedPins, viewportWidth, widths],
  );
  const pinnedOffsets = useMemo(
    () => computePinnedOffsets(effectiveColumns, widths, pins),
    [effectiveColumns, pins, widths],
  );
  const getPinnedCellState = useCallback(
    (columnKey: string, style?: CSSProperties): PersistentBusinessTableCellState => {
      const pin = pins[columnKey];
      const pinEdge =
        pinnedOffsets.leftEdgeKey === columnKey
          ? "left"
          : pinnedOffsets.rightEdgeKey === columnKey
            ? "right"
            : undefined;
      if (!pin) {
        return { style };
      }
      return {
        pin,
        pinEdge,
        style: {
          ...style,
          "--business-table-pin-offset": `${pinnedOffsets[pin][columnKey] ?? 0}px`,
        } as CSSProperties,
      };
    },
    [pinnedOffsets, pins],
  );

  function resetWidths() {
    if (hydratedKey !== hydrationKey) return;
    endResizeRef.current?.(false);
    const next = normalizeColumnWidths(effectiveColumns);
    setWidths(next);
    persistWidths(next);
  }

  function startResize(index: number, event: PointerEvent<HTMLElement>) {
    if (event.button !== 0 || hydratedKey !== hydrationKey || endResizeRef.current) return;
    event.preventDefault();
    const column = effectiveColumns[index];
    const startX = event.clientX;
    const startWidth = widths[index] ?? column.width;
    const pointerId = event.pointerId;
    let latestWidth = startWidth;
    let previewWidth = startWidth;
    let frame: number | null = null;

    function preview() {
      frame = null;
      if (latestWidth === previewWidth) return;
      previewWidth = latestWidth;
      const next = [...widths];
      next[index] = latestWidth;
      setWidths(next);
    }

    function onPointerMove(moveEvent: globalThis.PointerEvent) {
      if (moveEvent.pointerId !== pointerId) return;
      latestWidth = clampColumnWidth(column, startWidth + moveEvent.clientX - startX);
      if (frame === null && latestWidth !== previewWidth) frame = window.requestAnimationFrame(preview);
    }

    function finish(commit: boolean) {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerEnd);
      window.removeEventListener("pointercancel", onPointerEnd);
      window.removeEventListener("blur", onBlur);
      if (frame !== null) window.cancelAnimationFrame(frame);
      endResizeRef.current = null;
      if (!commit) return;
      preview();
      if (latestWidth !== startWidth) {
        const next = [...widths];
        next[index] = latestWidth;
        persistWidths(next);
      }
    }

    function onPointerEnd(endEvent: globalThis.PointerEvent) {
      if (endEvent.pointerId === pointerId) finish(true);
    }

    function onBlur() {
      finish(true);
    }

    endResizeRef.current = finish;
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerEnd);
    window.addEventListener("pointercancel", onPointerEnd);
    window.addEventListener("blur", onBlur);
  }

  return {
    attachScrollContainer,
    columns: effectiveColumns,
    widths,
    pins,
    pinnedOffsets,
    getPinnedCellState,
    tableStyle: { "--business-table-width": `${sumColumnWidths(widths)}px` } as CSSProperties,
    resetWidths,
    startResize,
    columnSettings: definition ? {
      tableKey, label: definition.label, columns: registeredColumns,
      activePins: pins,
      getGeometry: () => ({
        tableKey, label: definition.label, columns: registeredColumns,
        widths: {
          ...storedWidthsRef.current.get(storageKey),
          ...(hydratedKey === hydrationKey ? columnWidthsToMap(effectiveColumns, widths) : {}),
        },
        viewportWidth: container?.clientWidth ?? 0,
      }),
    } satisfies TableColumnSettingsControls : undefined,
  };
}

export type PersistentBusinessTableCellState = {
  pin?: "left" | "right";
  pinEdge?: "left" | "right";
  style?: CSSProperties;
};

export type GetPersistentBusinessTableCellState = (
  columnKey: string,
  style?: CSSProperties,
) => PersistentBusinessTableCellState;

type PersistentTableCellProps = ComponentPropsWithoutRef<"td"> & {
  "data-column-key"?: string;
  "data-pin"?: "left" | "right";
  "data-pin-edge"?: "left" | "right";
};

export function PersistentTableCells({
  children,
  columns,
  getPinnedCellState,
  sourceColumns = columns,
}: {
  children: ReactNode;
  columns: BusinessTableColumn[];
  getPinnedCellState: GetPersistentBusinessTableCellState;
  sourceColumns?: BusinessTableColumn[];
}) {
  const unwrappedChildren =
    isValidElement<{ children?: ReactNode }>(children) && children.type === Fragment
      ? children.props.children
      : children;
  const sourceCells = Children.toArray(unwrappedChildren);
  const cellsByKey = new Map(sourceColumns.map((column, index) => [column.key, sourceCells[index]]));

  return (
    <>
      {columns.map((column) => {
        const cell = cellsByKey.get(column.key);
        if (!isValidElement(cell) || cell.type !== "td") {
          return cell ?? null;
        }
        const typedCell = cell as ReactElement<PersistentTableCellProps>;
        const pinState = getPinnedCellState(column.key, typedCell.props.style);
        return cloneElement(typedCell, {
          "data-column-key": column.key,
          "data-pin": pinState.pin,
          "data-pin-edge": pinState.pinEdge,
          key: typedCell.key ?? column.key,
          style: pinState.style,
        });
      })}
    </>
  );
}

export function PersistentTableColGroup({
  columns,
  widths,
}: {
  columns: BusinessTableColumn[];
  widths: number[];
}) {
  return (
    <colgroup>
      {columns.map((column, index) => (
        <col key={column.key} style={{ width: `${widths[index] ?? column.width}px` }} />
      ))}
    </colgroup>
  );
}

export function ResizableHeaderCell({
  column,
  index,
  className,
  style,
  pin,
  pinEdge,
  onResizeStart,
}: {
  column: BusinessTableColumn;
  index: number;
  className?: string;
  style?: CSSProperties;
  pin?: "left" | "right";
  pinEdge?: "left" | "right";
  onResizeStart: (index: number, event: PointerEvent<HTMLElement>) => void;
}) {
  return (
    <th
      draggable={!column.locked}
      data-column-key={column.key}
      data-column-locked={Boolean(column.locked)}
      className={["resizableHeaderCell", className].filter(Boolean).join(" ")}
      data-pin={pin}
      data-pin-edge={pinEdge}
      scope="col"
      style={style}
    >
      <span>{column.label}</span>
      <button
        aria-label={`调整${column.label}列宽`}
        className="columnResizeHandle"
        type="button"
        onPointerDown={(event) => onResizeStart(index, event)}
      />
    </th>
  );
}

export function TableColumnWidthToolbar({ onReset, columnSettings }: {
  onReset: () => void;
  columnSettings?: TableColumnSettingsControls;
}) {
  return (
    <div className="tableWidthToolbar">
      {columnSettings ? <TableColumnSettings {...columnSettings} /> : null}
      <button className="secondaryButton denseTableButton" type="button" onClick={onReset}>
        重置列宽
      </button>
    </div>
  );
}
