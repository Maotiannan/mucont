"use client";

import { useEffect, useRef, useState } from "react";
import { useAuthSessionSuspended } from "../../app/AuthSessionContext";
import { workspaceContext } from "../../lib/auth";
import { loadGraphicPreview, type PreviewFailure } from "../../lib/graphicPreview";
import { useFileReadGuard } from "./RuntimeStorageProvider";

const labels = {
  denied: "无权查看图片", missing: "图片不存在", invalid: "无法显示图片",
  storage: "文件副本暂不可用", temporary: "图片暂不可用", auth: "正在核实图片权限",
};

export function GraphicPreview({ src, alt }: { src: string; alt: string }) {
  const { blocked } = useFileReadGuard();
  const suspended = useAuthSessionSuspended();
  const [failure, setFailure] = useState<PreviewFailure>();
  const [url, setUrl] = useState("");
  const [revision, setRevision] = useState(0);
  const context = workspaceContext();
  const attempts = useRef(0);
  const retry = () => { attempts.current = 0; setFailure(undefined); setRevision(n => n + 1); };

  useEffect(() => {
    if (blocked || suspended || failure || url) return;
    const controller = new AbortController();
    if (attempts.current >= 3) { setFailure("temporary"); return; }
    void loadGraphicPreview(src, controller.signal, undefined, 400, attempts).then(result => {
      if (controller.signal.aborted || context !== workspaceContext()) return;
      if (typeof result === "string") setFailure(result);
      else setUrl(URL.createObjectURL(result));
    });
    return () => controller.abort();
  }, [blocked, suspended, src, context, revision, failure, url]);

  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  useEffect(() => {
    if (failure !== "temporary" && failure !== "storage" && failure !== "auth") return;
    window.addEventListener("online", retry);
    if (failure === "auth") window.addEventListener("mu-contract:session-restored", retry);
    return () => {
      window.removeEventListener("online", retry);
      window.removeEventListener("mu-contract:session-restored", retry);
    };
  }, [failure]);
  useEffect(() => {
    if (!blocked && failure === "storage") retry();
  }, [blocked]);
  if (blocked || suspended) return <span>图片暂不可用</span>;
  if (failure) return <span>{labels[failure]}
    {["temporary", "storage", "auth"].includes(failure) &&
      <button type="button" onClick={retry}>重试</button>}
  </span>;
  return url ? <img src={url} alt={alt} onError={() => setFailure("invalid")} /> : <span>加载中…</span>;
}
