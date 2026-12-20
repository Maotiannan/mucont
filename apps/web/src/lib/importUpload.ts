import { apiRequest } from "./apiRequest.ts";

// XHR exposes bytes sent by the browser. Keep workspace headers, cookies and
// auth response handling on the same path as other API requests.
export function uploadImport(
  url: string, data: FormData, signal: AbortSignal, progress: (percent: number) => void,
) {
  return apiRequest(url, { method: "POST", body: data, signal }, (_, init) =>
    new Promise<Response>((resolve, reject) => {
      signal.throwIfAborted();
      const xhr = new XMLHttpRequest();
      const cancel = () => xhr.abort();
      xhr.open("POST", url);
      xhr.withCredentials = true;
      new Headers(init?.headers).forEach((value, key) => xhr.setRequestHeader(key, value));
      xhr.upload.onprogress = event => {
        if (event.lengthComputable && event.total) {
          progress(Math.min(99, Math.floor(event.loaded * 100 / event.total)));
        }
      };
      xhr.upload.onload = () => progress(100);
      xhr.onerror = () => reject(new TypeError("Upload interrupted"));
      xhr.onabort = () => reject(new DOMException("Cancelled", "AbortError"));
      xhr.onload = () => {
        const headers = new Headers();
        const auth = xhr.getResponseHeader("X-MuCont-Auth");
        if (auth) headers.set("X-MuCont-Auth", auth);
        resolve(new Response(xhr.responseText || null, {status: xhr.status, headers}));
      };
      xhr.onloadend = () => signal.removeEventListener("abort", cancel);
      signal.addEventListener("abort", cancel, {once: true});
      xhr.send(data);
    })
  );
}
