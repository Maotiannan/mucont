"use client";

import { RefreshCw, Trash2 } from "lucide-react";
import type { ClipboardEvent, DragEvent } from "react";

import { StorageAwareImage, useFileMutationGuard } from "@/components/page";

export type BusinessImageInputState =
  | "queued"
  | "saving"
  | "preparing"
  | "recovering"
  | "uploading"
  | "processing"
  | "associating"
  | "pending-save"
  | "failed"
  | "association-failed"
  | "uploaded";

export type BusinessImageInputImage = {
  source: string;
  url: string;
  alt: string;
  error?: string | null;
  fallbackUrl?: string;
  onLoad?: () => void;
  onRetry?: () => void;
  progress?: number;
  state?: BusinessImageInputState;
};

type BusinessImageInputProps = {
  images: BusinessImageInputImage[];
  label: string;
  disabled?: boolean;
  multiple?: boolean;
  onFiles: (files: File[]) => void | Promise<void>;
  onRemove?: (source: string) => void;
};

export function BusinessImageInput({
  images,
  label,
  disabled = false,
  multiple = true,
  onFiles,
  onRemove,
}: BusinessImageInputProps) {
  const storageMutation = useFileMutationGuard();
  const mutationDisabled = disabled || storageMutation.blocked;

  async function addFiles(files: FileList | File[]) {
    if (!storageMutation.ensureWritable() || disabled) {
      return;
    }
    const imageFiles = Array.from(files).filter((file) => file.type.startsWith("image/"));
    if (!imageFiles.length) {
      return;
    }
    await onFiles(imageFiles);
  }

  async function handlePaste(event: ClipboardEvent<HTMLDivElement>) {
    if (mutationDisabled) {
      return;
    }
    const files = Array.from(event.clipboardData.files).filter((file) => file.type.startsWith("image/"));
    if (!files.length) {
      return;
    }
    event.preventDefault();
    await addFiles(files);
  }

  async function handleDrop(event: DragEvent<HTMLDivElement>) {
    if (mutationDisabled) {
      return;
    }
    const files = Array.from(event.dataTransfer.files).filter((file) => file.type.startsWith("image/"));
    if (!files.length) {
      return;
    }
    event.preventDefault();
    await addFiles(files);
  }

  return (
    <div
      aria-disabled={mutationDisabled}
      aria-label={label}
      className={`businessImageInput${mutationDisabled ? " businessImageInputDisabled" : ""}`}
      tabIndex={mutationDisabled ? -1 : 0}
      title={storageMutation.blocked ? storageMutation.reason : disabled ? "只读" : "可上传、粘贴或拖入图片"}
      onDragOver={(event) => {
        if (!mutationDisabled) {
          event.preventDefault();
        }
      }}
      onDrop={(event) => {
        void handleDrop(event);
      }}
      onPaste={(event) => {
        void handlePaste(event);
      }}
    >
      <div className="productImageStrip businessImageInputStrip">
        {images.map((image) => {
          const statusText = businessImageStatusText(image);
          return (
            <span
              className={`piImageThumbWrap${image.state ? ` piImageUploadState piImageUploadState-${image.state}` : ""}`}
              key={`${image.source}:${image.url}`}
              style={image.fallbackUrl ? { backgroundImage: `url("${image.fallbackUrl.replaceAll('"', "%22")}")` } : undefined}
              title={image.error || undefined}
            >
              <StorageAwareImage alt={image.alt} className="productThumbnail" src={image.url} onLoad={image.onLoad} />
              {statusText ? <small className="piImageUploadStatus">{statusText}</small> : null}
              {image.onRetry && !mutationDisabled ? (
                <button
                  aria-label="重试图片上传"
                  className="piImageRetryButton"
                  title={image.error || "重试"}
                  type="button"
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    image.onRetry?.();
                  }}
                >
                  <RefreshCw aria-hidden="true" size={12} strokeWidth={2} />
                </button>
              ) : null}
              {onRemove && !mutationDisabled ? (
                <button
                  aria-label="删除图片"
                  className="piImageDeleteButton"
                  title="删除图片"
                  type="button"
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    onRemove(image.source);
                  }}
                >
                  <Trash2 aria-hidden="true" size={12} strokeWidth={2} />
                </button>
              ) : null}
            </span>
          );
        })}
        <label className="attachmentAddButton piImageAddButton">
          <span>+</span>
          <input
            accept="image/*"
            disabled={mutationDisabled}
            multiple={multiple}
            type="file"
            onChange={(event) => {
              if (event.target.files) {
                void addFiles(event.target.files);
              }
              event.currentTarget.value = "";
            }}
          />
        </label>
      </div>
    </div>
  );
}

function businessImageStatusText(image: BusinessImageInputImage): string {
  if (image.state === "saving") return "等待保存";
  if (image.state === "preparing") return "准备中";
  if (image.state === "recovering") return "备用上传中";
  if (image.state === "queued") {
    return "等待";
  }
  if (image.state === "uploading") {
    return `${Math.max(0, Math.min(100, Math.round(image.progress ?? 0)))}%`;
  }
  if (image.state === "processing") {
    return "处理中";
  }
  if (image.state === "associating") {
    return "关联中";
  }
  if (image.state === "pending-save") {
    return "待保存";
  }
  if (image.state === "failed") {
    return "上传失败";
  }
  if (image.state === "association-failed") {
    return "关联失败";
  }
  if (image.state === "uploaded") {
    return "载入中";
  }
  return "";
}
