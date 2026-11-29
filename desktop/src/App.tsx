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
  Settings,
  Shield,
  Wifi,
  WifiOff,
} from "lucide-react";
import { AuthScreen } from "./components/AuthScreen";
import { LiveRadarView } from "./components/LiveRadarView";
import { ParityViews, type ParityTab } from "./components/ParityViews";
import { PostGameView } from "./components/PostGameView";
import { SettingsView } from "./components/SettingsView";
import { UpdateBanner } from "./components/UpdateBanner";
import { ModeToggle, ThemeDots } from "./components/ThemeSwitcher";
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
import {
  apiRequest,
  connectEventWebSocket,
  detectWowsPath,
  listenWowsEvents,
  logoutSession,
  parseReplayFile,
  pickReplayFileDialog,
  readCurrentArena,
  restoreSession,
  startWowsWatcher,
  validateWowsPath,
} from "./lib/bridge";
import type {
  AppAccount,
  AuthMeResponse,
  Lang,
  LiveMatch,
  LogEntry,
  MatchSummaryItem,
  ParsedArenaInfo,
  Realm,
  WowsBinding,
  WowsPathStatus,
} from "./types";

type ActiveTab = "radar" | "postgame" | ParityTab | "settings";

function nowClock(): string {
  const d = new Date();
  return d.toISOString().slice(0, 19).replace("T", " ");
}

export const App: React.FC = () => {
  const [booting, setBooting] = useState(true);
  const [account, setAccount] = useState<AppAccount | null>(null);
  const [bindings, setBindings] = useState<WowsBinding[]>([]);
  const [lang, setLang] = useState<Lang>("zh");
  const [themePrefs, setThemePrefs] = useState<ThemePrefs>(() => loadThemePrefs());
  const [tab, setTab] = useState<ActiveTab>("radar");
  const [realm, setRealm] = useState<Realm>("na");

  const [pathStatus, setPathStatus] = useState<WowsPathStatus>({
    path: null,
    valid: false,
    replays_dir: null,
    replays_enabled: null,
    detected_realm: null,
    source: "init",
  });

  const [activeMatch, setActiveMatch] = useState<LiveMatch | null>(null);
  const [matchHistory, setMatchHistory] = useState<MatchSummaryItem[]>([]);
  const [lastArena, setLastArena] = useState<ParsedArenaInfo | null>(null);
  const [radarBusy, setRadarBusy] = useState(false);
  const [postPolling, setPostPolling] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [logs, setLogs] = useState<LogEntry[]>([]);

  const pushLog = useCallback((message: string) => {
    setLogs((prev) => [{ time: nowClock(), message }, ...prev].slice(0, 80));
  }, []);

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
      setAccount(null);
      return;
    }
    setAccount(me.body.account);
    setBindings(me.body.bindings || []);
    if (me.body.language === "zh" || me.body.language === "en") {
      setLang(me.body.language);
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
        const detected = await detectWowsPath();
        if (mounted) {
          setPathStatus(detected);
          if (detected.detected_realm) setRealm(detected.detected_realm);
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
    async (arena: ParsedArenaInfo, forceRefresh = false, skipPostgame = false) => {
      setLastArena(arena);
      setRadarBusy(true);
      pushLog(
        lang === "zh"
          ? `正在从服务器获取对局数据 (${arena.map_display_name || arena.map_name}, ${arena.vehicles.length}人)...`
          : `Fetching match stats from server (${arena.map_display_name || arena.map_name}, ${arena.vehicles.length} players)...`
      );
      const res = await apiRequest<{ match: LiveMatch }>("POST", "/api/v1/radar/ingest", {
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
      });
      setRadarBusy(false);
      if (res.ok && res.body?.match) {
        setActiveMatch(res.body.match);
        pushLog(lang === "zh" ? "阶段一阵容已载入，正在流式补全单船与 0-10 预测评分..." : "Stage-1 roster loaded; streaming ship stats & 0-10 predictions...");
        const mRes = await apiRequest<{ matches: MatchSummaryItem[] }>("GET", "/api/v1/radar/matches?limit=25");
        if (mRes.ok) setMatchHistory(mRes.body.matches || []);
      } else {
        pushLog(`❌ ${String((res.body as any)?.detail || `HTTP ${res.status}`)}`);
      }
    },
    [realm, lang, pushLog]
  );

  const handleLogout = useCallback(async () => {
    await logoutSession();
    setAccount(null);
    setActiveMatch(null);
    setMatchHistory([]);
  }, []);

  const latestIngestRef = useRef(ingestArena);
  latestIngestRef.current = ingestArena;
  const latestLangRef = useRef(lang);
  latestLangRef.current = lang;
  const latestLogoutRef = useRef(handleLogout);
  latestLogoutRef.current = handleLogout;

  // Start filesystem watcher + WebSocket stream once authenticated & approved
  useEffect(() => {
    if (!account?.is_approved) return;

    let cancelled = false;
    let stopWs: (() => void) | null = null;
    let stopEvents: (() => void) | null = null;

    (async () => {
      const wsCleanup = await connectEventWebSocket((ev) => {
        const curLang = latestLangRef.current;
        if (ev.type === "account.revoked") {
          void latestLogoutRef.current();
          return;
        }
        if (ev.type === "radar.stage1" || ev.type === "radar.completed" || ev.type === "postgame.updated") {
          setActiveMatch((cur) => (!cur || cur.id === ev.match.id ? ev.match : cur));
          if (ev.type === "radar.completed") {
            pushLog(curLang === "zh" ? "数据获取成功，已开启后台 30 分钟战后追踪。" : "Match data ready; 30-min post-game tracker active.");
          } else if (ev.type === "postgame.updated") {
            const cov = ev.match.coverage;
            pushLog(
              curLang === "zh"
                ? `战后总结更新：${cov.exact_count}/${cov.total_humans} 精确归因 (${ev.match.status})`
                : `Post-game updated: ${cov.exact_count}/${cov.total_humans} exact (${ev.match.status})`
            );
          }
          void apiRequest<{ matches: MatchSummaryItem[] }>("GET", "/api/v1/radar/matches?limit=25").then((r) => {
            if (r.ok) setMatchHistory(r.body.matches || []);
          });
        } else if (ev.type === "radar.player_resolved") {
          setActiveMatch((cur) => {
            if (!cur || cur.id !== ev.match_id) return cur;
            const nextPlayers = cur.players.map((p) =>
              p.team === ev.player.team && p.nickname === ev.player.nickname ? ev.player : p
            );
            return { ...cur, players: nextPlayers };
          });
        }
      }, setWsConnected);
      if (cancelled) {
        wsCleanup();
        return;
      }
      stopWs = wsCleanup;

      const evCleanup = await listenWowsEvents(
        (arena) => void latestIngestRef.current(arena, false, false),
        (_replayPath) => {
          const curLang = latestLangRef.current;
          pushLog(curLang === "zh" ? "检测到新 Replay 文件生成，触发战后检查..." : "New .wowsreplay detected; checking post-game...");
          setActiveMatch((cur) => {
            if (cur) {
              void apiRequest("POST", `/api/v1/radar/matches/${cur.id}/finalize`);
            }
            return cur;
          });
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
          pushLog(
            latestLangRef.current === "zh"
              ? `正在监听录像目录: ${pathStatus.replays_dir}`
              : `Watching replays dir: ${pathStatus.replays_dir}`
          );
          if (existing) {
            await latestIngestRef.current(existing, false, false);
          }
        } catch (e: any) {
          pushLog(`⚠️ Watcher: ${String(e)}`);
        }
      }
    })();

    return () => {
      cancelled = true;
      stopWs?.();
      stopEvents?.();
    };
  }, [account?.is_approved, pathStatus.valid, pathStatus.path, pathStatus.replays_dir, pushLog]);

  async function handleSelectWowsPath(dir: string) {
    const status = await validateWowsPath(dir);
    setPathStatus(status);
    if (status.detected_realm) setRealm(status.detected_realm);
    if (status.valid && status.path) {
      pushLog(lang === "zh" ? `已设置游戏路径: ${status.path}` : `WoWS path set: ${status.path}`);
    }
  }

  async function handleOpenReplay() {
    const fp = await pickReplayFileDialog();
    if (!fp) return;
    try {
      const arena = await parseReplayFile(fp);
      await ingestArena(arena, false, true);
      setTab("radar");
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
      setActiveMatch(res.body.match);
    }
  }

  async function handleTriggerPostPoll(matchId: string) {
    setPostPolling(true);
    await apiRequest("POST", `/api/v1/radar/matches/${matchId}/finalize`);
    await handleSelectHistoryMatch(matchId);
    setPostPolling(false);
  }

  async function handleChangeLang(nextLang: Lang) {
    setLang(nextLang);
    await apiRequest("PUT", "/api/v1/preferences/language", { lang: nextLang });
  }

  if (booting) {
    return (
      <ThemeContext.Provider value={themeCtx}>
        <div className="h-screen flex flex-col">
          <div className="top-stripe shrink-0" />
          <div className="flex-1 flex flex-col items-center justify-center gap-3 text-sm text-[var(--text-muted)]">
            <div className="relative w-12 h-12 rounded-full border border-[var(--border-color)] bg-[var(--bg-surface)] overflow-hidden">
              <div
                className="absolute inset-0 radar-sweep"
                style={{ background: "conic-gradient(from 0deg, transparent 0 75%, var(--accent-soft) 85%, var(--accent) 100%)" }}
              />
              <Shield className="absolute inset-0 m-auto w-5 h-5 text-[var(--accent-text)]" />
            </div>
            <span className="font-semibold tracking-wide">水表警察 · Loading…</span>
          </div>
        </div>
      </ThemeContext.Provider>
    );
  }

  if (!account || !account.is_approved) {
    return (
      <ThemeContext.Provider value={themeCtx}>
        <div className="h-screen flex flex-col overflow-hidden">
          <UpdateBanner lang={lang} updater={updater} />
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
    { id: "overview", label: zh ? "战绩总览" : "Overview", icon: <BarChart3 className="w-4 h-4" /> },
    { id: "ship", label: zh ? "单船查询" : "Ship Stats", icon: <Anchor className="w-4 h-4" /> },
    { id: "recent", label: zh ? "近期战绩" : "Recent", icon: <Clock className="w-4 h-4" /> },
    { id: "feed", label: zh ? "战斗记录" : "Battle Feed", icon: <History className="w-4 h-4" /> },
    { id: "rank", label: zh ? "单船排行" : "Ship Rank", icon: <Medal className="w-4 h-4" /> },
    { id: "clan", label: zh ? "军团信息" : "Clan", icon: <Users className="w-4 h-4" /> },
    { id: "roll", label: zh ? "随机抽船" : "Ship Roll", icon: <Dices className="w-4 h-4" /> },
    { id: "settings", label: zh ? "账号设置" : "Settings", icon: <Settings className="w-4 h-4" /> },
  ];

  return (
    <ThemeContext.Provider value={themeCtx}>
    <div className="h-screen flex flex-col overflow-hidden bg-[var(--bg-app)]">
      <div className="top-stripe shrink-0" />
      <UpdateBanner lang={lang} updater={updater} />
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Left Navigation Rail */}
        <aside className="w-48 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)] flex flex-col">
          <div className="px-3.5 py-3.5 flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center shadow-sm shrink-0">
              <Shield className="w-4.5 h-4.5" />
            </div>
            <div className="min-w-0">
              <div className="text-[13px] font-extrabold tracking-tight truncate">水表警察</div>
              <div className="text-[10px] text-[var(--text-muted)] truncate">WoWS Stats Police</div>
            </div>
          </div>
          <nav className="flex-1 px-2 pb-2 space-y-0.5 overflow-y-auto">
            {navItems.map((item, i) => {
              const active = tab === item.id;
              const groupBreak = i === 2 || i === navItems.length - 1;
              return (
                <React.Fragment key={item.id}>
                  {groupBreak && <div className="my-2 mx-2 border-t border-[var(--border-color)]" />}
                  <button
                    onClick={() => setTab(item.id)}
                    aria-current={active ? "page" : undefined}
                    className={`relative w-full px-3 py-2 rounded-lg text-xs font-semibold flex items-center gap-2.5 cursor-pointer transition-colors ${
                      active
                        ? "bg-[var(--accent-soft)] text-[var(--accent-text)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {active && <span className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full bg-[var(--accent)]" />}
                    {item.icon}
                    <span>{item.label}</span>
                  </button>
                </React.Fragment>
              );
            })}
          </nav>
          <div className="p-3 border-t border-[var(--border-color)] space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <ThemeDots lang={lang} />
              <ModeToggle lang={lang} compact />
            </div>
            <div className="flex items-center gap-2 min-w-0">
              {account.avatar_url ? (
                <img src={account.avatar_url} alt="" className="w-7 h-7 rounded-full border border-[var(--border-color)] shrink-0" />
              ) : (
                <div className="w-7 h-7 rounded-full bg-[var(--accent-soft)] text-[var(--accent-text)] text-xs font-bold flex items-center justify-center shrink-0">
                  {(account.display_name || "?").slice(0, 1).toUpperCase()}
                </div>
              )}
              <div className="min-w-0">
                <div className="text-[11px] font-semibold truncate">{account.display_name}</div>
                <div className="flex items-center gap-1 text-[10px] text-[var(--text-muted)]">
                  {wsConnected ? (
                    <>
                      <span className="relative flex w-1.5 h-1.5">
                        <span className="absolute inset-0 rounded-full bg-[var(--success)] opacity-60 animate-ping" />
                        <span className="relative w-1.5 h-1.5 rounded-full bg-[var(--success)]" />
                      </span>
                      <Wifi className="w-3 h-3 text-[var(--success)]" /> {zh ? "实时同步在线" : "Live Sync Online"}
                    </>
                  ) : (
                    <>
                      <WifiOff className="w-3 h-3 text-[var(--warning)]" /> {zh ? "重连中..." : "Reconnecting..."}
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>
        </aside>

        {/* Active View Content */}
        <main className="flex-1 min-w-0 h-full overflow-hidden">
          {tab === "radar" && (
            <LiveRadarView
              lang={lang}
              match={activeMatch}
              pathStatus={pathStatus}
              realm={realm}
              logs={logs}
              busy={radarBusy}
              onChangeRealm={setRealm}
              onRefresh={handleRefreshRadar}
              onOpenReplay={handleOpenReplay}
              onOpenSettings={() => setTab("settings")}
              onOpenPostGame={() => setTab("postgame")}
            />
          )}
          {tab === "postgame" && (
            <PostGameView
              lang={lang}
              match={activeMatch}
              history={matchHistory}
              onSelectMatch={handleSelectHistoryMatch}
              onTriggerPoll={handleTriggerPostPoll}
              polling={postPolling}
            />
          )}
          {(tab === "overview" ||
            tab === "ship" ||
            tab === "recent" ||
            tab === "feed" ||
            tab === "rank" ||
            tab === "clan" ||
            tab === "roll") && <ParityViews lang={lang} tab={tab} defaultRealm={realm} />}
          {tab === "settings" && (
            <SettingsView
              lang={lang}
              updater={updater}
              account={account}
              bindings={bindings}
              pathStatus={pathStatus}
              onChangeLang={handleChangeLang}
              onSelectWowsPath={handleSelectWowsPath}
              onRefreshAccount={loadAccountAndHistory}
              onLogout={handleLogout}
            />
          )}
        </main>
      </div>
    </div>
    </ThemeContext.Provider>
  );
};
