import React from "react";
import { Download, RotateCw, X, AlertTriangle, RefreshCw } from "lucide-react";
import { formatBytes, updateProgressPct, type AppUpdaterState } from "../lib/updater";
import type { Lang } from "../types";
import { UpdateOverlay } from "./UpdateOverlay";
import { MarkdownNotes } from "./MarkdownNotes";

export const UpdateProgressBar: React.FC<{
  downloaded: number;
  total: number | null;
  className?: string;
}> = ({ downloaded, total, className = "" }) => {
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
 * Floating, non-blocking update pop-up. Docks in the bottom-left corner next to the sidebar.
 */
export const UpdatePopup: React.FC<{
  lang: Lang;
  updater: AppUpdaterState;
  withSidebar?: boolean;
}> = ({ lang, updater, withSidebar = false }) => {
  const overlay = <UpdateOverlay lang={lang} updater={updater} />;
  const zh = lang === "zh";
  const { update, phase, downloaded, total, error, noticeDismissed, currentVersion } = updater;
  const show =
    !!update &&
    (phase === "available" || phase === "installing" || phase === "error") &&
    !noticeDismissed;
  if (!show || !update) return overlay;

  const installing = phase === "installing";
  const failed = phase === "error";
  const pct = updateProgressPct(downloaded, total);
  // The release title heading repeats the version shown above; drop it to save space.
  const notes = update.body.trim().replace(/^#{1,2}\s+[^\n]*\n+/, "").trim();

  return (
    <>
      {overlay}
      <div
        role="dialog"
        aria-live="polite"
        aria-label={zh ? "软件更新" : "Software update"}
        className={`update-popup fixed bottom-3 z-[55] w-[340px] max-w-[calc(100vw-1.5rem)] rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] overflow-hidden ${
          withSidebar ? "left-[calc(12rem+0.75rem)]" : "left-3"
        }`}
        style={{ boxShadow: "var(--shadow-popover)" }}
      >
        <div
          className="h-[2px]"
          style={{
            background: failed ? "var(--danger)" : "var(--accent)",
          }}
        />
        <div className="p-3 space-y-2.5">
          <div className="flex items-start gap-2">
            {failed ? (
              <AlertTriangle className="w-4 h-4 text-[var(--danger)] shrink-0 mt-0.5" />
            ) : (
              <Download className="w-4 h-4 text-[var(--accent)] shrink-0 mt-0.5" />
            )}
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-semibold text-[var(--text-primary)] leading-tight">
                {failed
                  ? zh
                    ? "更新失败"
                    : "Update failed"
                  : zh
                    ? "发现新版本"
                    : "Update available"}
              </div>
              <div className="mt-0.5 text-[11px] font-mono num text-[var(--text-muted)] truncate">
                {currentVersion ? `v${currentVersion} → ` : ""}
                <span className="text-[var(--text-primary)] font-medium">v{update.version}</span>
              </div>
            </div>
            {!installing && (
              <button
                type="button"
                onClick={updater.dismissNotice}
                className="-mr-1 -mt-1 p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
                aria-label={zh ? "关闭" : "Dismiss"}
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {failed ? (
            <div className="text-[11px] leading-snug text-[var(--danger)] break-words line-clamp-3" title={error ?? ""}>
              {error}
            </div>
          ) : installing ? (
            <div className="space-y-1">
              <UpdateProgressBar downloaded={downloaded} total={total} />
              <div className="flex justify-between text-[11px] num text-[var(--text-muted)]">
                <span>{zh ? "正在下载" : "Downloading"}</span>
                <span>{pct !== null ? `${pct}%` : formatBytes(downloaded)}</span>
              </div>
            </div>
          ) : notes ? (
            <div
              className="max-h-48 overflow-y-auto [scrollbar-gutter:stable] -mr-1.5 pr-1.5"
              data-testid="update-popup-notes"
            >
              <MarkdownNotes content={notes} compact />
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
                {failed ? <RotateCw className="w-3 h-3" /> : <Download className="w-3 h-3" />}
                {failed
                  ? zh
                    ? "重试"
                    : "Retry"
                  : zh
                    ? "更新并重启"
                    : "Install & Restart"}
              </button>
            </div>
          )}
        </div>
      </div>
    </>
  );
};

/** Compact update indicator rendered in the sidebar only when an update is available. */
export const SidebarUpdateControl: React.FC<{
  lang: Lang;
  updater: AppUpdaterState;
  onOpenSettings: () => void;
}> = ({ lang, updater, onOpenSettings }) => {
  const zh = lang === "zh";
  const { update, phase, downloaded, total } = updater;
  if (!update) return null;

  const checking = phase === "checking";
  const failed = phase === "error";
  const installing = phase === "installing";
  const pct = updateProgressPct(downloaded, total);

  return (
    <div className="rounded-md border border-[var(--border-color)] bg-[var(--bg-surface)] p-2 space-y-1.5">
      <div className="flex items-center justify-between gap-1.5 text-[11px]">
        <button
          type="button"
          onClick={onOpenSettings}
          className="inline-flex items-center gap-1.5 font-medium text-[var(--text-primary)] hover:underline cursor-pointer truncate"
          title={zh ? "查看更新日志" : "View release notes"}
        >
          <span className="w-1.5 h-1.5 rounded-full bg-[var(--accent)] shrink-0" />
          <span className="font-mono truncate">v{update.version}</span>
        </button>
        <button
          type="button"
          onClick={() => void updater.check()}
          disabled={checking || installing}
          className="p-0.5 rounded text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer disabled:opacity-40"
          title={zh ? "重新检查" : "Re-check"}
        >
          <RefreshCw className={`w-3 h-3 ${checking ? "animate-spin" : ""}`} />
        </button>
      </div>
      {installing && (
        <div className="space-y-1">
          <UpdateProgressBar downloaded={downloaded} total={total} />
          <div className="text-[11px] num text-[var(--text-muted)] text-right">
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
            ? "更新中…"
            : "Updating…"
          : failed
            ? zh
              ? "重试更新"
              : "Retry Update"
            : zh
              ? "立即更新"
              : "Update Now"}
      </button>
    </div>
  );
};
