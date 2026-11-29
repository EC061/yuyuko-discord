import React, { useEffect, useState } from "react";
import {
  FolderOpen,
  Link2,
  Unlink,
  LogOut,
  ShieldCheck,
  Ticket,
  Check,
  Ban,
  Palette,
  Download,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  User,
  Gamepad2,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { ModeToggle, ThemePicker } from "./ThemeSwitcher";
import { UpdateProgressBar } from "./UpdateBanner";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import {
  apiRequest,
  getServerUrl,
  pickDirectoryDialog,
  setServerUrl,
  startDiscordOAuth,
} from "../lib/bridge";
import type { AppAccount, Lang, Realm, WowsBinding, WowsPathStatus } from "../types";

interface Props {
  lang: Lang;
  updater: AppUpdaterState;
  account: AppAccount;
  bindings: WowsBinding[];
  pathStatus: WowsPathStatus;
  onChangeLang: (l: Lang) => Promise<void>;
  onSelectWowsPath: (dir: string) => Promise<void>;
  onRefreshAccount: () => Promise<void>;
  onLogout: () => Promise<void>;
}

export const SettingsView: React.FC<Props> = ({
  lang,
  updater,
  account,
  bindings,
  pathStatus,
  onChangeLang,
  onSelectWowsPath,
  onRefreshAccount,
  onLogout,
}) => {
  const zh = lang === "zh";
  const [bindRealm, setBindRealm] = useState<Realm>("na");
  const [bindNick, setBindNick] = useState("");
  const [addEmail, setAddEmail] = useState("");
  const [addPass, setAddPass] = useState("");
  const [serverInput, setServerInput] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // Admin panel state
  const [adminAccounts, setAdminAccounts] = useState<AppAccount[]>([]);
  const [invites, setInvites] = useState<any[]>([]);

  useEffect(() => {
    void getServerUrl().then(setServerInput);
    if (account.is_admin) {
      void loadAdminData();
    }
  }, [account.is_admin]);

  async function loadAdminData() {
    const [aRes, iRes] = await Promise.all([
      apiRequest<any>("GET", "/api/v1/admin/accounts"),
      apiRequest<any>("GET", "/api/v1/admin/invites"),
    ]);
    if (aRes.ok) setAdminAccounts(aRes.body.accounts || []);
    if (iRes.ok) setInvites(iRes.body.invites || []);
  }

  async function handleBindWows() {
    setMsg(null);
    setErr(null);
    const res = await apiRequest("POST", "/api/v1/bindings", { realm: bindRealm, nickname: bindNick.trim() });
    if (res.ok) {
      setBindNick("");
      setMsg(zh ? "WoWS 账号绑定成功（已与 Discord 同步）" : "WoWS account bound (synced with Discord)");
      await onRefreshAccount();
    } else {
      setErr(String(res.body?.detail || "Bind failed"));
    }
  }

  async function handleLinkDiscord() {
    setMsg(null);
    setErr(null);
    try {
      await startDiscordOAuth("link");
      setMsg(zh ? "Discord 绑定并合并数据成功！" : "Discord linked & data merged!");
      await onRefreshAccount();
    } catch (e: any) {
      setErr(String(e));
    }
  }

  async function handleUnlinkDiscord() {
    setMsg(null);
    setErr(null);
    const res = await apiRequest("POST", "/api/v1/auth/unlink-discord");
    if (res.ok) {
      setMsg(zh ? "已解绑 Discord（Bot 数据仍保留在原 Discord ID 下）" : "Discord unlinked (bot data remains on Discord ID)");
      await onRefreshAccount();
    } else {
      setErr(String(res.body?.detail || "Unlink failed"));
    }
  }

  async function handleAddEmail() {
    setMsg(null);
    setErr(null);
    const res = await apiRequest("POST", "/api/v1/auth/add-email", { email: addEmail, password: addPass });
    if (res.ok) {
      setAddEmail("");
      setAddPass("");
      setMsg(zh ? "邮箱与密码已添加！" : "Email & password added!");
      await onRefreshAccount();
    } else {
      setErr(String(res.body?.detail || "Failed to add email"));
    }
  }

  async function handlePickGameDir() {
    const dir = await pickDirectoryDialog();
    if (dir) {
      await onSelectWowsPath(dir);
    }
  }

  async function handleCreateInvite() {
    const res = await apiRequest("POST", "/api/v1/admin/invites", { max_uses: 5, ttl_hours: 168 });
    if (res.ok) {
      await loadAdminData();
    }
  }

  async function handleApprove(accId: string, approved: boolean) {
    await apiRequest("POST", `/api/v1/admin/accounts/${accId}/approve`, { approved });
    await loadAdminData();
  }

  async function handleToggleActive(accId: string, active: boolean) {
    await apiRequest("POST", `/api/v1/admin/accounts/${accId}/active`, { active });
    await loadAdminData();
  }

  const upd = updater;
  const updPct = updateProgressPct(upd.downloaded, upd.total);

  return (
    <div className="h-full overflow-y-auto">
      <div className="p-5 max-w-4xl mx-auto space-y-4 animate-in">
        <div className="flex items-end justify-between">
          <div>
            <h1 className="text-lg font-extrabold tracking-tight">{zh ? "设置" : "Settings"}</h1>
            <p className="text-xs text-[var(--text-muted)]">
              {zh ? "账号、外观、游戏路径与软件更新" : "Account, appearance, game path & updates"}
            </p>
          </div>
        </div>

        {msg && (
          <div className="alert alert-success animate-in">
            <CheckCircle2 className="w-4 h-4 shrink-0" />
            <span>{msg}</span>
          </div>
        )}
        {err && (
          <div className="alert alert-danger animate-in">
            <AlertCircle className="w-4 h-4 shrink-0" />
            <span>{err}</span>
          </div>
        )}

        {/* Appearance */}
        <section className="card p-5 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <SectionTitle icon={<Palette className="w-4 h-4" />} title={zh ? "外观主题" : "Appearance"} subtitle={zh ? "主题与明暗模式会保存在本机" : "Theme & mode are saved on this device"} />
            <ModeToggle lang={lang} />
          </div>
          <ThemePicker lang={lang} />
          <div className="flex items-center justify-between pt-3 border-t border-[var(--border-color)] text-xs">
            <span className="font-semibold">{zh ? "界面语言" : "Language"}</span>
            <select value={lang} onChange={(e) => void onChangeLang(e.target.value as Lang)} className="field">
              <option value="zh">简体中文</option>
              <option value="en">English</option>
            </select>
          </div>
        </section>

        {/* App Updates */}
        <section className="card p-5 space-y-3 text-xs">
          <div className="flex items-center justify-between gap-3">
            <SectionTitle
              icon={<Sparkles className="w-4 h-4" />}
              title={zh ? "软件更新" : "App Updates"}
              subtitle={
                <>
                  {zh ? "当前版本" : "Current version"}{" "}
                  <span className="font-mono font-semibold text-[var(--text-primary)]">v{upd.currentVersion ?? "—"}</span>
                  {upd.lastCheckedAt && (
                    <span className="ml-1.5">
                      · {zh ? "上次检查" : "checked"} {new Date(upd.lastCheckedAt).toLocaleTimeString()}
                    </span>
                  )}
                </>
              }
            />
            <button
              onClick={() => void upd.check()}
              disabled={upd.phase === "checking" || upd.phase === "installing"}
              className="btn"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${upd.phase === "checking" ? "animate-spin" : ""}`} />
              {upd.phase === "checking" ? (zh ? "检查中..." : "Checking...") : zh ? "检查更新" : "Check for Updates"}
            </button>
          </div>

          {upd.phase === "up_to_date" && (
            <div className="alert alert-success">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{zh ? "已是最新版本。" : "You're on the latest version."}</span>
            </div>
          )}
          {upd.phase === "error" && upd.error && (
            <div className="alert alert-danger">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{upd.error}</span>
            </div>
          )}

          {upd.update && (
            <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] overflow-hidden">
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5 bg-[var(--accent-soft)]">
                <div className="font-semibold">
                  {zh ? "新版本可用" : "New version available"}{" "}
                  <span className="font-mono text-[var(--accent-text)]">v{upd.update.version}</span>
                </div>
                <button
                  onClick={() => void upd.install()}
                  disabled={upd.phase === "installing"}
                  className="btn btn-primary"
                >
                  <Download className="w-3.5 h-3.5" />
                  {upd.phase === "installing"
                    ? zh
                      ? "正在下载..."
                      : "Downloading..."
                    : zh
                      ? "立即更新并重启"
                      : "Install & Restart"}
                </button>
              </div>
              {upd.phase === "installing" && (
                <div className="px-3.5 pt-3 flex items-center gap-2">
                  <UpdateProgressBar downloaded={upd.downloaded} total={upd.total} />
                  <span className="tnum text-[11px] text-[var(--text-muted)] shrink-0">
                    {updPct !== null ? `${updPct}%` : formatBytes(upd.downloaded)}
                  </span>
                </div>
              )}
              <div className="px-3.5 py-3">
                <div className="section-label mb-1.5">{zh ? "更新说明" : "Release Notes"}</div>
                <pre className="whitespace-pre-wrap font-sans text-[12px] leading-relaxed text-[var(--text-secondary)] max-h-48 overflow-y-auto">
                  {upd.update.body.trim() || (zh ? "（无更新说明）" : "(No release notes provided)")}
                </pre>
              </div>
            </div>
          )}
          {!upd.update && upd.phase !== "error" && upd.phase !== "up_to_date" && (
            <p className="text-[var(--text-muted)]">
              {zh ? "启动时会在后台静默检查更新。" : "Updates are checked silently in the background at startup."}
            </p>
          )}
        </section>

        {/* Unified Account & Discord Sync */}
        <section className="card p-5 space-y-4">
          <div className="flex items-center justify-between gap-3">
            <SectionTitle
              icon={<User className="w-4 h-4" />}
              title={zh ? "账号与 Discord 数据互通" : "Unified Account & Discord Sync"}
              subtitle={
                <>
                  {account.display_name} · {account.email || (zh ? "未绑定邮箱" : "No email")} ·{" "}
                  {account.discord_linked ? `Discord: @${account.discord_username}` : zh ? "未绑定 Discord" : "Discord not linked"}
                </>
              }
            />
            <button onClick={onLogout} className="btn btn-danger">
              <LogOut className="w-3.5 h-3.5" />
              {zh ? "退出登录" : "Sign Out"}
            </button>
          </div>

          <div className="flex flex-wrap gap-2">
            {!account.discord_linked ? (
              <button onClick={handleLinkDiscord} className="btn btn-discord">
                <Link2 className="w-3.5 h-3.5" />
                {zh ? "绑定 Discord 账号（合并既有水表数据）" : "Link Discord (Merge Existing Bot Data)"}
              </button>
            ) : (
              <button onClick={handleUnlinkDiscord} className="btn">
                <Unlink className="w-3.5 h-3.5" />
                {zh ? "解除 Discord 绑定" : "Unlink Discord"}
              </button>
            )}
          </div>

          {!account.has_password && (
            <div className="pt-3 border-t border-[var(--border-color)] space-y-2">
              <div className="text-xs font-semibold">{zh ? "添加邮箱与密码登录方式" : "Add Email + Password Login"}</div>
              <div className="flex gap-2">
                <input
                  type="email"
                  value={addEmail}
                  onChange={(e) => setAddEmail(e.target.value)}
                  placeholder="email@example.com"
                  className="field flex-1"
                />
                <input
                  type="password"
                  value={addPass}
                  onChange={(e) => setAddPass(e.target.value)}
                  placeholder={zh ? "密码（至少 10 位）" : "Password (min 10 chars)"}
                  className="field flex-1"
                />
                <button onClick={handleAddEmail} className="btn btn-primary">
                  {zh ? "保存" : "Add"}
                </button>
              </div>
            </div>
          )}
        </section>

        {/* WoWS Account Bindings */}
        <section className="card p-5 space-y-3">
          <SectionTitle icon={<Gamepad2 className="w-4 h-4" />} title={zh ? "战舰世界角色绑定（同步 wws bind）" : "WoWS Account Bindings"} />
          <div className="flex gap-2">
            <select value={bindRealm} onChange={(e) => setBindRealm(e.target.value as Realm)} className="field font-semibold">
              <option value="na">NA (美服)</option>
              <option value="eu">EU (欧服)</option>
              <option value="asia">ASIA (亚服)</option>
            </select>
            <input
              value={bindNick}
              onChange={(e) => setBindNick(e.target.value)}
              placeholder={zh ? "游戏昵称" : "WoWS Nickname"}
              className="field flex-1"
            />
            <button onClick={handleBindWows} disabled={!bindNick.trim()} className="btn btn-primary">
              {zh ? "绑定" : "Bind"}
            </button>
          </div>
          {bindings.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[var(--border-color)] p-4 text-center text-xs text-[var(--text-muted)]">
              {zh ? "尚未绑定任何战舰世界角色。" : "No WoWS accounts bound yet."}
            </div>
          ) : (
            <div className="rounded-xl border border-[var(--border-color)] divide-y divide-[var(--border-color)] text-xs overflow-hidden">
              {bindings.map((b) => (
                <div key={b.id} className="px-3 py-2 flex items-center justify-between bg-[var(--bg-card)]">
                  <div>
                    <span className="font-semibold">{b.nickname}</span>
                    <span className="ml-2 text-[var(--text-muted)] uppercase tnum">
                      {b.realm} · AID {b.account_id}
                    </span>
                  </div>
                  {b.is_default && (
                    <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">{zh ? "默认" : "Default"}</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Game Path & Server URL */}
        <section className="card p-5 space-y-4 text-xs">
          <SectionTitle icon={<SlidersHorizontal className="w-4 h-4" />} title={zh ? "游戏路径与连接" : "WoWS Path & Connection"} />
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="font-semibold flex items-center gap-1.5">
                <span
                  className="w-1.5 h-1.5 rounded-full"
                  style={{ background: pathStatus.valid ? "var(--success)" : "var(--warning)" }}
                />
                {zh ? "战舰世界安装目录" : "World of Warships Directory"}
              </div>
              <div className="text-[var(--text-muted)] font-mono mt-0.5 truncate">
                {pathStatus.path || (zh ? "未设置" : "Not configured")}
              </div>
              {pathStatus.replays_enabled === false && (
                <div className="text-[var(--warning)] mt-1">
                  {zh
                    ? "⚠️ 检测到 preferences.xml 关闭了录像 (isReplayEnabled=false)，请开启录像以启用实时雷达。"
                    : "⚠️ Replays appear disabled in preferences.xml. Enable replays for Live Radar."}
                </div>
              )}
            </div>
            <button onClick={handlePickGameDir} className="btn shrink-0">
              <FolderOpen className="w-3.5 h-3.5" />
              {zh ? "选择目录" : "Browse"}
            </button>
          </div>

          <div className="flex items-center gap-2 pt-3 border-t border-[var(--border-color)]">
            <span className="font-semibold shrink-0">{zh ? "后端地址" : "Server URL"}</span>
            <input value={serverInput} onChange={(e) => setServerInput(e.target.value)} className="field flex-1 font-mono" />
            <button
              onClick={async () => {
                setErr(null);
                setMsg(null);
                try {
                  await setServerUrl(serverInput);
                  await onLogout();
                } catch (e: any) {
                  setErr(String(e));
                }
              }}
              className="btn"
            >
              {zh ? "保存并重登" : "Save & Sign Out"}
            </button>
          </div>
        </section>

        {/* Admin Panel (visible only to admins) */}
        {account.is_admin && (
          <section className="card p-5 space-y-4 text-xs" style={{ borderColor: "color-mix(in srgb, var(--accent) 35%, var(--border-color))" }}>
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold flex items-center gap-1.5 text-[var(--accent-text)]">
                <ShieldCheck className="w-4 h-4" />
                {zh ? "管理员控制台（账号审批 & 邀请码）" : "Admin Console (Approvals & Invites)"}
              </h2>
              <button onClick={handleCreateInvite} className="btn btn-primary">
                <Ticket className="w-3.5 h-3.5" />
                {zh ? "生成邀请码" : "New Invite Code"}
              </button>
            </div>

            {invites.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {invites.slice(0, 8).map((inv) => (
                  <div key={inv.code} className="px-2.5 py-1 rounded-lg bg-[var(--bg-subtle)] border border-[var(--border-color)] font-mono">
                    {inv.code} <span className="text-[var(--text-muted)]">({inv.uses_count}/{inv.max_uses})</span>
                  </div>
                ))}
              </div>
            )}

            <div className="rounded-xl border border-[var(--border-color)] divide-y divide-[var(--border-color)] overflow-hidden">
              {adminAccounts.map((a) => (
                <div key={a.id} className="px-3 py-2 flex items-center justify-between gap-2 bg-[var(--bg-card)]">
                  <div className="min-w-0">
                    <span className="font-semibold">{a.display_name}</span>
                    <span className="ml-2 text-[var(--text-muted)]">{a.email || `@${a.discord_username}`}</span>
                    {!a.is_approved && (
                      <span className="chip ml-2" style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 14%, transparent)" }}>
                        {zh ? "待审批" : "Pending"}
                      </span>
                    )}
                    {!a.is_active && (
                      <span className="chip ml-1.5" style={{ color: "var(--danger)", background: "color-mix(in srgb, var(--danger) 12%, transparent)" }}>
                        {zh ? "已禁用" : "Banned"}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {!a.is_approved && (
                      <button
                        onClick={() => handleApprove(a.id, true)}
                        className="btn py-1 px-2"
                        style={{ background: "var(--success)", color: "#fff", borderColor: "transparent" }}
                      >
                        <Check className="w-3 h-3" /> {zh ? "通过" : "Approve"}
                      </button>
                    )}
                    <button onClick={() => handleToggleActive(a.id, !a.is_active)} className="btn py-1 px-2">
                      <Ban className="w-3 h-3" /> {a.is_active ? (zh ? "禁用" : "Ban") : zh ? "解封" : "Unban"}
                    </button>
                  </div>
                </div>
              ))}
              {adminAccounts.length === 0 && (
                <div className="p-4 text-center text-[var(--text-muted)]">{zh ? "暂无账号" : "No accounts"}</div>
              )}
            </div>
          </section>
        )}
      </div>
    </div>
  );
};

function SectionTitle({ icon, title, subtitle }: { icon: React.ReactNode; title: string; subtitle?: React.ReactNode }) {
  return (
    <div className="flex items-start gap-2.5 min-w-0">
      <div className="w-7 h-7 rounded-lg bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center shrink-0">
        {icon}
      </div>
      <div className="min-w-0">
        <h2 className="text-sm font-bold leading-tight">{title}</h2>
        {subtitle && <p className="text-xs text-[var(--text-muted)] mt-0.5 truncate">{subtitle}</p>}
      </div>
    </div>
  );
}
