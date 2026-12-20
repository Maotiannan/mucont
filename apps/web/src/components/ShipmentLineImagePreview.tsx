"use client";

import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Trash2, X } from "lucide-react";
import { BusinessImageInput } from "@/app/BusinessImageInput";
import { useAuthSessionSuspended } from "@/app/AuthSessionContext";
import { useFileMutationGuard } from "./page/RuntimeStorageProvider";
import { durableFileReference, uploadDurableFile, type DurableFileReference } from "@/lib/durableFileUpload";
import { BusinessDialog } from "./page/BusinessDialog";
import { StorageAwareImage } from "./page/StorageAwareImage";
import { resolveApiBaseUrl } from "@/lib/apiBase";
import { normalizeBusinessDisplayImageSource, normalizeBusinessImageSource } from "@/lib/businessImageSources";
import { fetchShipmentLineImages, saveShipmentLineImages, type ShipmentLineImages } from "@/lib/shipmentWorkflow";
import { imagePreviewLayout } from "@/lib/imagePreviewLayout";
import { userFacingErrorMessage } from "@/lib/userFacingErrors";

type PreviewTarget = { lineId: string; label: string; anchor: HTMLButtonElement; keyboard: boolean };

/** One active preview for the whole table, with no listeners on dormant rows. */
export function useShipmentLineImagePreview(apiBaseUrl?: string, editable = false) {
  const [target, setTarget] = useState<PreviewTarget | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pinned = useRef(false);
  const cancelHide = useCallback(() => { if (timer.current) clearTimeout(timer.current); timer.current = null; }, []);
  const close = useCallback(() => { if (!pinned.current) { cancelHide(); setTarget(null); } }, [cancelHide]);
  const hideSoon = useCallback(() => { cancelHide(); if (!pinned.current) timer.current = setTimeout(close, 240); }, [cancelHide, close]);
  const pin = useCallback((value: boolean) => { pinned.current = value; cancelHide(); }, [cancelHide]);
  const open = useCallback((lineId: string, label: string, anchor: HTMLButtonElement, keyboard = false) => {
    if (pinned.current) return;
    cancelHide();
    setTarget((current) => current?.lineId === lineId && current.anchor === anchor && !keyboard ? current : { lineId, label, anchor, keyboard });
  }, [cancelHide]);
  useEffect(() => cancelHide, [cancelHide]);
  return { open, hideSoon, cancelHide,
    preview: target ? <ShipmentLineImagePreview key={target.lineId} target={target} apiBaseUrl={apiBaseUrl} editable={editable}
      cancelHide={cancelHide} hideSoon={hideSoon} onClose={close} onPinChange={pin} /> : null };
}

function ShipmentLineImagePreview({ target, apiBaseUrl, editable, onClose, cancelHide, hideSoon, onPinChange }: {
  target: PreviewTarget; apiBaseUrl?: string; editable: boolean; onClose: () => void; cancelHide: () => void; hideSoon: () => void; onPinChange: (value: boolean) => void;
}) {
  const suspended = useAuthSessionSuspended();
  const [result, setResult] = useState<ShipmentLineImages | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [footerHeight, setFooterHeight] = useState(88);
  const pending = useRef<{ file: File; clientId: string; ref?: DurableFileReference }[]>([]);
  const footer = useRef<HTMLDivElement>(null);
  const fileMutation = useFileMutationGuard();
  const [zoom, setZoom] = useState<{ src: string; index: number } | null>(null);
  const [viewport, setViewport] = useState(() => ({ width: window.innerWidth, height: window.innerHeight }));
  const panel = useRef<HTMLElement>(null);
  const titleId = useId();
  const baseUrl = resolveApiBaseUrl(apiBaseUrl);
  const images = (result?.image_paths ?? []).flatMap((source) => {
    const thumbnail = normalizeBusinessDisplayImageSource(source, baseUrl, { width: 640, height: 640 });
    const full = normalizeBusinessImageSource(source, baseUrl);
    return thumbnail && full ? [{ source, thumbnail, full }] : [];
  });
  const layout = imagePreviewLayout(images.length, viewport, target.anchor.getBoundingClientRect(), footerHeight + (result?.reason && images.length ? 36 : 0));

  useLayoutEffect(() => {
    if (!footer.current) return;
    const observer = new ResizeObserver(() => setFooterHeight(footer.current?.getBoundingClientRect().height ?? 88));
    observer.observe(footer.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setResult(null); setError(null);
    fetchShipmentLineImages({ apiBaseUrl, payload: { shipment_line_id: target.lineId }, signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setResult(value); })
      .catch((caught) => { if (!controller.signal.aborted) setError(userFacingErrorMessage(caught)); });
    return () => controller.abort();
  }, [apiBaseUrl, target.lineId, revision]);

  useLayoutEffect(() => {
    const resize = () => setViewport({ width: window.innerWidth, height: window.innerHeight });
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);

  useEffect(() => () => onPinChange(false), [onPinChange]);
  useEffect(() => {
    if (!suspended && target.keyboard) panel.current?.querySelector<HTMLButtonElement>("button")?.focus({ preventScroll: true });
  }, [target, suspended]);

  useEffect(() => {
    if (suspended) { cancelHide(); return; }
    const inside = (node: EventTarget | null) => node instanceof Node && (target.anchor.contains(node) || panel.current?.contains(node));
    const outside = (event: Event) => { if (!inside(event.target)) onClose(); };
    // A zoom overlay can consume pointerleave. Observe target transitions while
    // this single preview is open so leaving after closing zoom still dismisses it.
    const pointerOver = (event: PointerEvent) => {
      if (event.pointerType === "touch") return;
      if (inside(event.target)) cancelHide(); else hideSoon();
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    const openedAnchor = target.anchor.getBoundingClientRect();
    const scroll = () => {
      const current = target.anchor.getBoundingClientRect();
      // The browser may deliver the click's scroll-into-view event after opening.
      // Dismiss only for actual subsequent anchor motion, not that queued event.
      if (Math.abs(current.top - openedAnchor.top) > 1 || Math.abs(current.left - openedAnchor.left) > 1) onClose();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("pointerover", pointerOver);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape);
    window.addEventListener("scroll", scroll, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("pointerover", pointerOver);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape);
      window.removeEventListener("scroll", scroll, true);
    };
  }, [onClose, target.anchor, cancelHide, hideSoon, suspended]);

  function enlarge(src: string, index: number) { onPinChange(true); setZoom({ src, index }); }
  function closeZoom() { onPinChange(editing || busy); setZoom(null); }

  function finishEditing() { if (!busy) { setEditing(false); onPinChange(false); } }
  function closePreview() { if (!busy) { onPinChange(false); onClose(); } }

  async function saveImages(refs: DurableFileReference[], current: ShipmentLineImages) {
    const saved = await saveShipmentLineImages({ apiBaseUrl, payload: {
      shipment_line_id: target.lineId, expected_revision: current.image_revision ?? 0, images: refs,
    } });
    setResult(saved);
    return saved;
  }

  async function upload(files?: File[]) {
    if (busy || !editable || !result || !fileMutation.ensureWritable()) return;
    if (files) pending.current = files.map((file) => ({ file, clientId: `shipment-image-${crypto.randomUUID()}` }));
    setEditing(true); onPinChange(true); setBusy(true); setSaveError(null);
    try {
      // Re-read before a retry; an earlier successful response may have been lost.
      let current = await fetchShipmentLineImages({ apiBaseUrl, payload: { shipment_line_id: target.lineId } });
      for (const item of pending.current) {
        if (!item.ref) {
          const uploaded = await uploadDurableFile({ apiBaseUrl: baseUrl, actorId: "authenticated-operator",
            uploadKind: "shipment_image", owner: { objectType: "shipment_line", objectId: target.lineId, role: "image", linkKey: item.clientId },
            file: item.file, clientUploadId: item.clientId, onProgress: (value) => setProgress(Math.round(value * 100)),
          });
          item.ref = durableFileReference(uploaded);
        }
        if (!(current.uploaded_images ?? []).some((ref) => ref.version_id === item.ref?.version_id)) {
          current = await saveImages([...(current.uploaded_images ?? []), item.ref], current);
        }
      }
      pending.current = []; setResult(current);
    } catch (caught) {
      setSaveError(userFacingErrorMessage(caught));
    } finally { setBusy(false); setProgress(0); }
  }

  async function removeImage(path: string) {
    if (busy || !editable || !result || !fileMutation.ensureWritable()) return;
    setBusy(true); setSaveError(null); onPinChange(true);
    try { await saveImages((result.uploaded_images ?? []).filter((ref) => ref.logical_path !== path), result); }
    catch (caught) {
      setSaveError(userFacingErrorMessage(caught));
      try { setResult(await fetchShipmentLineImages({ apiBaseUrl, payload: { shipment_line_id: target.lineId } })); } catch { /* preserve the save error */ }
    } finally { setBusy(false); if (!editing) onPinChange(false); }
  }

  return createPortal(<div style={{ display: suspended ? "none" : "contents" }}>
    <section aria-labelledby={titleId} className="shipmentImagePreview" ref={panel} role="region"
      style={{ left: layout.left, top: layout.top, width: layout.width }}
      onPointerEnter={cancelHide} onPointerLeave={hideSoon} onFocusCapture={cancelHide} onBlurCapture={hideSoon}>
      <header className="shipmentImagePreviewHeader">
        <div><strong id={titleId}>{target.label}</strong><small>{result?.image_source === "shipment" ? "本行出货图片" : result?.image_source === "product" ? "产品库图片" : "PI 行图片"}{result ? ` · ${images.length} 张` : ""}</small></div>
        <button aria-label="关闭图片预览" className="iconMiniButton" disabled={busy} type="button" onClick={closePreview}><X aria-hidden="true" size={14} /></button>
      </header>
      {result?.reason && images.length ? <p className="shipmentImageSourceNotice">{result.reason}</p> : null}
      {error ? <div className="shipmentImagePreviewMessage" role="alert">{error}<button className="secondaryButton" type="button" onClick={() => setRevision((value) => value + 1)}>重试</button></div>
        : !result ? <p className="shipmentImagePreviewMessage" role="status">正在读取 PI 行图片…</p>
          : !images.length ? <p className="shipmentImagePreviewMessage">{result.reason || "该 PI 行暂无可预览图片"}</p>
            : <div className="shipmentImagePreviewGrid" style={{ gridTemplateColumns: `repeat(${layout.columns}, ${layout.tile}px)`, gap: layout.gap }}>
              {images.map((image, index) => <div className="shipmentImageTileWrap" key={image.source}><button aria-label={`放大第 ${index + 1} 张图片`} className="shipmentImagePreviewTile"
                style={{ width: layout.tile, height: layout.tile }} type="button" onClick={() => enlarge(image.full, index)}>
                <StorageAwareImage alt={`${target.label} · 图片 ${index + 1}`} decoding="async" src={image.thumbnail} />
              </button>{editing && result.image_source === "shipment" ? <button type="button" className="shipmentImageRemove iconMiniButton"
                aria-label={`删除本行第 ${index + 1} 张图片`} disabled={busy || !editable || fileMutation.blocked} onClick={() => void removeImage(image.source)}><Trash2 size={14} /></button> : null}</div>)}
            </div>}
      <div className="shipmentImageEditor" ref={footer}>
        {editing ? <>
          <BusinessImageInput label="本行出货图片" images={[]} disabled={busy || !editable || !result} onFiles={(files) => upload(files)} />
          <small>仅保存到当前出货行；可在 PI 历史图片中选用。删完后恢复 PI／产品库图片。</small>
          <div className="compactActionLine"><button type="button" className="secondaryButton" disabled={busy} onClick={finishEditing}>完成</button>
            {busy ? <span role="status">正在上传并保存 {progress}%</span> : null}</div>
        </> : <button type="button" className="secondaryButton" disabled={!editable || !result || fileMutation.blocked}
          title={!editable ? "该出货单已锁定，仅可查看图片" : fileMutation.blocked ? fileMutation.reason : "上传、粘贴或拖入图片，仅保存当前出货行"}
          onClick={() => { setEditing(true); onPinChange(true); }}>维护本行图片</button>}
        {saveError ? <div role="alert" className="errorLine">{saveError}{pending.current.length ? <button className="secondaryButton" type="button" disabled={busy} onClick={() => void upload()}>重试上传并保存</button> : null}</div> : null}
      </div>
    </section>
    {zoom ? <BusinessDialog title={`${target.label} · 图片 ${zoom.index + 1}`} size="wide" className="shipmentImageZoom" bodyClassName="shipmentImageZoomBody"
      headerAction={<button aria-label="关闭图片大图" className="iconButton" type="button" onClick={closeZoom}><X aria-hidden="true" size={18} /></button>}
      onCancel={closeZoom}>
      <StorageAwareImage alt={`${target.label} · 大图 ${zoom.index + 1}`} src={zoom.src} />
    </BusinessDialog> : null}
  </div>, document.body);
}
