import React, { useCallback, useEffect, useRef, useState } from "react";
import { domToBlob } from "modern-screenshot";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Compass,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Ship,
  Snowflake,
} from "lucide-react";
import { apiRequest } from "../../lib/bridge";
import {
  bumpViewCacheSessionGen,
  clearAccountViewCache,
  getViewCacheSessionGen,
  isViewCacheStale,
  readViewCache,
  removeViewCache,
  serverSecondsToMs,
  VIEW_CACHE_REFRESH_MS,
  writeViewCache,
} from "../../lib/viewCache";
import type { CurrencyCode, Lang, Realm, WowsBinding } from "../../types";
import type {
  FestiveSnapshotResponse,
  PersistedFestiveState,
  WgAuthorizationItem,
} from "../../types/festive";
import { PlanAndSimulateTab, type PlanSimMode } from "./PlanAndSimulateTab";
import { SantaPoolTab } from "./SantaPoolTab";
import { SnowflakesTab } from "./SnowflakesTab";
import { WgAuthModal } from "./WgAuthModal";

type FestiveSubTab = "snowflakes" | "pool" | "planner";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  onChangeCurrency: (c: CurrencyCode) => void;
  defaultRealm: Realm;
  bindings: WowsBinding[];
  wgAuthEventSeq: number;
  accountId?: string;
  onRefreshAccount?: () => Promise<void>;
}

const WG_AUTH_CACHE_KEY = "festive:wg-auth";
const DEFAULT_SNAPSHOT_CACHE_KEY = "festive:snapshot:default";

function snapshotCacheKey(realm?: Realm, aid?: number): string {
  return realm && aid ? `festive:snapshot:${realm}:${aid}` : DEFAULT_SNAPSHOT_CACHE_KEY;
}

const DEFAULT_PERSISTED_STATE: PersistedFestiveState = {
  clanCoalPct: 10,
  clanSteelPct: 10,
  whatIfOwnedIds: [],
  wishlistIds: [],
  paymentPath: "real_money",
  birthdayMode: "none",
  birthdayTopupDubs: 75000,
  startingDubValuation: "standard",
  goal: "max_ships",
  cashBudgetMajor: "200",
  boxCounts: {
    santas_ultra_gift: 20,
    santas_mega_gift: 0,
    santas_gift: 0,
  },
  reinvestDoubloons: false,
  planReinvestDoubloons: true,
  pityCounters: {
    santas_ultra_gift: 0,
    santas_mega_gift: 0,
    santas_gift: 0,
    golden_gift: 0,
  },
  walletManual: {
    doubloonsOverride: null,
    coal: 0,
    steel: 0,
    creditsOverride: null,
    freeXpOverride: null,
    researchPoints: 0,
    communityTokens: 0,
    hasResourceCoupon25: true,
    hasDoubloonCoupon25: true,
  },
  guardrails: {
    allowSteelScrub: false,
    allowSteelToCoal: false,
    steelReserveGoal: 0,
    includeTechTreeRebuy: false,
    includeRbReset: false,
    rbDoubleBonus: true,
    researchedUnboughtT10: 0,
  },
  customPricesMinor: {},
};

function storageKeyFor(realm: string, accountId: number, seasonId: string): string {
  return `wsp.festive.v2.${seasonId}.${realm}.${accountId}`;
}

function loadPersistedState(key: string): PersistedFestiveState {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return DEFAULT_PERSISTED_STATE;
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_PERSISTED_STATE,
      ...parsed,
      boxCounts: { ...DEFAULT_PERSISTED_STATE.boxCounts, ...(parsed.boxCounts || {}) },
      pityCounters: { ...DEFAULT_PERSISTED_STATE.pityCounters, ...(parsed.pityCounters || {}) },
      walletManual: { ...DEFAULT_PERSISTED_STATE.walletManual, ...(parsed.walletManual || {}) },
      guardrails: { ...DEFAULT_PERSISTED_STATE.guardrails, ...(parsed.guardrails || {}) },
      customPricesMinor: parsed.customPricesMinor || {},
    };
  } catch {
    return DEFAULT_PERSISTED_STATE;
  }
}

export const FestiveView: React.FC<Props> = ({
  lang,
  currency,
  onChangeCurrency,
  defaultRealm,
  bindings,
  wgAuthEventSeq,
  accountId,
  onRefreshAccount,
}) => {
  const zh = lang === "zh";
  const initialHydrateRef = useRef<{
    snap: FestiveSnapshotResponse | null;
    auths: WgAuthorizationItem[];
    persistedKey: string | null;
  } | null>(null);
  if (initialHydrateRef.current === null) {
    const snap = readViewCache<FestiveSnapshotResponse>(accountId, DEFAULT_SNAPSHOT_CACHE_KEY)?.data ?? null;
    const auths = readViewCache<WgAuthorizationItem[]>(accountId, WG_AUTH_CACHE_KEY)?.data ?? [];
    const persistedKey = snap
      ? storageKeyFor(snap.target.realm, snap.target.account_id, snap.season.season_id)
      : null;
    initialHydrateRef.current = { snap, auths, persistedKey };
  }

  const [subTab, setSubTab] = useState<FestiveSubTab>("snowflakes");
  const [planSimMode, setPlanSimMode] = useState<PlanSimMode>("plan");
  const [snapshot, setSnapshot] = useState<FestiveSnapshotResponse | null>(() => initialHydrateRef.current!.snap);
  const [authorizations, setAuthorizations] = useState<WgAuthorizationItem[]>(() => initialHydrateRef.current!.auths);
  const [loading, setLoading] = useState(() => !initialHydrateRef.current!.snap);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshWarning, setRefreshWarning] = useState<string | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  const [state, setState] = useState<PersistedFestiveState>(() =>
    initialHydrateRef.current!.persistedKey
      ? loadPersistedState(initialHydrateRef.current!.persistedKey)
      : DEFAULT_PERSISTED_STATE
  );
  const activeKeyRef = useRef<string | null>(initialHydrateRef.current.persistedKey);
  const snapshotRef = useRef<FestiveSnapshotResponse | null>(snapshot);
  snapshotRef.current = snapshot;
  const captureRef = useRef<HTMLDivElement | null>(null);
  const reqIdRef = useRef(0);
  const prevWgAuthSeqRef = useRef(wgAuthEventSeq);
  const followUpTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (followUpTimerRef.current !== null) {
        clearTimeout(followUpTimerRef.current);
        followUpTimerRef.current = null;
      }
    };
  }, []);

  const applySnapshot = useCallback(
    (s: FestiveSnapshotResponse, isDefaultTarget: boolean, expectedSessionGen?: number) => {
      setSnapshot(s);
      // When the server marks a snapshot stale (e.g. expired WG token, and NOT an active SWR refresh),
      // use savedAt instead of the old fetched_at so tab switches don't trigger perpetual revalidation loops.
      const fetchedMs =
        s.target?.stale && !s.target?.refreshing
          ? undefined
          : serverSecondsToMs(s.target?.fetched_at);
      writeViewCache(
        accountId,
        snapshotCacheKey(s.target.realm, s.target.account_id),
        s,
        fetchedMs,
        expectedSessionGen
      );
      if (isDefaultTarget) {
        writeViewCache(accountId, DEFAULT_SNAPSHOT_CACHE_KEY, s, fetchedMs, expectedSessionGen);
      }
      const key = storageKeyFor(s.target.realm, s.target.account_id, s.season.season_id);
      if (activeKeyRef.current !== key) {
        activeKeyRef.current = key;
        setState(loadPersistedState(key));
      }
    },
    [accountId]
  );

  const loadData = useCallback(
    async (
      forceRefresh = false,
      targetRealm?: Realm,
      targetAid?: number,
      options?: { bypassLocalCache?: boolean; silentBackground?: boolean; isFollowUp?: boolean }
    ) => {
      if (followUpTimerRef.current !== null) {
        clearTimeout(followUpTimerRef.current);
        followUpTimerRef.current = null;
      }
      const isDefaultTarget = !targetRealm || !targetAid;
      const cacheKey = snapshotCacheKey(targetRealm, targetAid);
      const cachedSnap = readViewCache<FestiveSnapshotResponse>(accountId, cacheKey);
      const cachedAuth = readViewCache<WgAuthorizationItem[]>(accountId, WG_AUTH_CACHE_KEY);

      let servedFromCache = false;
      if (!forceRefresh && !options?.bypassLocalCache && cachedSnap) {
        servedFromCache = true;
        setSnapshot(cachedSnap.data);
        setError(null);
        const key = storageKeyFor(
          cachedSnap.data.target.realm,
          cachedSnap.data.target.account_id,
          cachedSnap.data.season.season_id
        );
        if (activeKeyRef.current !== key) {
          activeKeyRef.current = key;
          setState(loadPersistedState(key));
        }
        if (cachedAuth) {
          setAuthorizations(cachedAuth.data);
        }
        const snapStale = isViewCacheStale(cachedSnap);
        const authStale = isViewCacheStale(cachedAuth);
        if (!snapStale && !authStale) {
          setLoading(false);
          setRefreshing(false);
          return;
        }
      }

      const isBackground = Boolean(options?.silentBackground || servedFromCache);
      const reqId = ++reqIdRef.current;
      const sessionGen = getViewCacheSessionGen();
      if (isBackground || snapshotRef.current) {
        setLoading(false);
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      if (!isBackground) {
        setError(null);
        setRefreshWarning(null);
      }

      try {
        const qs = new URLSearchParams();
        // Only send `refresh=true` on explicit user Sync Port clicks so automatic SWR never
        // consumes the 60s manual port refresh cooldown (server performs its own SWR when >=5m old).
        if (forceRefresh) qs.set("refresh", "true");
        if (targetRealm && targetAid) {
          qs.set("realm", targetRealm);
          qs.set("account_id", String(targetAid));
        }
        const [snapRes, authRes] = await Promise.all([
          apiRequest<FestiveSnapshotResponse>("GET", `/api/v1/festive/snapshot${qs.toString() ? `?${qs}` : ""}`),
          apiRequest<{ enabled: boolean; accounts: WgAuthorizationItem[] }>("GET", "/api/v1/wg-auth/accounts"),
        ]);
        if (reqId !== reqIdRef.current || sessionGen !== getViewCacheSessionGen()) return;

        if (authRes.ok && authRes.body?.accounts) {
          setAuthorizations(authRes.body.accounts);
          writeViewCache(accountId, WG_AUTH_CACHE_KEY, authRes.body.accounts, undefined, sessionGen);
        }
        if (!snapRes.ok) {
          const detail = (snapRes.body as any)?.detail || `Error ${snapRes.status}`;
          if (snapRes.status === 401 || snapRes.status === 403) {
            removeViewCache(accountId, cacheKey);
            if (isDefaultTarget) removeViewCache(accountId, DEFAULT_SNAPSHOT_CACHE_KEY);
            setSnapshot(null);
            setError(String(detail));
            return;
          }
          if (isBackground && snapRes.status === 429) {
            // Silent background revalidation hit rate limit: keep cached snapshot quietly.
            return;
          }
          if (snapshotRef.current && (snapRes.status === 429 || forceRefresh || isBackground)) {
            setRefreshWarning(
              detail === "port_refresh_cooldown"
                ? zh
                  ? "港口同步冷却中（每 60 秒 1 次），已保留当前快照。"
                  : "Port refresh cooldown (1 per 60s); keeping current snapshot."
                : String(detail)
            );
          } else {
            setError(String(detail));
            setSnapshot(null);
          }
        } else {
          setError(null);
          setRefreshWarning(null);
          applySnapshot(snapRes.body, isDefaultTarget, sessionGen);
          // If the server served an older (>=5m) active snapshot while kicking off server-side
          // background SWR, schedule one short non-refresh follow-up poll to pick up the fresh copy.
          const respFetchedMs = serverSecondsToMs(snapRes.body?.target?.fetched_at);
          const shouldFollowUp =
            !forceRefresh &&
            !options?.isFollowUp &&
            (Boolean(snapRes.body?.target?.refreshing) ||
              (!snapRes.body?.target?.stale &&
                respFetchedMs !== undefined &&
                Date.now() - respFetchedMs >= VIEW_CACHE_REFRESH_MS));
          if (shouldFollowUp) {
            followUpTimerRef.current = setTimeout(() => {
              followUpTimerRef.current = null;
              if (sessionGen !== getViewCacheSessionGen()) return;
              void loadData(false, targetRealm, targetAid, {
                bypassLocalCache: true,
                silentBackground: true,
                isFollowUp: true,
              });
            }, 2500);
          }
        }
      } catch (e: any) {
        if (reqId !== reqIdRef.current || sessionGen !== getViewCacheSessionGen()) return;
        const msg = e?.message || String(e);
        if (snapshotRef.current) {
          if (!isBackground) setRefreshWarning(msg);
        } else {
          setError(msg);
        }
      } finally {
        if (reqId === reqIdRef.current && sessionGen === getViewCacheSessionGen()) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [accountId, applySnapshot, zh]
  );

  useEffect(() => {
    const authSeqChanged = prevWgAuthSeqRef.current !== wgAuthEventSeq;
    prevWgAuthSeqRef.current = wgAuthEventSeq;
    void loadData(false, undefined, undefined, { bypassLocalCache: authSeqChanged });
  }, [loadData, wgAuthEventSeq]);

  const updateState = useCallback((patch: Partial<PersistedFestiveState>) => {
    setState((prev) => {
      const next = { ...prev, ...patch };
      if (activeKeyRef.current) {
        try {
          window.localStorage.setItem(activeKeyRef.current, JSON.stringify(next));
        } catch {
          /* ignore storage quota errors */
        }
      }
      return next;
    });
  }, []);

  async function handleExportPng() {
    if (!captureRef.current || !snapshot || exporting) return;
    setExporting(true);
    try {
      const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg-app").trim() || "#0f172a";
      const blob = await domToBlob(captureRef.current, {
        scale: 2,
        backgroundColor: bg,
        fetch: {
          placeholderImage: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        },
      });
      if (!blob) throw new Error("empty_blob");
      let copied = false;
      if (navigator.clipboard && "ClipboardItem" in window) {
        try {
          await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
          copied = true;
        } catch {
          copied = false;
        }
      }
      if (copied) {
        setExportNotice(zh ? "已复制高清图片到剪贴板" : "Copied PNG to clipboard");
      } else {
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `festive_${subTab}_${snapshot.target.nickname}.png`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
        setExportNotice(zh ? "已下载高清 PNG 图片" : "Downloaded PNG image");
      }
      setTimeout(() => setExportNotice(null), 2500);
    } catch {
      setExportNotice(zh ? "导出失败" : "Export failed");
      setTimeout(() => setExportNotice(null), 2500);
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Shared Header */}
      <div className="card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center shrink-0">
              <Snowflake className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="font-bold text-base truncate">
                {snapshot ? (zh ? snapshot.season.title_zh : snapshot.season.title_en) : zh ? "扫雪与圣诞船池" : "Festive Snowflakes & Santa Pool"}
              </div>
              {snapshot && (
                <div className="text-xs text-[var(--text-muted)] tnum truncate">
                  {snapshot.target.clan_tag ? `[${snapshot.target.clan_tag}] ` : ""}
                  {snapshot.target.nickname} · {snapshot.target.realm.toUpperCase()} · AID {snapshot.target.account_id}
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {bindings.length > 1 && snapshot && (
              <select
                aria-label={zh ? "切换游戏账号" : "Switch WoWS account"}
                value={`${snapshot.target.realm}:${snapshot.target.account_id}`}
                onChange={(e) => {
                  const [r, aid] = e.target.value.split(":");
                  void loadData(false, r as Realm, Number(aid));
                }}
                className="field text-xs py-1"
              >
                {bindings.map((b) => (
                  <option key={b.id} value={`${b.realm}:${b.account_id}`}>
                    {b.nickname} ({b.realm.toUpperCase()})
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              onClick={() => setAuthModalOpen(true)}
              className={`btn text-xs flex items-center gap-1.5 ${
                snapshot?.target.mode === "authorized" && !snapshot.target.stale
                  ? "text-[var(--friendly)]"
                  : !snapshot && loading
                    ? "text-[var(--text-muted)]"
                    : "text-[var(--warning)]"
              }`}
            >
              {snapshot?.target.mode === "authorized" ? (
                <CheckCircle2 className="w-3.5 h-3.5" />
              ) : !snapshot && loading ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <ShieldCheck className="w-3.5 h-3.5" />
              )}
              {!snapshot && loading
                ? zh
                  ? "读取港口授权..."
                  : "Loading Port Auth..."
                : snapshot?.target.mode === "authorized"
                  ? snapshot.target.stale
                    ? snapshot.target.auth_status === "active" || snapshot.target.auth_status === "expiring"
                      ? zh
                        ? "缓存快照 · 上游暂不可用"
                        : "Cached · WG Unavailable"
                      : zh
                        ? "缓存快照 · 需重新授权"
                        : "Stale Snapshot · Re-Auth"
                    : zh
                      ? "已授权港口 · 永久保活"
                      : "Port Verified · Keep-Alive"
                  : zh
                    ? "未授权估算 · 点击授权港口"
                    : "Estimate Mode · Authorize Port"}
            </button>

            <button
              type="button"
              disabled={loading || refreshing}
              onClick={() =>
                void loadData(true, snapshot?.target.realm, snapshot?.target.account_id)
              }
              className="btn text-xs flex items-center gap-1"
              title={zh ? "同步最新港口数据" : "Sync Port"}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading || refreshing ? "animate-spin" : ""}`} />
              {zh ? "同步港口" : "Sync Port"}
            </button>

            <button
              type="button"
              disabled={!snapshot || loading || exporting}
              onClick={() => void handleExportPng()}
              className="btn text-xs flex items-center gap-1"
            >
              <Camera className="w-3.5 h-3.5" />
              {exportNotice || (zh ? "复制图片" : "Copy PNG")}
            </button>
          </div>
        </div>

        {/* 3-Tab Switcher */}
        <div className="segmented w-full grid grid-cols-3 text-xs">
          <button type="button" aria-pressed={subTab === "snowflakes"} onClick={() => setSubTab("snowflakes")} className={subTab === "snowflakes" ? "active" : ""}>
            <Snowflake className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "圣诞扫雪" : "Snowflakes"}
          </button>
          <button type="button" aria-pressed={subTab === "pool"} onClick={() => setSubTab("pool")} className={subTab === "pool" ? "active" : ""}>
            <Ship className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "圣诞船池" : "Ship Pool"}
            {snapshot && (
              <span className="ml-1 opacity-75 tnum">
                ({snapshot.santa_pool.owned_ships}/{snapshot.santa_pool.total_ships})
              </span>
            )}
          </button>
          <button type="button" aria-pressed={subTab === "planner"} onClick={() => setSubTab("planner")} className={subTab === "planner" ? "active" : ""}>
            <Compass className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "规划与模拟" : "Plan & Simulate"}
          </button>
        </div>
      </div>

      {/* Edge-State Banners */}
      {snapshot?.target.mode === "approximate" && (
        <div className="alert alert-warning text-xs flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-[var(--warning)] shrink-0" />
            <span>
              {snapshot.target.hidden_profile
                ? zh
                  ? "该账号隐藏了公开战绩；点击右侧授权本人 Wargaming 账号即可读取完整隐藏港口！"
                  : "Public stats are hidden for this profile. Authorize your Wargaming account to read your exact private port."
                : zh
                  ? "当前为公开战绩估算模式（缺少 0 场港口船且包含已售船只；达布隆需手动输入）。"
                  : "Unauthenticated Estimate Mode (missing 0-battle port ships and may include sold ships; Doubloons must be entered manually)."}
            </span>
          </div>
          <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-[11px] py-1 px-2.5">
            {zh ? "立即授权精确港口" : "Authorize Exact Port"}
          </button>
        </div>
      )}

      {snapshot?.target.stale && (() => {
        const authActive =
          snapshot.target.auth_status === "active" || snapshot.target.auth_status === "expiring";
        return (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
            <span>
              {authActive
                ? zh
                  ? "当前展示为上次缓存的加密港口快照（WG 上游暂时不可用），稍后点击同步港口即可刷新。"
                  : "Showing preserved encrypted port snapshot (WG API temporarily unreachable). Click Sync Port shortly to retry."
                : zh
                  ? "当前展示为上次缓存的加密港口快照（WG 授权已失效或为只读来源），重新授权即可恢复实时同步。"
                  : "Showing preserved encrypted port snapshot (WG auth expired or read-only). Re-authorize to resume live sync."}
            </span>
            {authActive ? (
              <button
                type="button"
                disabled={loading || refreshing}
                onClick={() => void loadData(true, snapshot.target.realm, snapshot.target.account_id)}
                className="btn btn-primary text-[11px] py-1 px-2.5"
              >
                {zh ? "重试同步" : "Retry Sync"}
              </button>
            ) : (
              <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-[11px] py-1 px-2.5">
                {zh ? "重新授权" : "Re-authorize"}
              </button>
            )}
          </div>
        );
      })()}

      {refreshWarning && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-xs flex items-center justify-between gap-2">
          <span>{refreshWarning}</span>
          <button type="button" onClick={() => setRefreshWarning(null)} className="btn text-[11px] py-0.5 px-2">
            {zh ? "关闭" : "Dismiss"}
          </button>
        </div>
      )}

      {/* Body */}
      <div ref={captureRef}>
        {loading && !snapshot ? (
          <div className="card p-10 flex items-center justify-center gap-2 text-xs text-[var(--text-muted)]">
            <Loader2 className="w-4 h-4 animate-spin" />
            {zh ? "正在加载港口与圣诞船池..." : "Loading port & Santa ship pool..."}
          </div>
        ) : error && !snapshot ? (
          <div className="card p-8 text-center space-y-3 text-xs">
            <div className="text-[var(--danger)] font-semibold">{error}</div>
            <p className="text-[var(--text-muted)]">
              {error === "no_bound_wows_account"
                ? zh
                  ? "请先在「账号设置」绑定战舰世界角色，或直接点击上方「授权港口」。"
                  : "Bind a WoWS account in Settings or click Authorize Port above."
                : zh
                  ? "请稍后重试。"
                  : "Please try again."}
            </p>
            <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-xs">
              {zh ? "直接授权 Wargaming 账号" : "Authorize Wargaming Account"}
            </button>
          </div>
        ) : (
          snapshot && (
            <>
              {subTab === "snowflakes" && (
                <SnowflakesTab
                  lang={lang}
                  snapshot={snapshot}
                  clanCoalPct={state.clanCoalPct}
                  clanSteelPct={state.clanSteelPct}
                  onChangeClanCoal={(p) => updateState({ clanCoalPct: p })}
                  onChangeClanSteel={(p) => updateState({ clanSteelPct: p })}
                  onSendTokensToSimulator={(megas, gifts) => {
                    updateState({
                      boxCounts: {
                        ...state.boxCounts,
                        santas_mega_gift: megas,
                        santas_gift: gifts,
                      },
                    });
                    setPlanSimMode("sim");
                    setSubTab("planner");
                  }}
                />
              )}
              {subTab === "pool" && (
                <SantaPoolTab
                  lang={lang}
                  snapshot={snapshot}
                  goldenPity={state.pityCounters.golden_gift ?? 0}
                  whatIfOwnedIds={state.whatIfOwnedIds}
                  wishlistIds={state.wishlistIds}
                  onToggleWhatIf={(sid) => {
                    const exists = state.whatIfOwnedIds.includes(sid);
                    updateState({
                      whatIfOwnedIds: exists
                        ? state.whatIfOwnedIds.filter((x) => x !== sid)
                        : [...state.whatIfOwnedIds, sid],
                    });
                  }}
                  onToggleWishlist={(sid) => {
                    const exists = state.wishlistIds.includes(sid);
                    updateState({
                      wishlistIds: exists
                        ? state.wishlistIds.filter((x) => x !== sid)
                        : [...state.wishlistIds, sid],
                    });
                  }}
                  onResetWhatIf={() => updateState({ whatIfOwnedIds: [] })}
                  onClearWishlist={() => updateState({ wishlistIds: [] })}
                />
              )}
              {subTab === "planner" && (
                <PlanAndSimulateTab
                  lang={lang}
                  currency={currency}
                  onChangeCurrency={onChangeCurrency}
                  snapshot={snapshot}
                  state={state}
                  onUpdateState={updateState}
                  mode={planSimMode}
                  onChangeMode={setPlanSimMode}
                  onApplyScrubbedToWhatIf={(ids) => {
                    const merged = Array.from(new Set([...state.whatIfOwnedIds, ...ids]));
                    updateState({ whatIfOwnedIds: merged });
                    setSubTab("pool");
                  }}
                />
              )}
            </>
          )
        )}
      </div>

      <WgAuthModal
        open={authModalOpen}
        lang={lang}
        defaultRealm={snapshot?.target.realm || defaultRealm}
        authorizations={authorizations}
        onClose={() => setAuthModalOpen(false)}
        onAuthorized={async () => {
          bumpViewCacheSessionGen();
          clearAccountViewCache(accountId);
          if (onRefreshAccount) await onRefreshAccount();
          await loadData(false, undefined, undefined, { bypassLocalCache: true });
        }}
        onSyncPort={async (r, aid) => {
          await loadData(true, r, aid);
          setAuthModalOpen(false);
        }}
      />
    </div>
  );
};
