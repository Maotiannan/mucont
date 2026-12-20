export type UploadFilePayload = {
  file_name: string;
  content_base64: string;
  content_type: string;
};

export async function fileToUploadPayload(file: File, fallbackName = "upload.bin"): Promise<UploadFilePayload> {
  const fileName = file.name || fallbackName;
  return {
    file_name: fileName,
    content_base64: await fileToBase64Content(file),
    content_type: file.type || guessUploadContentType(fileName),
  };
}

export async function fileToBase64Content(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const chunkSize = 8192;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    const chunk = bytes.slice(index, index + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary);
}

export function guessUploadContentType(fileName: string): string {
  const lower = fileName.toLowerCase();
  if (lower.endsWith(".png")) return "image/png";
  if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
  if (lower.endsWith(".webp")) return "image/webp";
  if (lower.endsWith(".svg")) return "image/svg+xml";
  if (lower.endsWith(".pdf")) return "application/pdf";
  return "application/octet-stream";
}
