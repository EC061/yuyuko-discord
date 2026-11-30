import React from "react";
import { Download, RotateCw, Sparkles, X, AlertTriangle, RefreshCw, CheckCircle2 } from "lucide-react";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import type { Lang } from "../types";
import { UpdateOverlay } from "./UpdateOverlay";

export const UpdateProgressBar: React.FC<{ downloaded: number; total: number | null; className?: string }> = ({
  downloaded,
  total,
  className = "",
}) => {
  const pct = updateProgressPct(downloaded, total);
  return (
    <div className={`h-1.5 w-full rounded-full bg-[var(--bg-subtle)] overflow-hidden ${className}`}>
      <div
        className={`h-full rounded-full bg-[var(--accent)] transition-[width] duration-200 ${pct === null ? "w-1/3 animate-pulse" : ""}`}
        style={pct === null ? undefined : { width: `${pct}%` }}
      />
    </div>
  );
};

/**
 * Slim, non-blocking notification bar shown above the app when a new version is available.
 * While an update installs (from any entry point) it also mounts the full-window progress overlay.
 */
export const UpdateBanner: React.FC<{ lang: Lang; updater: AppUpdaterState }> = ({ lang, updater }) => {
  const overlay = <UpdateOverlay lang={lang} updater={updater} />;
  const zh = lang === "zh";
  const { update, phase, downloaded, total, error, bannerDismissed } = updater;
  const show = !!update && (phase === "available" || phase === "installing" || phase === "error") && !bannerDismissed;
  if (!show || !update) return overlay;

  const installing = phase === "installing";
  const pct = updateProgressPct(downloaded, total);

  return (
    <>
      {overlay}
      <div
        role="status"
        className="animate-in shrink-0 flex items-center gap-3 px-4 py-2 border-b border-[var(--border-color)] bg-[var(--accent-soft)] text-xs"
      >
        <div className="w-6 h-6 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center shrink-0">
          {phase === "error" ? <AlertTriangle className="w-3.5 h-3.5" /> : <Sparkles className="w-3.5 h-3.5" />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="font-semibold text-[var(--text-primary)] truncate">
            {phase === "error"
              ? zh
                ? `更新失败：${error ?? ""}`
                : `Update failed: ${error ?? ""}`
              : zh
                ? `发现新版本 v${update.version}`
                : `Version v${update.version} is available`}
            {updater.currentVersion && phase !== "error" && (
              <span className="ml-2 font-normal text-[var(--text-muted)] tnum">
                ({zh ? "当前" : "current"} v{updater.currentVersion})
              </span>
            )}
          </div>
          {installing && (
            <div className="mt-1 flex items-center gap-2 max-w-md">
              <UpdateProgressBar downloaded={downloaded} total={total} />
              <span className="tnum text-[11px] text-[var(--text-muted)] shrink-0">
                {pct !== null ? `${pct}%` : formatBytes(downloaded)}
              </span>
            </div>
          )}
        </div>
        <button onClick={() => void updater.install()} disabled={installing} className="btn btn-primary py-1.5">
          {installing ? <RotateCw className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
          {installing
            ? zh
              ? "正在下载..."
              : "Downloading..."
            : phase === "error"
              ? zh
                ? "重试"
                : "Retry"
              : zh
                ? "立即更新并重启"
                : "Install & Restart"}
        </button>
        {!installing && (
          <button
            onClick={updater.dismissBanner}
            className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-surface)] cursor-pointer"
            title={zh ? "稍后提醒" : "Later"}
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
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
            <RefreshCw className={`w-3 h-3 ${checking ? "animate-spin" : ""}`} />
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
        >
          {installing ? <RotateCw className="w-3 h-3 animate-spin" /> : <Download className="w-3 h-3" />}
          {installing ? (zh ? "正在更新..." : "Updating...") : zh ? "立即更新" : "Update Now"}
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
          <RefreshCw className={`w-3.5 h-3.5 text-[var(--text-muted)] shrink-0 ${checking ? "animate-spin" : ""}`} />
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
        <span className="pl-5 font-mono text-[10px] text-[var(--text-muted)] truncate">v{currentVersion}</span>
      )}
    </button>
  );
};
