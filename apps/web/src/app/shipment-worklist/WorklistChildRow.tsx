import { memo, type ReactNode } from "react";

import {
  PersistentTableCells,
  type GetPersistentBusinessTableCellState,
} from "@/components/PersistentBusinessTable";
import type { BusinessTableColumn } from "@/lib/businessTableColumns";
import type { WorklistRow } from "@/lib/shipmentWorkflow";

type WorklistChildRowProps = {
  row: WorklistRow;
  className: string;
  visibleColumns: BusinessTableColumn[];
  layoutKey: string;
  renderStateKey: string;
  getPinnedCellState: GetPersistentBusinessTableCellState;
  cellClassName: (columnKey: string) => string;
  renderCell: (row: WorklistRow, columnKey: string) => ReactNode;
};

export const WorklistChildRow = memo(function WorklistChildRow({
  row,
  className,
  visibleColumns,
  getPinnedCellState,
  cellClassName,
  renderCell,
}: WorklistChildRowProps) {
  return (
    <tr className={className} data-row-key={`row:${row.row_id}`}>
      <PersistentTableCells columns={visibleColumns} getPinnedCellState={getPinnedCellState}>
        {visibleColumns.map((column) => (
          <td className={cellClassName(column.key)} key={`${row.row_id}:${column.key}`}>
            {renderCell(row, column.key)}
          </td>
        ))}
      </PersistentTableCells>
    </tr>
  );
}, (previous, next) => (
  previous.row === next.row
  && previous.className === next.className
  && previous.layoutKey === next.layoutKey
  && previous.renderStateKey === next.renderStateKey
));
