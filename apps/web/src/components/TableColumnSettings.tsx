"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useDisplayPreferences } from "./useDisplayPreferences";
import { useChangeBusinessTableLayout } from "./useChangeBusinessTableLayout";
import { resolveColumnPins, type BusinessColumnPin, type ResolvedBusinessColumnPins } from "@/lib/businessTableColumns";
import type { BusinessTableLayoutGeometry } from "@/lib/businessTableLayout";
import { isColumnHidden, resolveColumnOrder } from "@/lib/displayPreferences";

export type TableColumnSettingsControls = Pick<BusinessTableLayoutGeometry, "tableKey" | "label" | "columns"> & {
  getGeometry: () => BusinessTableLayoutGeometry;
  activePins: ResolvedBusinessColumnPins;
};

export function TableColumnSettings({ tableKey, label, columns, getGeometry, activePins }: TableColumnSettingsControls) {
  const preferences = useDisplayPreferences();
  const changeLayout = useChangeBusinessTableLayout(preferences);
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const ordered = open ? resolveColumnOrder(preferences, tableKey, columns) : [];
  const requested = resolveColumnPins(ordered, preferences.columnLayout[tableKey]?.pins);

  useLayoutEffect(() => {
    if (!open || !panel.current || !trigger.current) return;
    const button = trigger.current;
    const popup = panel.current;
    function position() {
      const anchor = button.getBoundingClientRect();
      const width = Math.min(340, window.innerWidth - 16);
      const anchorTop = Math.max(8, Math.min(anchor.top, window.innerHeight - 8));
      const anchorBottom = Math.max(8, Math.min(anchor.bottom, window.innerHeight - 8));
      const below = window.innerHeight - anchorBottom - 14;
      const above = anchorTop - 14;
      const placeBelow = below >= Math.min(400, above);
      const available = Math.max(above, below);
      const left = Math.max(8, Math.min(anchor.right - width, window.innerWidth - width - 8));
      const maxHeight = Math.min(440, available < 148 ? window.innerHeight - 16 : placeBelow ? below : above);
      popup.style.width = `${width}px`;
      popup.style.left = `${left}px`;
      popup.style.maxHeight = `${maxHeight}px`;
      popup.style.top = available < 148 ? "8px" : placeBelow ? `${anchorBottom + 6}px` : "auto";
      popup.style.bottom = available >= 148 && !placeBelow ? `${window.innerHeight - anchorTop + 6}px` : "auto";
    }
    function closeOnOutside(event: PointerEvent) {
      if (event.target instanceof Node && !popup.contains(event.target) && !button.contains(event.target)) setOpen(false);
    }
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      button.focus({ preventScroll: true });
    }
    position();
    popup.focus({ preventScroll: true });
    window.addEventListener("scroll", position, { capture: true, passive: true });
    window.addEventListener("resize", position);
    document.addEventListener("pointerdown", closeOnOutside, true);
    document.addEventListener("keydown", closeOnEscape, true);
    return () => {
      window.removeEventListener("scroll", position, true);
      window.removeEventListener("resize", position);
      document.removeEventListener("pointerdown", closeOnOutside, true);
      document.removeEventListener("keydown", closeOnEscape, true);
    };
  }, [open]);

  return (
    <>
      <button ref={trigger} type="button" className="secondaryButton denseTableButton"
        aria-expanded={open} aria-haspopup="dialog" aria-controls={open ? panelId : undefined}
        onClick={() => {
          if (open) trigger.current?.focus({ preventScroll: true });
          setOpen(!open);
        }}>
        列设置
      </button>
      {open && createPortal(
        <div ref={panel} id={panelId} role="dialog" aria-label={`${label}列设置`} tabIndex={-1} className="tableColumnSettingsPanel">
          <strong>列设置</strong>
          <div className="tableColumnSettingsRows">
            {ordered.map(column => {
              const hidden = !column.locked && isColumnHidden(preferences, tableKey, column.key);
              const desiredPin = requested[column.key];
              const pending = !hidden && desiredPin && activePins[column.key] !== desiredPin;
              return (
                <div key={column.key} className="tableColumnSettingsRow">
                  <label>
                    <input type="checkbox" checked={!hidden} disabled={column.locked}
                      aria-label={`显示${column.label}`}
                      onChange={() => changeLayout(getGeometry(), { kind: "visibility", key: column.key })} />
                    <span>{column.label}</span>
                  </label>
                  <select aria-label={`${column.label}固定位置`} value={desiredPin ?? ""}
                    aria-describedby={pending ? `${panelId}-${column.key}` : undefined}
                    disabled={hidden && !desiredPin}
                    onChange={event => changeLayout(getGeometry(), {
                      kind: "pin", key: column.key, pin: (event.target.value || null) as BusinessColumnPin,
                    })}>
                    <option value="">不固定</option>
                    <option value="left" disabled={hidden}>左固定</option>
                    <option value="right" disabled={hidden}>右固定</option>
                  </select>
                  {pending ? <small id={`${panelId}-${column.key}`}>当前宽度不足，暂未固定</small> : null}
                </div>
              );
            })}
          </div>
          <button type="button" className="secondaryButton denseTableButton"
            onClick={() => changeLayout(getGeometry(), { kind: "reset" })}>恢复默认列布局</button>
        </div>,
        document.body,
      )}
    </>
  );
}
