import React, { useEffect, useState } from "react";
import {
  isTauriRuntime,
  windowClose,
  windowIsMaximized,
  windowMinimize,
  windowToggleMaximize,
} from "../lib/bridge";
import type { Lang } from "../types";

/**
 * Marks <html> so views can reserve room for the floating window controls
 * (see `.chrome-safe-r` / `.chrome-safe-t` in styles.css).
 */
export function useFramelessChrome(): boolean {
  const [frameless] = useState(() => isTauriRuntime());
  useEffect(() => {
    if (!frameless) return;
    document.documentElement.dataset.chrome = "frameless";
    return () => {
      delete document.documentElement.dataset.chrome;
    };
  }, [frameless]);
  return frameless;
}

/** Thin invisible strip along the top edge so the window can always be grabbed. */
export const TopDragStrip: React.FC = () => {
  if (!isTauriRuntime()) return null;
  return <div data-tauri-drag-region className="fixed top-0 left-0 right-[140px] h-2 z-40" aria-hidden="true" />;
};

/** Minimal frameless window controls docked in the top-right corner (Tauri runtime only). */
export const WindowControls: React.FC<{ lang: Lang }> = ({ lang }) => {
  const zh = lang === "zh";
  const [maximized, setMaximized] = useState(false);
  const enabled = isTauriRuntime();

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const sync = () => {
      void windowIsMaximized()
        .then((m) => {
          if (alive) setMaximized(m);
        })
        .catch(() => {});
    };
    sync();
    window.addEventListener("resize", sync);
    return () => {
      alive = false;
      window.removeEventListener("resize", sync);
    };
  }, [enabled]);

  if (!enabled) return null;

  return (
    <div className="window-controls" role="group" aria-label={zh ? "窗口控制" : "Window controls"}>
      <button
        type="button"
        className="window-control"
        onClick={() => void windowMinimize()}
        title={zh ? "最小化" : "Minimize"}
        aria-label={zh ? "最小化" : "Minimize"}
      >
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M0 5.5h10" stroke="currentColor" strokeWidth="1" />
        </svg>
      </button>
      <button
        type="button"
        className="window-control"
        onClick={() => void windowToggleMaximize().then(setMaximized).catch(() => {})}
        title={maximized ? (zh ? "还原" : "Restore") : zh ? "最大化" : "Maximize"}
        aria-label={maximized ? (zh ? "还原" : "Restore") : zh ? "最大化" : "Maximize"}
      >
        {maximized ? (
          <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1">
            <rect x="0.5" y="2.5" width="7" height="7" rx="1" />
            <path d="M2.5 2.5V1.5a1 1 0 0 1 1-1h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-1" />
          </svg>
        ) : (
          <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1">
            <rect x="0.5" y="0.5" width="9" height="9" rx="1" />
          </svg>
        )}
      </button>
      <button
        type="button"
        className="window-control window-control-close"
        onClick={() => void windowClose()}
        title={zh ? "关闭" : "Close"}
        aria-label={zh ? "关闭" : "Close"}
      >
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" stroke="currentColor" strokeWidth="1.1">
          <path d="M0.5 0.5l9 9M9.5 0.5l-9 9" />
        </svg>
      </button>
    </div>
  );
};
