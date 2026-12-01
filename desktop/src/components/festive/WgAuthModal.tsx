import React, { useEffect, useState } from "react";
import { ShieldCheck, ExternalLink, RefreshCw, Trash2, X, Loader2, Lock } from "lucide-react";
import { apiRequest, isTauriRuntime, startWgOpenId } from "../../lib/bridge";
import type { Lang, Realm } from "../../types";
import type { WgAuthorizationItem } from "../../types/festive";

interface Props {
  open: boolean;
  lang: Lang;
  defaultRealm: Realm;
  authorizations: WgAuthorizationItem[];
  onClose: () => void;
  onAuthorized: () => Promise<void>;
  onSyncPort?: (realm: Realm, accountId: number) => Promise<void>;
}

export const WgAuthModal: React.FC<Props> = ({
  open,
  lang,
  defaultRealm,
  authorizations,
  onClose,
  onAuthorized,
  onSyncPort,
}) => {
  const zh = lang === "zh";
  const [realm, setRealm] = useState<Realm>(defaultRealm);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setRealm(defaultRealm);
      setError(null);
    }
  }, [open, defaultRealm]);

  if (!open) return null;

  async function handleStartAuth() {
    setBusy(true);
    setError(null);
    try {
      await startWgOpenId(realm);
      await onAuthorized();
      onClose();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setBusy(false);
    }
  }

  async function handleRevoke(item: WgAuthorizationItem) {
    setBusy(true);
    setError(null);
    try {
      const res = await apiRequest("DELETE", `/api/v1/wg-auth/accounts/${item.realm}/${item.account_id}`);
      if (!res.ok) {
        setError((res.body as any)?.detail || `Error ${res.status}`);
      } else {
        await onAuthorized();
      }
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-[2px] flex items-center justify-center p-4">
      <div className="card w-full max-w-lg p-5 space-y-4 shadow-xl">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 font-bold text-base">
            <ShieldCheck className="w-5 h-5 text-[var(--accent-text)]" />
            {zh ? "绑定 / 授权 Wargaming 港口数据" : "Authorize Wargaming Port Access"}
          </div>
          <button onClick={onClose} className="btn p-1.5" aria-label="Close">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-1.5">
          <div className="text-xs font-semibold text-[var(--text-secondary)]">
            {zh ? "选择服务器" : "Select Server"}
          </div>
          <div className="segmented w-full grid grid-cols-3">
            {(["na", "eu", "asia"] as Realm[]).map((r) => (
              <button
                key={r}
                type="button"
                aria-pressed={realm === r}
                onClick={() => setRealm(r)}
                className={realm === r ? "active" : ""}
              >
                {r === "na" ? (zh ? "美服 NA" : "NA") : r === "eu" ? (zh ? "欧服 EU" : "EU") : zh ? "亚服 ASIA" : "ASIA"}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3.5 text-xs space-y-1.5">
          <div className="font-semibold flex items-center gap-1.5">
            <Lock className="w-3.5 h-3.5 text-[var(--accent-text)]" />
            {zh ? "只读权限与服务器永久保活说明" : "Read-Only Privacy & Automatic Keep-Alive"}
          </div>
          <p className="text-[var(--text-secondary)]">
            {zh
              ? "将跳转到 Wargaming 官方页面登录，仅申请只读港口船只（含 0 场未出战船只、排除已售船只）及达布隆/银币/全局经验余额。绝不接触账号密码，亦无任何消费或修改权限。"
              : "Opens Wargaming's official HTTPS login page for read-only port inventory (including 0-battle ships, excluding sold ships) plus Doubloons, Credits, and Free XP. Zero password visibility and zero write/spend access."}
          </p>
          <p className="text-[var(--text-muted)]">
            {zh
              ? "令牌使用 AES-256-GCM 加密保存在服务端并每 6 小时自动续期（修改 WG 密码或官方撤销时需一键重新授权），您随时可在此或 Discord 中一键撤销。"
              : "Stored encrypted (AES-256-GCM) on the server with automatic 6-hour keep-alive renewal (password resets or WG session revocations require 1-click re-auth). Revoke anytime here or via Discord."}
          </p>
        </div>

        {error && (
          <div className="rounded-lg border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <button type="button" onClick={onClose} className="btn text-xs">
            {zh ? "继续使用未授权估算模式" : "Use Unauthenticated Estimate"}
          </button>
          <button
            type="button"
            disabled={busy || !isTauriRuntime()}
            onClick={() => void handleStartAuth()}
            className="btn btn-primary text-xs flex items-center gap-1.5"
            title={!isTauriRuntime() ? "Requires Tauri desktop runtime" : undefined}
          >
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ExternalLink className="w-3.5 h-3.5" />}
            {busy
              ? zh
                ? "等待浏览器完成授权..."
                : "Waiting for browser..."
              : zh
                ? "前往 Wargaming 官方授权"
                : "Authorize on Wargaming"}
          </button>
        </div>

        {authorizations.length > 0 && (
          <div className="pt-3 border-t border-[var(--border-color)] space-y-2">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-[var(--text-muted)]">
              {zh ? "已授权的港口账号" : "Authorized Port Accounts"}
            </div>
            <div className="divide-y divide-[var(--border-color)] rounded-xl border border-[var(--border-color)] overflow-hidden text-xs">
              {authorizations.map((a) => (
                <div key={`${a.realm}:${a.account_id}`} className="px-3 py-2 flex items-center justify-between gap-2 bg-[var(--bg-card)]">
                  <div className="min-w-0">
                    <div className="font-semibold truncate">
                      {a.nickname}{" "}
                      <span className="uppercase text-[10.5px] text-[var(--text-muted)]">
                        {a.realm} · {a.account_id}
                      </span>
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {a.status === "active" || a.status === "expiring"
                        ? zh
                          ? "自动续期中 · 永久保留"
                          : "Keep-alive active · Permanent"
                        : zh
                          ? `状态：${a.status}（需重新授权）`
                          : `Status: ${a.status} (re-auth needed)`}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {onSyncPort && a.status === "active" && !a.read_only && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void onSyncPort(a.realm, a.account_id)}
                        className="btn text-[11px] px-2 py-1 flex items-center gap-1"
                      >
                        <RefreshCw className="w-3 h-3" />
                        {zh ? "同步港口" : "Sync Port"}
                      </button>
                    )}
                    {!a.read_only && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRevoke(a)}
                        className="btn text-[11px] px-2 py-1 text-[var(--danger)] flex items-center gap-1"
                      >
                        <Trash2 className="w-3 h-3" />
                        {zh ? "撤销" : "Revoke"}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
