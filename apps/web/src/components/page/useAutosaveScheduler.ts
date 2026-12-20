"use client";

import { useEffect, useRef } from "react";
import { createAutosaveScheduler } from "../../lib/autosaveScheduler";

export function useAutosaveScheduler(save: (key: string) => Promise<unknown>, onError: (error: unknown) => void) {
  const callbacks = useRef({ save, onError });
  callbacks.current = { save, onError };
  const scheduler = useRef<ReturnType<typeof createAutosaveScheduler> | null>(null);
  if (!scheduler.current) scheduler.current = createAutosaveScheduler(
    key => callbacks.current.save(key), error => callbacks.current.onError(error),
  );
  useEffect(() => () => scheduler.current?.clear(), []);
  return scheduler.current;
}
