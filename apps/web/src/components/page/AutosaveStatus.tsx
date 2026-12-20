import { useEffect, useRef, useState } from "react";

export function AutosaveStatus({ dirty, saving, failed, invalid = false, saved = true, onRetry }: {
  dirty: boolean; saving: boolean; failed?: boolean; invalid?: boolean; saved?: boolean; onRetry: () => void;
}) {
  const savingSeen = useRef(false);
  const [confirmed, setConfirmed] = useState(false);
  const issue = invalid || failed;
  useEffect(() => {
    if (saving) savingSeen.current = true;
    if (issue) savingSeen.current = false;
    if (saving || dirty || issue || !saved) {
      setConfirmed(false);
      return;
    }
    if (!savingSeen.current) return;
    savingSeen.current = false;
    setConfirmed(true);
    const timer = window.setTimeout(() => setConfirmed(false), 1800);
    return () => window.clearTimeout(timer);
  }, [saving, dirty, issue, saved]);

  if (!dirty && !invalid && !saving && (!confirmed || !saved || failed)) return null;
  return <div className="autosaveStatus" data-state={issue ? "error" : dirty || saving ? "pending" : "saved"} role="status" aria-live="polite">
    <span>{saving ? "保存中，可继续编辑" : invalid ? "输入有误，请修正标记项，修改尚未保存" : failed && dirty ? "保存失败，修改已保留" : dirty ? "有修改，等待自动保存" : saved ? "已保存" : "尚未保存"}</span>
    {!saving && dirty && !invalid ? <button type="button" className="linkButton" onClick={onRetry}>{failed ? "重试保存" : "立即保存"}</button> : null}
  </div>;
}
