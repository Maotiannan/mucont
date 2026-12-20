"use client";

import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { createContext, useContext, type ComponentPropsWithoutRef, type ReactNode } from "react";
import { GripVertical } from "lucide-react";

export type SortableBusinessTableHandleProps = Pick<
  ReturnType<typeof useSortable>,
  "attributes" | "listeners" | "setActivatorNodeRef"
>;

type SortableBusinessTableRowProps = Omit<ComponentPropsWithoutRef<"tr">, "children"> & {
  children?: ReactNode | ((handleProps: SortableBusinessTableHandleProps) => ReactNode);
  disabled?: boolean;
  id: string;
};

const SortableHandleContext = createContext<SortableBusinessTableHandleProps | null>(null);

export function SortableBusinessTableDragHandle({ label, disabled }: { label: string; disabled: boolean }) {
  const handle = useContext(SortableHandleContext);
  return <button {...handle?.attributes} {...handle?.listeners} ref={handle?.setActivatorNodeRef}
    type="button" className="shipmentGroupDragHandle" aria-label={label} disabled={disabled}
    title="拖动调整同一 ORDER NO 内顺序；也可按空格后使用上下方向键">
    <GripVertical aria-hidden="true" size={14} />
  </button>;
}

export function SortableBusinessTableRow({
  children,
  className,
  disabled = false,
  id,
  style,
  ...rowProps
}: SortableBusinessTableRowProps) {
  const sortable = useSortable({ id, disabled: disabled || !id });
  const transform = sortable.transform
    ? { ...sortable.transform, x: 0, scaleX: 1, scaleY: 1 }
    : null;
  const resolvedClassName = [className, sortable.isDragging ? "businessSortableRowDragging" : ""]
    .filter(Boolean)
    .join(" ") || undefined;

  const handle = {
    attributes: sortable.attributes,
    listeners: sortable.listeners,
    setActivatorNodeRef: sortable.setActivatorNodeRef,
  };
  return (
    <SortableHandleContext.Provider value={handle}>
    <tr
      {...rowProps}
      className={resolvedClassName}
      ref={sortable.setNodeRef}
      style={{
        ...style,
        transform: CSS.Transform.toString(transform),
        transition: sortable.transition,
      }}
    >
      {typeof children === "function" ? children(handle) : children}
    </tr>
    </SortableHandleContext.Provider>
  );
}
