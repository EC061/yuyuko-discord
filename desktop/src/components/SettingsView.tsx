import React, { useEffect, useRef, useState } from "react";
import {
  FolderOpen,
  Link2,
  Unlink,
  LogOut,
  Download,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  ShieldCheck,
} from "lucide-react";
import { ModeToggle, ThemePicker } from "./ThemeSwitcher";
import { usePrFocus } from "./SignalQualityBadge";
import { WowsPathNotice } from "./WowsPathNotice";
import { UpdateProgressBar } from "./UpdatePopup";
import { MarkdownNotes } from "./MarkdownNotes";
import { WgAuthModal } from "./festive/WgAuthModal";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import { apiRequest, getServerUrl, setServerUrl, startDiscordOAuth } from "../lib/bridge";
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
  liveBattle?: boolean;
  /** Missing outside the desktop app. */
  onChangeLiveBattle?: (enabled: boolean) => void;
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
  liveBattle = false,
  onChangeLiveBattle,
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
      setMsg(zh ? "WoWS 账号绑定成功" : "WoWS account bound");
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
      setMsg(zh ? "Discord 绑定成功" : "Discord linked");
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
      setMsg(zh ? "已解绑 Discord" : "Discord unlinked");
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
      setMsg(zh ? "邮箱与密码已添加" : "Email & password added");
      await onRefreshAccount();
    } else {
      setErr(String(res.body?.detail || "Failed to add email"));
    }
  }

  const upd = updater;
  const updPct = updateProgressPct(upd.downloaded, upd.total);

  return (
    <div className="h-full overflow-y-auto">
      <div className="chrome-safe-t p-5 max-w-3xl mx-auto space-y-4 animate-in">
        <div data-tauri-drag-region className="flex items-center justify-between">
          <h1 className="text-[20px] font-semibold tracking-tight">{zh ? "设置" : "Settings"}</h1>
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
        <section className="card p-4 space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[15px] font-semibold">{zh ? "外观" : "Appearance"}</h2>
            <ModeToggle lang={lang} />
          </div>
          <ThemePicker lang={lang} />
          <div className="pt-1">
            <div className="kv">
              <span className="kv-label">{zh ? "语言" : "Language"}</span>
              <select value={lang} onChange={(e) => void onChangeLang(e.target.value as Lang)} className="field">
                <option value="zh">简体中文</option>
                <option value="en">English</option>
              </select>
            </div>
            <div className="kv">
              <span className="kv-label">{zh ? "首选货币" : "Currency"}</span>
              <select value={currency} onChange={(e) => void onChangeCurrency(e.target.value as CurrencyCode)} className="field">
                <option value="USD">USD ($)</option>
                <option value="EUR">EUR (€)</option>
                <option value="CNY">CNY (¥)</option>
                <option value="JPY">JPY (¥)</option>
              </select>
            </div>
            <div className="kv">
              <span className="kv-label">{zh ? "默认 PR 口径" : "PR Focus"}</span>
              <div className="segmented" role="group" aria-label={zh ? "默认 PR 口径" : "Default PR Focus"}>
                <button type="button" aria-pressed={prFocus === "impact"} onClick={() => setPrFocusMode("impact")}>
                  {zh ? "贡献 / 均权 PR" : "Impact / Ship-Norm"}
                </button>
                <button type="button" aria-pressed={prFocus === "classic"} onClick={() => setPrFocusMode("classic")}>
                  {zh ? "经典 PR (WN)" : "Classic PR (WN)"}
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* Game Path & Connection */}
        <section className="card p-4 space-y-3">
          <h2 className="text-[15px] font-semibold">{zh ? "游戏路径与连接" : "Game Path & Connection"}</h2>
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
          <div>
            <div className="kv">
              <div className="min-w-0">
                <div className="kv-label flex items-center gap-1.5">
                  <span
                    className="w-1.5 h-1.5 rounded-full shrink-0"
                    style={{ background: pathStatus.valid && watcherActive ? "var(--success)" : "var(--warning)" }}
                  />
                  <span>{zh ? "安装目录" : "Install Folder"}</span>
                </div>
                <div className="meta font-mono mt-0.5 truncate">
                  {pathStatus.path || (zh ? "未设置" : "Not configured")}
                </div>
                {pathStatus.replays_enabled === false && (
                  <div className="text-[11px] text-[var(--warning)] mt-0.5">
                    {zh ? "preferences.xml 已关闭录像 (isReplayEnabled=false)" : "Replays disabled in preferences.xml"}
                  </div>
                )}
              </div>
              <button onClick={() => void onPickWowsFolder()} disabled={pathBusy} className="btn shrink-0">
                <FolderOpen className="w-3.5 h-3.5" />
                {zh ? "选择目录" : "Browse"}
              </button>
            </div>

            {onChangeAutoScanReplay && (
              <div className="kv">
                <div className="min-w-0">
                  <div className="kv-label">{zh ? "自动扫描回放" : "Auto-Scan Replays"}</div>
                  <div className="meta">{zh ? "未含录像时自动在 replays 目录查找" : "Scan replays folder when missing replay data"}</div>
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
                    className={`inline-block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                      autoScanReplay ? "translate-x-4" : "translate-x-0.5"
                    }`}
                  />
                </button>
              </div>
            )}

            {onChangeLiveBattle && (
              <div className="kv">
                <div className="min-w-0">
                  <div className="kv-label">{zh ? "实时战局（实验）" : "Live Battle (experimental)"}</div>
                  <div className="meta !text-[var(--text-secondary)]">{zh
                      ? "战斗中从游戏正在写的录像读取局势，显示实时胜率、集火目标和小窗。只用客户端已显示的信息，但战斗中使用第三方软件仍可能违反 WG 规则，请自行判断。"
                      : "Reads the replay the game is writing to show live win chance, targets and the overlay. It only uses what the client was already sent, but using outside software in battle may still break Wargaming's rules. Turn it on at your own discretion."}</div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={liveBattle}
                  aria-label={zh ? "实时战局" : "Live Battle"}
                  onClick={() => onChangeLiveBattle(!liveBattle)}
                  className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition-colors ${
                    liveBattle
                      ? "bg-[var(--accent)] border-transparent"
                      : "bg-[var(--bg-subtle)] border-[var(--border-color)]"
                  }`}
                >
                  <span
                    className={`inline-block h-3.5 w-3.5 rounded-full bg-white transition-transform ${
                      liveBattle ? "translate-x-4" : "translate-x-0.5"
                    }`}
                  />
                </button>
              </div>
            )}

            <div className="kv flex-wrap">
              <span className="kv-label">{zh ? "后端地址" : "Server URL"}</span>
              <div className="flex items-center gap-2 flex-1 max-w-md justify-end">
                <input
                  value={serverInput}
                  onChange={(e) => setServerInput(e.target.value)}
                  className="field flex-1 font-mono"
                />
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
                  className="btn shrink-0"
                >
                  {zh ? "保存并重登" : "Save"}
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* App Updates */}
        <section className="card p-4 space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[15px] font-semibold">{zh ? "软件更新" : "Updates"}</h2>
            <button
              onClick={() => void upd.check()}
              disabled={upd.phase === "checking" || upd.phase === "installing"}
              className="btn"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${upd.phase === "checking" ? "animate-spin" : ""}`} />
              {upd.phase === "checking" ? (zh ? "检查中…" : "Checking…") : zh ? "检查更新" : "Check"}
            </button>
          </div>
          <div>
            <div className="kv">
              <span className="kv-label">{zh ? "当前版本" : "Version"}</span>
              <span className="kv-value font-mono num">v{upd.currentVersion ?? "—"}</span>
            </div>
            {upd.lastCheckedAt && (
              <div className="kv">
                <span className="kv-label">{zh ? "上次检查" : "Last Checked"}</span>
                <span className="kv-value num">{new Date(upd.lastCheckedAt).toLocaleTimeString()}</span>
              </div>
            )}
          </div>

          {upd.phase === "up_to_date" && (
            <div className="alert alert-success">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>{zh ? "已是最新版本" : "Up to date"}</span>
            </div>
          )}
          {upd.phase === "error" && upd.error && (
            <div className="alert alert-danger">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{upd.error}</span>
            </div>
          )}

          {upd.update && (
            <div className="rounded-md border border-[var(--border-color)] overflow-hidden">
              <div className="flex items-center justify-between gap-3 px-3.5 py-2.5 border-b border-[var(--border-color)]">
                <div className="text-[13px] font-medium">
                  {zh ? "新版本" : "Available"}{" "}
                  <span className="font-mono font-semibold text-[var(--text-primary)]">v{upd.update.version}</span>
                </div>
                <button
                  onClick={() => void upd.install()}
                  disabled={upd.phase === "installing"}
                  className="btn btn-primary"
                >
                  <Download className="w-3.5 h-3.5" />
                  {upd.phase === "installing"
                    ? zh
                      ? "下载中…"
                      : "Downloading…"
                    : zh
                      ? "更新并重启"
                      : "Install & Restart"}
                </button>
              </div>
              {upd.phase === "installing" && (
                <div className="px-3.5 pt-3 flex items-center gap-2">
                  <UpdateProgressBar downloaded={upd.downloaded} total={upd.total} />
                  <span className="meta num shrink-0">
                    {updPct !== null ? `${updPct}%` : formatBytes(upd.downloaded)}
                  </span>
                </div>
              )}
              <div className="px-3.5 py-3">
                <div className="max-h-56 overflow-y-auto pr-1">
                  <MarkdownNotes
                    content={upd.update.body}
                    emptyLabel={zh ? "（无更新说明）" : "(No release notes)"}
                  />
                </div>
              </div>
            </div>
          )}
        </section>

        {/* Account */}
        <section className="card p-4 space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-[15px] font-semibold">{zh ? "账号" : "Account"}</h2>
            <button onClick={onLogout} className="btn btn-danger">
              <LogOut className="w-3.5 h-3.5" />
              {zh ? "退出登录" : "Sign Out"}
            </button>
          </div>
          <div>
            <div className="kv">
              <span className="kv-label">{zh ? "名称" : "Name"}</span>
              <span className="kv-value">{account.display_name}</span>
            </div>
            <div className="kv">
              <span className="kv-label">{zh ? "邮箱" : "Email"}</span>
              <span className="kv-value">{account.email || "—"}</span>
            </div>
            <div className="kv">
              <span className="kv-label">Discord</span>
              <div className="flex items-center gap-2">
                <span className="kv-value">{account.discord_linked ? `@${account.discord_username}` : "—"}</span>
                {!account.discord_linked ? (
                  <button onClick={handleLinkDiscord} className="btn btn-discord !py-1 !text-[11px]">
                    <Link2 className="w-3 h-3" />
                    {zh ? "绑定" : "Link"}
                  </button>
                ) : (
                  <button onClick={handleUnlinkDiscord} className="btn !py-1 !text-[11px]">
                    <Unlink className="w-3 h-3" />
                    {zh ? "解绑" : "Unlink"}
                  </button>
                )}
              </div>
            </div>
          </div>

          {!account.has_password && (
            <div className="pt-2 border-t border-[var(--border-color)] space-y-2">
              <div className="text-[12px] font-medium text-[var(--text-secondary)]">
                {zh ? "添加邮箱密码登录" : "Add Email + Password"}
              </div>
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
                  placeholder={zh ? "密码（至少 10 位）" : "Password (min 10)"}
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
        <section className="card p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[15px] font-semibold">{zh ? "战舰世界绑定" : "WoWS Bindings"}</h2>
            <button type="button" onClick={() => setWgModalOpen(true)} className="btn !text-[11px]">
              <ShieldCheck className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              {zh ? "WG 港口授权" : "WG Port Auth"}
            </button>
          </div>
          <div className="flex gap-2">
            <select value={bindRealm} onChange={(e) => setBindRealm(e.target.value as Realm)} className="field font-medium">
              <option value="na">NA</option>
              <option value="eu">EU</option>
              <option value="asia">ASIA</option>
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
            <div className="meta py-2">{zh ? "尚未绑定任何角色" : "No accounts bound"}</div>
          ) : (
            <div className="divide-y divide-[var(--border-color)] border-t border-[var(--border-color)] text-[12px]">
              {bindings.map((b) => {
                const wgAuth = wgAuths.find((a) => a.realm === b.realm && a.account_id === b.account_id);
                return (
                  <div key={b.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="font-medium text-[var(--text-primary)]">{b.nickname}</span>
                      <span className="ml-2 meta uppercase num">
                        {b.realm} · {b.account_id}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      {wgAuth ? (
                        <span
                          className={
                            wgAuth.status === "active" || wgAuth.status === "expiring"
                              ? "chip chip-neutral"
                              : "chip chip-warn"
                          }
                        >
                          {wgAuth.status === "active" || wgAuth.status === "expiring"
                            ? zh
                              ? "已授权港口"
                              : "Port Authorized"
                            : zh
                              ? `授权失效 (${wgAuth.status})`
                              : `Auth ${wgAuth.status}`}
                        </span>
                      ) : (
                        <span className="chip chip-neutral">{zh ? "未授权港口" : "Unverified"}</span>
                      )}
                      {b.is_default && <span className="chip chip-neutral">{zh ? "默认" : "Default"}</span>}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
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
      </div>
    </div>
  );
};
