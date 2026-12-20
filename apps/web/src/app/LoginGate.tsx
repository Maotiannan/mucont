"use client";

import { MuMark } from "@/components/MuMark";
import { ArrowRight, Eye, EyeOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { CSSProperties, FormEvent, ReactNode } from "react";

import { LogoutSessionChanged, canLogoutOffline, usesStaffLogin, authUnavailable, staffCredentials, notifyWorkspaceChange, grantAccess, isAccessGranted, revokeAccess } from "@/lib/auth";
import { businessQueryCache } from "@/lib/businessQueryCache";
import { invalidateProductMaintenanceDetails } from "@/lib/productMaintenanceCache";
import { AuthSessionProvider } from "./AuthSessionContext";

// Gates the workspace behind a simple login. Children are only mounted after a
// successful sign-in, so the app does not load (or fetch) until access is
// granted.
export function LoginGate({ children }: { children: ReactNode }) {
  const [passwordChanged, setPasswordChanged] = useState(false);
  const [rechecking, setRechecking] = useState(false);
  const [checkingFailed, setCheckingFailed] = useState(false);
  const [logout, setLogout] = useState<"idle" | "pending" | "failed" | "changed">("idle");
  const [retry, setRetry] = useState(0);
  const [ready, setReady] = useState(false);
  const [granted, setGranted] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);
  const sessionGeneration = useRef(0);
  const [account, setAccount] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const verify = async () => {
      const ok = await isAccessGranted();
      if (ok || cancelled || !authUnavailable()) return ok;
      return new Promise<boolean>(resolve => {
        timer = window.setTimeout(() => resolve(isAccessGranted()), 450);
      });
    };
    void verify()
      .then((accessGranted) => {
        if (!cancelled) {
          setCheckingFailed(!accessGranted && authUnavailable());
          setGranted(accessGranted);
          try {
            if (!accessGranted && usesStaffLogin() && sessionStorage.getItem("mucont-password-updated")) {
              sessionStorage.removeItem("mucont-password-updated");
              setPasswordChanged(true);
            }
          } catch { /* Storage may be disabled. */ }
        }
      })
      .finally(() => {
        if (!cancelled) {
          setReady(true);
        }
      });
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [retry]);

  useEffect(() => {
    if (!granted || sessionExpired || logout !== "idle") return;
    let retryTimer: number | undefined;
    let failures = 0;
    let protectionRequired = false;
    let recoveryNeeded = false;
    let outageTimer: number | undefined;
    let cancelled = false;
    let checking = false;
    let checkAgain = false;
    // Routine focus/visibility events share a background check. Only an actual
    // identity signal may hide editors, including when a quiet check is in flight.
    const verifyCurrent = (protect: boolean) => {
      if (protect && usesStaffLogin()) {
        // A denial or account switch takes priority even during a quiet retry.
        protectionRequired = true;
        setRechecking(true);
        window.clearTimeout(retryTimer);
        retryTimer = undefined;
      }
      if (retryTimer !== undefined) return;
      if (checking) {
        if (protect) checkAgain = true;
        return;
      }
      checking = true;

      const generation = sessionGeneration.current;
      // An earlier request can return 401 after a successful new login. Check
      // the current HttpOnly cookie before asking the user to sign in again.
      void isAccessGranted().then(valid => {
        if (cancelled || generation !== sessionGeneration.current) return;
        if (!valid && authUnavailable()) {
          if (checkAgain) return;
          failures += 1;
          recoveryNeeded = true;
          if (protectionRequired) {
            setRechecking(false);
            setCheckingFailed(true);
          } else if (outageTimer === undefined) {
            // Do not hide a verified workspace for a transient focus check.
            // Bound prolonged uncertainty. All requests still require live authorization.
            outageTimer = window.setTimeout(() => {
              protectionRequired = true;
              setCheckingFailed(true);
            }, 30_000);
          }
          retryTimer = window.setTimeout(() => {
            retryTimer = undefined;
            verifyCurrent(false);
          }, Math.min(15000, 450 * 2 ** (failures - 1)));
          return;
        }
        if (valid && checkAgain) return;
        window.clearTimeout(outageTimer);
        outageTimer = undefined;
        if (valid && recoveryNeeded) window.dispatchEvent(new Event("mu-contract:session-restored"));
        protectionRequired = false;
        recoveryNeeded = false;
        failures = 0;
        setRechecking(false);
        setCheckingFailed(false);
        if (!valid) {
          if (usesStaffLogin()) {
            setGranted(false);
            invalidateProductMaintenanceDetails();
            businessQueryCache.clear();
          }
          setSessionExpired(true);
          setError(null);
        }
      }).finally(() => {
        checking = false;
        if (checkAgain && !cancelled) {
          checkAgain = false;
          handleExpired();
        }
      });
    };
    const handleExpired = () => verifyCurrent(true);
    const refresh = () => verifyCurrent(false);
    const unavailable = () => {
      recoveryNeeded = true;
      refresh();
    };
    const online = () => {
      window.clearTimeout(retryTimer);
      retryTimer = undefined;
      refresh();
    };
    const channel = usesStaffLogin() && typeof BroadcastChannel !== "undefined"
      ? new BroadcastChannel("mucont-workspace") : null;
    const retryNow = () => {
      window.clearTimeout(retryTimer);
      retryTimer = undefined;
      handleExpired();
    };
    const visible = () => { if (!document.hidden) refresh(); };
    const onMessage = (event: MessageEvent) => {
      if (event.data === "mounted") refresh();
      else retryNow();
    };
    if (usesStaffLogin()) {
      window.addEventListener("focus", refresh);
      window.addEventListener("pageshow", refresh);
      document.addEventListener("visibilitychange", visible);
      channel?.addEventListener("message", onMessage);
      channel?.postMessage("mounted");
    }
    window.addEventListener("online", online);
    window.addEventListener("mu-contract:session-unavailable", unavailable);
    window.addEventListener("mu-contract:retry-auth", retryNow);
    window.addEventListener("mu-contract:session-expired", handleExpired);
    return () => {
      cancelled = true;
      window.clearTimeout(retryTimer);
      window.clearTimeout(outageTimer);
      channel?.close();
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("pageshow", refresh);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("online", online);
      window.removeEventListener("mu-contract:session-unavailable", unavailable);
      window.removeEventListener("mu-contract:retry-auth", retryNow);
      window.removeEventListener("mu-contract:session-expired", handleExpired);
    };
  }, [granted, sessionExpired, logout]);

  useEffect(() => {
    if (granted || !checkingFailed || logout !== "idle") return;
    const again = () => setRetry(value => value + 1);
    const timer = window.setTimeout(again, Math.min(15000, 1500 * 2 ** retry));
    window.addEventListener("online", again);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("online", again);
    };
  }, [granted, checkingFailed, logout, retry]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    try {
      if (usesStaffLogin()) {
        const fields = new FormData(event.currentTarget);
        const failure = await staffCredentials({ email: String(fields.get("email")).trim(), password: String(fields.get("password")) });
        setPassword("");
        if (failure) { setError(failure); return; }
        notifyWorkspaceChange();
        // Reset module caches and outstanding editor callbacks before adopting a new identity.
        location.reload();
        return;
      }
      if (await grantAccess(account, password)) {
        sessionGeneration.current += 1;
        setShowPassword(false);
        setGranted(true);
        setSessionExpired(false);
        setError(null);
        setPassword("");
      } else {
        setError("账户或密码不正确");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSignOut() {
    if (logout === "pending") return;
    sessionGeneration.current += 1;
    setRechecking(false);
    setLogout("pending");
    try { await revokeAccess(); } catch (error) {
      setLogout(error instanceof LogoutSessionChanged ? "changed" : "failed");
      return;
    }
    invalidateProductMaintenanceDetails();
    businessQueryCache.clear();
    sessionGeneration.current += 1;
    if (usesStaffLogin()) {
      notifyWorkspaceChange();
      location.reload();
      return;
    }
    setLogout("idle");
    setGranted(false);
    setSessionExpired(false);
    setAccount("");
    setPassword("");
  }

  if (!ready) {
    return <div style={bootStyle} role="status">正在核实登录状态…</div>;
  }

  const suspended = sessionExpired || checkingFailed || rechecking || logout !== "idle";
  return (
    <>
    {granted ? <AuthSessionProvider signOut={handleSignOut} suspended={suspended}>
      {/* Keep editor state and recovery alive; do not discard failed edits on 401. */}
      <div hidden={suspended} style={suspended ? undefined : { display: "contents" }}>{children}</div>
    </AuthSessionProvider> : null}
    {rechecking ? <div style={bootStyle} role="status">正在重新核实登录状态…</div> :
      !granted || suspended ? (
    checkingFailed || logout !== "idle" ? (
      <div style={pageStyle}><div style={cardStyle}>
        {logout !== "idle" ? <>
          <p role="status">{logout === "pending" ? "正在退出登录…" : logout === "changed" ? "页面或登录账号已变更，未退出其他会话。请刷新后核对当前账号。" : "未能确认退出，请重试。"}</p>
          {logout === "changed" && <button type="button" style={submitStyle} onClick={() => location.reload()}>刷新并核对账号</button>}
          {logout === "failed" && <button type="button" style={submitStyle} onClick={handleSignOut}>重试退出</button>}
        </> : <>
          <p role="alert" style={errorStyle}>{granted ? "连接尚未恢复，已暂时保护工作区。恢复后会自动继续。" : "暂时无法连接登录服务，正在重试。"}</p>
          <button type="button" style={submitStyle} onClick={() => {
            if (granted) window.dispatchEvent(new Event("mu-contract:retry-auth"));
            else { setReady(false); setRetry(value => value + 1); }
          }}>重新检查</button>
          {canLogoutOffline() && <button type="button" onClick={handleSignOut}>退出当前会话</button>}
        </>}
      </div></div>
    ) : <main className="mcLogin">
      <section className="mcLoginPanel">
      <div className="mcBrand"><MuMark />MuCont</div>
      <form method="post" onSubmit={handleSubmit}>
        <h1>登录工作台</h1>
        <p className="mcLoginText">{sessionExpired
          ? usesStaffLogin() ? "登录已失效或账号已切换，请重新登录。" : "登录已失效，请重新登录。未保存的修改仍保留在当前页面，登录后请确认保存。"
          : passwordChanged ? "密码已修改，请用新密码登录" : "使用你的账号继续处理业务单据"}</p>

        <label >
          <span >{usesStaffLogin() ? "账号（邮箱）" : "账户"}</span>
          <input
            name="email"
            type={usesStaffLogin() ? "email" : "text"}
            required
            autoComplete="username"
            autoFocus

            value={account}
            onChange={(event) => setAccount(event.target.value)}
          />
        </label>

        <label >
          <span >密码</span>
          <span className="mcPassword"><input
            name="password"
            required
            autoComplete="current-password"

            type={showPassword ? "text" : "password"}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          /><button type="button" className="mcIcon" aria-label={showPassword ? "隐藏密码" : "显示密码"}
            onClick={()=>setShowPassword(v=>!v)}>{showPassword?<EyeOff size={18}/>:<Eye size={18}/>}</button></span>
        </label>

        {error ? <p role="alert" style={errorStyle}>{error}</p> : null}

        <button type="submit" className="mcLoginButton" disabled={submitting || (!usesStaffLogin() && (!account.trim() || !password))}>
          {submitting ? "登录中" : "登录"} <ArrowRight size={18}/>
        </button>
      </form>
      </section>
      <div className="mcMotif" aria-hidden="true"><MuMark /></div>
    </main>
    ) : null}
    </>
  );
}

const bootStyle: CSSProperties = {
  minHeight: "100vh",
  background: "#f4f5f7",
};

const pageStyle: CSSProperties = {
  alignItems: "center",
  background: "#f4f5f7",
  display: "flex",
  justifyContent: "center",
  minHeight: "100vh",
  padding: "24px",
};

const cardStyle: CSSProperties = {
  background: "var(--paper, #ffffff)",
  border: "1px solid var(--border, #e1e4e9)",
  borderRadius: "12px",
  boxShadow: "0 12px 40px rgb(16 24 40 / 12%)",
  display: "grid",
  gap: "14px",
  maxWidth: "360px",
  padding: "26px 24px",
  width: "100%",
};

const errorStyle: CSSProperties = {
  background: "#fbeeec",
  border: "1px solid #d8aaa2",
  borderRadius: "6px",
  color: "var(--danger, #b23a2b)",
  fontSize: "13px",
  margin: 0,
  padding: "8px 11px",
};

const submitStyle: CSSProperties = {
  background: "var(--accent, #1f4f86)",
  border: "1px solid var(--accent, #1f4f86)",
  borderRadius: "6px",
  color: "#ffffff",
  cursor: "pointer",
  fontSize: "15px",
  fontWeight: 700,
  letterSpacing: "0.1em",
  marginTop: "4px",
  minHeight: "40px",
};
