"use client";

import { useBusinessNotice } from "@/components/page";
import {
  changeBusinessTableLayout,
  type BusinessTableLayoutChange,
  type BusinessTableLayoutGeometry,
} from "@/lib/businessTableLayout";
import { publishDisplayPreferences, type DisplayPreferences } from "@/lib/displayPreferences";

export function useChangeBusinessTableLayout(preferences: DisplayPreferences) {
  const notice = useBusinessNotice();
  return (geometry: BusinessTableLayoutGeometry, change: BusinessTableLayoutChange) => {
    const next = changeBusinessTableLayout(preferences, geometry, change);
    if (!next) {
      notice.warn(`display-pin-limit:${geometry.tableKey}`, {
        title: "固定列宽度已达上限",
        summary: `${geometry.label}：请为可横滑的列留出足够宽度，可以先取消固定其他列。`,
      });
    } else if (next !== preferences) {
      publishDisplayPreferences(next);
    }
  };
}
