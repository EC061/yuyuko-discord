import React from "react";
import { createPortal } from "react-dom";
import { Loader2 } from "lucide-react";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import type { Lang } from "../types";

/**
 * Full-window, in-app progress card shown while an update downloads and hands off to the silent installer.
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

  return createPortal(
    <div
      data-tauri-drag-region
      role="alertdialog"
      aria-live="polite"
      aria-label={title}
      className="update-overlay fixed inset-0 z-[100] flex items-center justify-center p-6"
    >
      <div className="update-overlay-card w-full max-w-[360px] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] p-6 text-center">
        <Loader2 className="mx-auto mb-3 h-6 w-6 animate-spin text-[var(--accent)]" />
        <div className="text-[15px] font-semibold tracking-tight text-[var(--text-primary)]">{title}</div>

        <div className="mt-4 h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
          {pct === null || restarting ? (
            <div className="update-overlay-indeterminate h-full w-1/3 rounded-full bg-[var(--accent)]" />
          ) : (
            <div
              className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-200 ease-out"
              style={{ width: `${pct}%` }}
            />
          )}
        </div>

        <div className="mt-2 flex items-center justify-between text-[11px] num text-[var(--text-muted)]">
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
