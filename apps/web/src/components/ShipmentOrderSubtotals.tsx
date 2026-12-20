"use client";

import { closestCenter, DndContext, KeyboardSensor, PointerSensor, useSensor, useSensors } from "@dnd-kit/core";
import { SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { GripVertical } from "lucide-react";
import type { ReactNode } from "react";
import { SortableBusinessTableRow } from "@/components/SortableBusinessTableRow";
import { moveShipmentGroup } from "@/lib/shipmentGroupOrder";
import { shipmentSummaryNumber } from "@/lib/shipmentSummaryDisplay";

export type ShipmentOrderSubtotal = {
  orderNo: string;
  displayOrderNo?: string;
  salesTotal: number;
  purchaseTotal: number;
  packages: number;
  grossWeight: number;
  netWeight: number;
  cbm: number;
};

const sortableId = (key: string) => `order:${JSON.stringify(key)}`;
export type SubtotalColumn = { key: string; label: ReactNode; renderCell: (item: ShipmentOrderSubtotal) => ReactNode };

export function ShipmentOrderSubtotals({ items, disabled, saving, onReorder, feedback, extraColumn, freightColumn, renderOrderNo, trailingColumns = [] }: {
  items: ShipmentOrderSubtotal[];
  disabled: boolean;
  saving: boolean;
  onReorder: (sequence: string[]) => void;
  feedback: { text: string; failed: boolean } | null;
  extraColumn?: { label: ReactNode; renderCell: (item: ShipmentOrderSubtotal) => ReactNode };
  freightColumn?: { label: ReactNode; renderCell: (item: ShipmentOrderSubtotal) => ReactNode };
  renderOrderNo?: (item: ShipmentOrderSubtotal) => ReactNode;
  trailingColumns?: SubtotalColumn[];
}) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const keys = items.map(item => item.orderNo);
  const ids = keys.map(sortableId);
  return (
    <section className="shipmentOrderSubtotals" aria-label="按 ORDER NO 小计" aria-busy={saving}>
      <span className="shipmentGroupOrderStatus" data-failed={feedback?.failed || undefined} role={feedback?.failed ? "alert" : "status"} aria-live="polite">
        {saving ? "正在保存排序…" : feedback?.text || "拖动 ORDER NO 手柄调整整组顺序，松开后自动保存"}
      </span>
      <DndContext sensors={sensors} collisionDetection={closestCenter}
        accessibility={{ screenReaderInstructions: { draggable: "按空格开始移动 ORDER NO，按上下方向键调整，按空格保存，按 Escape 取消。" } }}
        onDragEnd={({ active, over }) => {
          if (disabled || !over || active.id === over.id) return;
          const from = ids.indexOf(String(active.id));
          const to = ids.indexOf(String(over.id));
          if (from >= 0 && to >= 0) onReorder(moveShipmentGroup(keys, keys[from], keys[to]));
        }}>
        <table>
          <thead><tr><th>ORDER NO</th><th>销售总价<br />USD</th>{freightColumn ? <th>{freightColumn.label}</th> : null}<th>采购总价<br />RMB</th><th>总件数<br />外箱数</th><th>总毛重</th><th>总净重</th><th>总体积<br />CBM</th>{extraColumn ? <th>{extraColumn.label}</th> : null}{trailingColumns.map(column => <th key={column.key}>{column.label}</th>)}</tr></thead>
          <SortableContext items={ids} strategy={verticalListSortingStrategy}>
            <tbody>{items.map(subtotal => (
              <SortableBusinessTableRow key={subtotal.orderNo} id={sortableId(subtotal.orderNo)} disabled={disabled || items.length < 2} data-order-no={subtotal.orderNo}>
                {({ attributes, listeners, setActivatorNodeRef }) => <>
                  <th scope="row"><span className="shipmentGroupOrderLabel">
                    <button {...attributes} {...listeners} ref={setActivatorNodeRef} type="button" className="shipmentGroupDragHandle"
                      disabled={disabled || items.length < 2} aria-label={`拖动排序 ${subtotal.displayOrderNo || subtotal.orderNo || "未填写 ORDER NO"}`}
                      title="拖动调整顺序；也可按空格后使用上下方向键">
                      <GripVertical aria-hidden="true" size={14} />
                    </button>
                    {renderOrderNo ? renderOrderNo(subtotal) : subtotal.displayOrderNo || subtotal.orderNo || "未填写 ORDER NO"}
                  </span></th>
                  <td>{shipmentSummaryNumber(subtotal.salesTotal)}</td>
                  {freightColumn ? <td>{freightColumn.renderCell(subtotal)}</td> : null}
                  <td>{shipmentSummaryNumber(subtotal.purchaseTotal)}</td>
                  <td>{shipmentSummaryNumber(subtotal.packages)}</td>
                  <td>{shipmentSummaryNumber(subtotal.grossWeight)}</td>
                  <td>{shipmentSummaryNumber(subtotal.netWeight)}</td>
                  <td>{shipmentSummaryNumber(subtotal.cbm, true)}</td>
                  {extraColumn ? <td>{extraColumn.renderCell(subtotal)}</td> : null}
                  {trailingColumns.map(column => <td key={column.key}>{column.renderCell(subtotal)}</td>)}
                </>}
              </SortableBusinessTableRow>
            ))}</tbody>
          </SortableContext>
        </table>
      </DndContext>
    </section>
  );
}
