import type {
  Lang,
  ParsedArenaInfo,
  PostGameAISummary,
  PostGameSummaryResponse,
  ReplayMatchQuery,
  ReplayScanOutcome,
  WowsPathStatus,
} from "../types";
import type { LiveBattle, MiniPayload } from "../types/live";

export interface ApiEnvelope<T = unknown> {
  status: number;
  ok: boolean;
  body: T;
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

async function tauriInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<T>(cmd, args);
}

// Browser-dev fallback state (only used outside Tauri, e.g. `npm run dev` in Chrome)
let devServerUrl = "http://127.0.0.1:8080";
let devAccessToken: string | null = null;
let devRefreshToken: string | null = null;

export async function getServerUrl(): Promise<string> {
  if (isTauriRuntime()) return tauriInvoke<string>("get_server_url");
  return devServerUrl;
}

export async function setServerUrl(url: string): Promise<string> {
  if (isTauriRuntime()) return tauriInvoke<string>("set_server_url", { url });
  devServerUrl = url.trim().replace(/\/+$/, "");
  return devServerUrl;
}

export async function loginEmail(email: string, password: string): Promise<ApiEnvelope<any>> {
  if (isTauriRuntime()) {
    return tauriInvoke<ApiEnvelope<any>>("auth_login_email", { email, password });
  }
  const resp = await fetch(`${devServerUrl}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, device_name: "Browser Dev" }),
  });
  const body = await resp.json().catch(() => ({}));
  if (resp.ok) {
    devAccessToken = body.access_token ?? null;
    devRefreshToken = body.refresh_token ?? null;
  }
  return { status: resp.status, ok: resp.ok, body };
}

export async function restoreSession(): Promise<{ account?: any } | null> {
  if (isTauriRuntime()) {
    return tauriInvoke<{ account?: any } | null>("auth_restore_session");
  }
  return null;
}

export async function logoutSession(): Promise<void> {
  if (isTauriRuntime()) {
    await tauriInvoke<void>("auth_logout");
    return;
  }
  if (devRefreshToken) {
    await fetch(`${devServerUrl}/api/v1/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: devRefreshToken }),
    }).catch(() => {});
  }
  devAccessToken = null;
  devRefreshToken = null;
}

export async function startDiscordOAuth(purpose: "login" | "link"): Promise<{ account?: any }> {
  if (isTauriRuntime()) {
    return tauriInvoke<{ account?: any }>("auth_discord_oauth", { purpose });
  }
  throw new Error("Discord loopback OAuth requires the Windows desktop app runtime.");
}

export async function startWgOpenId(realm: "na" | "eu" | "asia"): Promise<any> {
  if (isTauriRuntime()) {
    return tauriInvoke<any>("auth_wg_openid", { realm });
  }
  throw new Error("Wargaming loopback OpenID requires the Windows desktop app runtime.");
}

export async function apiRequest<T = any>(
  method: "GET" | "POST" | "PUT" | "DELETE",
  path: string,
  body?: unknown,
  requireAuth = true
): Promise<ApiEnvelope<T>> {
  if (isTauriRuntime()) {
    return tauriInvoke<ApiEnvelope<T>>("api_request", {
      method,
      path,
      body: body ?? null,
      requireAuth,
    });
  }
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (requireAuth && devAccessToken) headers["Authorization"] = `Bearer ${devAccessToken}`;
  const resp = await fetch(`${devServerUrl}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const parsed = await resp.json().catch(() => ({}));
  return { status: resp.status, ok: resp.ok, body: parsed as T };
}

function playerSummaryPath(matchId: string, accountDbId: number, lang: Lang): string {
  return `/api/v1/radar/matches/${encodeURIComponent(matchId)}/players/${encodeURIComponent(String(accountDbId))}/summary?lang=${lang}`;
}

export function isValidPostGameSummary(raw: unknown): raw is PostGameAISummary {
  if (!raw || typeof raw !== "object") return false;
  const s = raw as Record<string, unknown>;
  if (typeof s.headline !== "string" || typeof s.summary !== "string") return false;
  if (s.claims !== undefined) {
    if (!Array.isArray(s.claims)) return false;
    for (const c of s.claims) {
      if (!c || typeof c !== "object" || typeof (c as Record<string, unknown>).text !== "string") {
        return false;
      }
    }
  }
  if (s.role_fit !== undefined) {
    if (
      !s.role_fit ||
      typeof s.role_fit !== "object" ||
      typeof (s.role_fit as Record<string, unknown>).note !== "string"
    ) {
      return false;
    }
  }
  if (s.coaching_tip !== undefined && typeof s.coaching_tip !== "string") return false;
  return true;
}

export async function getPlayerPostGameSummary(
  matchId: string,
  accountDbId: number,
  lang: Lang
): Promise<ApiEnvelope<PostGameSummaryResponse>> {
  return apiRequest<PostGameSummaryResponse>("GET", playerSummaryPath(matchId, accountDbId, lang));
}

export async function triggerPlayerPostGameSummary(
  matchId: string,
  accountDbId: number,
  lang: Lang,
  opts?: { force?: boolean }
): Promise<ApiEnvelope<PostGameSummaryResponse>> {
  const path = playerSummaryPath(matchId, accountDbId, lang);
  return apiRequest<PostGameSummaryResponse>(
    "POST",
    opts?.force ? `${path}${path.includes("?") ? "&" : "?"}force=true` : path
  );
}

export async function extractReplayTimeline(filePath: string): Promise<Record<string, unknown> | null> {
  if (!isTauriRuntime()) return null;
  try {
    return await tauriInvoke<Record<string, unknown> | null>("extract_replay_timeline", { filePath });
  } catch (err) {
    console.warn("extract_replay_timeline skipped:", err);
    return null;
  }
}

export async function detectWowsPath(): Promise<WowsPathStatus> {
  if (isTauriRuntime()) return tauriInvoke<WowsPathStatus>("detect_wows_path");
  return {
    path: null,
    valid: false,
    replays_dir: null,
    replays_enabled: null,
    detected_realm: null,
    source: "browser_dev",
    error: "not_found",
    missing_items: [],
    suggested_path: null,
    has_replays_dir: false,
  };
}

export async function validateWowsPath(path: string): Promise<WowsPathStatus> {
  if (isTauriRuntime()) return tauriInvoke<WowsPathStatus>("validate_wows_path", { path });
  return {
    path,
    valid: false,
    replays_dir: null,
    replays_enabled: null,
    detected_realm: null,
    source: "browser_dev",
    error: "missing_wows_structure",
    missing_items: ["WorldOfWarships.exe", "bin/<build>/", "game_info.xml"],
    suggested_path: null,
    has_replays_dir: false,
  };
}

export async function startWowsWatcher(gameDir: string): Promise<ParsedArenaInfo | null> {
  if (isTauriRuntime()) return tauriInvoke<ParsedArenaInfo | null>("start_wows_watcher", { gameDir });
  return null;
}

export async function stopWowsWatcher(): Promise<void> {
  if (isTauriRuntime()) {
    await tauriInvoke<void>("stop_wows_watcher");
  }
}

export async function windowMinimize(): Promise<void> {
  if (!isTauriRuntime()) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().minimize();
}

export async function windowToggleMaximize(): Promise<boolean> {
  if (!isTauriRuntime()) return false;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  const win = getCurrentWindow();
  await win.toggleMaximize();
  return win.isMaximized();
}

export async function windowIsMaximized(): Promise<boolean> {
  if (!isTauriRuntime()) return false;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  return getCurrentWindow().isMaximized();
}

export async function windowClose(): Promise<void> {
  if (!isTauriRuntime()) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().close();
}

export async function readCurrentArena(gameDir: string): Promise<ParsedArenaInfo | null> {
  if (isTauriRuntime()) return tauriInvoke<ParsedArenaInfo | null>("read_current_arena", { gameDir });
  return null;
}

/** Live state of the battle in progress, from the stream file the game writes. Null = nothing to read. */
export async function readLiveBattle(gameDir: string): Promise<LiveBattle | null> {
  if (!isTauriRuntime()) return null;
  return tauriInvoke<LiveBattle | null>("read_live_battle", { gameDir });
}

export async function openMiniWindow(): Promise<void> {
  if (isTauriRuntime()) await tauriInvoke("open_mini_window");
}

export async function closeMiniWindow(): Promise<void> {
  if (isTauriRuntime()) await tauriInvoke("close_mini_window");
}

/** Locked: clicks pass through the overlay to the game. */
export async function setMiniLocked(locked: boolean): Promise<void> {
  if (isTauriRuntime()) await tauriInvoke("set_mini_locked", { locked });
}

const MINI_EVENT = "mini:update";
const MINI_READY_EVENT = "mini:ready";
const MINI_CLOSED_EVENT = "mini:closed";

export async function sendToMini(payload: MiniPayload): Promise<void> {
  if (!isTauriRuntime()) return;
  const { emitTo } = await import("@tauri-apps/api/event");
  await emitTo("mini", MINI_EVENT, payload);
}

/** In the overlay: receive updates, then tell the main window that it can send the first one. */
export async function listenMini(onUpdate: (payload: MiniPayload) => void): Promise<() => void> {
  if (!isTauriRuntime()) return () => undefined;
  const { emitTo, listen } = await import("@tauri-apps/api/event");
  const stop = await listen<MiniPayload>(MINI_EVENT, (e) => onUpdate(e.payload));
  await emitTo("main", MINI_READY_EVENT);
  return stop;
}

/** In the main window: the overlay is ready for data, or was closed (by any means). */
export async function listenMiniWindow(onReady: () => void, onClosed: () => void): Promise<() => void> {
  if (!isTauriRuntime()) return () => undefined;
  const { listen } = await import("@tauri-apps/api/event");
  const stops = [await listen(MINI_READY_EVENT, onReady), await listen(MINI_CLOSED_EVENT, onClosed)];
  return () => stops.forEach((stop) => stop());
}

export async function parseReplayFile(filePath: string): Promise<ParsedArenaInfo> {
  if (isTauriRuntime()) return tauriInvoke<ParsedArenaInfo>("parse_replay_file", { filePath });
  throw new Error("Replay file parsing requires the desktop runtime.");
}

export interface ReplayBattleResults {
  client_version: string;
  results: Record<string, unknown>;
}

/** Exact end-of-battle results from a finished replay; `null` when the replay has none (left early). */
export async function readReplayBattleResults(filePath: string): Promise<ReplayBattleResults | null> {
  if (isTauriRuntime()) return tauriInvoke<ReplayBattleResults | null>("read_replay_battle_results", { filePath });
  return null;
}

/** Scan `<gameDir>/replays` (flat, versioned, nested) for a replay matching `query`. */
export async function scanReplayForMatch(
  gameDir: string,
  query: ReplayMatchQuery
): Promise<ReplayScanOutcome> {
  if (isTauriRuntime()) {
    return tauriInvoke<ReplayScanOutcome>("scan_replay_for_match", { gameDir, query });
  }
  return {
    status: "failed",
    reason: "wows_path_missing",
    terminal: true,
    replay_path: null,
    file_name: null,
    diagnostics: {
      replays_dir: null,
      dirs_scanned: 0,
      files_seen: 0,
      files_in_window: 0,
      near_misses: [],
      elapsed_ms: 0,
    },
  };
}

/** Validate and extract an explicit `.wowsreplay` file against `query`. */
export async function inspectReplayForMatch(
  filePath: string,
  query: ReplayMatchQuery
): Promise<ReplayScanOutcome> {
  if (isTauriRuntime()) {
    return tauriInvoke<ReplayScanOutcome>("inspect_replay_for_match", { filePath, query });
  }
  return {
    status: "failed",
    reason: "unsupported_path",
    terminal: true,
    replay_path: filePath,
    file_name: null,
    diagnostics: {
      replays_dir: null,
      dirs_scanned: 0,
      files_seen: 0,
      files_in_window: 0,
      near_misses: [],
      elapsed_ms: 0,
    },
  };
}

export async function pickDirectoryDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({ directory: true, multiple: false });
  return typeof selected === "string" ? selected : null;
}

export async function pickReplayFileDialog(): Promise<string | null> {
  if (!isTauriRuntime()) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selected = await open({
    multiple: false,
    filters: [{ name: "WoWS Replay", extensions: ["wowsreplay"] }],
  });
  return typeof selected === "string" ? selected : null;
}

export async function listenWowsEvents(
  onArena: (arena: ParsedArenaInfo) => void,
  onBattleEnded: (source: string) => void,
  onReplayFinished?: (replayPath: string) => void
): Promise<() => void> {
  if (!isTauriRuntime()) return () => {};
  const { listen } = await import("@tauri-apps/api/event");
  const un1 = await listen<ParsedArenaInfo>("wows://arena-detected", (ev) => onArena(ev.payload));
  const un2 = await listen<string>("wows://battle-ended", (ev) => onBattleEnded(ev.payload));
  const un3 = await listen<string>("wows://replay-created", (ev) => {
    onBattleEnded(ev.payload);
    onReplayFinished?.(ev.payload);
  });
  return () => {
    un1();
    un2();
    un3();
  };
}

export async function getAppVersion(): Promise<string> {
  if (isTauriRuntime()) {
    const { getVersion } = await import("@tauri-apps/api/app");
    return getVersion();
  }
  return "0.0.3-dev";
}

export interface AvailableUpdateInfo {
  version: string;
  body: string;
  /**
   * Downloads the update (reporting progress), then hands off to the installer.
   * `onInstalling` fires once the download is verified, right before the app exits for the silent install.
   */
  install: (
    onProgress?: (downloaded: number, total: number | null) => void,
    onInstalling?: () => void
  ) => Promise<void>;
}

/**
 * Reveals the main window. It is created hidden (see tauri.conf.json) so it never flashes at the default
 * position or with an unpainted webview; the window-state plugin restores the saved geometry first.
 */
export async function revealMainWindow(): Promise<void> {
  if (!isTauriRuntime()) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  const win = getCurrentWindow();
  if (await win.isVisible()) return;
  await win.show();
  await win.setFocus();
}

/** Flushes the current window geometry to disk so the relaunched app reopens exactly where it was. */
async function persistWindowGeometry(): Promise<void> {
  const { saveWindowState, StateFlags } = await import("@tauri-apps/plugin-window-state");
  await saveWindowState(StateFlags.SIZE | StateFlags.POSITION | StateFlags.MAXIMIZED);
}

/** Lets React paint the "installing" state before the process exits for the silent install. */
const nextPaint = () => new Promise<void>((resolve) => window.setTimeout(resolve, 450));

export async function checkForAppUpdate(): Promise<AvailableUpdateInfo | null> {
  if (!isTauriRuntime()) return null;
  const { check } = await import("@tauri-apps/plugin-updater");
  const update = await check();
  if (!update) return null;
  return {
    version: update.version,
    body: update.body || "",
    install: async (onProgress, onInstalling) => {
      let downloaded = 0;
      let total: number | null = null;
      await update.download((event) => {
        if (event.event === "Started") {
          total = event.data.contentLength ?? null;
          onProgress?.(0, total);
        } else if (event.event === "Progress") {
          downloaded += event.data.chunkLength;
          onProgress?.(downloaded, total);
        }
      });
      onInstalling?.();
      try {
        await persistWindowGeometry();
      } catch (e) {
        console.warn("Failed to persist window geometry before update", e);
      }
      await nextPaint();
      // Windows: the installer runs silently (`installMode: "quiet"`), this process exits, and the
      // installer relaunches the app itself — so `install()` never returns there.
      await update.install();
      const { relaunch } = await import("@tauri-apps/plugin-process");
      await relaunch();
    },
  };
}

export async function connectEventWebSocket(
  onEvent: (event: any) => void,
  onStateChange?: (connected: boolean) => void
): Promise<() => void> {
  let closed = false;
  let ws: WebSocket | null = null;
  let pingTimer: number | null = null;
  let reconnectTimer: number | null = null;

  function scheduleReconnect(delayMs: number) {
    if (closed) return;
    if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = null;
      void openSocket();
    }, delayMs);
  }

  async function openSocket() {
    if (closed) return;
    let ticketResp: ApiEnvelope<{ ticket: string }>;
    try {
      ticketResp = await apiRequest<{ ticket: string }>("POST", "/api/v1/ws/ticket");
    } catch {
      if (closed) return;
      onStateChange?.(false);
      scheduleReconnect(8000);
      return;
    }
    if (closed) return;
    if (!ticketResp.ok || !ticketResp.body?.ticket) {
      onStateChange?.(false);
      if (ticketResp.status === 401) {
        closed = true;
        onEvent({ type: "account.revoked", reason: "unauthorized" });
        return;
      }
      if (ticketResp.status === 403) {
        onEvent({ type: "account.approval_changed" });
        // Keep a slow backoff reconnect alive in case approval was already restored
        // before /auth/me resolves; if unapproved, React's effect cleanup calls close().
        scheduleReconnect(5000);
        return;
      }
      scheduleReconnect(8000);
      return;
    }
    const base = await getServerUrl();
    if (closed) return;
    const wsUrl = base.replace(/^http/, "ws") + "/api/v1/ws";
    const socket = new WebSocket(wsUrl);
    ws = socket;
    socket.onopen = () => {
      if (closed) {
        socket.close();
        return;
      }
      socket.send(JSON.stringify({ type: "auth", ticket: ticketResp.body.ticket }));
      pingTimer = window.setInterval(() => {
        if (socket.readyState === WebSocket.OPEN) {
          socket.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    };
    socket.onmessage = (ev) => {
      if (closed) return;
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "auth.ok") {
          onStateChange?.(true);
        } else if (msg.type === "account.revoked") {
          // Deduplicate against the imminent 4401 close frame and stop any reconnect
          closed = true;
          if (pingTimer !== null) window.clearInterval(pingTimer);
          if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
          onEvent(msg);
          socket.close();
        } else if (msg.type !== "pong") {
          onEvent(msg);
        }
      } catch {
        // ignore malformed frame
      }
    };
    socket.onclose = (ev) => {
      onStateChange?.(false);
      if (pingTimer !== null) {
        window.clearInterval(pingTimer);
        pingTimer = null;
      }
      if (closed) return;
      if (ev.code === 4401 && ev.reason === "session_revoked") {
        closed = true;
        onEvent({ type: "account.revoked", reason: ev.reason });
        return;
      }
      scheduleReconnect(5000);
    };
    socket.onerror = () => {
      socket.close();
    };
  }

  void openSocket();
  return () => {
    closed = true;
    if (pingTimer !== null) window.clearInterval(pingTimer);
    if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
    ws?.close();
  };
}
