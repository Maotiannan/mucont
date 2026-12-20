"use client";

import { useEffect, useState } from "react";

import {
  type DisplayPreferences,
  defaultDisplayPreferences,
  readDisplayPreferences,
  subscribeDisplayPreferences,
} from "@/lib/displayPreferences";

// Live, read-only view of the operator's display preferences. Any component
// that renders computed numbers can use this to re-render the moment the
// operator changes precision in 设置 → 显示偏好.
export function useDisplayPreferences(): DisplayPreferences {
  const [preferences, setPreferences] = useState<DisplayPreferences>(defaultDisplayPreferences);

  useEffect(() => {
    setPreferences(readDisplayPreferences());
    return subscribeDisplayPreferences(setPreferences);
  }, []);

  return preferences;
}
