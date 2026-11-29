import type { ParsedArenaInfo, WowsPathStatus } from "../types";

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

export async function parseReplayFile(filePath: string): Promise<ParsedArenaInfo> {
  if (isTauriRuntime()) return tauriInvoke<ParsedArenaInfo>("parse_replay_file", { filePath });
  throw new Error("Replay file parsing requires the desktop runtime.");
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
  onReplayCreated: (path: string) => void
): Promise<() => void> {
  if (!isTauriRuntime()) return () => {};
  const { listen } = await import("@tauri-apps/api/event");
  const un1 = await listen<ParsedArenaInfo>("wows://arena-detected", (ev) => onArena(ev.payload));
  const un2 = await listen<string>("wows://replay-created", (ev) => onReplayCreated(ev.payload));
  return () => {
    un1();
    un2();
  };
}

export async function getAppVersion(): Promise<string> {
  if (isTauriRuntime()) {
    const { getVersion } = await import("@tauri-apps/api/app");
    return getVersion();
  }
  return "0.0.1-dev";
}

export interface AvailableUpdateInfo {
  version: string;
  body: string;
  install: (onProgress?: (downloaded: number, total: number | null) => void) => Promise<void>;
}

export async function checkForAppUpdate(): Promise<AvailableUpdateInfo | null> {
  if (!isTauriRuntime()) return null;
  const { check } = await import("@tauri-apps/plugin-updater");
  const update = await check();
  if (!update) return null;
  return {
    version: update.version,
    body: update.body || "",
    install: async (onProgress) => {
      let downloaded = 0;
      let total: number | null = null;
      await update.downloadAndInstall((event) => {
        if (event.event === "Started") {
          total = event.data.contentLength ?? null;
        } else if (event.event === "Progress") {
          downloaded += event.data.chunkLength;
          onProgress?.(downloaded, total);
        }
      });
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

  async function openSocket() {
    if (closed) return;
    const ticketResp = await apiRequest<{ ticket: string }>("POST", "/api/v1/ws/ticket");
    if (!ticketResp.ok || !ticketResp.body?.ticket) {
      onStateChange?.(false);
      if (!closed) window.setTimeout(openSocket, 8000);
      return;
    }
    const base = await getServerUrl();
    const wsUrl = base.replace(/^http/, "ws") + "/api/v1/ws";
    ws = new WebSocket(wsUrl);
    ws.onopen = () => {
      ws?.send(JSON.stringify({ type: "auth", ticket: ticketResp.body.ticket }));
      pingTimer = window.setInterval(() => {
        if (ws?.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "auth.ok") {
          onStateChange?.(true);
        } else if (msg.type !== "pong") {
          onEvent(msg);
        }
      } catch {
        // ignore malformed frame
      }
    };
    ws.onclose = (ev) => {
      onStateChange?.(false);
      if (pingTimer) window.clearInterval(pingTimer);
      if (ev.code === 4401) {
        closed = true;
        onEvent({ type: "account.revoked", reason: ev.reason || "session_revoked" });
        return;
      }
      if (!closed) window.setTimeout(openSocket, 5000);
    };
    ws.onerror = () => {
      ws?.close();
    };
  }

  void openSocket();
  return () => {
    closed = true;
    if (pingTimer) window.clearInterval(pingTimer);
    ws?.close();
  };
}
