import { useCallback, useEffect, useRef, useState } from "react";
import { checkForAppUpdate, getAppVersion, type AvailableUpdateInfo } from "./bridge";

export type UpdatePhase = "idle" | "checking" | "available" | "up_to_date" | "installing" | "error";

/** Sub-stage while `phase === "installing"`: downloading the package, then handing off to the silent installer. */
export type InstallStage = "downloading" | "restarting";

export interface AppUpdaterState {
  currentVersion: string | null;
  phase: UpdatePhase;
  installStage: InstallStage | null;
  update: AvailableUpdateInfo | null;
  downloaded: number;
  total: number | null;
  error: string | null;
  lastCheckedAt: number | null;
  noticeDismissed: boolean;
  check: () => Promise<void>;
  install: () => Promise<void>;
  dismissNotice: () => void;
}

/** 0–100, or null when the server didn't send Content-Length. */
export function updateProgressPct(downloaded: number, total: number | null): number | null {
  if (!total || total <= 0) return null;
  return Math.max(0, Math.min(100, Math.round((downloaded / total) * 100)));
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Owns the whole update lifecycle so the update pop-up, sidebar button, and Settings card share one state.
 * Checks silently after startup and periodically (every 10 minutes by default) in the background.
 */
export function useAppUpdater(startupDelayMs = 3000, periodicIntervalMs = 10 * 60 * 1000): AppUpdaterState {
  const [currentVersion, setCurrentVersion] = useState<string | null>(null);
  const [phase, setPhase] = useState<UpdatePhase>("idle");
  const [installStage, setInstallStage] = useState<InstallStage | null>(null);
  const [update, setUpdate] = useState<AvailableUpdateInfo | null>(null);
  const [downloaded, setDownloaded] = useState(0);
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lastCheckedAt, setLastCheckedAt] = useState<number | null>(null);
  const [noticeDismissed, setNoticeDismissed] = useState(false);
  const busyRef = useRef(false);
  const seenVersionRef = useRef<string | null>(null);
  const failedInstallVersionRef = useRef<string | null>(null);

  // Return "up_to_date" back to "idle" ("Check for Updates") after 30 seconds
  useEffect(() => {
    if (phase !== "up_to_date") return;
    const t = window.setTimeout(() => {
      setPhase((cur) => (cur === "up_to_date" ? "idle" : cur));
    }, 30_000);
    return () => window.clearTimeout(t);
  }, [phase, lastCheckedAt]);

  const runCheck = useCallback(async (silent: boolean) => {
    if (busyRef.current) return;
    busyRef.current = true;
    if (!silent) {
      setPhase("checking");
      setError(null);
    }
    try {
      const found = await checkForAppUpdate();
      setLastCheckedAt(Date.now());
      setUpdate(found);
      if (found) {
        const isNewerDiscovery = seenVersionRef.current !== found.version;
        seenVersionRef.current = found.version;
        if (isNewerDiscovery) {
          failedInstallVersionRef.current = null;
        }
        const keepInstallError = silent && !isNewerDiscovery && failedInstallVersionRef.current === found.version;
        if (!keepInstallError) {
          setError(null);
          setPhase("available");
          if (!silent || isNewerDiscovery) {
            setNoticeDismissed(false);
          }
        }
      } else {
        setError(null);
        seenVersionRef.current = null;
        failedInstallVersionRef.current = null;
        setPhase((cur) => (silent ? (cur === "up_to_date" ? cur : "idle") : "up_to_date"));
      }
    } catch (e) {
      if (!silent) {
        setError(String(e));
        setPhase("error");
      }
    } finally {
      busyRef.current = false;
    }
  }, []);

  useEffect(() => {
    void getAppVersion()
      .then(setCurrentVersion)
      .catch(() => setCurrentVersion(null));
    const t = window.setTimeout(() => void runCheck(true), startupDelayMs);
    const interval =
      periodicIntervalMs > 0
        ? window.setInterval(() => void runCheck(true), periodicIntervalMs)
        : null;
    return () => {
      window.clearTimeout(t);
      if (interval !== null) window.clearInterval(interval);
    };
  }, [runCheck, startupDelayMs, periodicIntervalMs]);

  const install = useCallback(async () => {
    if (!update || busyRef.current) return;
    busyRef.current = true;
    setPhase("installing");
    setInstallStage("downloading");
    setError(null);
    failedInstallVersionRef.current = null;
    setDownloaded(0);
    setTotal(null);
    try {
      await update.install(
        (d, t) => {
          setDownloaded(d);
          setTotal(t);
        },
        () => setInstallStage("restarting")
      );
      // On success the process exits and the installer relaunches it; nothing more to do here.
    } catch (e) {
      setInstallStage(null);
      failedInstallVersionRef.current = update.version;
      setError(String(e));
      setPhase("error");
      setNoticeDismissed(false);
    } finally {
      busyRef.current = false;
    }
  }, [update]);

  return {
    currentVersion,
    phase,
    installStage,
    update,
    downloaded,
    total,
    error,
    lastCheckedAt,
    noticeDismissed,
    check: () => runCheck(false),
    install,
    dismissNotice: () => setNoticeDismissed(true),
  };
}
