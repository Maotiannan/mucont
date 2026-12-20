import { apiRequest } from "./apiRequest.ts";

export type PiSaveTiming = ReturnType<typeof createPiSaveTiming>;
type TimingReport = {
  request_id?: string; status?: number; result: "success" | "failure";
  total_ms: number; stages_ms: Record<string, number>; request_bytes?: number;
  line_count: number; image_count: number;
};

// Same bounded policy as server requests: slow saves, failures and 1% of fast saves.
// Reports use the existing audit retention/backup policy and never include draft text.
export function createPiSaveTiming(input: {
  apiBaseUrl: string; queuedAt: number; lineCount: number; imageCount: number;
}, dependencies: { now?: () => number; sample?: () => number; report?: (value: TimingReport) => Promise<unknown> } = {}) {
  const now = dependencies.now ?? (() => performance.now());
  const report: TimingReport = { result: "failure", total_ms: 0,
    stages_ms: { queue: Math.max(0, now() - input.queuedAt) },
    line_count: input.lineCount, image_count: input.imageCount };
  let finished = false;
  const timing = {
    async measure<T>(stage: "request" | "parse", action: () => Promise<T>): Promise<T> {
      const started = now();
      try { return await action(); }
      finally { report.stages_ms[stage] = now() - started; }
    },
    requestBytes(value: string) { report.request_bytes = new TextEncoder().encode(value).byteLength; },
    response(value: Response) {
      report.status = value.status;
      const id = value.headers.get("X-Request-ID");
      if (id && /^[a-f0-9]{32}$/.test(id)) report.request_id = id;
    },
    finish(result: "success" | "failure") {
      if (finished) return;
      finished = true;
      report.result = result;
      report.total_ms = Math.round(Math.max(0, now() - input.queuedAt));
      report.stages_ms.ui = Math.max(0, report.total_ms - Object.values(report.stages_ms).reduce((sum, value) => sum + value, 0));
      for (const key of Object.keys(report.stages_ms)) report.stages_ms[key] = Math.round(report.stages_ms[key]);
      if (report.total_ms < 1000 && result === "success" && (dependencies.sample ?? Math.random)() >= 0.01) return;
      try {
        const send = dependencies.report ?? ((metadata: TimingReport) => apiRequest(`${input.apiBaseUrl.replace(/\/$/, "")}/platform/operation-events`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
            action: "pi.save.timing", object_type: "pi", result, title: "PI 保存分段耗时", metadata,
          }),
        }));
        void Promise.resolve(send(report)).catch(() => undefined);
      } catch { /* Timing must never delay or fail a business save. */ }
    },
  };
  return timing;
}
