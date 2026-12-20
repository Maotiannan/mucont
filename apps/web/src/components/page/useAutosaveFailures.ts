"use client";

import { useCallback, useState } from "react";

/** Save errors belong to records, not to unrelated reads/uploads on the page. */
export function useAutosaveFailures() {
  const [failedKeys, setFailedKeys] = useState<ReadonlySet<string>>(() => new Set());
  const report = useCallback((key: string, failed: boolean) => {
    setFailedKeys(current => {
      if (current.has(key) === failed) return current;
      const next = new Set(current);
      if (failed) next.add(key);
      else next.delete(key);
      return next;
    });
  }, []);
  const reset = useCallback(() => setFailedKeys(current => current.size ? new Set() : current), []);
  return { failedKeys, report, reset };
}
