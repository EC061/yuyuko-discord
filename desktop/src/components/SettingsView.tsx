import React, { useEffect, useRef, useState } from "react";
import {
  FolderOpen,
  Link2,
  Unlink,
  LogOut,
  Palette,
  Download,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  User,
  Gamepad2,
  SlidersHorizontal,
  Sparkles,
  ShieldCheck,
} from "lucide-react";
import { ModeToggle, ThemePicker } from "./ThemeSwitcher";
import { usePrFocus } from "./SignalQualityBadge";
import { WowsPathNotice } from "./WowsPathNotice";
import { UpdateProgressBar } from "./UpdatePopup";
import { MarkdownNotes } from "./MarkdownNotes";
import { WgAuthModal } from "./festive/WgAuthModal";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import {
  apiRequest,
  getServerUrl,
  setServerUrl,
  startDiscordOAuth,
} from "../lib/bridge";
import {
  bumpViewCacheSessionGen,
  clearAccountViewCache,
  getViewCacheSessionGen,
  isViewCacheStale,
  readViewCache,
  writeViewCache,
} from "../lib/viewCache";
import type { AppAccount, CurrencyCode, Lang, Realm, WowsBinding, WowsPathStatus } from "../types";
import type { WgAuthorizationItem } from "../types/festive";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  updater: AppUpdaterState;
  account: AppAccount;
  bindings: WowsBinding[];
  pathStatus: WowsPathStatus;
  pathNotice: WowsPathStatus | null;
  watcherActive: boolean;
  pathBusy: boolean;
  onPickWowsFolder: () => Promise<void>;
  onDismissPathNotice: () => void;
  onChangeLang: (l: Lang) => Promise<void>;
  onChangeCurrency: (c: CurrencyCode) => Promise<void>;
  onSelectWowsPath: (dir: string) => Promise<void>;
  onRefreshAccount: () => Promise<void>;
  onLogout: () => Promise<void>;
  wgAuthEventSeq?: number;
  autoScanReplay?: boolean;
  onChangeAutoScanReplay?: (enabled: boolean) => void;
}

export const SettingsView: React.FC<Props> = ({
  lang,
  currency,
  updater,
  account,
  bindings,
  pathStatus,
  pathNotice,
  watcherActive,
  pathBusy,
  onPickWowsFolder,
  onDismissPathNotice,
  onChangeLang,
  onChangeCurrency,
  onSelectWowsPath,
  onRefreshAccount,
  onLogout,
  wgAuthEventSeq = 0,
  autoScanReplay = true,
  onChangeAutoScanReplay,
}) => {
  const zh = lang === "zh";
  const [prFocus, setPrFocusMode] = usePrFocus();
  const [bindRealm, setBindRealm] = useState<Realm>("na");
  const [bindNick, setBindNick] = useState("");
  const [wgAuths, setWgAuths] = useState<WgAuthorizationItem[]>(
    () => readViewCache<WgAuthorizationItem[]>(account.id, "festive:wg-auth")?.data ?? []
  );
  const [wgModalOpen, setWgModalOpen] = useState(false);
  const prevWgAuthSeqRef = useRef(wgAuthEventSeq);

  async function loadWgAuths(force = false) {
    const cached = readViewCache<WgAuthorizationItem[]>(account.id, "festive:wg-auth");
    if (cached) setWgAuths(cached.data);
    if (!force && cached && !isViewCacheStale(cached)) return;
    const sessionGen = getViewCacheSessionGen();
    try {
      const res = await apiRequest<{ enabled: boolean; accounts: WgAuthorizationItem[] }>("GET", "/api/v1/wg-auth/accounts");
      if (sessionGen !== getViewCacheSessionGen()) return;
      if (res.ok && res.body?.accounts) {
        setWgAuths(res.body.accounts);
        writeViewCache(account.id, "festive:wg-auth", res.body.accounts, undefined, sessionGen);
      }
    } catch {
      /* ignore transient network error */
    }
  }

  useEffect(() => {
    const seqChanged = prevWgAuthSeqRef.current !== wgAuthEventSeq;
    prevWgAuthSeqRef.current = wgAuthEventSeq;
    void loadWgAuths(seqChanged);
  }, [account.id, wgAuthEventSeq]);
  const [addEmail, setAddEmail] = useState("");
  const [addPass, setAddPass] = useState("");
  const [serverInput, setServerInput] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    void getServerUrl().then(setServerInput).catch(() => {});
  }, []);

  async function handleBindWows() {
    setMsg(null);
    setErr(null);
    const res = await apiRequest("POST", "/api/v1/bindings", { realm: bindRealm, nickname: bindNick.trim() });
    if (res.ok) {
      setBindNick("");
      bumpViewCacheSessionGen();
      clearAccountViewCache(account.id);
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
      bumpViewCacheSessionGen();
      clearAccountViewCache(account.id);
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
      bumpViewCacheSessionGen();
      clearAccountViewCache(account.id);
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

  const upd = updater;
  const updPct = updateProgressPct(upd.downloaded, upd.total);

  return (
    <div className="h-full overflow-y-auto">
      <div className="p-5 max-w-4xl mx-auto space-y-4 animate-in">
        <div data-tauri-drag-region className="flex items-end justify-between">
          <div>
            <h1 className="text-[17px] font-bold tracking-tight">{zh ? "设置" : "Settings"}</h1>
            <p className="text-xs text-[var(--text-muted)]">
              {zh ? "账号、外观、游戏路径与软件更新" : "Account, appearance, game path & updates"}
              {account.is_admin && (zh ? " · 管理功能已移至左侧「管理后台」" : " · Admin tools live under “Admin” in the sidebar")}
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
            <SectionTitle icon={<Palette className="w-4 h-4" />} title={zh ? "外观主题" : "Appearance"} />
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
          <div className="flex items-center justify-between pt-3 border-t border-[var(--border-color)] text-xs">
            <div>
              <div className="font-semibold">{zh ? "首选货币（圣诞模拟与规划）" : "Preferred Currency (Festive Simulator)"}</div>
              <div className="text-[11px] text-[var(--text-muted)]">
                {zh ? "与「扫雪与船池」页内切换实时同步" : "Synced with the inline switcher in Festive & Santa"}
              </div>
            </div>
            <select value={currency} onChange={(e) => void onChangeCurrency(e.target.value as CurrencyCode)} className="field font-semibold">
              <option value="USD">USD ($)</option>
              <option value="EUR">EUR (€)</option>
              <option value="CNY">CNY (¥)</option>
              <option value="JPY">JPY (¥)</option>
            </select>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-[var(--border-color)] text-xs">
            <div>
              <div className="font-semibold">{zh ? "默认 PR 口径" : "Default PR Focus"}</div>
              <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                {zh
                  ? "两类 PR 与 0–10 评分均会同时显示，此项决定哪一个 PR 排在首位"
                  : "Both PRs and 0–10 Rating stay visible; chooses which PR sits first"}
              </div>
            </div>
            <div className="segmented" role="group" aria-label={zh ? "默认 PR 口径" : "Default PR Focus"}>
              <button
                type="button"
                aria-pressed={prFocus === "impact"}
                onClick={() => setPrFocusMode("impact")}
              >
                {zh ? "均权 / 贡献 PR" : "Impact / Ship-Norm PR"}
              </button>
              <button
                type="button"
                aria-pressed={prFocus === "classic"}
                onClick={() => setPrFocusMode("classic")}
              >
                {zh ? "经典 PR (WN)" : "Classic PR (WN)"}
              </button>
            </div>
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
                <div className="max-h-56 overflow-y-auto pr-1">
                  <MarkdownNotes
                    content={upd.update.body}
                    emptyLabel={zh ? "（无更新说明）" : "(No release notes provided)"}
                  />
                </div>
              </div>
            </div>
          )}
          {!upd.update && upd.phase !== "error" && upd.phase !== "up_to_date" && (
            <p className="text-[var(--text-muted)]">
              {zh
                ? "启动时及每 10 分钟会自动在后台静默检查更新。"
                : "Updates are checked silently at startup and every 10 minutes."}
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
              {bindings.map((b) => {
                const wgAuth = wgAuths.find((a) => a.realm === b.realm && a.account_id === b.account_id);
                return (
                  <div key={b.id} className="px-3 py-2 flex flex-wrap items-center justify-between gap-2 bg-[var(--bg-card)]">
                    <div>
                      <span className="font-semibold">{b.nickname}</span>
                      <span className="ml-2 text-[var(--text-muted)] uppercase tnum">
                        {b.realm} · AID {b.account_id}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {wgAuth ? (
                        <span
                          className={`chip ${
                            wgAuth.status === "active" || wgAuth.status === "expiring"
                              ? "bg-[var(--friendly)]/15 text-[var(--friendly)]"
                              : "bg-amber-500/15 text-amber-500"
                          }`}
                          title={
                            zh
                              ? "服务端每 6 小时自动续期；修改 WG 密码或官方撤销时需重新授权"
                              : "Auto-renewed every 6h server-side; password reset or WG revocation requires re-auth"
                          }
                        >
                          {wgAuth.status === "active" || wgAuth.status === "expiring"
                            ? zh
                              ? "港口已授权 · 永久保活"
                              : "Port Authorized · Keep-Alive"
                            : zh
                              ? `授权已失效 (${wgAuth.status})`
                              : `Auth ${wgAuth.status}`}
                        </span>
                      ) : (
                        <span className="chip bg-[var(--bg-subtle)] text-[var(--text-muted)]">
                          {zh ? "未授权港口" : "Port Unverified"}
                        </span>
                      )}
                      {b.is_default && (
                        <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">{zh ? "默认" : "Default"}</span>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
          <div className="flex items-center justify-between pt-2 text-xs">
            <span className="text-[var(--text-muted)]">
              {zh ? "授权 Wargaming 港口以获取 0 场战舰与达布隆余额" : "Authorize Wargaming port for exact 0-battle ships & Doubloons"}
            </span>
            <button type="button" onClick={() => setWgModalOpen(true)} className="btn text-xs flex items-center gap-1">
              <ShieldCheck className="w-3.5 h-3.5 text-[var(--accent-text)]" />
              {zh ? "管理 WG 港口授权" : "Manage WG Port Auth"}
            </button>
          </div>
          <WgAuthModal
            open={wgModalOpen}
            lang={lang}
            defaultRealm={bindRealm}
            authorizations={wgAuths}
            onClose={() => setWgModalOpen(false)}
            onAuthorized={async () => {
              bumpViewCacheSessionGen();
              clearAccountViewCache(account.id);
              await loadWgAuths(true);
              await onRefreshAccount();
            }}
          />
        </section>

        {/* Game Path & Server URL */}
        <section className="card p-5 space-y-4 text-xs">
          <SectionTitle icon={<SlidersHorizontal className="w-4 h-4" />} title={zh ? "游戏路径与连接" : "WoWS Path & Connection"} />
          {pathNotice && (
            <WowsPathNotice
              lang={lang}
              notice={pathNotice}
              keptPath={pathStatus.valid ? pathStatus.path : null}
              onUseSuggested={(p) => void onSelectWowsPath(p)}
              onPickAgain={() => void onPickWowsFolder()}
              onDismiss={onDismissPathNotice}
            />
          )}
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="font-semibold flex items-center gap-1.5">
                <span
                  className="w-1.5 h-1.5 rounded-full"
                  style={{
                    background: pathStatus.valid && watcherActive ? "var(--success)" : "var(--warning)",
                  }}
                />
                {zh ? "战舰世界安装目录" : "World of Warships Directory"}
                <span className="font-normal text-[var(--text-muted)]">
                  ·{" "}
                  {pathStatus.valid
                    ? watcherActive
                      ? zh
                        ? "监听中"
                        : "Watching"
                      : zh
                        ? "监听未启动"
                        : "Watcher idle"
                    : zh
                      ? "未设置"
                      : "Not set"}
                </span>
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
            <button onClick={() => void onPickWowsFolder()} disabled={pathBusy} className="btn shrink-0">
              <FolderOpen className="w-3.5 h-3.5" />
              {zh ? "选择目录" : "Browse"}
            </button>
          </div>

          {onChangeAutoScanReplay && (
            <div className="flex items-center justify-between gap-4 pt-3 border-t border-[var(--border-color)]">
              <div className="min-w-0">
                <div className="font-semibold">
                  {zh ? "战后自动扫描补全回放" : "Auto-Scan Replay After Battle"}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                  {zh
                    ? "当战后总结未包含录像数据时，自动在游戏 replays 目录（含或不含版本子目录）检索匹配的 .wowsreplay 并补全隐藏玩家、勋章与伤害构成。"
                    : "Automatically scan your WoWS replays folder (flat or versioned subfolders) when a post-game summary is missing replay data."}
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={autoScanReplay}
                aria-label={zh ? "战后自动扫描补全回放" : "Auto-Scan Replay After Battle"}
                onClick={() => onChangeAutoScanReplay(!autoScanReplay)}
                className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition-colors ${
                  autoScanReplay
                    ? "bg-[var(--accent)] border-transparent"
                    : "bg-[var(--bg-subtle)] border-[var(--border-color)]"
                }`}
              >
                <span
                  className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform ${
                    autoScanReplay ? "translate-x-4" : "translate-x-0.5"
                  }`}
                />
              </button>
            </div>
          )}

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
