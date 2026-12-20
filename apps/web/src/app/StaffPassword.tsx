"use client";

import { KeyRound } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useBusinessLeaveProtection } from "@/components/page";
import { BusinessDialog } from "@/components/page/BusinessDialog";
import { notifyWorkspaceChange, staffCredentials } from "@/lib/auth";

export function StaffPassword() {
  const { requestLeave } = useBusinessLeaveProtection();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const newPassword = String(data.get("newPassword"));
    if (newPassword.length < 8) return setError("新密码至少需要 8 位");
    if (newPassword !== data.get("confirm")) return setError("两次输入的新密码不一致");
    setBusy(true);
    const failure = await staffCredentials({ oldPassword: String(data.get("oldPassword")), newPassword });
    if (failure) {
      setBusy(false);
      setError(failure);
      return;
    }
    notifyWorkspaceChange();
    try { sessionStorage.setItem("mucont-password-updated", "1"); } catch { /* Storage may be disabled. */ }
    location.reload();
  }
  return <>
    <button className="settingsCenterNavItem" type="button" onClick={() => { void requestLeave(() => { setError(""); setOpen(true); }).catch(() => setError("请先保存当前修改")); }}>
      <KeyRound size={16} aria-hidden="true" /><strong>修改密码</strong>
    </button>
    {open && <BusinessDialog title="修改密码" size="small" onCancel={busy ? undefined : () => setOpen(false)}
      description="新密码至少 8 位。修改后，本账号在 MuCont 和 Ledger 的所有设备上都需要重新登录。"
      footer={<>
        <button type="button" className="secondaryButton" disabled={busy} onClick={() => setOpen(false)}>取消</button>
        <button type="submit" form="staff-password" className="primaryButton" disabled={busy}>{busy ? "正在修改" : "确认修改"}</button>
      </>}>
      <form id="staff-password" method="post" onSubmit={submit} style={{ display: "grid", gap: 14 }}>
        {([["oldPassword", "当前密码"], ["newPassword", "新密码"], ["confirm", "确认新密码"]] as const).map(([name, label]) =>
          <label key={name} style={{ display: "grid", gap: 5 }}>{label}
            <input name={name} type="password" minLength={name === "oldPassword" ? undefined : 8} required autoComplete={name === "oldPassword" ? "current-password" : "new-password"} />
          </label>)}
        {error && <p role="alert">{error}</p>}
      </form>
    </BusinessDialog>}
  </>;
}
