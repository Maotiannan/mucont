import type {
  DocumentImagePreviewWorkerRequest,
  DocumentImagePreviewWorkerResponse,
} from "../lib/documentImagePreview.ts";
import { apiRequest } from "../lib/apiRequest.ts";

let sampleCache: { url: string; promise: Promise<ImageBitmap> } | null = null;

self.addEventListener("message", (event: MessageEvent<DocumentImagePreviewWorkerRequest>) => {
  if (event.data.type !== "render") {
    return;
  }
  void renderPreview(event.data)
    .then((response) => self.postMessage(response))
    .catch((caught) => {
      const response: DocumentImagePreviewWorkerResponse = {
        type: "error",
        requestId: event.data.requestId,
        message: caught instanceof Error ? caught.message : "图片清晰度预览生成失败",
      };
      self.postMessage(response);
    });
});

async function renderPreview(
  request: DocumentImagePreviewWorkerRequest,
): Promise<DocumentImagePreviewWorkerResponse> {
  const sample = await loadSample(request.sampleUrl);
  const targetWidth = roundHalfUp(request.targetDpi * request.maxWidthInches);
  const targetHeight = roundHalfUp(request.targetDpi * request.maxHeightInches);
  const scale = Math.min(1, targetWidth / sample.width, targetHeight / sample.height);
  const outputWidth = Math.max(1, roundHalfUp(sample.width * scale));
  const outputHeight = Math.max(1, roundHalfUp(sample.height * scale));
  const outputCanvas = new OffscreenCanvas(outputWidth, outputHeight);
  const outputContext = outputCanvas.getContext("2d");
  if (!outputContext) {
    throw new Error("当前浏览器无法创建图片预览");
  }
  outputContext.imageSmoothingEnabled = true;
  outputContext.imageSmoothingQuality = "high";
  outputContext.drawImage(sample, 0, 0, outputWidth, outputHeight);
  const outputBlob = await outputCanvas.convertToBlob({
    type: "image/jpeg",
    quality: request.jpegQuality / 100,
  });
  const outputImage = await createImageBitmap(outputBlob);
  try {
    const [originalDetailBlob, outputDetailBlob] = await Promise.all([
      detailBlob(sample, sample.width, sample.height, request.detail),
      detailBlob(outputImage, outputImage.width, outputImage.height, request.detail),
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
  } finally {
    outputImage.close();
  }
}

function loadSample(sampleUrl: string): Promise<ImageBitmap> {
  if (!sampleCache || sampleCache.url !== sampleUrl) {
    const promise = apiRequest(sampleUrl).then(async (response) => {
      if (!response.ok) {
        throw new Error("图片清晰度样图读取失败");
      }
      return createImageBitmap(await response.blob());
    });
    sampleCache = {
      url: sampleUrl,
      promise,
    };
    void promise.catch(() => {
      if (sampleCache?.promise === promise) {
        sampleCache = null;
      }
    });
  }
  return sampleCache.promise;
}

function detailBlob(
  source: CanvasImageSource,
  sourceWidth: number,
  sourceHeight: number,
  detail: DocumentImagePreviewWorkerRequest["detail"],
): Promise<Blob> {
  const canvas = new OffscreenCanvas(detail.outputWidth, detail.outputHeight);
  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("当前浏览器无法创建图片细节预览");
  }
  context.imageSmoothingEnabled = false;
  context.drawImage(
    source,
    roundHalfUp(sourceWidth * detail.x),
    roundHalfUp(sourceHeight * detail.y),
    Math.max(1, roundHalfUp(sourceWidth * detail.width)),
    Math.max(1, roundHalfUp(sourceHeight * detail.height)),
    0,
    0,
    detail.outputWidth,
    detail.outputHeight,
  );
  return canvas.convertToBlob({ type: "image/png" });
}

function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}
