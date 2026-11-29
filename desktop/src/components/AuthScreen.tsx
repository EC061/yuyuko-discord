import React, { useEffect, useState } from "react";
import { Shield, Server, Mail, KeyRound, CheckCircle2, AlertCircle, Link2 } from "lucide-react";
import {
  apiRequest,
  getServerUrl,
  loginEmail,
  setServerUrl,
  startDiscordOAuth,
} from "../lib/bridge";
import type { AppAccount, Lang, ServerMeta } from "../types";
import { ModeToggle, ThemeDots } from "./ThemeSwitcher";

interface Props {
  lang: Lang;
  pendingAccount?: AppAccount | null;
  onAuthenticated: () => Promise<void>;
  onLogout?: () => Promise<void>;
}

const BACKDROP: React.CSSProperties = {
  backgroundImage:
    "radial-gradient(circle at 15% 10%, var(--accent-soft), transparent 40%), radial-gradient(circle at 85% 90%, var(--enemy-soft), transparent 40%)",
};

function ThemeCorner({ lang }: { lang: Lang }) {
  return (
    <div className="chrome-corner absolute top-4 right-4 flex items-center gap-2.5 px-2.5 py-1.5 rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)]/80 backdrop-blur">
      <ThemeDots lang={lang} />
      <ModeToggle lang={lang} compact />
    </div>
  );
}

type Mode = "login" | "register" | "verify" | "reset_req" | "reset_confirm";

export const AuthScreen: React.FC<Props> = ({ lang, pendingAccount, onAuthenticated, onLogout }) => {
  const zh = lang === "zh";
  const [mode, setMode] = useState<Mode>("login");
  const [serverInput, setServerInput] = useState("http://127.0.0.1:8080");
  const [showServerConfig, setShowServerConfig] = useState(false);
  const [meta, setMeta] = useState<ServerMeta | null>(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [newPassword, setNewPassword] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function loadServerMeta() {
    const url = await getServerUrl();
    setServerInput(url);
    const res = await apiRequest<ServerMeta>("GET", "/api/v1/meta", undefined, false);
    if (res.ok) {
      setMeta(res.body);
    } else {
      setMeta(null);
    }
  }

  useEffect(() => {
    void loadServerMeta();
  }, []);

  async function handleSaveServer() {
    setError(null);
    try {
      await setServerUrl(serverInput);
      await loadServerMeta();
      setNotice(zh ? "服务器地址已更新" : "Server URL updated");
      setShowServerConfig(false);
    } catch (e: any) {
      setError(String(e));
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      if (mode === "login") {
        const res = await loginEmail(email, password);
        if (!res.ok) {
          setError(String(res.body?.detail || `Login failed (${res.status})`));
        } else {
          await onAuthenticated();
        }
      } else if (mode === "register") {
        const res = await apiRequest<any>(
          "POST",
          "/api/v1/auth/register",
          {
            email,
            password,
            display_name: displayName,
            invite_code: inviteCode.trim() || null,
          },
          false
        );
        if (!res.ok) {
          setError(String(res.body?.detail || `Register failed (${res.status})`));
        } else if (res.body?.requires_verification) {
          setNotice(
            zh
              ? "注册成功！请查收验证邮件并输入验证令牌（或点击邮件链接）。"
              : "Registered! Check your email for the verification link or paste the token below."
          );
          setMode("verify");
        } else {
          setNotice(
            zh
              ? "注册成功，请登录。"
              : "Account created! You can now sign in."
          );
          setMode("login");
        }
      } else if (mode === "verify") {
        const res = await apiRequest<any>("POST", "/api/v1/auth/verify-email", { token: tokenInput }, false);
        if (!res.ok) {
          setError(String(res.body?.detail || "Invalid or expired verification token"));
        } else {
          setNotice(zh ? "邮箱验证成功！请登录。" : "Email verified! Please sign in.");
          setMode("login");
        }
      } else if (mode === "reset_req") {
        const res = await apiRequest<any>(
          "POST",
          "/api/v1/auth/password-reset/request",
          { email },
          false
        );
        if (!res.ok) {
          setError(String(res.body?.detail || "Reset request failed"));
        } else {
          setNotice(
            zh
              ? "如果该邮箱存在，重置令牌已发送，请在下方输入。"
              : "If that email exists, a reset token was sent. Enter it below."
          );
          setMode("reset_confirm");
        }
      } else if (mode === "reset_confirm") {
        const res = await apiRequest<any>(
          "POST",
          "/api/v1/auth/password-reset/confirm",
          { token: tokenInput, new_password: newPassword },
          false
        );
        if (!res.ok) {
          setError(String(res.body?.detail || "Password reset failed"));
        } else {
          setNotice(zh ? "密码已重置！请使用新密码登录。" : "Password reset! Sign in with your new password.");
          setMode("login");
        }
      }
    } catch (err: any) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleResendVerify() {
    setError(null);
    setNotice(null);
    if (!email.trim()) {
      setError(zh ? "请先填写需要重发验证邮件的邮箱地址。" : "Enter your email address first to resend verification.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiRequest<any>(
        "POST",
        "/api/v1/auth/verify-email/resend",
        { email: email.trim() },
        false
      );
      if (!res.ok) {
        setError(String(res.body?.detail || "Resend failed"));
      } else {
        setNotice(
          zh
            ? "如果该邮箱尚未验证，新的验证邮件已发送，请查收。"
            : "If that email is unverified, a new verification email has been sent."
        );
      }
    } catch (err: any) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleDiscord(purpose: "login" | "link") {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await startDiscordOAuth(purpose);
      await onAuthenticated();
    } catch (err: any) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  if (pendingAccount && !pendingAccount.is_approved) {
    return (
      <div data-tauri-drag-region className="relative min-h-full flex items-center justify-center p-6" style={BACKDROP}>
        <ThemeCorner lang={lang} />
        <div className="animate-in w-full max-w-md rounded-2xl border border-[var(--border-color)] bg-[var(--bg-card)] shadow-xl overflow-hidden">
          <div className="top-stripe" />
          <div className="p-6 space-y-4">
            <div className="flex items-center gap-3">
              <div className="w-11 h-11 rounded-xl flex items-center justify-center shrink-0" style={{ background: "color-mix(in srgb, var(--warning) 14%, transparent)", color: "var(--warning)" }}>
                <Shield className="w-6 h-6" />
              </div>
              <div>
                <h1 className="text-lg font-bold">{zh ? "账号等待审批" : "Account Pending Approval"}</h1>
                <p className="text-xs text-[var(--text-muted)]">{pendingAccount.email || pendingAccount.discord_username}</p>
              </div>
            </div>
            <p className="text-sm text-[var(--text-secondary)] leading-relaxed">
              {zh
                ? "当前后端处于「内部/工会模式」。请绑定已加入本 Discord 服务器的账号以自动通过，或联系管理员审批（外部用户请自行部署后端）。"
                : "This backend is configured for internal guild use only. Link your Discord account (if you are in the guild) to auto-approve, or ask an admin to approve your account."}
            </p>
            {error && (
              <div className="alert alert-danger animate-in">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}
            <div className="flex flex-col gap-2">
              {!pendingAccount.discord_linked && (
                <button
                  disabled={busy}
                  onClick={() => handleDiscord("link")}
                  className="w-full py-2.5 rounded-xl btn-discord font-semibold text-sm flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                >
                  <Link2 className="w-4 h-4" />
                  {zh ? "绑定 Discord 以自动通过并同步数据" : "Link Discord to Auto-Approve & Sync"}
                </button>
              )}
              <button
                disabled={busy}
                onClick={() => onAuthenticated()}
                className="w-full py-2 field rounded-xl text-sm font-medium cursor-pointer"
              >
                {zh ? "刷新审批状态" : "Refresh Approval Status"}
              </button>
              {onLogout && (
                <button
                  onClick={onLogout}
                  className="w-full py-2 text-xs text-[var(--text-muted)] hover:underline cursor-pointer"
                >
                  {zh ? "退出登录" : "Sign Out"}
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="relative min-h-full flex items-center justify-center p-6" style={BACKDROP}>
      <ThemeCorner lang={lang} />
      <div className="animate-in w-full max-w-md rounded-2xl border border-[var(--border-color)] bg-[var(--bg-card)] shadow-xl overflow-hidden">
        <div className="top-stripe" />
        <div className="p-6 space-y-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-[var(--accent-soft)] border border-[color-mix(in_srgb,var(--accent)_25%,transparent)] flex items-center justify-center">
                <Shield className="w-6 h-6 text-[var(--accent-text)]" />
              </div>
              <div>
                <h1 className="text-[17px] font-bold tracking-tight">水表警察 · WoWS Stats Police</h1>
                <p className="text-xs text-[var(--text-muted)]">
                  {zh ? "实时雷达 • 0-10 评分预测 • 战后总结 • Discord 同步" : "Live Radar • 0-10 Ratings • Post-Game • Discord Sync"}
                </p>
              </div>
            </div>
            <button
              onClick={() => setShowServerConfig((v) => !v)}
              className="p-2 rounded-lg border border-[var(--border-color)] hover:bg-[var(--bg-subtle)] cursor-pointer"
              title={zh ? "配置后端服务器地址" : "Configure Backend Server URL"}
            >
              <Server className="w-4 h-4 text-[var(--text-secondary)]" />
            </button>
          </div>

          <div className="p-3 rounded-xl bg-[var(--accent-soft)] border border-[color-mix(in_srgb,var(--accent)_22%,transparent)] text-xs text-[var(--text-secondary)] leading-relaxed">
            {zh
              ? "提示：默认服务器仅限内部工会使用。外部用户请通过仓库中的 docker-compose.yml 自建后端，并在右上角图标处填入自己的服务器地址。"
              : "Note: The default server is for internal guild use only. External users should deploy their own backend via docker-compose.yml and configure its Server URL above."}
          </div>

          {showServerConfig && (
            <div className="p-3 card space-y-2">
              <label className="block text-xs font-semibold text-[var(--text-secondary)]">
                {zh ? "后端服务器 URL (HTTPS 或本地 127.0.0.1)" : "Backend Server URL (HTTPS or localhost)"}
              </label>
              <div className="flex gap-2">
                <input
                  value={serverInput}
                  onChange={(e) => setServerInput(e.target.value)}
                  className="flex-1 px-3 py-1.5 field text-sm"
                  placeholder="https://stats.yourdomain.com"
                />
                <button
                  type="button"
                  onClick={handleSaveServer}
                  className="px-3 py-1.5 rounded-lg bg-[var(--accent)] hover:brightness-110 text-[var(--accent-fg)] transition text-xs font-semibold cursor-pointer"
                >
                  {zh ? "保存" : "Save"}
                </button>
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">
                {meta ? (
                  <span className="inline-flex items-center gap-1.5">
                    <span className="w-1.5 h-1.5 rounded-full bg-[var(--success)]" />
                    {zh ? "后端已连接: " : "Connected: "}
                    <span className="font-semibold text-[var(--text-secondary)] tnum">Backend v{meta.version}</span>
                    <span>({meta.registration_mode})</span>
                  </span>
                ) : zh ? (
                  "尚未连接到服务器"
                ) : (
                  "Server unreachable"
                )}
              </div>
            </div>
          )}

          {error && (
            <div className="alert alert-danger animate-in">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          {notice && (
            <div className="alert alert-success animate-in">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          <button
            type="button"
            disabled={busy}
            onClick={() => handleDiscord("login")}
            className="w-full py-2.5 rounded-xl btn-discord font-semibold text-sm flex items-center justify-center gap-2 shadow-sm cursor-pointer disabled:opacity-50"
          >
            <svg className="w-5 h-5 fill-current" viewBox="0 0 24 24">
              <path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994a.076.076 0 0 0-.041-.106 13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.061 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028z" />
            </svg>
            {zh ? "使用 Discord 登录（自动同步 Bot 数据）" : "Continue with Discord (Auto-Sync Bot Data)"}
          </button>

          <div className="relative flex items-center">
            <div className="flex-1 border-t border-[var(--border-color)]" />
            <span className="px-3 text-xs text-[var(--text-muted)]">{zh ? "或使用邮箱" : "or with Email"}</span>
            <div className="flex-1 border-t border-[var(--border-color)]" />
          </div>

          <form onSubmit={handleSubmit} className="space-y-3" key={mode}>
            {(mode === "login" || mode === "register" || mode === "reset_req" || mode === "verify") && (
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                  {zh ? "邮箱" : "Email"}
                  {mode === "verify" ? (zh ? "（重发验证邮件时填写）" : " (needed to resend)") : ""}
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-2.5" />
                  <input
                    type="email"
                    required={mode !== "verify"}
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full pl-9 pr-3 py-2 field rounded-xl text-sm"
                    placeholder="captain@example.com"
                  />
                </div>
              </div>
            )}

            {(mode === "login" || mode === "register") && (
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                  {zh ? "密码" : "Password"}
                </label>
                <div className="relative">
                  <KeyRound className="w-4 h-4 text-[var(--text-muted)] absolute left-3 top-2.5" />
                  <input
                    type="password"
                    required
                    minLength={mode === "register" ? 10 : 1}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className="w-full pl-9 pr-3 py-2 field rounded-xl text-sm"
                    placeholder={mode === "register" ? (zh ? "至少 10 位字符" : "Min 10 characters") : "••••••••••"}
                  />
                </div>
              </div>
            )}

            {mode === "register" && (
              <>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                      {zh ? "显示名称" : "Display Name"}
                    </label>
                    <input
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      className="w-full px-3 py-2 field rounded-xl text-sm"
                      placeholder="Captain"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                      {zh ? "邀请码（可选）" : "Invite Code (optional)"}
                    </label>
                    <input
                      value={inviteCode}
                      onChange={(e) => setInviteCode(e.target.value)}
                      className="w-full px-3 py-2 field rounded-xl text-sm font-mono"
                      placeholder="Paste invite code"
                    />
                  </div>
                </div>
              </>
            )}

            {(mode === "verify" || mode === "reset_confirm") && (
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                  {zh ? "邮件令牌" : "Email Token"}
                </label>
                <input
                  required
                  value={tokenInput}
                  onChange={(e) => setTokenInput(e.target.value)}
                  className="w-full px-3 py-2 field rounded-xl text-sm font-mono"
                  placeholder="Paste token from email"
                />
              </div>
            )}

            {mode === "reset_confirm" && (
              <div>
                <label className="block text-xs font-medium text-[var(--text-secondary)] mb-1">
                  {zh ? "新密码（至少 10 位）" : "New Password (min 10 chars)"}
                </label>
                <input
                  type="password"
                  required
                  minLength={10}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="w-full px-3 py-2 field rounded-xl text-sm"
                />
              </div>
            )}

            <button
              type="submit"
              disabled={busy}
              className="w-full py-2.5 rounded-xl bg-[var(--accent)] hover:brightness-110 active:translate-y-px text-[var(--accent-fg)] transition font-semibold text-sm cursor-pointer disabled:opacity-50"
            >
              {busy
                ? zh
                  ? "处理中..."
                  : "Working..."
                : mode === "login"
                  ? zh
                    ? "登录"
                    : "Sign In"
                  : mode === "register"
                    ? zh
                      ? "创建账号"
                      : "Create Account"
                    : mode === "verify"
                      ? zh
                        ? "验证邮箱"
                        : "Verify Email"
                      : mode === "reset_req"
                        ? zh
                          ? "发送重置邮件"
                          : "Send Reset Email"
                        : zh
                          ? "确认重置密码"
                          : "Reset Password"}
            </button>
          </form>

          <div className="flex items-center justify-between gap-2 text-xs text-[var(--text-muted)] pt-1">
            {mode === "login" ? (
              <>
                <button type="button" onClick={() => setMode("register")} className="hover:text-[var(--accent-text)] cursor-pointer">
                  {zh ? "注册新账号" : "Create account"}
                </button>
                <button type="button" onClick={() => setMode("verify")} className="hover:text-[var(--accent-text)] cursor-pointer">
                  {zh ? "验证邮箱" : "Verify email"}
                </button>
                <button type="button" onClick={() => setMode("reset_req")} className="hover:text-[var(--accent-text)] cursor-pointer">
                  {zh ? "忘记密码？" : "Forgot password?"}
                </button>
              </>
            ) : (
              <>
                <button type="button" onClick={() => setMode("login")} className="hover:text-[var(--accent-text)] cursor-pointer">
                  {zh ? "← 返回登录" : "← Back to Sign In"}
                </button>
                {mode === "verify" && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleResendVerify()}
                    className="hover:text-[var(--accent-text)] cursor-pointer disabled:opacity-50"
                  >
                    {zh ? "重新发送验证邮件" : "Resend verification email"}
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
