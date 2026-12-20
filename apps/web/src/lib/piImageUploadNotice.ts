export type PiImageUploadNoticePhase =
  | "queued"
  | "preparing"
  | "recovering"
  | "uploading"
  | "processing"
  | "associating"
  | "saving"
  | "success"
  | "error";

export type PiImageUploadNoticeView = {
  id: string;
  title: string;
  summary: string;
};

export function piImageUploadNoticeId(uploadId: string): string {
  return `pi-image:${uploadId.trim() || "unknown"}`;
}

export function piImageUploadNoticeView(input: {
  uploadId: string;
  fileName: string;
  phase: PiImageUploadNoticePhase;
  progress: number;
  error?: string | null;
}): PiImageUploadNoticeView {
  const progress = Math.min(100, Math.max(0, Math.round(Number.isFinite(input.progress) ? input.progress : 0)));
  const summary =
    input.phase === "queued"
      ? "等待上传"
      : input.phase === "preparing" ? "正在准备上传"
      : input.phase === "recovering" ? "正在通过备用通路上传"
      : input.phase === "uploading"
        ? `上传中 ${progress}%`
        : input.phase === "processing"
          ? "服务器处理中（图片已传完）"
          : input.phase === "associating"
            ? "正在关联 PI"
        : input.phase === "saving"
          ? "等待保存 PI"
          : input.phase === "success"
            ? "已保存到当前 PI 行"
            : input.error?.trim() || "图片上传失败";
  return {
    id: piImageUploadNoticeId(input.uploadId),
    title: input.fileName.trim() || "图片",
    summary,
  };
}
