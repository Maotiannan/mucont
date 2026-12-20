import {
  resolveDocumentImageProfile,
  type DocumentImageQualityConfig,
} from "./documentImageQuality.ts";
import { apiRequest } from "./apiRequest.ts";

const DETAIL_REGION = { x: 0.72, y: 0.34, width: 0.18, height: 0.18 } as const;
const DETAIL_WIDTH = 480;
const DETAIL_HEIGHT = 300;

export type DocumentImagePreviewRenderInput = {
  config: DocumentImageQualityConfig;
  percentage: number;
  sampleUrl: string;
};

export type DocumentImagePreviewResult = {
  outputUrl: string;
  originalDetailUrl: string;
  outputDetailUrl: string;
  outputWidth: number;
  outputHeight: number;
};

export type DocumentImagePreviewWorkerRequest = {
  type: "render";
  requestId: number;
  sampleUrl: string;
  targetDpi: number;
  jpegQuality: number;
  maxWidthInches: number;
  maxHeightInches: number;
  detail: {
    x: number;
    y: number;
    width: number;
    height: number;
    outputWidth: number;
    outputHeight: number;
  };
};

export type DocumentImagePreviewWorkerResponse =
  | {
      type: "rendered";
      requestId: number;
      outputBlob: Blob;
      originalDetailBlob: Blob;
      outputDetailBlob: Blob;
      outputWidth: number;
      outputHeight: number;
    }
  | {
      type: "error";
      requestId: number;
      message: string;
    };

type PreviewBlobs = Extract<DocumentImagePreviewWorkerResponse, { type: "rendered" }>;

export function createLatestPreviewGate(): {
  begin: () => number;
  isCurrent: (requestId: number) => boolean;
} {
  let currentRequestId = 0;
  return {
    begin() {
      currentRequestId += 1;
      return currentRequestId;
    },
    isCurrent(requestId) {
      return requestId === currentRequestId;
    },
  };
}

export class DocumentImagePreviewController {
  private readonly gate = createLatestPreviewGate();
  private readonly pendingWorkerRequests = new Map<
    number,
    { resolve: (value: PreviewBlobs) => void; reject: (reason: Error) => void }
  >();
  private worker: Worker | null = null;
  private fallbackSample: { url: string; promise: Promise<HTMLImageElement> } | null = null;
  private objectUrls: string[] = [];
  private disposed = false;

  constructor() {
    if (!supportsWorkerPreview()) {
      return;
    }
    this.worker = new Worker(new URL("../workers/documentImagePreview.worker.ts", import.meta.url), {
      type: "module",
    });
    this.worker.addEventListener("message", this.handleWorkerMessage);
    this.worker.addEventListener("error", this.handleWorkerError);
  }

  async render(input: DocumentImagePreviewRenderInput): Promise<DocumentImagePreviewResult | null> {
    if (this.disposed) {
      throw new Error("图片清晰度预览已关闭");
    }
    const requestId = this.gate.begin();
    const profile = resolveDocumentImageProfile(input.config, input.percentage);
    const request: DocumentImagePreviewWorkerRequest = {
      type: "render",
      requestId,
      sampleUrl: input.sampleUrl,
      targetDpi: profile.targetDpi,
      jpegQuality: profile.jpegQuality,
      maxWidthInches: input.config.sample.maxWidthInches,
      maxHeightInches: input.config.sample.maxHeightInches,
      detail: {
        ...DETAIL_REGION,
        outputWidth: DETAIL_WIDTH,
        outputHeight: DETAIL_HEIGHT,
      },
    };
    try {
      const rendered = this.worker
        ? await this.renderWithWorker(request)
        : await this.renderOnMainThread(request);
      if (this.disposed || !this.gate.isCurrent(requestId)) {
        return null;
      }
      return this.publish(rendered);
    } catch (caught) {
      if (this.disposed || !this.gate.isCurrent(requestId)) {
        return null;
      }
      throw caught;
    }
  }

  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.gate.begin();
    this.worker?.removeEventListener("message", this.handleWorkerMessage);
    this.worker?.removeEventListener("error", this.handleWorkerError);
    this.worker?.terminate();
    this.worker = null;
    const cancelled = abortError();
    for (const pending of this.pendingWorkerRequests.values()) {
      pending.reject(cancelled);
    }
    this.pendingWorkerRequests.clear();
    this.revokeObjectUrls();
  }

  private renderWithWorker(request: DocumentImagePreviewWorkerRequest): Promise<PreviewBlobs> {
    const worker = this.worker;
    if (!worker) {
      return this.renderOnMainThread(request);
    }
    return new Promise((resolve, reject) => {
      this.pendingWorkerRequests.set(request.requestId, { resolve, reject });
      try {
        worker.postMessage(request);
      } catch (caught) {
        this.pendingWorkerRequests.delete(request.requestId);
        reject(caught instanceof Error ? caught : new Error("图片清晰度预览启动失败"));
      }
    });
  }

  private async renderOnMainThread(request: DocumentImagePreviewWorkerRequest): Promise<PreviewBlobs> {
    const sample = await this.loadFallbackSample(request.sampleUrl);
    const targetWidth = roundHalfUp(request.targetDpi * request.maxWidthInches);
    const targetHeight = roundHalfUp(request.targetDpi * request.maxHeightInches);
    const scale = Math.min(1, targetWidth / sample.naturalWidth, targetHeight / sample.naturalHeight);
    const outputWidth = Math.max(1, roundHalfUp(sample.naturalWidth * scale));
    const outputHeight = Math.max(1, roundHalfUp(sample.naturalHeight * scale));
    const outputCanvas = drawScaledCanvas(sample, outputWidth, outputHeight);
    const outputBlob = await canvasBlob(outputCanvas, "image/jpeg", request.jpegQuality / 100);
    const outputImage = await loadImageBlob(outputBlob);
    const [originalDetailBlob, outputDetailBlob] = await Promise.all([
      detailBlob(sample, sample.naturalWidth, sample.naturalHeight),
      detailBlob(outputImage, outputImage.naturalWidth, outputImage.naturalHeight),
    ]);
    return {
      type: "rendered",
      requestId: request.requestId,
      outputBlob,
      originalDetailBlob,
      outputDetailBlob,
      outputWidth,
      outputHeight,
    };
  }

  private loadFallbackSample(sampleUrl: string): Promise<HTMLImageElement> {
    if (!this.fallbackSample || this.fallbackSample.url !== sampleUrl) {
      const promise = loadImageUrl(sampleUrl);
      this.fallbackSample = { url: sampleUrl, promise };
      void promise.catch(() => {
        if (this.fallbackSample?.promise === promise) {
          this.fallbackSample = null;
        }
      });
    }
    return this.fallbackSample.promise;
  }

  private publish(rendered: PreviewBlobs): DocumentImagePreviewResult {
    const nextUrls: string[] = [];
    try {
      nextUrls.push(URL.createObjectURL(rendered.outputBlob));
      nextUrls.push(URL.createObjectURL(rendered.originalDetailBlob));
      nextUrls.push(URL.createObjectURL(rendered.outputDetailBlob));
    } catch (caught) {
      for (const objectUrl of nextUrls) {
        URL.revokeObjectURL(objectUrl);
      }
      throw caught;
    }
    this.revokeObjectUrls();
    this.objectUrls = nextUrls;
    return {
      outputUrl: nextUrls[0] ?? "",
      originalDetailUrl: nextUrls[1] ?? "",
      outputDetailUrl: nextUrls[2] ?? "",
      outputWidth: rendered.outputWidth,
      outputHeight: rendered.outputHeight,
    };
  }

  private revokeObjectUrls(): void {
    for (const objectUrl of this.objectUrls) {
      URL.revokeObjectURL(objectUrl);
    }
    this.objectUrls = [];
  }

  private readonly handleWorkerMessage = (event: MessageEvent<DocumentImagePreviewWorkerResponse>) => {
    const response = event.data;
    const pending = this.pendingWorkerRequests.get(response.requestId);
    if (!pending) {
      return;
    }
    this.pendingWorkerRequests.delete(response.requestId);
    if (response.type === "error") {
      pending.reject(new Error(response.message));
      return;
    }
    pending.resolve(response);
  };

  private readonly handleWorkerError = (event: ErrorEvent) => {
    event.preventDefault();
    const error = new Error(event.message || "图片清晰度 Worker 运行失败");
    for (const pending of this.pendingWorkerRequests.values()) {
      pending.reject(error);
    }
    this.pendingWorkerRequests.clear();
    this.worker?.removeEventListener("message", this.handleWorkerMessage);
    this.worker?.removeEventListener("error", this.handleWorkerError);
    this.worker?.terminate();
    this.worker = null;
  };
}

function supportsWorkerPreview(): boolean {
  return (
    typeof Worker !== "undefined"
    && typeof OffscreenCanvas !== "undefined"
    && typeof OffscreenCanvas.prototype.convertToBlob === "function"
    && typeof createImageBitmap === "function"
  );
}

function drawScaledCanvas(source: CanvasImageSource, width: number, height: number): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("当前浏览器无法创建图片预览");
  }
  context.imageSmoothingEnabled = true;
  context.imageSmoothingQuality = "high";
  context.drawImage(source, 0, 0, width, height);
  return canvas;
}

function detailBlob(
  source: CanvasImageSource,
  sourceWidth: number,
  sourceHeight: number,
): Promise<Blob> {
  const canvas = document.createElement("canvas");
  canvas.width = DETAIL_WIDTH;
  canvas.height = DETAIL_HEIGHT;
  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("当前浏览器无法创建图片细节预览");
  }
  context.imageSmoothingEnabled = false;
  context.drawImage(
    source,
    roundHalfUp(sourceWidth * DETAIL_REGION.x),
    roundHalfUp(sourceHeight * DETAIL_REGION.y),
    Math.max(1, roundHalfUp(sourceWidth * DETAIL_REGION.width)),
    Math.max(1, roundHalfUp(sourceHeight * DETAIL_REGION.height)),
    0,
    0,
    DETAIL_WIDTH,
    DETAIL_HEIGHT,
  );
  return canvasBlob(canvas, "image/png");
}

async function loadImageUrl(url: string): Promise<HTMLImageElement> {
  const response = await apiRequest(url);
  if (!response.ok) {
    throw new Error("图片清晰度样图读取失败");
  }
  return loadImageBlob(await response.blob());
}

async function loadImageBlob(blob: Blob): Promise<HTMLImageElement> {
  const objectUrl = URL.createObjectURL(blob);
  try {
    const image = new Image();
    image.src = objectUrl;
    await image.decode();
    return image;
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

function canvasBlob(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => {
        if (blob) {
          resolve(blob);
        } else {
          reject(new Error("图片清晰度预览编码失败"));
        }
      },
      type,
      quality,
    );
  });
}

function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}

function abortError(): Error {
  const error = new Error("图片清晰度预览已取消");
  error.name = "AbortError";
  return error;
}
