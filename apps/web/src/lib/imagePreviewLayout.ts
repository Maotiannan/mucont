type PreviewAnchor = { left: number; right: number; top: number };

/** Equal, uncropped tiles; maximize their size inside the visible screen. */
export function imagePreviewLayout(count: number, viewport: { width: number; height: number }, anchor: PreviewAnchor, extraHeight = 0) {
  const margin = 12;
  const padding = 24;
  const heading = 44 + extraHeight;
  const total = Math.max(1, count);
  const gap = Math.min(8, Math.max(1, Math.floor(Math.min(viewport.width, viewport.height) / Math.sqrt(total) / 8)));
  const leftSpace = anchor.left - margin * 2;
  const rightSpace = viewport.width - anchor.right - margin * 2;
  const sideSpace = Math.max(leftSpace, rightSpace);
  const maxWidth = Math.min(820, viewport.width - margin * 2, sideSpace >= 240 ? sideSpace : Infinity);
  const maxHeight = viewport.height - margin * 2;
  let columns = 1;
  let tile = 0;
  for (let candidate = 1; candidate <= total; candidate++) {
    const rows = Math.ceil(total / candidate);
    const size = Math.min(320,
      (maxWidth - padding - gap * (candidate - 1)) / candidate,
      (maxHeight - padding - heading - gap * (rows - 1)) / rows);
    if (size > tile) { tile = size; columns = candidate; }
  }
  const rows = Math.ceil(total / columns);
  const width = columns * tile + (columns - 1) * gap + padding;
  const height = rows * tile + (rows - 1) * gap + padding + heading;
  const preferredLeft = leftSpace >= width ? anchor.left - width - 8 : anchor.right + 8;
  return { columns, rows, tile, gap, width, height,
    left: Math.max(margin, Math.min(preferredLeft, viewport.width - width - margin)),
    top: Math.max(margin, Math.min(anchor.top, viewport.height - height - margin)) };
}
