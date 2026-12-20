"use client";

import { getCoreRowModel, useReactTable, type ColumnDef } from "@tanstack/react-table";
import { Fragment, useCallback, useMemo } from "react";
import type React from "react";
import type { ComponentPropsWithoutRef, CSSProperties, ReactElement, ReactNode } from "react";

import { TableSkeletonRows } from "@/components/BusinessSkeleton";
import {
  type GetPersistentBusinessTableCellState,
  PersistentTableColGroup,
  ResizableHeaderCell,
  usePersistentBusinessTableColumns,
} from "@/components/PersistentBusinessTable";
import type { TableColumnSettingsControls } from "./TableColumnSettings";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import {
  resolveEffectiveTableDensity,
  tableDensityCssVariables,
  type TableDensity,
} from "@/lib/displayPreferences";
import { useDisplayPreferences } from "@/components/useDisplayPreferences";
import { useTableCellHighlight } from "@/components/useTableCellHighlight";

export type BusinessDataTableColumn<Row> = BusinessTableColumn & {
  cell: (row: Row, columnKey: string, rowIndex: number) => ReactNode;
  headerCell?: (column: BusinessTableColumn, columnIndex: number) => ReactNode;
  headerClassName?:
    | string
    | ((column: BusinessTableColumn, columnIndex: number, widths: number[], columns: BusinessTableColumn[]) => string);
  headerStyle?:
    | CSSProperties
    | ((
        column: BusinessTableColumn,
        columnIndex: number,
        widths: number[],
        columns: BusinessTableColumn[],
      ) => CSSProperties | undefined);
  className?: string | ((row: Row, columnKey: string, rowIndex: number, columnIndex: number) => string);
  style?:
    | CSSProperties
    | ((
        row: Row,
        columnKey: string,
        rowIndex: number,
        columnIndex: number,
        widths: number[],
        columns: BusinessTableColumn[],
      ) => CSSProperties | undefined);
};

export type BusinessDataTableProps<Row> = {
  tableKey: string;
  ariaLabel: string;
  columns: BusinessDataTableColumn<Row>[];
  rows: Row[];
  getRowKey: (row: Row, index: number) => string;
  loading?: boolean;
  skeletonRows?: number;
  emptyText?: string;
  className?: string;
  wrapClassName?: string;
  tableClassName?: string;
  defaultDensity?: TableDensity;
  highlightActiveCell?: boolean;
  scrollContainerRef?: (element: HTMLDivElement | null) => void;
  onPaste?: (event: React.ClipboardEvent<HTMLTableElement>, visibleColumns: BusinessTableColumn[]) => void;
  toolbar?: (controls: { resetWidths: () => void; columnSettings?: TableColumnSettingsControls }) => ReactNode;
  rowClassName?: string | ((row: Row, rowIndex: number) => string);
  rowRole?: string | ((row: Row, rowIndex: number) => string | undefined);
  rowTabIndex?: number | ((row: Row, rowIndex: number) => number | undefined);
  onRowClick?: (row: Row, rowIndex: number, event: React.MouseEvent<HTMLTableRowElement>) => void;
  onRowMouseEnter?: (row: Row, rowIndex: number, event: React.MouseEvent<HTMLTableRowElement>) => void;
  onRowFocus?: (row: Row, rowIndex: number, event: React.FocusEvent<HTMLTableRowElement>) => void;
  onRowKeyDown?: (row: Row, rowIndex: number, event: React.KeyboardEvent<HTMLTableRowElement>) => void;
  renderRow?: (row: Row, rowIndex: number, element: ReactElement<ComponentPropsWithoutRef<"tr">>) => ReactNode;
  renderAfterRow?: (
    row: Row,
    rowIndex: number,
    visibleColumnCount: number,
    visibleColumns: BusinessTableColumn[],
    visibleWidths: number[],
    getPinnedCellState: GetPersistentBusinessTableCellState,
  ) => ReactNode;
};

function joinClasses(...classes: Array<string | undefined | false>): string | undefined {
  const className = classes.filter(Boolean).join(" ");
  return className || undefined;
}

export function BusinessDataTable<Row>({
  tableKey,
  ariaLabel,
  columns,
  rows,
  getRowKey,
  loading = false,
  skeletonRows = 7,
  emptyText = "暂无数据",
  className,
  wrapClassName,
  tableClassName,
  defaultDensity,
  highlightActiveCell = false,
  scrollContainerRef,
  onPaste,
  toolbar,
  rowClassName,
  rowRole,
  rowTabIndex,
  onRowClick,
  onRowMouseEnter,
  onRowFocus,
  onRowKeyDown,
  renderRow,
  renderAfterRow,
}: BusinessDataTableProps<Row>) {
  const displayPreferences = useDisplayPreferences();
  const effectiveDensity = resolveEffectiveTableDensity(displayPreferences, defaultDensity);
  const densityStyle = tableDensityCssVariables(displayPreferences, defaultDensity, tableKey) as CSSProperties;
  const tableRef = useTableCellHighlight(highlightActiveCell);
  const persistentTable = usePersistentBusinessTableColumns(tableKey, columns);
  const { attachScrollContainer } = persistentTable;
  const setScrollContainerRef = useCallback((element: HTMLDivElement | null) => {
    attachScrollContainer(element);
    scrollContainerRef?.(element);
  }, [attachScrollContainer, scrollContainerRef]);
  const columnByKey = new Map(columns.map((column) => [column.key, column]));
  const tableColumns = useMemo<Array<ColumnDef<Row>>>(() => persistentTable.columns.map((column) => ({
    id: column.key,
  })), [persistentTable.columns]);
  const table = useReactTable({
    columns: tableColumns,
    data: rows,
    getCoreRowModel: getCoreRowModel(),
    getRowId: getRowKey,
  });
  const visibleRows = table.getRowModel().rows;
  const visibleColumnCount = Math.max(1, persistentTable.columns.length);

  const tableNode = (
      <div
        data-business-table-scroll-container="true"
        data-effective-table-density={effectiveDensity}
        ref={setScrollContainerRef}
        className={joinClasses(
          "denseBusinessTableWrap",
          className,
          wrapClassName,
        )}
        style={densityStyle}
      >
      <table
        ref={tableRef}
        aria-label={ariaLabel}
        className={joinClasses("denseBusinessTable", "resizableBusinessTable", tableClassName)}
        onPaste={onPaste ? event => onPaste(event, persistentTable.columns) : undefined}
        style={persistentTable.tableStyle}
      >
        <PersistentTableColGroup columns={persistentTable.columns} widths={persistentTable.widths} />
        <thead>
          <tr>
            {persistentTable.columns.map((column, index) => {
              const businessColumn = columnByKey.get(column.key);
              const headerContent = businessColumn?.headerCell?.(column, index);
              const headerClassName =
                typeof businessColumn?.headerClassName === "function"
                  ? businessColumn.headerClassName(column, index, persistentTable.widths, persistentTable.columns)
                  : businessColumn?.headerClassName;
              const headerStyle =
                typeof businessColumn?.headerStyle === "function"
                  ? businessColumn.headerStyle(column, index, persistentTable.widths, persistentTable.columns)
                  : businessColumn?.headerStyle;
              const pinState = persistentTable.getPinnedCellState(column.key, headerStyle);
              if (headerContent === undefined) {
                return (
                  <ResizableHeaderCell
                    className={headerClassName}
                    column={column}
                    index={index}
                    key={column.key}
                    onResizeStart={persistentTable.startResize}
                    pin={pinState.pin}
                    pinEdge={pinState.pinEdge}
                    style={pinState.style}
                  />
                );
              }
              return (
                <th
                  draggable={!column.locked}
                  data-column-key={column.key}
                  data-column-locked={Boolean(column.locked)}
                  className={joinClasses("resizableHeaderCell", headerClassName)}
                  data-pin={pinState.pin}
                  data-pin-edge={pinState.pinEdge}
                  key={column.key}
                  scope="col"
                  style={pinState.style}
                >
                  <span>{headerContent}</span>
                  <button
                    aria-label={`调整${column.label}列宽`}
                    className="columnResizeHandle"
                    type="button"
                    onPointerDown={(event) => persistentTable.startResize(index, event)}
                  />
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {loading && !visibleRows.length ? (
            <TableSkeletonRows columns={visibleColumnCount} rows={skeletonRows} />
          ) : visibleRows.length ? (
            visibleRows.map((row) => {
              const resolvedRowRole = typeof rowRole === "function" ? rowRole(row.original, row.index) : rowRole;
              const resolvedRowTabIndex =
                typeof rowTabIndex === "function" ? rowTabIndex(row.original, row.index) : rowTabIndex;
              const rowElement = (
                  <tr
                    data-row-key={row.id}
                    className={
                      typeof rowClassName === "function" ? rowClassName(row.original, row.index) : rowClassName
                    }
                    role={resolvedRowRole}
                    tabIndex={resolvedRowTabIndex}
                    onClick={onRowClick ? (event) => onRowClick(row.original, row.index, event) : undefined}
                    onMouseEnter={
                      onRowMouseEnter ? (event) => onRowMouseEnter(row.original, row.index, event) : undefined
                    }
                    onFocus={onRowFocus ? (event) => onRowFocus(row.original, row.index, event) : undefined}
                    onKeyDown={
                      onRowKeyDown ? (event) => onRowKeyDown(row.original, row.index, event) : undefined
                    }
                  >
                    {row.getVisibleCells().map((cell, cellIndex) => {
                      const businessColumn = columnByKey.get(cell.column.id);
                      const cellClassName =
                        typeof businessColumn?.className === "function"
                          ? businessColumn.className(row.original, cell.column.id, row.index, cellIndex)
                          : businessColumn?.className;
                      const cellStyle =
                        typeof businessColumn?.style === "function"
                          ? businessColumn.style(
                              row.original,
                              cell.column.id,
                              row.index,
                              cellIndex,
                              persistentTable.widths,
                              persistentTable.columns,
                            )
                          : businessColumn?.style;
                      const pinState = persistentTable.getPinnedCellState(cell.column.id, cellStyle);
                      return (
                        <td
                          data-column-key={cell.column.id}
                          className={cellClassName}
                          data-pin={pinState.pin}
                          data-pin-edge={pinState.pinEdge}
                          key={cell.id}
                          style={pinState.style}
                        >
                          {businessColumn?.cell(row.original, cell.column.id, row.index) ?? null}
                        </td>
                      );
                    })}
                  </tr>
              );
              return (
                <Fragment key={row.id}>
                  {renderRow ? renderRow(row.original, row.index, rowElement) : rowElement}
                  {renderAfterRow?.(
                    row.original,
                    row.index,
                    visibleColumnCount,
                    persistentTable.columns,
                    persistentTable.widths,
                    persistentTable.getPinnedCellState,
                  )}
                </Fragment>
              );
            })
          ) : (
            <tr>
              <td className="businessTableEmptyCell" colSpan={visibleColumnCount}>
                {emptyText}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      </div>
  );

  return (
    <>
      {toolbar?.({ resetWidths: persistentTable.resetWidths, columnSettings: persistentTable.columnSettings })}
      {tableNode}
    </>
  );
}
