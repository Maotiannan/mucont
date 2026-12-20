"use client";

import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, InputHTMLAttributes, KeyboardEvent, RefObject } from "react";
import { findAdjacentColumnControl } from "@/lib/gridNavigation";

type DenseEditableCellProps = {
  ariaLabel: string;
  value: string;
  multiline?: boolean;
  className?: string;
  error?: string | null;
  disabled?: boolean;
  inputMode?: InputHTMLAttributes<HTMLInputElement>["inputMode"];
  inputAttributes?: Record<string, string | number | undefined>;
  onDraftChange?: (nextValue: string) => void;
  onCommit: (nextValue: string) => Promise<void> | void;
};

export function DenseReadonlyCell({
  value,
  className,
  title,
}: {
  value: string | number | null | undefined;
  className?: string;
  title?: string;
}) {
  const text = value === null || value === undefined || value === "" ? "—" : String(value);
  return (
    <span className={["denseReadonlyCell", className].filter(Boolean).join(" ")} title={title ?? text}>
      {text}
    </span>
  );
}

export function DenseEditableCell({
  ariaLabel,
  value,
  multiline = false,
  className,
  error,
  disabled = false,
  inputMode,
  inputAttributes,
  onDraftChange,
  onCommit,
}: DenseEditableCellProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [localError, setLocalError] = useState<string | null>(null);
  const originalValueRef = useRef(value);
  const editRunRef = useRef(0);
  const editFinishedRef = useRef(false);
  const controlRef = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const visibleError = localError ?? error ?? null;

  useEffect(() => {
    if (!editing) {
      setDraft(value);
      originalValueRef.current = value;
    }
  }, [editing, value]);

  useEffect(() => {
    if (!editing) return;
    const frame = window.requestAnimationFrame(() => controlRef.current?.focus());
    return () => window.cancelAnimationFrame(frame);
  }, [editing]);

  function openEditor() {
    if (disabled) {
      return;
    }
    editRunRef.current += 1;
    editFinishedRef.current = false;
    originalValueRef.current = value;
    setDraft(value);
    setLocalError(null);
    setEditing(true);
  }

  async function commitIfChanged() {
    if (editFinishedRef.current) return;
    editFinishedRef.current = true;
    if (draft === originalValueRef.current) {
      setEditing(false);
      setLocalError(null);
      return;
    }
    const run = ++editRunRef.current;
    const committed = draft;
    originalValueRef.current = committed;
    setEditing(false);
    setLocalError(null);
    try {
      await onCommit(committed);
    } catch (caught) {
      // A late failure must never reopen the editor or steal another cell's focus.
      if (editRunRef.current === run) setLocalError(caught instanceof Error ? caught.message : "保存失败");
    }
  }

  function cancelEdit() {
    editFinishedRef.current = true;
    editRunRef.current += 1;
    onDraftChange?.(originalValueRef.current);
    setDraft(originalValueRef.current);
    setLocalError(null);
    setEditing(false);
  }

  const wrapperClassName = [
    "denseEditableCell",
    visibleError ? "denseEditableCellError" : "",
    className,
  ].filter(Boolean).join(" ");

  if (!editing) {
    return (
      <button
        aria-label={ariaLabel}
        className={["denseEditableCellReadButton", wrapperClassName].filter(Boolean).join(" ")}
        disabled={disabled}
        title={visibleError ? `${value || "—"}\n${visibleError}` : value || "—"}
        type="button"
        onClick={openEditor}
        {...inputAttributes}
      >
        {value || "—"}
      </button>
    );
  }

  const sharedProps = {
    "aria-label": ariaLabel,
    className: ["denseEditableCellEditor", wrapperClassName].filter(Boolean).join(" "),
    disabled,
    title: visibleError ?? undefined,
    value: draft,
    onBlur: commitIfChanged,
    onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => { setDraft(event.target.value); onDraftChange?.(event.target.value); },
    onKeyDown: (event: KeyboardEvent<HTMLInputElement | HTMLTextAreaElement>) => {
      if (event.nativeEvent.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        cancelEdit();
        return;
      }
      if (!multiline && event.key === "Enter") {
        event.preventDefault();
        const next = findAdjacentColumnControl<HTMLButtonElement>(
          event.currentTarget,
          event.shiftKey ? "up" : "down",
          "button.denseEditableCellReadButton:not(:disabled)",
        );
        void commitIfChanged();
        next?.click();
      }
    },
    ...inputAttributes,
  };

  if (multiline) {
    return <textarea ref={controlRef as RefObject<HTMLTextAreaElement>} rows={3} {...sharedProps} />;
  }

  return <input ref={controlRef as RefObject<HTMLInputElement>} inputMode={inputMode} {...sharedProps} />;
}
