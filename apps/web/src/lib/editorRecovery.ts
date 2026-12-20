export const EDITOR_RECOVERY_PREFIX = "mu-contract-editor-recovery-v1:";
const MAX_RECOVERY_AGE_MS = 7 * 24 * 60 * 60 * 1000;

export type EditorRecovery<T> = { schema: 1; savedAt: number; value: T };
export function parseEditorRecovery<T>(raw: string | null, now = Date.now()): EditorRecovery<T> | null {
  if (!raw) return null;
  try {
    const item = JSON.parse(raw);
    return item?.schema === 1 && Number.isFinite(item.savedAt) && item.savedAt <= now
      && now - item.savedAt < MAX_RECOVERY_AGE_MS && item.value != null ? item : null;
  } catch { return null; }
}

/** Compare only fields the operator edited. Never overwrite a changed server field. */
export function reconcileRecoveryPatch<T extends object>(base: T, current: T, desired: Partial<T>,
  equal: (field: keyof T, left: any, right: any) => boolean = (_field, a, b) => a === b): Partial<T> {
  const patch: Partial<T> = {};
  for (const key of Object.keys(desired) as (keyof T)[]) {
    if (equal(key, current[key], desired[key])) continue; // Response may have been lost after commit.
    if (!equal(key, current[key], base[key])) throw new Error("服务器中的相同字段已更新，本地草稿需要核对后再录入");
    patch[key] = desired[key];
  }
  return patch;
}
