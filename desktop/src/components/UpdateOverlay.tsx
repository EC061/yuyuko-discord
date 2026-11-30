import React from "react";
import { createPortal } from "react-dom";
import { Shield } from "lucide-react";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import type { Lang } from "../types";

/**
 * Full-window, in-app progress card shown while an update downloads and hands off to the silent installer.
 * Replaces the old NSIS progress window: the installer itself now runs with no UI, and the app relaunches
 * at the same window position afterwards.
 */
export const UpdateOverlay: React.FC<{ lang: Lang; updater: AppUpdaterState }> = ({ lang, updater }) => {
  const { phase, installStage, update, downloaded, total, currentVersion } = updater;
  if (phase !== "installing" || !update || typeof document === "undefined") return null;

  const zh = lang === "zh";
  const restarting = installStage === "restarting";
  const pct = restarting ? 100 : updateProgressPct(downloaded, total);

  const title = restarting
    ? zh
      ? "正在安装更新"
      : "Installing update"
    : zh
      ? `正在更新到 v${update.version}`
      : `Updating to v${update.version}`;
  const subtitle = restarting
    ? zh
      ? "马上就好，应用将在原位置自动重新打开"
      : "Almost there — the app will reopen right where you left it"
    : zh
      ? "正在下载更新包，可以继续等待片刻"
      : "Downloading the update package…";

  return createPortal(
    <div
      data-tauri-drag-region
      role="alertdialog"
      aria-live="polite"
      aria-label={title}
      className="update-overlay fixed inset-0 z-[100] flex items-center justify-center p-6"
    >
      <div className="update-overlay-card w-full max-w-[380px] rounded-2xl border border-[var(--border-color)] bg-[var(--bg-card)] p-6 text-center">
        <div className="relative mx-auto mb-4 h-16 w-16">
          <div className="absolute inset-0 rounded-full border border-[var(--border-color)] bg-[var(--bg-surface)] overflow-hidden">
            <div
              className="absolute inset-0 radar-sweep"
              style={{ background: "conic-gradient(from 0deg, transparent 0 70%, var(--accent-soft) 82%, var(--accent) 100%)" }}
            />
          </div>
          <div className="absolute inset-[14px] rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center shadow-sm">
            <Shield className="h-4.5 w-4.5" />
          </div>
        </div>

        <div className="text-[15px] font-bold tracking-tight text-[var(--text-primary)]">{title}</div>
        <div className="mt-1 text-xs text-[var(--text-muted)]">{subtitle}</div>

        <div className="mt-5 h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
          {pct === null || restarting ? (
            <div className="update-overlay-indeterminate h-full w-1/3 rounded-full bg-[var(--accent)]" />
          ) : (
            <div
              className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-200 ease-out"
              style={{ width: `${pct}%` }}
            />
          )}
        </div>

        <div className="mt-2 flex items-center justify-between text-[11px] tnum text-[var(--text-muted)]">
          <span className="font-mono">
            {currentVersion ? `v${currentVersion}` : ""} → v{update.version}
          </span>
          <span>
            {restarting
              ? zh
                ? "即将重启…"
                : "Restarting…"
              : total
                ? `${formatBytes(downloaded)} / ${formatBytes(total)}${pct !== null ? ` · ${pct}%` : ""}`
                : formatBytes(downloaded)}
          </span>
        </div>
      </div>
    </div>,
    document.body
  );
};
