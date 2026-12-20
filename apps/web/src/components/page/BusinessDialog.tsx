"use client";

import { useEffect, useId, useRef } from "react";
import type { MouseEvent, ReactNode, RefObject } from "react";
import { useAuthSessionSuspended } from "@/app/AuthSessionContext";

const FOCUSABLE_SELECTOR = [
  "button:not([disabled])",
  "[href]",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

const activeBusinessDialogStack: symbol[] = [];
let businessDialogBodyLockCount = 0;
let previousBusinessDialogBodyOverflow = "";

function lockBusinessDialogBody(): () => void {
  if (businessDialogBodyLockCount === 0) {
    previousBusinessDialogBodyOverflow = document.body.style.overflow;
  }
  businessDialogBodyLockCount += 1;
  document.body.style.overflow = "hidden";
  let released = false;
  return () => {
    if (released) {
      return;
    }
    released = true;
    businessDialogBodyLockCount -= 1;
    if (businessDialogBodyLockCount === 0) {
      document.body.style.overflow = previousBusinessDialogBodyOverflow;
    }
  };
}

function joinClasses(...classes: Array<string | undefined | false>): string {
  return classes.filter(Boolean).join(" ");
}

export type BusinessDialogSize = "small" | "medium" | "large" | "wide";
export type BusinessDialogLayer = "standard" | "confirmation";

export type BusinessDialogProps = {
  title: ReactNode;
  description?: ReactNode;
  headerAction?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  initialFocusRef?: RefObject<HTMLElement | null>;
  onCancel?: () => void;
  closeOnBackdrop?: boolean;
  closeOnEscape?: boolean;
  size?: BusinessDialogSize;
  layer?: BusinessDialogLayer;
  className?: string;
  bodyClassName?: string;
};

export function BusinessDialog({
  title,
  description,
  headerAction,
  children,
  footer,
  initialFocusRef,
  onCancel,
  closeOnBackdrop = true,
  closeOnEscape = true,
  size = "medium",
  layer = "standard",
  className,
  bodyClassName,
}: BusinessDialogProps) {
  const suspended = useAuthSessionSuspended();
  const dialogRef = useRef<HTMLElement>(null);
  const dialogTokenRef = useRef(Symbol("business-dialog"));
  const onCancelRef = useRef(onCancel);
  const titleId = useId();
  const descriptionId = useId();

  useEffect(() => {
    onCancelRef.current = onCancel;
  }, [onCancel]);

  useEffect(() => {
    // Opening order and the original opener belong to the mounted dialog, not
    // its active listeners. Reauthentication must not reorder nested dialogs.
    const dialogToken = dialogTokenRef.current;
    const previouslyFocused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    activeBusinessDialogStack.push(dialogToken);
    return () => {
      const stackIndex = activeBusinessDialogStack.lastIndexOf(dialogToken);
      if (stackIndex >= 0) {
        activeBusinessDialogStack.splice(stackIndex, 1);
      }
      previouslyFocused?.focus();
    };
  }, []);

  useEffect(() => {
    if (suspended) return;
    const dialogToken = dialogTokenRef.current;
    const releaseBodyLock = lockBusinessDialogBody();

    const focusFrame = window.requestAnimationFrame(() => {
      if (activeBusinessDialogStack[activeBusinessDialogStack.length - 1] !== dialogToken) return;
      const firstFocusable = dialogRef.current?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR) ?? null;
      (initialFocusRef?.current ?? firstFocusable ?? dialogRef.current)?.focus();
    });

    const handleKeyDown = (event: KeyboardEvent) => {
      // A child may unmount synchronously during Escape. The parent must not
      // consume that same event after becoming the new topmost dialog.
      if (event.defaultPrevented || activeBusinessDialogStack[activeBusinessDialogStack.length - 1] !== dialogToken) {
        return;
      }
      if (event.key === "Escape") {
        event.stopPropagation();
        if (closeOnEscape && onCancelRef.current) {
          event.preventDefault();
          onCancelRef.current();
        }
        return;
      }
      if (event.key !== "Tab") {
        return;
      }
      const focusable = Array.from(
        dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR) ?? [],
      );
      if (!focusable.length) {
        event.preventDefault();
        dialogRef.current?.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && (document.activeElement === first || !dialogRef.current?.contains(document.activeElement))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !dialogRef.current?.contains(document.activeElement))) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.cancelAnimationFrame(focusFrame);
      document.removeEventListener("keydown", handleKeyDown);
      releaseBodyLock();
    };
  }, [closeOnEscape, initialFocusRef, suspended]);

  const cancelFromBackdrop = (event: MouseEvent<HTMLDivElement>) => {
    if (event.target === event.currentTarget && closeOnBackdrop && onCancel) {
      onCancel();
    }
  };

  return (
    <div
      style={suspended ? { display: "none" } : undefined}
      className={joinClasses(
        "businessDialogBackdrop",
        layer === "confirmation" && "businessDialogBackdropConfirmation",
      )}
      onMouseDown={cancelFromBackdrop}
    >
      <section
        aria-describedby={description ? descriptionId : undefined}
        aria-labelledby={titleId}
        aria-modal="true"
        className={joinClasses("businessDialog", `businessDialogSize${size[0].toUpperCase()}${size.slice(1)}`, className)}
        ref={dialogRef}
        role="dialog"
        tabIndex={-1}
      >
        <header className="businessDialogHeader">
          <div className="businessDialogHeading">
            <h2 id={titleId}>{title}</h2>
            {description ? <p id={descriptionId}>{description}</p> : null}
          </div>
          {headerAction ? <div className="businessDialogHeaderAction">{headerAction}</div> : null}
        </header>
        <div className={joinClasses("businessDialogBody", bodyClassName)}>{children}</div>
        {footer ? <footer className="businessDialogFooter">{footer}</footer> : null}
      </section>
    </div>
  );
}
