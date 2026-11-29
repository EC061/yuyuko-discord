import React from "react";
import { Download, RotateCw, Sparkles, X, AlertTriangle } from "lucide-react";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import type { Lang } from "../types";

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

/** Slim, non-blocking notification bar shown above the app when a new version is available. */
export const UpdateBanner: React.FC<{ lang: Lang; updater: AppUpdaterState }> = ({ lang, updater }) => {
  const zh = lang === "zh";
  const { update, phase, downloaded, total, error, bannerDismissed } = updater;
  const show = !!update && (phase === "available" || phase === "installing" || phase === "error") && !bannerDismissed;
  if (!show || !update) return null;

  const installing = phase === "installing";
  const pct = updateProgressPct(downloaded, total);

  return (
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
  );
};
