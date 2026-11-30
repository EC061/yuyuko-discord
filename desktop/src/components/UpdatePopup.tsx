import React from "react";
import {
  Download,
  RotateCw,
  Sparkles,
  X,
  AlertTriangle,
  RefreshCw,
  CheckCircle2,
} from "lucide-react";
import {
  formatBytes,
  updateProgressPct,
  type AppUpdaterState,
} from "../lib/updater";
import type { Lang } from "../types";
import { UpdateOverlay } from "./UpdateOverlay";

export const UpdateProgressBar: React.FC<{
  downloaded: number;
  total: number | null;
  className?: string;
}> = ({ downloaded, total, className = "" }) => {
  const pct = updateProgressPct(downloaded, total);
  return (
    <div
      className={`h-1.5 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden ${className}`}
    >
      <div
        className={`h-full rounded-full bg-[var(--accent)] transition-[width] duration-200 ${pct === null ? "w-1/3 animate-pulse" : ""}`}
        style={pct === null ? undefined : { width: `${pct}%` }}
      />
    </div>
  );
};

/**
 * Floating, non-blocking update pop-up. It docks in the bottom-left corner right next to the sidebar's
 * update control (so it never collides with the frameless window controls at the top-right), and can be
 * dismissed — the sidebar control remains as the persistent entry point. While an update installs (from any
 * entry point) it also mounts the full-window progress overlay.
 */
export const UpdatePopup: React.FC<{
  lang: Lang;
  updater: AppUpdaterState;
  withSidebar?: boolean;
}> = ({ lang, updater, withSidebar = false }) => {
  const overlay = <UpdateOverlay lang={lang} updater={updater} />;
  const zh = lang === "zh";
  const {
    update,
    phase,
    downloaded,
    total,
    error,
    noticeDismissed,
    currentVersion,
  } = updater;
  const show =
    !!update &&
    (phase === "available" || phase === "installing" || phase === "error") &&
    !noticeDismissed;
  if (!show || !update) return overlay;

  const installing = phase === "installing";
  const failed = phase === "error";
  const pct = updateProgressPct(downloaded, total);
  const notes = update.body.trim();

  return (
    <>
      {overlay}
      <div
        role="dialog"
        aria-live="polite"
        aria-label={zh ? "软件更新" : "Software update"}
        className={`update-popup fixed bottom-3 z-[55] w-[300px] max-w-[calc(100vw-1.5rem)] rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] shadow-2xl overflow-hidden ${
          withSidebar ? "left-[calc(12rem+0.75rem)]" : "left-3"
        }`}
      >
        <div
          className="h-[3px]"
          style={{
            background: failed ? "var(--danger)" : "var(--stripe-gradient)",
          }}
        />
        <div className="p-3 space-y-2.5">
          <div className="flex items-start gap-2.5">
            <div
              className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${
                failed
                  ? "bg-[color-mix(in_srgb,var(--danger)_14%,transparent)] text-[var(--danger)]"
                  : "bg-[var(--accent-soft)] text-[var(--accent-text)]"
              }`}
            >
              {failed ? (
                <AlertTriangle className="w-4 h-4" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
            </div>
            <div className="min-w-0 flex-1">
              <div className="text-[12.5px] font-semibold text-[var(--text-primary)] leading-tight">
                {failed
                  ? zh
                    ? "更新失败"
                    : "Update failed"
                  : zh
                    ? "发现新版本"
                    : "Update available"}
              </div>
              <div className="mt-0.5 text-[11px] font-mono tnum text-[var(--text-muted)] truncate">
                {currentVersion ? `v${currentVersion} → ` : ""}
                <span className="text-[var(--accent-text)] font-semibold">
                  v{update.version}
                </span>
              </div>
            </div>
            {!installing && (
              <button
                type="button"
                onClick={updater.dismissNotice}
                className="-mr-1 -mt-1 p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
                title={
                  zh
                    ? "稍后提醒（可在左下角随时更新）"
                    : "Later (update anytime from the sidebar)"
                }
                aria-label={zh ? "关闭" : "Dismiss"}
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {failed ? (
            <div
              className="text-[11px] leading-snug text-[var(--danger)] break-words line-clamp-3"
              title={error ?? ""}
            >
              {error}
            </div>
          ) : installing ? (
            <div className="space-y-1">
              <UpdateProgressBar downloaded={downloaded} total={total} />
              <div className="flex justify-between text-[10.5px] tnum text-[var(--text-muted)]">
                <span>
                  {zh
                    ? "正在下载，完成后将自动重启"
                    : "Downloading — the app restarts when done"}
                </span>
                <span>
                  {pct !== null ? `${pct}%` : formatBytes(downloaded)}
                </span>
              </div>
            </div>
          ) : notes ? (
            <div className="text-[11px] leading-snug text-[var(--text-secondary)] whitespace-pre-line line-clamp-3">
              {notes}
            </div>
          ) : null}

          {!installing && (
            <div className="flex items-center justify-end gap-1.5">
              <button
                type="button"
                onClick={updater.dismissNotice}
                className="btn !py-1 !px-2.5 !text-[11px]"
              >
                {zh ? "稍后" : "Later"}
              </button>
              <button
                type="button"
                onClick={() => void updater.install()}
                className="btn btn-primary !py-1 !px-2.5 !text-[11px]"
              >
                {failed ? (
                  <RotateCw className="w-3 h-3" />
                ) : (
                  <Download className="w-3 h-3" />
                )}
                {failed
                  ? zh
                    ? "重试"
                    : "Retry"
                  : zh
                    ? "立即更新并重启"
                    : "Install & Restart"}
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
};

/** Compact update & check-for-updates control rendered in the left sidebar right above the theme picker. */
export const SidebarUpdateControl: React.FC<{
  lang: Lang;
  updater: AppUpdaterState;
  onOpenSettings: () => void;
}> = ({ lang, updater, onOpenSettings }) => {
  const zh = lang === "zh";
  const { update, phase, downloaded, total, currentVersion } = updater;
  const checking = phase === "checking";
  const failed = phase === "error";
  const installing = phase === "installing";
  const pct = updateProgressPct(downloaded, total);

  if (update) {
    return (
      <div className="rounded-lg border border-[var(--border-color)] bg-[var(--accent-soft)] p-2 space-y-1.5">
        <div className="flex items-center justify-between gap-1.5 text-[11px]">
          <button
            type="button"
            onClick={onOpenSettings}
            className="inline-flex items-center gap-1 font-semibold text-[var(--accent-text)] hover:underline cursor-pointer truncate"
            title={zh ? "查看更新日志" : "View release notes"}
          >
            <Sparkles className="w-3 h-3 shrink-0" />
            <span className="font-mono truncate">v{update.version}</span>
          </button>
          <button
            type="button"
            onClick={() => void updater.check()}
            disabled={checking || installing}
            className="p-0.5 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-40"
            title={zh ? "重新检查更新" : "Re-check updates"}
          >
            <RefreshCw
              className={`w-3 h-3 ${checking ? "animate-spin" : ""}`}
            />
          </button>
        </div>
        {installing && (
          <div className="space-y-1">
            <UpdateProgressBar downloaded={downloaded} total={total} />
            <div className="text-[10px] tnum text-[var(--text-muted)] text-right">
              {pct !== null ? `${pct}%` : formatBytes(downloaded)}
            </div>
          </div>
        )}
        <button
          type="button"
          onClick={() => void updater.install()}
          disabled={installing}
          className="btn btn-primary w-full justify-center !py-1 !text-[11px]"
          title={failed && updater.error ? updater.error : undefined}
        >
          {installing ? (
            <RotateCw className="w-3 h-3 animate-spin" />
          ) : failed ? (
            <AlertTriangle className="w-3 h-3" />
          ) : (
            <Download className="w-3 h-3" />
          )}
          {installing
            ? zh
              ? "正在更新..."
              : "Updating..."
            : failed
              ? zh
                ? "更新失败，重试"
                : "Retry Update"
              : zh
                ? "立即更新"
                : "Update Now"}
        </button>
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={() => void updater.check()}
      disabled={checking}
      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] hover:bg-[var(--bg-surface)] text-left flex flex-col gap-0.5 cursor-pointer transition-colors disabled:opacity-60"
      title={
        updater.error
          ? updater.error
          : zh
            ? "点击检查新版本（每 10 分钟自动检查）"
            : "Click to check for updates (auto-checks every 10 min)"
      }
    >
      <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-[var(--text-secondary)]">
        {phase === "up_to_date" ? (
          <CheckCircle2 className="w-3.5 h-3.5 text-[var(--success)] shrink-0" />
        ) : phase === "error" ? (
          <AlertTriangle className="w-3.5 h-3.5 text-[var(--danger)] shrink-0" />
        ) : (
          <RefreshCw
            className={`w-3.5 h-3.5 text-[var(--text-muted)] shrink-0 ${checking ? "animate-spin" : ""}`}
          />
        )}
        <span>
          {checking
            ? zh
              ? "检查更新中..."
              : "Checking..."
            : phase === "up_to_date"
              ? zh
                ? "已是最新版本"
                : "Up to date"
              : phase === "error"
                ? zh
                  ? "检查更新失败"
                  : "Check failed"
                : zh
                  ? "检查更新"
                  : "Check for Updates"}
        </span>
      </span>
      {currentVersion && (
        <span className="pl-5 font-mono text-[10px] text-[var(--text-muted)] truncate">
          v{currentVersion}
        </span>
      )}
    </button>
  );
};
