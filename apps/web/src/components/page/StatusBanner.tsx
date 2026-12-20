"use client";

import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

import {
  legacyNotice,
  visibleBusinessNotices,
  visibleBusinessNoticeGroups,
  type BusinessNotice,
} from "./businessNotice";

export type StatusTone = "info" | "success" | "error" | "warning";

const toneClassName: Record<BusinessNotice["tone"], string> = {
  progress: "pageStatusBannerInfo",
  info: "pageStatusBannerInfo",
  success: "pageStatusBannerSuccess",
  error: "pageStatusBannerError",
  warning: "pageStatusBannerWarning",
};

export function StatusBanner({
  notice,
  notices,
  status,
  error,
  tone = "info",
  onDismiss,
}: {
  notice?: BusinessNotice | null;
  notices?: BusinessNotice[];
  status?: ReactNode;
  error?: ReactNode;
  tone?: StatusTone;
  onDismiss?: (id: string) => void;
}) {
  const adaptedLegacy = legacyNotice({ status, error, tone });
  const sourceNotices = notices?.length ? notices : notice ? [notice] : adaptedLegacy ? [adaptedLegacy] : [];
  const { notices: visibleNotices, hiddenCount } = visibleBusinessNotices(sourceNotices);

  if (!visibleNotices.length) {
    return null;
  }

  return (
    <div className="pageStatusBannerStack" aria-label="操作提示">
      {visibleNotices.map((item) => (
        <BusinessNoticeCard key={item.id} notice={item} onDismiss={onDismiss} />
      ))}
      {hiddenCount > 0 ? (
        <div className="businessNoticeOverflow">另有 {hiddenCount} 项处理中</div>
      ) : null}
    </div>
  );
}

function BusinessNoticeCard({
  notice,
  onDismiss,
}: {
  notice: BusinessNotice;
  onDismiss?: (id: string) => void;
}) {
  const noticeKey = JSON.stringify(notice);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    setExpanded(false);
  }, [noticeKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const visibleDetails = useMemo(
    () => visibleBusinessNoticeGroups(notice, expanded),
    [expanded, notice],
  );

  const dismiss = () => {
    onDismiss?.(notice.id);
  };

  return (
    <div
      className={`pageStatusBanner pageStatusBannerToast ${toneClassName[notice.tone]}`}
      role={notice.tone === "error" ? "alert" : "status"}
      aria-live={notice.tone === "error" ? "assertive" : "polite"}
    >
      <div className="businessNoticeHeader">
        <strong>{notice.title}</strong>
        {notice.persist ? (
          <button type="button" className="businessNoticeDismiss" aria-label="关闭提示" onClick={dismiss}>
            ×
          </button>
        ) : null}
      </div>
      {notice.summary ? <p className="businessNoticeSummary">{notice.summary}</p> : null}
      {visibleDetails.groups.map((group) => (
        <div className="businessNoticeGroup" key={group.label}>
          <span>{group.label}</span>
          <ul className="businessNoticeGroupItems">
            {group.items.map((item, index) => (
              <li key={`${group.label}-${index}`}>{item}</li>
            ))}
          </ul>
        </div>
      ))}
      {(visibleDetails.hiddenCount > 0 || expanded) && (notice.groups?.length ?? 0) > 0 ? (
        <button type="button" className="businessNoticeDetailsButton" onClick={() => setExpanded((value) => !value)}>
          {expanded ? "收起详情" : `查看详情（另有 ${visibleDetails.hiddenCount} 项）`}
        </button>
      ) : null}
    </div>
  );
}
