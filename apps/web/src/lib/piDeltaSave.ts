import type { BusinessPiDraft } from "./businessHandoff.ts";
import { toApiPi } from "./realFlow.ts";
import type { PiFieldDelta, PiRecordDetail, PiRecordSaveResult, PiSaveAck, PiSaveBaselineMetadata } from "./realFlow.ts";

type Fields = Record<string, unknown>;
export type PiSavePayload = Fields & { customer: Fields; lines: Fields[] };
export type PiSaveBaseline = {
  piId: string; version: string; payload: PiSavePayload;
  metadata: PiSaveBaselineMetadata; receipt: PiRecordSaveResult;
};
const identityCustomer = new Set(["customer_id", "customer_key", "muledger_customer_id", "profile_read_id"]);
const structureLine = new Set(["sequence", "line_id", "product_id", "enabled", "source_product_deleted", "source_product_deleted_message"]);
const decimalFields = new Set(["discount_amount", "order_quantity", "unit_price", "outer_capacity", "outer_length", "outer_width", "outer_height", "carton_volume", "carton_gross_weight", "carton_net_weight", "packages", "volume", "gross_weight", "net_weight", "amount", "purchase_unit_price"]);

function decimalText(value: unknown): unknown {
  if (typeof value !== "string" && typeof value !== "number") return value;
  const text = String(value);
  if (!/^-?\d+(?:\.\d+)?$/.test(text)) return text;
  const [whole, fraction = ""] = text.split(".");
  const trimmed = fraction.replace(/0+$/, "");
  const integer = whole.replace(/^(-?)0+(?=\d)/, "$1");
  const result = `${integer}${trimmed ? `.${trimmed}` : ""}`;
  return result === "-0" ? "0" : result;
}
function normalizedFields(source: Fields, defaults: Fields): Fields {
  return Object.fromEntries(Object.entries(defaults).map(([key, fallback]) => {
    const value = source[key] === undefined ? structuredClone(fallback) : source[key];
    return [key, decimalFields.has(key) ? decimalText(value) : value];
  }));
}
export function normalizePiSavePayload(source: Fields, metadata: PiSaveBaselineMetadata): PiSavePayload {
  return {
    ...normalizedFields(source, metadata.defaults.fields),
    customer: normalizedFields((source.customer ?? {}) as Fields, metadata.defaults.customer),
    lines: ((source.lines ?? []) as Fields[]).map(line => normalizedFields(line, metadata.defaults.line)),
  };
}
export function applyPiFieldDelta(payload: PiSavePayload, delta: PiFieldDelta): PiSavePayload {
  const changes = new Map(delta.lines.map(line => [line.line_id, line.fields]));
  return { ...payload, ...delta.fields, customer: { ...payload.customer, ...delta.customer },
    lines: payload.lines.map(line => ({ ...line, ...changes.get(String(line.line_id)) })) };
}
function equal(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (a == null || b == null || typeof a !== "object" || typeof b !== "object") return false;
  if (Array.isArray(a) || Array.isArray(b)) return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => equal(v, b[i]));
  const left = a as Fields, right = b as Fields;
  return Object.keys(left).length === Object.keys(right).length && Object.keys(left).every(key => Object.hasOwn(right, key) && equal(left[key], right[key]));
}
export function samePiSavePayload(a: PiSavePayload, b: PiSavePayload): boolean { return equal(a, b); }
export function piSaveBaselineFromDetail(detail: PiRecordDetail): PiSaveBaseline | null {
  const metadata = detail.save_baseline;
  if (!metadata || metadata.schema !== 1) return null; // old API/legacy identity: full CAS save
  const projected = normalizePiSavePayload(detail.pi, metadata);
  const payload = normalizePiSavePayload(applyPiFieldDelta(projected, metadata.persisted), metadata);
  const ids = payload.lines.map(line => line.line_id);
  if (ids.some(id => typeof id !== "string" || !id) || new Set(ids).size !== ids.length) return null;
  return { piId: detail.pi_id, version: detail.updated_at, payload, metadata, receipt: detail };
}
function changedFields(before: Fields, after: Fields): Fields {
  return Object.fromEntries(Object.entries(after).filter(([key, value]) => !equal(before[key], value)));
}
export type PiSaveOperation = { kind: "full"; reason: string } | {
  kind: "delta" | "noop"; target: PiSavePayload; delta: PiFieldDelta;
};
export function preparePiSave(baseline: PiSaveBaseline | null, draft: BusinessPiDraft, status: string, keepStatusIfUnchanged = false): PiSaveOperation {
  if (!baseline || baseline.piId !== draft.piId) return { kind: "full", reason: "baseline-unavailable" };
  const target = normalizePiSavePayload(toApiPi(draft), baseline.metadata);
  const old = baseline.payload;
  // Issuance owns the document date. A normal save must not advance it at midnight.
  target.pi_date = old.pi_date;
  if (!equal(old.order_no, target.order_no) || [...identityCustomer].some(key => !equal(old.customer[key], target.customer[key]))) {
    return { kind: "full", reason: "identity" };
  }
  if (old.lines.length !== target.lines.length || old.lines.some((line, index) => [...structureLine].some(key => !equal(line[key], target.lines[index][key])))) {
    return { kind: "full", reason: "structure" };
  }
  const { customer: _customer, lines: _lines, ...header } = target;
  const delta: PiFieldDelta = { fields: changedFields(old, header), customer: changedFields(old.customer, target.customer),
    lines: target.lines.map((line, index) => ({ line_id: String(line.line_id), fields: changedFields(old.lines[index], line) })).filter(line => Object.keys(line.fields).length > 0) };
  const dirty = Object.keys(delta.fields).length || Object.keys(delta.customer).length || delta.lines.length || (!keepStatusIfUnchanged && baseline.receipt.status !== status);
  return { kind: dirty ? "delta" : "noop", target, delta };
}
export function acknowledgePiDelta(baseline: PiSaveBaseline, ack: PiSaveAck): PiSaveBaseline {
  if (baseline.piId !== ack.pi_id) throw new Error("PI 保存确认身份不一致");
  return { ...baseline, version: ack.updated_at, receipt: ack,
    payload: normalizePiSavePayload(applyPiFieldDelta(baseline.payload, ack.accepted), baseline.metadata) };
}
export function acknowledgePiImage(baseline: PiSaveBaseline | null, update: {
  pi_id: string; line_id: string; previous_updated_at: string; updated_at: string;
}, path: string): PiSaveBaseline | null {
  if (!baseline || baseline.piId !== update.pi_id || ![update.previous_updated_at, update.updated_at].includes(baseline.version)) return null;
  if (!baseline.payload.lines.some(line => line.line_id === update.line_id)) return null;
  return { ...baseline, version: update.updated_at, receipt: { ...baseline.receipt, updated_at: update.updated_at, generated_files_stale: true },
    payload: { ...baseline.payload, lines: baseline.payload.lines.map(line => line.line_id !== update.line_id ? line : {
      ...line, image_paths: [...new Set([...(line.image_paths as string[]), path])],
    }) } };
}

// A failed response is ambiguous: read once on retry and prove either the old
// state or the intended write. Never silently rebase a local draft onto another editor.
export function recoverPiSaveBaseline(detail: PiRecordDetail, before: PiSaveBaseline | null, target: PiSavePayload | null, targetStatus: string): PiSaveBaseline | null {
  const current = piSaveBaselineFromDetail(detail);
  if (!current || !before) return null;
  const unchanged = samePiSavePayload(current.payload, before.payload) && current.receipt.status === before.receipt.status;
  const accepted = target && samePiSavePayload(current.payload, target) && current.receipt.status === targetStatus;
  if (!unchanged && !accepted) throw new Error("PI 已在其他页面更新，修改已保留，请重新打开并核对后保存");
  return current;
}

export function createPiSaveSession() {
  let baseline: PiSaveBaseline | null = null;
  let recovery: { before: PiSaveBaseline | null; submitted: Fields; status: string; expected: string; issuedVersion?: string } | null = null;
  return {
    get baseline() { return baseline; },
    reset() { baseline = null; recovery = null; },
    accept(detail: PiRecordDetail) { baseline = piSaveBaselineFromDetail(detail); recovery = null; },
    reconcileBeforeNextSave(issuedVersion: string) {
      // A generation receipt proves file availability, not the current draft's
      // contents. Keep downloads immediate and reconcile only if editing resumes.
      if (baseline && !recovery) recovery = {
        before: baseline, submitted: baseline.payload, issuedVersion,
        status: baseline.receipt.status, expected: baseline.version,
      };
    },
    acceptImage(update: Parameters<typeof acknowledgePiImage>[1], path: string) { baseline = acknowledgePiImage(baseline, update, path); },
    async save({ draft, status, expectedVersion, read, full, patch, keepStatusIfUnchanged }: {
      draft: BusinessPiDraft; status: string; expectedVersion: string; keepStatusIfUnchanged?: boolean;
      read: () => Promise<PiRecordDetail>;
      full: (version: string) => Promise<PiRecordDetail>;
      patch: (delta: PiFieldDelta, version: string) => Promise<PiSaveAck>;
    }): Promise<PiRecordSaveResult> {
      if (recovery) {
        let detail: PiRecordDetail | null;
        try { detail = await read(); }
        catch (error) {
          if (recovery.expected === "new" && (error as { status?: number }).status === 404) detail = null;
          else throw error;
        }
        if (detail) {
          const current = piSaveBaselineFromDetail(detail);
          if (recovery.before) {
            const expected = normalizePiSavePayload(recovery.submitted, recovery.before.metadata);
            // Only the verified generation revision can advance the date on our behalf.
            if (recovery.issuedVersion === detail.updated_at) expected.pi_date = detail.pi.pi_date;
            else if (detail.generated_files?.length) expected.pi_date = recovery.before.payload.pi_date;
            baseline = recoverPiSaveBaseline(detail, recovery.before, expected, recovery.status);
            if (!baseline) throw new Error("无法确认 PI 保存结果，修改已保留，请重新打开并核对");
          } else if (detail.updated_at === recovery.expected) baseline = current;
          else if (current && samePiSavePayload(current.payload, normalizePiSavePayload(recovery.submitted, current.metadata)) && detail.status === recovery.status) baseline = current;
          else throw new Error("PI 已在其他页面更新，修改已保留，请重新打开并核对后保存");
          expectedVersion = detail.updated_at;
        }
        recovery = null;
      }
      if (baseline?.version !== expectedVersion) baseline = null;
      const operation = preparePiSave(baseline, draft, status, keepStatusIfUnchanged);
      if (operation.kind === "noop" && baseline) return baseline.receipt;
      const submitted = operation.kind === "full" ? toApiPi(draft) : operation.target;
      recovery = { before: baseline, submitted, status, expected: expectedVersion };
      let result: PiRecordSaveResult;
      try {
        result = operation.kind !== "full" && baseline
          ? await patch(operation.delta, baseline.version)
          : await full(expectedVersion);
      } catch (error) {
        // Authentication and validation rejections prove that this request did
        // not write. Retain the draft without introducing a recovery GET on login.
        if ([400, 401, 403, 422].includes((error as { status?: number }).status ?? 0)) recovery = null;
        throw error;
      }
      if ("kind" in result && result.kind === "delta") {
        if (!baseline) throw new Error("PI 保存基线丢失，请重新打开并核对");
        baseline = acknowledgePiDelta(baseline, result);
      } else baseline = piSaveBaselineFromDetail(result as PiRecordDetail);
      recovery = null;
      return result;
    },
  };
}
