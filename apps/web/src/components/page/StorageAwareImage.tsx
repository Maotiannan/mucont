"use client";

import { useEffect, useRef, useState, type ImgHTMLAttributes } from "react";

import { GraphicPreview } from "./GraphicPreview";
import { scopedProductImage, workspaceContext } from "../../lib/auth";
import { runtimeStorageFilesRecovered } from "../../lib/runtimeStorage";
import { useFileReadGuard } from "./RuntimeStorageProvider";


type StorageAwareImageProps = ImgHTMLAttributes<HTMLImageElement> & {
  fallbackLabel?: string;
};

export function StorageAwareImage({
  alt,
  className,
  fallbackLabel = "图片暂不可用",
  onError,
  src,
  style,
  ...props
}: StorageAwareImageProps) {
  const { blocked } = useFileReadGuard();
  const [failed, setFailed] = useState(false);
  const filesAvailable = !blocked;
  const previousFilesAvailableRef = useRef(filesAvailable);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  useEffect(() => {
    const recovered = runtimeStorageFilesRecovered(
      previousFilesAvailableRef.current,
      filesAvailable,
    );
    previousFilesAvailableRef.current = filesAvailable;
    if (recovered) {
      setFailed(false);
    }
  }, [filesAvailable]);

  if (src?.includes("/products/contract-graphic-assets/file?")) {
    const scoped = scopedProductImage(src)!;
    return <GraphicPreview key={workspaceContext() + scoped} src={scoped} alt={alt ?? fallbackLabel} />;
  }

  if (!filesAvailable || failed) {
    return (
      <span
        aria-label={alt || fallbackLabel}
        className={["storageImagePlaceholder", className].filter(Boolean).join(" ")}
        role="img"
        style={style}
      >
        {fallbackLabel}
      </span>
    );
  }
  return (
    <img
      {...props}
      alt={alt}
      className={className}
      src={scopedProductImage(src)}
      style={style}
      onError={(event) => {
        const failedSource = event.currentTarget.src;
        onError?.(event);
        const replacementSource = event.currentTarget.src;
        if (!event.defaultPrevented && replacementSource === failedSource) {
          setFailed(true);
        }
      }}
    />
  );
}
