import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Radar,
  Trophy,
  BarChart3,
  Anchor,
  Clock,
  History,
  Medal,
  Users,
  Dices,
  CalendarDays,
  NotebookPen,
  Snowflake,
  Settings,
  Shield,
  ShieldCheck,
  WifiOff,
  Loader2,
} from "lucide-react";
import { AuthScreen } from "./components/AuthScreen";
import { LiveRadarView } from "./components/LiveRadarView";
import { loadLivePref, saveLivePref, useLiveBattle } from "./lib/useLiveBattle";
import { useMiniWindow } from "./lib/useMiniWindow";
import { PlayerNotesProvider } from "./lib/playerNotes";
import { NotebookView } from "./components/NotebookView";
import { RecapView, type RecapPlace } from "./components/RecapView";
import { ParityViews, type ParityTab } from "./components/ParityViews";
import { FestiveView } from "./components/festive/FestiveView";
import { PostGameView } from "./components/PostGameView";
import type { SummaryReadySignal } from "./components/PostGameSpotlight";
import { SettingsView } from "./components/SettingsView";
import { AdminView } from "./components/AdminView";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { TopDragStrip, WindowControls, useFramelessChrome } from "./components/WindowControls";
import { UpdatePopup, SidebarUpdateControl } from "./components/UpdatePopup";
import { ModeIconButton } from "./components/ThemeSwitcher";
import {
  ThemeContext,
  applyTheme,
  getThemeTokens,
  loadThemePrefs,
  saveThemePrefs,
  type ThemeContextValue,
  type ThemePrefs,
} from "./lib/themes";
import { useAppUpdater } from "./lib/updater";
import { useHistoryArchive } from "./lib/useHistoryArchive";
import {
  bumpViewCacheSessionGen,
  clearAccountViewCache,
  clearAllViewCaches,
  removeViewCacheByPrefix,
} from "./lib/viewCache";
import {
  loadAutoScanReplayPref,
  mergeMatchPreferReplay,
  projectMatchIntoHistory,
  saveAutoScanReplayPref,
  useReplayAttach,
} from "./lib/replayAttach";
import {
  apiRequest,
  connectEventWebSocket,
  detectWowsPath,
  listenWowsEvents,
  logoutSession,
  parseReplayFile,
  pickDirectoryDialog,
  pickReplayFileDialog,
  readCurrentArena,
  restoreSession,
  startWowsWatcher,
  stopWowsWatcher,
  validateWowsPath,
  isTauriRuntime,
} from "./lib/bridge";
import type {
  AppAccount,
  AuthMeResponse,
  CurrencyCode,
  Lang,
  LiveMatch,
  LogEntry,
  MatchSummaryItem,
  ParsedArenaInfo,
  Realm,
  WowsBinding,
  WowsPathStatus,
} from "./types";

type ActiveTab = "radar" | "postgame" | "recap" | "notebook" | "festive" | ParityTab | "settings" | "admin";

const CURRENCY_STORAGE_KEY = "wows_preferred_currency_v2";

interface CurrencyCache {
  accountId: string;
  currency: CurrencyCode;
  dirty: boolean;
}

function loadSavedCurrency(): CurrencyCache | null {
  try {
    const raw = window.localStorage.getItem(CURRENCY_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      typeof parsed?.accountId === "string" &&
      ["USD", "EUR", "CNY", "JPY"].includes(parsed?.currency)
    ) {
      return {
        accountId: parsed.accountId,
        currency: parsed.currency,
        dirty: Boolean(parsed.dirty),
      };
    }
  } catch {
    /* ignore */
  }
  return null;
}

function saveCurrencyCache(accountId: string, currency: CurrencyCode, dirty: boolean): void {
  try {
    window.localStorage.setItem(CURRENCY_STORAGE_KEY, JSON.stringify({ accountId, currency, dirty }));
  } catch {
    /* ignore */
  }
}

function clearCurrencyCache(): void {
  try {
    window.localStorage.removeItem(CURRENCY_STORAGE_KEY);
  } catch {
    /* ignore */
  }
}

const GAME_DIR_STORAGE_KEY = "wows_custom_game_dir";

function loadSavedGameDir(): string | null {
  try {
    const v = window.localStorage.getItem(GAME_DIR_STORAGE_KEY);
    return v && v.trim() ? v : null;
  } catch {
    return null;
  }
}

function saveGameDir(dir: string | null): void {
  try {
    if (dir) window.localStorage.setItem(GAME_DIR_STORAGE_KEY, dir);
    else window.localStorage.removeItem(GAME_DIR_STORAGE_KEY);
  } catch {
    /* storage unavailable (private mode / blocked) — path just won't persist */
  }
}

const EMPTY_PATH_STATUS: WowsPathStatus = {
  path: null,
  valid: false,
  replays_dir: null,
  replays_enabled: null,
  detected_realm: null,
  source: "init",
  error: null,
  missing_items: [],
  suggested_path: null,
  has_replays_dir: false,
};

function nowClock(): string {
  const d = new Date();
  return d.toISOString().slice(0, 19).replace("T", " ");
}

/**
 * Results are in: the battle on the radar is definitely over. Status alone can't say "still playing":
 * the server marks a match `post_pending` seconds into the battle once Stage 2 finishes.
 */
function isFinishedMatch(m: LiveMatch): boolean {
  return m.status === "completed" || m.status === "partial" || m.coverage?.result_source === "replay";
}

export const App: React.FC = () => {
  const [booting, setBooting] = useState(true);
  const [account, setAccount] = useState<AppAccount | null>(null);
  const [bindings, setBindings] = useState<WowsBinding[]>([]);
  const [lang, setLang] = useState<Lang>("zh");
  const [currency, setCurrency] = useState<CurrencyCode>(() => loadSavedCurrency()?.currency || "USD");
  const currencyReqSeqRef = useRef(0);
  const [wgAuthEventSeq, setWgAuthEventSeq] = useState(0);
  const [themePrefs, setThemePrefs] = useState<ThemePrefs>(() => loadThemePrefs());
  const [tab, setTab] = useState<ActiveTab>("radar");
  const [realm, setRealm] = useState<Realm>("na");

  const [pathStatus, setPathStatus] = useState<WowsPathStatus>(EMPTY_PATH_STATUS);
  /** Last rejected folder pick; shown as a banner without disturbing a working `pathStatus`. */
  const [pathNotice, setPathNotice] = useState<WowsPathStatus | null>(null);
  /** True only once the native watcher actually started for the current valid path. */
  const [watcherActive, setWatcherActive] = useState(false);
  const [pathBusy, setPathBusy] = useState(false);
  useFramelessChrome();

  /** Post-game selection: only history clicks, opened replays and battles that just ended land here. */
  const [activeMatch, setActiveMatch] = useState<LiveMatch | null>(null);
  /** The battle in progress right now; the live radar shows only this, never a past match. */
  const [liveMatch, setLiveMatch] = useState<LiveMatch | null>(null);
  const [matchHistory, setMatchHistory] = useState<MatchSummaryItem[]>([]);
  const archiveRequest = useCallback(
    <T,>(path: string) => apiRequest<T>("GET", path) as Promise<{ ok: boolean; body: T; status?: number }>,
    []
  );
  const historyArchive = useHistoryArchive({
    enabled: Boolean(account?.is_approved),
    request: archiveRequest,
    headKey: `${matchHistory[0]?.id ?? ""}:${matchHistory.length}`,
  });
  const archiveApplyRef = useRef(historyArchive.apply);
  archiveApplyRef.current = historyArchive.apply;
  /** Apply one list transform to the recent list and to loaded archive pages alike. */
  const updateHistories = useCallback((fn: (items: MatchSummaryItem[]) => MatchSummaryItem[]) => {
    setMatchHistory(fn);
    archiveApplyRef.current(fn);
  }, []);
  const archiveResetRef = useRef(historyArchive.reset);
  archiveResetRef.current = historyArchive.reset;
  useEffect(() => {
    archiveResetRef.current();
  }, [account?.id]);
  const [lastArena, setLastArena] = useState<ParsedArenaInfo | null>(null);
  const [radarBusy, setRadarBusy] = useState(false);
  const [postPolling, setPostPolling] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [summaryReadySignal, setSummaryReadySignal] = useState<SummaryReadySignal | null>(null);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [autoScanReplay, setAutoScanReplay] = useState<boolean>(() => loadAutoScanReplayPref());

  const handleChangeAutoScanReplay = useCallback((enabled: boolean) => {
    setAutoScanReplay(enabled);
    saveAutoScanReplayPref(enabled);
  }, []);

  /** Kept here so that opening a battle from the recap and coming back returns to the same day. */
  const [recapPlace, setRecapPlace] = useState<RecapPlace>({ days: 7, date: null, mode: "random" });
  const [liveEnabled, setLiveEnabled] = useState<boolean>(() => loadLivePref());
  const live = useLiveBattle(liveEnabled, pathStatus.valid ? pathStatus.path : null, liveMatch, lang);

  // Without an approved account there is no radar, so nothing could control the overlay.
  const mini = useMiniWindow(liveEnabled && !!account?.is_approved, { lang, view: live?.view ?? null, event: live?.events[0] ?? null });

  const handleChangeLive = useCallback((enabled: boolean) => {
    setLiveEnabled(enabled);
    saveLivePref(enabled);
  }, []);

  const pushLog = useCallback((message: string) => {
    setLogs((prev) => [{ time: nowClock(), message }, ...prev].slice(0, 80));
  }, []);

  /** Take the battle off the radar (it's over) and make it the post-game selection. */
  const retireLiveMatch = useCallback((m: LiveMatch) => {
    endedLiveIdsRef.current.add(m.id);
    setLiveMatch((cur) => (cur && cur.id === m.id ? null : cur));
    setActiveMatch((cur) => mergeMatchPreferReplay(cur && cur.id === m.id ? cur : null, m));
  }, []);

  const handleReplayMatchUpgraded = useCallback((updated: LiveMatch) => {
    setActiveMatch((cur) => (cur && cur.id === updated.id ? mergeMatchPreferReplay(cur, updated) : cur));
    const live = liveMatchRef.current;
    if (live && live.id === updated.id && isFinishedMatch(updated)) {
      retireLiveMatch(mergeMatchPreferReplay(live, updated));
    } else {
      setLiveMatch((cur) => (cur && cur.id === updated.id ? mergeMatchPreferReplay(cur, updated) : cur));
    }
    updateHistories((prev) => projectMatchIntoHistory(prev, updated));
  }, []);

  const isAnotherBattleLive = useCallback((matchId: string) => {
    const cur = liveMatchRef.current;
    return Boolean(cur && cur.id !== matchId);
  }, []);

  const replayAttach = useReplayAttach({
    pathStatus,
    autoScanEnabled: autoScanReplay,
    lang,
    isAnotherBattleLive,
    onMatchUpgraded: handleReplayMatchUpgraded,
    pushLog,
  });
  const replayAttachRef = useRef(replayAttach);
  replayAttachRef.current = replayAttach;
  const matchHistoryRef = useRef(matchHistory);
  matchHistoryRef.current = matchHistory;

  const updater = useAppUpdater();

  const themeTokens = useMemo(() => getThemeTokens(themePrefs), [themePrefs]);
  useLayoutEffect(() => {
    applyTheme(themePrefs);
    saveThemePrefs(themePrefs);
  }, [themePrefs]);
  const themeCtx = useMemo<ThemeContextValue>(
    () => ({
      prefs: themePrefs,
      tokens: themeTokens,
      setTheme: (theme) => setThemePrefs((p) => ({ ...p, theme })),
      setMode: (mode) => setThemePrefs((p) => ({ ...p, mode })),
      toggleMode: () => setThemePrefs((p) => ({ ...p, mode: p.mode === "dark" ? "light" : "dark" })),
    }),
    [themePrefs, themeTokens]
  );

  const loadAccountAndHistory = useCallback(async () => {
    const me = await apiRequest<AuthMeResponse>("GET", "/api/v1/auth/me");
    if (!me.ok || !me.body?.account) {
      if (me.status === 401) {
        bumpViewCacheSessionGen();
        clearAllViewCaches();
        setAccount(null);
      }
      return;
    }
    setAccount(me.body.account);
    setBindings(me.body.bindings || []);
    if (me.body.language === "zh" || me.body.language === "en") {
      setLang(me.body.language);
    }
    const srvCur = me.body.preferred_currency;
    const accId = me.body.account.id;
    const localCur = loadSavedCurrency();
    if (localCur && localCur.accountId === accId && localCur.dirty) {
      setCurrency(localCur.currency);
      try {
        const syncRes = await apiRequest<{ currency: CurrencyCode }>("PUT", "/api/v1/preferences/currency", {
          currency: localCur.currency,
        });
        if (syncRes.ok) {
          saveCurrencyCache(accId, localCur.currency, false);
        }
      } catch {
        /* keep dirty flag for next reconnect */
      }
    } else if (srvCur && ["USD", "EUR", "CNY", "JPY"].includes(srvCur)) {
      setCurrency(srvCur);
      saveCurrencyCache(accId, srvCur, false);
    }
    const def = (me.body.bindings || []).find((b) => b.is_default);
    if (def) setRealm(def.realm);

    if (me.body.account.is_approved) {
      const mRes = await apiRequest<{ matches: MatchSummaryItem[] }>("GET", "/api/v1/radar/matches?limit=25");
      if (mRes.ok) {
        setMatchHistory(mRes.body.matches || []);
      }
    }
  }, []);

  // Boot: restore native DPAPI session + detect WoWS install path
  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        let resolved: WowsPathStatus | null = null;
        const saved = loadSavedGameDir();
        if (saved) {
          try {
            const v = await validateWowsPath(saved);
            if (v.valid && v.path) resolved = v;
            else saveGameDir(null);
          } catch {
            /* fall back to auto-detect */
          }
        }
        if (!resolved) {
          try {
            resolved = await detectWowsPath();
          } catch {
            resolved = null;
          }
        }
        if (mounted) {
          const next = resolved ?? { ...EMPTY_PATH_STATUS, source: "none", error: "not_found" };
          setPathStatus(next);
          if (next.detected_realm) setRealm(next.detected_realm);
        }
        const restored = await restoreSession();
        if (restored?.account && mounted) {
          await loadAccountAndHistory();
        }
      } finally {
        if (mounted) setBooting(false);
      }
    })();
    return () => {
      mounted = false;
    };
  }, [loadAccountAndHistory]);

  const ingestArena = useCallback(
    async (arena: ParsedArenaInfo, forceRefresh = false, skipPostgame = false): Promise<LiveMatch | null> => {
      let ingested: LiveMatch | null = null;
      setLastArena(arena);
      setRadarBusy(true);
      pushLog(
        lang === "zh"
          ? `正在从服务器获取对局数据 (${arena.map_display_name || arena.map_name}, ${arena.vehicles.length}人)...`
          : `Fetching match stats from server (${arena.map_display_name || arena.map_name}, ${arena.vehicles.length} players)...`
      );
      const ingestPayload = {
        realm,
        map_name: arena.map_name,
        map_display_name: arena.map_display_name,
        match_group: arena.match_group,
        game_logic: arena.game_logic,
        started_at: arena.started_at,
        vehicles: arena.vehicles,
        lang,
        force_refresh: forceRefresh,
        skip_postgame: skipPostgame,
      };
      let res = await apiRequest<{ match: LiveMatch }>("POST", "/api/v1/radar/ingest", ingestPayload);
      const firstDetail = String((res.body as any)?.detail || "");
      const isTransientIngestError =
        !res.ok &&
        !forceRefresh &&
        (res.status >= 500 ||
          res.status === 0 ||
          (res.status === 429 && firstDetail === "radar_ingest_already_in_progress"));
      if (isTransientIngestError) {
        await new Promise((r) => window.setTimeout(r, 1500));
        res = await apiRequest<{ match: LiveMatch }>("POST", "/api/v1/radar/ingest", ingestPayload);
      }
      setRadarBusy(false);
      if (res.ok && res.body?.match) {
        ingested = res.body.match;
        const m = res.body.match;
        replayAttachRef.current.registerMatch(m);
        if (skipPostgame) {
          // An opened replay file is never a live battle, even though the server marks it unsupported_mode.
          endedLiveIdsRef.current.add(m.id);
        }
        if (!skipPostgame && !isFinishedMatch(m) && !endedLiveIdsRef.current.has(m.id)) {
          // A battle in progress: radar only. The post-game selection is left alone.
          liveMatchIdRef.current = m.id;
          setLiveMatch((cur) => mergeMatchPreferReplay(cur, m));
          setActiveMatch((cur) => (cur && cur.id === m.id ? mergeMatchPreferReplay(cur, m) : cur));
        } else {
          // Opened replay file or an already-finished battle: post-game only.
          setActiveMatch((cur) => mergeMatchPreferReplay(cur, m));
          setLiveMatch((cur) => (cur && cur.id === m.id ? null : cur));
        }
        pushLog(lang === "zh" ? "阶段一阵容已载入，正在流式补全单船与 0-10 预测评分..." : "Stage-1 roster loaded; streaming ship stats & 0-10 predictions...");
        const mRes = await apiRequest<{ matches: MatchSummaryItem[] }>("GET", "/api/v1/radar/matches?limit=25");
        if (mRes.ok) setMatchHistory(mRes.body.matches || []);
      } else {
        pushLog(`❌ ${String((res.body as any)?.detail || `HTTP ${res.status}`)}`);
      }
      return ingested;
    },
    [realm, lang, pushLog]
  );

  const startupCatchUpDoneRef = useRef(false);
  useEffect(() => {
    if (!account?.is_approved || !watcherActive || !pathStatus.valid || matchHistory.length === 0) return;
    if (startupCatchUpDoneRef.current) return;
    startupCatchUpDoneRef.current = true;
    void replayAttachRef.current.runStartupCatchUp(matchHistory);
  }, [account?.is_approved, watcherActive, pathStatus.valid, matchHistory]);

  const handleLogout = useCallback(async () => {
    bumpViewCacheSessionGen();
    clearAllViewCaches();
    void stopWowsWatcher();
    await logoutSession();
    clearCurrencyCache();
    clearAccountViewCache(account?.id);
    setCurrency("USD");
    setAccount(null);
    setActiveMatch(null);
    setLiveMatch(null);
    endedLiveIdsRef.current.clear();
    setMatchHistory([]);
    setLogs([]);
    setWatcherActive(false);
    setWsConnected(false);
    autoSwitchedPostgameMatchIdRef.current = null;
    lastFinalizeRef.current = null;
    liveMatchIdRef.current = null;
    startupCatchUpDoneRef.current = false;
    replayAttachRef.current.resetAll();
  }, [account?.id]);

  const accountIdRef = useRef<string | undefined>(account?.id);
  accountIdRef.current = account?.id;
  const latestIngestRef = useRef(ingestArena);
  latestIngestRef.current = ingestArena;
  const latestLangRef = useRef(lang);
  latestLangRef.current = lang;
  const latestLogoutRef = useRef(handleLogout);
  latestLogoutRef.current = handleLogout;
  const latestReloadRef = useRef(loadAccountAndHistory);
  latestReloadRef.current = loadAccountAndHistory;
  const activeTabRef = useRef(tab);
  activeTabRef.current = tab;
  const activeMatchRef = useRef(activeMatch);
  activeMatchRef.current = activeMatch;
  const liveMatchRef = useRef(liveMatch);
  liveMatchRef.current = liveMatch;
  /** Battles whose end was observed: late live events must not put them back on the radar. */
  const endedLiveIdsRef = useRef(new Set<string>());
  const liveMatchIdRef = useRef<string | null>(null);
  const autoSwitchedPostgameMatchIdRef = useRef<string | null>(null);
  const lastFinalizeRef = useRef<{ matchId: string; at: number } | null>(null);

  // WebSocket stream lifecycle (independent of WoWS folder changes so picking a folder never drops WS)
  useEffect(() => {
    if (!account?.is_approved) return;

    let cancelled = false;
    let stopWs: (() => void) | null = null;

    (async () => {
      const wsCleanup = await connectEventWebSocket((ev) => {
        const curLang = latestLangRef.current;
        if (ev.type === "account.revoked") {
          void latestLogoutRef.current();
          return;
        }
        if (ev.type === "account.approval_changed") {
          void latestReloadRef.current();
          return;
        }
        if (ev.type === "wg_auth.linked" || ev.type === "wg_auth.expired") {
          bumpViewCacheSessionGen();
          clearAccountViewCache(accountIdRef.current);
          setWgAuthEventSeq((n) => n + 1);
          void latestReloadRef.current();
          return;
        }
        if ((ev as { type?: string }).type === "feed.new_match") {
          removeViewCacheByPrefix(accountIdRef.current, "feed:items:");
          return;
        }
        if (ev.type === "postgame.teammate_replay_status" && ev.match_id) {
          const pendingNames: string[] = Array.isArray(ev.pending_teammate_replays)
            ? ev.pending_teammate_replays
            : [];
          const pendingCount: number =
            typeof ev.pending_teammate_count === "number"
              ? ev.pending_teammate_count
              : pendingNames.length;
          const waitUntil: number | null =
            typeof ev.teammate_wait_until === "number" ? ev.teammate_wait_until : null;
          const patchTeammates = (cur: LiveMatch | null): LiveMatch | null => {
            if (!cur || cur.id !== ev.match_id || cur.coverage?.result_source === "replay") return cur;
            return {
              ...cur,
              coverage: {
                ...cur.coverage,
                pending_teammate_replays: pendingNames,
                pending_teammate_count: pendingCount,
                teammate_wait_until: waitUntil,
              },
            };
          };
          setActiveMatch(patchTeammates);
          setLiveMatch(patchTeammates);
          updateHistories((prev) =>
            prev.map((item) =>
              item.id === ev.match_id && item.coverage?.result_source !== "replay"
                ? {
                    ...item,
                    coverage: {
                      ...item.coverage,
                      pending_teammate_replays: pendingNames,
                      pending_teammate_count: pendingCount,
                      teammate_wait_until: waitUntil,
                    },
                  }
                : item
            )
          );
          replayAttachRef.current.applyTeammateReplayStatus(
            ev.match_id,
            pendingNames,
            pendingCount,
            waitUntil
          );
          return;
        }
        if (ev.type === "radar.summary_ready") {
          if (ev.match_id && ev.account_db_id && ev.lang) {
            setSummaryReadySignal((prev) => ({
              match_id: String(ev.match_id),
              account_db_id: Number(ev.account_db_id),
              lang: String(ev.lang),
              status: String(ev.status || "ready"),
              nonce: (prev?.nonce ?? 0) + 1,
            }));
          }
          return;
        }
        if (ev.type === "radar.stage1" || ev.type === "radar.completed" || ev.type === "postgame.updated") {
          if (ev.type === "postgame.updated" && ev.match.status !== "live") {
            removeViewCacheByPrefix(accountIdRef.current, "feed:items:");
            removeViewCacheByPrefix(accountIdRef.current, "overview:");
            removeViewCacheByPrefix(accountIdRef.current, "recent:");
          }
          const prevLive =
            liveMatchRef.current && liveMatchRef.current.id === ev.match.id ? liveMatchRef.current : null;
          const prevMatchForId =
            activeMatchRef.current && activeMatchRef.current.id === ev.match.id ? activeMatchRef.current : prevLive;
          if (prevLive && isFinishedMatch(ev.match)) {
            // Results for the battle on the radar: it's over, so it moves to post-game and the radar clears.
            retireLiveMatch(mergeMatchPreferReplay(prevLive, ev.match));
          } else {
            const adoptable =
              ev.match.id === liveMatchIdRef.current &&
              !endedLiveIdsRef.current.has(ev.match.id) &&
              !isFinishedMatch(ev.match);
            setLiveMatch((cur) => {
              if (cur) return cur.id === ev.match.id ? mergeMatchPreferReplay(cur, ev.match) : cur;
              // Only the battle this client ingested as live may (re)appear on the radar.
              return adoptable ? ev.match : cur;
            });
            setActiveMatch((cur) => (cur && cur.id === ev.match.id ? mergeMatchPreferReplay(cur, ev.match) : cur));
          }
          updateHistories((prev) => projectMatchIntoHistory(prev, ev.match));
          replayAttachRef.current.registerMatch(ev.match);
          if (ev.type === "radar.completed") {
            pushLog(curLang === "zh" ? "数据获取成功，已开启后台 30 分钟战后追踪。" : "Match data ready; 30-min post-game tracker active.");
          } else if (ev.type === "postgame.updated") {
            const cov = ev.match.coverage;
            pushLog(
              curLang === "zh"
                ? `战后总结更新：${cov.exact_count}/${cov.total_humans} 精确归因 (${ev.match.status})`
                : `Post-game updated: ${cov.exact_count}/${cov.total_humans} exact (${ev.match.status})`
            );
            if (cov?.result_source === "replay") {
              replayAttachRef.current.notifySquadReplaySync(prevMatchForId, ev.match);
            } else if (ev.match.status !== "live") {
              replayAttachRef.current.notifyBattleEndedOrSummary(ev.match);
            }
            // Auto-switch from Live Radar to Post-Game once per match only when the match actually
            // finished (completed/partial or our own player resolved), never on 1 stray lagged opponent.
            // Never pull the user off the radar while a different battle is being played.
            const otherBattleLive = Boolean(liveMatchRef.current && liveMatchRef.current.id !== ev.match.id);
            const curMatch = otherBattleLive ? null : (prevLive ?? activeMatchRef.current);
            const selfResolved = (ev.match.players || []).some(
              (p: any) => p.is_self && (p.post_status === "exact" || p.post_status === "diluted")
            );
            const hasResults =
              selfResolved ||
              ev.match.status === "completed" ||
              ev.match.status === "partial";
            if (
              hasResults &&
              curMatch &&
              curMatch.id === ev.match.id &&
              activeTabRef.current === "radar" &&
              autoSwitchedPostgameMatchIdRef.current !== ev.match.id
            ) {
              autoSwitchedPostgameMatchIdRef.current = ev.match.id;
              setActiveMatch((cur) => mergeMatchPreferReplay(cur && cur.id === ev.match.id ? cur : prevLive, ev.match));
              setTab("postgame");
            }
          }
          void apiRequest<{ matches: MatchSummaryItem[] }>("GET", "/api/v1/radar/matches?limit=25").then((r) => {
            if (r.ok) setMatchHistory(r.body.matches || []);
          });
        } else if (ev.type === "radar.player_resolved") {
          const applyResolved = (cur: LiveMatch | null): LiveMatch | null => {
            if (!cur || cur.id !== ev.match_id) return cur;
            const evNickLow = ev.player.nickname.toLowerCase();
            const nextPlayers = cur.players.map((p) => {
              const samePlayer =
                p.team === ev.player.team &&
                p.nickname.toLowerCase() === evNickLow &&
                (ev.player.ship_id == null || p.ship_id === ev.player.ship_id);
              if (!samePlayer) return p;
              // Never let a late Stage-2 pre-match event overwrite already-attached replay / post-game fields.
              if (p.post_source) {
                return {
                  ...p,
                  account_id: ev.player.account_id ?? p.account_id,
                  clan_tag: ev.player.clan_tag || p.clan_tag,
                  is_guildmate: ev.player.is_guildmate || p.is_guildmate,
                  hidden_profile: p.hidden_profile || ev.player.hidden_profile,
                  last_battle_time: ev.player.last_battle_time || p.last_battle_time,
                  last_battle_days: ev.player.last_battle_days ?? p.last_battle_days,
                  account_battles: ev.player.account_battles ?? p.account_battles,
                  account_wr: ev.player.account_wr ?? p.account_wr,
                  account_pr: ev.player.account_pr ?? p.account_pr,
                  account_ship_norm_pr: ev.player.account_ship_norm_pr ?? p.account_ship_norm_pr,
                  weighted_wr: ev.player.weighted_wr ?? p.weighted_wr,
                  stats_status: ev.player.stats_status === "retrying" ? "unavailable" : ev.player.stats_status,
                  stats_retry_at: null,
                  ship_battles: ev.player.ship_battles ?? p.ship_battles,
                  ship_wr: ev.player.ship_wr ?? p.ship_wr,
                  ship_avg_damage: ev.player.ship_avg_damage ?? p.ship_avg_damage,
                  ship_pr: ev.player.ship_pr ?? p.ship_pr,
                  predicted_rating: ev.player.predicted_rating ?? p.predicted_rating,
                  predicted_tier: ev.player.predicted_tier ?? p.predicted_tier,
                  predicted_color: ev.player.predicted_color ?? p.predicted_color,
                  predicted_confidence: ev.player.predicted_confidence ?? p.predicted_confidence,
                  predicted_breakdown: ev.player.predicted_breakdown ?? p.predicted_breakdown,
                };
              }
              return ev.player;
            });
            return { ...cur, players: nextPlayers };
          };
          setLiveMatch(applyResolved);
          setActiveMatch(applyResolved);
        }
      }, setWsConnected);
      if (cancelled) {
        wsCleanup();
        return;
      }
      stopWs = wsCleanup;
    })();

    return () => {
      cancelled = true;
      stopWs?.();
    };
  }, [account?.is_approved, pushLog]);

  // Native filesystem watcher lifecycle (properly torn down via stopWowsWatcher on logout/path change)
  useEffect(() => {
    if (!account?.is_approved) return;

    let cancelled = false;
    setWatcherActive(false);
    let stopEvents: (() => void) | null = null;

    (async () => {
      const evCleanup = await listenWowsEvents(
        (arena) => {
          // New live match detected: automatically switch back to Live Radar main page
          autoSwitchedPostgameMatchIdRef.current = null;
          setTab("radar");
          void latestIngestRef.current(arena, false, false);
        },
        (_source) => {
          const cur = liveMatchRef.current;
          // Already retired (e.g. results arrived over WS in the same tick): don't overwrite with a stale copy.
          if (!cur || endedLiveIdsRef.current.has(cur.id)) return;
          if (cur.status === "unsupported_mode") {
            // No post-game for unsupported modes, but the battle is over: clear the radar.
            endedLiveIdsRef.current.add(cur.id);
            setLiveMatch((m) => (m && m.id === cur.id ? null : m));
            return;
          }
          if (isFinishedMatch(cur)) {
            retireLiveMatch(cur);
            return;
          }
          const nowMs = Date.now();
          if (
            lastFinalizeRef.current &&
            lastFinalizeRef.current.matchId === cur.id &&
            nowMs - lastFinalizeRef.current.at < 20_000
          ) {
            return;
          }
          lastFinalizeRef.current = { matchId: cur.id, at: nowMs };
          const curLang = latestLangRef.current;
          pushLog(
            curLang === "zh"
              ? "检测到对局结束，已切换至战后总结并检查战后数据..."
              : "Battle ended; switched to Post-Game and checking stats..."
          );
          // The battle is over: it leaves the radar and becomes the post-game selection.
          retireLiveMatch(cur);
          if (autoSwitchedPostgameMatchIdRef.current !== cur.id) {
            autoSwitchedPostgameMatchIdRef.current = cur.id;
            setTab("postgame");
          }
          void apiRequest("POST", `/api/v1/radar/matches/${cur.id}/finalize`);
          replayAttachRef.current.notifyBattleEndedOrSummary(cur);
        },
        (replayPath) => {
          void replayAttachRef.current.handleWatcherReplayCreated(replayPath);
        }
      );
      if (cancelled) {
        evCleanup();
        return;
      }
      stopEvents = evCleanup;

      if (pathStatus.valid && pathStatus.path) {
        try {
          const existing = await startWowsWatcher(pathStatus.path);
          if (cancelled) return;
          setWatcherActive(true);
          pushLog(
            latestLangRef.current === "zh"
              ? `正在监听录像目录: ${pathStatus.replays_dir}`
              : `Watching replays dir: ${pathStatus.replays_dir}`
          );
          if (existing) {
            await latestIngestRef.current(existing, false, false);
          }
        } catch (e: any) {
          if (cancelled) return;
          setWatcherActive(false);
          pushLog(`⚠️ Watcher: ${String(e)}`);
        }
      }
    })();

    return () => {
      cancelled = true;
      stopEvents?.();
      void stopWowsWatcher();
    };
  }, [account?.is_approved, pathStatus.valid, pathStatus.path, pathStatus.replays_dir, pushLog]);

  /** Validate a candidate folder; only a valid one replaces the active path. */
  async function handleSelectWowsPath(dir: string) {
    const zhNow = lang === "zh";
    setPathBusy(true);
    try {
      let status: WowsPathStatus;
      try {
        status = await validateWowsPath(dir);
      } catch (e: any) {
        status = { ...EMPTY_PATH_STATUS, path: dir, source: "user", error: String(e?.message ?? e) };
      }
      if (status.valid && status.path) {
        setPathStatus(status);
        setPathNotice(null);
        saveGameDir(status.path);
        if (status.detected_realm) setRealm(status.detected_realm);
        pushLog(zhNow ? `已设置游戏路径: ${status.path}` : `WoWS path set: ${status.path}`);
      } else {
        setPathNotice({ ...status, path: status.path || dir });
        const missing = (status.missing_items || []).join(", ");
        pushLog(
          zhNow
            ? `❌ 游戏目录无效: ${dir}${missing ? `（缺少 ${missing}）` : ""}`
            : `❌ Invalid WoWS folder: ${dir}${missing ? ` (missing ${missing})` : ""}`
        );
      }
    } finally {
      setPathBusy(false);
    }
  }

  async function handlePickWowsFolder() {
    let dir: string | null = null;
    try {
      dir = await pickDirectoryDialog();
    } catch (e: any) {
      pushLog(`❌ ${String(e?.message ?? e)}`);
      return;
    }
    if (dir) await handleSelectWowsPath(dir);
  }

  async function handleOpenReplay() {
    const fp = await pickReplayFileDialog();
    if (!fp) return;
    try {
      const arena = await parseReplayFile(fp);
      const match = await ingestArena(arena, false, true);
      if (match) {
        await replayAttachRef.current.attachExplicitReplayFile(fp, match);
        setTab("postgame");
      } else {
        setTab("radar");
      }
    } catch (e: any) {
      pushLog(`❌ Replay parse failed: ${String(e)}`);
    }
  }

  async function handleRefreshRadar() {
    if (lastArena) {
      await ingestArena(lastArena, true);
      return;
    }
    if (pathStatus.valid && pathStatus.path) {
      const arena = await readCurrentArena(pathStatus.path);
      if (arena) {
        await ingestArena(arena, true);
        return;
      }
    }
    pushLog(lang === "zh" ? "当前没有活跃的 tempArenaInfo.json。" : "No active tempArenaInfo.json found.");
  }

  async function handleSelectHistoryMatch(matchId: string) {
    const res = await apiRequest<{ match: LiveMatch }>("GET", `/api/v1/radar/matches/${matchId}`);
    if (res.ok && res.body?.match) {
      const loaded = res.body.match;
      setActiveMatch((cur) => mergeMatchPreferReplay(cur, loaded));
      updateHistories((prev) => projectMatchIntoHistory(prev, loaded));
      replayAttachRef.current.registerMatch(loaded);
      replayAttachRef.current.notifyMatchSelected(loaded);
    }
  }

  // Trigger a single silent scan when switching to the Post-Game tab on a match missing replay data.
  useEffect(() => {
    const cur = activeMatchRef.current;
    if (tab === "postgame" && cur && cur.status !== "live") {
      replayAttachRef.current.notifyMatchSelected(cur);
    }
  }, [tab]);

  // Results that arrive by upload or push carry no sinkings; the match detail has them. Ask once per battle.
  const sinkingsAskedRef = useRef(new Set<string>());
  useEffect(() => {
    if (!activeMatch || activeMatch.sinkings !== undefined || activeMatch.coverage?.result_source !== "replay") return;
    if (sinkingsAskedRef.current.has(activeMatch.id)) return;
    const id = activeMatch.id;
    sinkingsAskedRef.current.add(id);
    void apiRequest<{ match: LiveMatch }>("GET", `/api/v1/radar/matches/${id}`)
      .then((res) => {
        const sinkings = res.ok ? res.body?.match?.sinkings : undefined;
        if (sinkings !== undefined) setActiveMatch((cur) => (cur?.id === id ? { ...cur, sinkings } : cur));
      })
      .catch(() => sinkingsAskedRef.current.delete(id));
  }, [activeMatch]);

  async function handleTriggerPostPoll(matchId: string) {
    setPostPolling(true);
    try {
      const res = await apiRequest<{ queued?: boolean; status?: string; detail?: string }>(
        "POST",
        `/api/v1/radar/matches/${matchId}/finalize`
      );
      if (res.status === 429) {
        pushLog(lang === "zh" ? "⏳ 战后检查冷却中，请稍后再试。" : "⏳ Post-game check on cooldown; please wait a moment.");
      } else if (res.ok && res.body?.queued === false) {
        pushLog(lang === "zh" ? "ℹ️ 该对局暂无可重新检查的未解析数据。" : "ℹ️ No retryable unresolved data for this match.");
      }
      await handleSelectHistoryMatch(matchId);
    } finally {
      setPostPolling(false);
    }
  }

  async function handleChangeLang(nextLang: Lang) {
    setLang(nextLang);
    await apiRequest("PUT", "/api/v1/preferences/language", { lang: nextLang });
  }

  async function handleChangeCurrency(nextCur: CurrencyCode) {
    const seq = ++currencyReqSeqRef.current;
    setCurrency(nextCur);
    const accId = account?.id || "";
    if (accId) saveCurrencyCache(accId, nextCur, true);
    try {
      const res = await apiRequest<{ currency: CurrencyCode; updated_at: number }>(
        "PUT",
        "/api/v1/preferences/currency",
        { currency: nextCur }
      );
      if (seq === currencyReqSeqRef.current && res.ok && accId) {
        saveCurrencyCache(accId, nextCur, false);
      }
    } catch {
      /* offline: dirty flag stays true so next /auth/me syncs it */
    }
  }

  useEffect(() => {
    if (tab === "admin" && account && !account.is_admin) setTab("radar");
  }, [tab, account]);

  // AdminView refreshes the account itself before calling this.
  const handleAdminForbidden = useCallback(() => {
    pushLog(lang === "zh" ? "⚠️ 管理员权限已失效，已返回实时雷达。" : "⚠️ Admin access revoked; returned to Live Radar.");
    setTab("radar");
  }, [lang, pushLog]);

  const handleViewError = useCallback(
    (error: Error) => {
      pushLog(`💥 ${lang === "zh" ? "界面错误" : "UI error"} [${tab}]: ${error.message || String(error)}`);
    },
    [lang, pushLog, tab]
  );

  if (booting) {
    return (
      <ThemeContext.Provider value={themeCtx}>
        <div className="h-screen flex flex-col bg-[var(--bg-app)]">
          <TopDragStrip />
          <WindowControls lang={lang} />
          <div data-tauri-drag-region className="flex-1 flex flex-col items-center justify-center gap-2.5 text-[13px] text-[var(--text-muted)]">
            <Loader2 className="w-5 h-5 animate-spin text-[var(--accent)]" />
            <span className="font-medium text-[var(--text-secondary)]">水表警察</span>
          </div>
        </div>
      </ThemeContext.Provider>
    );
  }

  if (!account || !account.is_approved) {
    return (
      <ThemeContext.Provider value={themeCtx}>
        <div className="h-screen flex flex-col overflow-hidden">
          <TopDragStrip />
          <WindowControls lang={lang} />
          <UpdatePopup lang={lang} updater={updater} />
          <div className="flex-1 min-h-0 overflow-y-auto">
            <AuthScreen
              lang={lang}
              pendingAccount={account}
              onAuthenticated={loadAccountAndHistory}
              onLogout={handleLogout}
            />
          </div>
        </div>
      </ThemeContext.Provider>
    );
  }

  const zh = lang === "zh";
  const navItems: Array<{ id: ActiveTab; label: string; icon: React.ReactNode }> = [
    { id: "radar", label: zh ? "实时雷达" : "Live Radar", icon: <Radar className="w-4 h-4" /> },
    { id: "postgame", label: zh ? "战后总结" : "Post-Game", icon: <Trophy className="w-4 h-4" /> },
    { id: "recap", label: zh ? "每日复盘" : "Daily Recap", icon: <CalendarDays className="w-4 h-4" /> },
    { id: "notebook", label: zh ? "小本本" : "Notebook", icon: <NotebookPen className="w-4 h-4" /> },
    { id: "festive", label: zh ? "扫雪与船池" : "Festive & Santa", icon: <Snowflake className="w-4 h-4" /> },
    { id: "overview", label: zh ? "战绩总览" : "Overview", icon: <BarChart3 className="w-4 h-4" /> },
    { id: "ship", label: zh ? "单船查询" : "Ship Stats", icon: <Anchor className="w-4 h-4" /> },
    { id: "recent", label: zh ? "近期战绩" : "Recent", icon: <Clock className="w-4 h-4" /> },
    { id: "feed", label: zh ? "战斗记录" : "Battle Feed", icon: <History className="w-4 h-4" /> },
    { id: "rank", label: zh ? "单船排行" : "Ship Rank", icon: <Medal className="w-4 h-4" /> },
    { id: "clan", label: zh ? "军团信息" : "Clan", icon: <Users className="w-4 h-4" /> },
    { id: "roll", label: zh ? "随机抽船" : "Ship Roll", icon: <Dices className="w-4 h-4" /> },
    { id: "settings", label: zh ? "账号设置" : "Settings", icon: <Settings className="w-4 h-4" /> },
  ];
  if (account.is_admin) {
    navItems.push({ id: "admin", label: zh ? "管理后台" : "Admin", icon: <ShieldCheck className="w-4 h-4" /> });
  }
  const settingsIndex = navItems.findIndex((n) => n.id === "settings");

  return (
    <ThemeContext.Provider value={themeCtx}>
    <PlayerNotesProvider key={account.id}>
    <div className="h-screen flex flex-col overflow-hidden bg-[var(--bg-app)]">
      <TopDragStrip />
      <WindowControls lang={lang} />
      <UpdatePopup lang={lang} updater={updater} withSidebar />
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Left Navigation Rail */}
        <aside className="w-48 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-app)] flex flex-col">
          <div data-tauri-drag-region className="px-3.5 pt-4 pb-3 flex items-center gap-2 select-none">
            <Shield className="w-4 h-4 text-[var(--accent)] shrink-0 pointer-events-none" />
            <div data-tauri-drag-region className="text-[14px] font-semibold tracking-tight truncate">
              水表警察
            </div>
          </div>
          <nav className="flex-1 px-2 pb-2 space-y-0.5 overflow-y-auto">
            {navItems.map((item, i) => {
              const active = tab === item.id;
              const groupBreak = item.id === "overview" || i === settingsIndex;
              return (
                <React.Fragment key={item.id}>
                  {groupBreak && <div className="my-2 mx-2 border-t border-[var(--border-color)]" />}
                  <button
                    onClick={() => setTab(item.id)}
                    aria-current={active ? "page" : undefined}
                    className={`w-full px-2.5 py-1.5 rounded-md text-[13px] flex items-center gap-2.5 cursor-pointer transition-colors ${
                      active
                        ? "bg-[var(--bg-subtle)] text-[var(--text-primary)] font-semibold"
                        : "text-[var(--text-secondary)] font-medium hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <span className={active ? "text-[var(--accent)]" : "text-[var(--text-muted)]"}>{item.icon}</span>
                    <span>{item.label}</span>
                  </button>
                </React.Fragment>
              );
            })}
          </nav>
          <div className="p-2.5 border-t border-[var(--border-color)] space-y-2">
            <SidebarUpdateControl lang={lang} updater={updater} onOpenSettings={() => setTab("settings")} />
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="flex items-center gap-2 min-w-0">
                {account.avatar_url ? (
                  <img src={account.avatar_url} alt="" className="w-6 h-6 rounded-full border border-[var(--border-color)] shrink-0" />
                ) : (
                  <div className="w-6 h-6 rounded-full bg-[var(--bg-subtle)] border border-[var(--border-color)] text-[var(--text-secondary)] text-[11px] font-semibold flex items-center justify-center shrink-0">
                    {(account.display_name || "?").slice(0, 1).toUpperCase()}
                  </div>
                )}
                <div className="min-w-0">
                  <div className="text-[12px] font-medium truncate text-[var(--text-primary)]">{account.display_name}</div>
                  {!wsConnected && (
                    <div className="flex items-center gap-1 text-[11px] text-[var(--warning)]">
                      <WifiOff className="w-3 h-3 shrink-0" />
                      <span>{zh ? "重连中" : "Reconnecting"}</span>
                    </div>
                  )}
                </div>
              </div>
              <ModeIconButton lang={lang} />
            </div>
          </div>
        </aside>

        {/* Active View Content */}
        <main className="flex-1 min-w-0 h-full overflow-hidden">
          <ErrorBoundary
            lang={lang}
            resetKey={tab}
            onError={handleViewError}
            onNavigateHome={tab !== "radar" ? () => setTab("radar") : undefined}
          >
          {tab === "radar" && (
            <LiveRadarView
              lang={lang}
              match={liveMatch}
              pathStatus={pathStatus}
              pathNotice={pathNotice}
              watcherActive={watcherActive}
              pathBusy={pathBusy}
              onPickWowsFolder={handlePickWowsFolder}
              onSelectWowsPath={handleSelectWowsPath}
              onDismissPathNotice={() => setPathNotice(null)}
              realm={realm}
              logs={logs}
              busy={radarBusy}
              onChangeRealm={setRealm}
              onRefresh={handleRefreshRadar}
              onOpenReplay={handleOpenReplay}
              live={live}
              mini={liveEnabled && isTauriRuntime() ? mini : undefined}
            />
          )}
          {tab === "postgame" && (
            <PostGameView
              lang={lang}
              match={activeMatch}
              history={matchHistory}
              archive={historyArchive}
              onSelectMatch={handleSelectHistoryMatch}
              onTriggerPoll={handleTriggerPostPoll}
              polling={postPolling}
              replayScanStates={replayAttach.scanStates}
              concludedNoReplayIds={replayAttach.concludedUnavailableIds}
              onScanReplay={(m) => void replayAttach.triggerManualScan(m)}
              onPickReplayFile={(m) => void replayAttach.pickReplayFileForMatch(m)}
              onCancelAutoScan={replayAttach.cancelAutoScan}
              onOpenSettings={() => setTab("settings")}
              summaryReadySignal={summaryReadySignal}
              isAdmin={account.is_admin}
              onRegenerateFromReplay={
                isTauriRuntime() ? (m) => void replayAttach.regenerateFromReplay(m) : undefined
              }
              replayRegenStates={replayAttach.regenStates}
            />
          )}
          {tab === "recap" && (
            <RecapView
              key={account.id}
              lang={lang}
              place={recapPlace}
              onChangePlace={setRecapPlace}
              onOpenMatch={(id) => {
                setTab("postgame");
                void handleSelectHistoryMatch(id);
              }}
            />
          )}
          {tab === "notebook" && <NotebookView lang={lang} />}
          {tab === "festive" && (
            <div className="chrome-safe-t h-full overflow-y-auto p-5">
              <FestiveView
                lang={lang}
                currency={currency}
                onChangeCurrency={(c) => void handleChangeCurrency(c)}
                defaultRealm={realm}
                bindings={bindings}
                wgAuthEventSeq={wgAuthEventSeq}
                accountId={account.id}
                onRefreshAccount={loadAccountAndHistory}
              />
            </div>
          )}
          {(tab === "overview" ||
            tab === "ship" ||
            tab === "recent" ||
            tab === "feed" ||
            tab === "rank" ||
            tab === "clan" ||
            tab === "roll") && <ParityViews lang={lang} tab={tab} defaultRealm={realm} accountId={account.id} />}
          {tab === "settings" && (
            <SettingsView
              lang={lang}
              currency={currency}
              updater={updater}
              account={account}
              bindings={bindings}
              pathStatus={pathStatus}
              pathNotice={pathNotice}
              watcherActive={watcherActive}
              pathBusy={pathBusy}
              onPickWowsFolder={handlePickWowsFolder}
              onDismissPathNotice={() => setPathNotice(null)}
              onChangeLang={handleChangeLang}
              onChangeCurrency={handleChangeCurrency}
              onSelectWowsPath={handleSelectWowsPath}
              onRefreshAccount={loadAccountAndHistory}
              onLogout={handleLogout}
              wgAuthEventSeq={wgAuthEventSeq}
              autoScanReplay={autoScanReplay}
              onChangeAutoScanReplay={handleChangeAutoScanReplay}
              liveBattle={liveEnabled}
              onChangeLiveBattle={isTauriRuntime() ? handleChangeLive : undefined}
            />
          )}
          {tab === "admin" && account.is_admin && (
            <AdminView
              key={account.id}
              lang={lang}
              account={account}
              onRefreshAccount={loadAccountAndHistory}
              onForbidden={handleAdminForbidden}
              onLog={pushLog}
            />
          )}
          </ErrorBoundary>
        </main>
      </div>
    </div>
    </PlayerNotesProvider>
    </ThemeContext.Provider>
  );
};
