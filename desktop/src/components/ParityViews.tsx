import React, { useEffect, useRef, useState } from "react";
import {
  Search,
  Dices,
  Plus,
  Trash2,
  Trophy,
  Users,
  History,
  Anchor,
  BarChart3,
  Clock,
  Medal,
  Loader2,
  Inbox,
  CalendarDays,
  Hash,
  AlertCircle,
  HelpCircle,
  ShieldCheck,
  RefreshCw,
} from "lucide-react";
import { apiRequest } from "../lib/bridge";
import {
  getViewCacheSessionGen,
  isViewCacheStale,
  readViewCache,
  removeViewCache,
  removeViewCacheByPrefix,
  serverSecondsToMs,
  writeViewCache,
} from "../lib/viewCache";
import { formatCompactNumber, formatTier, prColor, winRateColor } from "../lib/radarMath";
import { SignalQualityBadge, describeExpectedSource, usePrFocus } from "./SignalQualityBadge";
import {
  RECENT_MAX_DAYS,
  RECENT_MIN_DAYS,
  RECENT_PRESET_DAYS,
  buildRecentParams,
  clampRecentDays,
  describeRecentRange,
  todayIsoDate,
  validateRecentRange,
  type RecentRange,
} from "../lib/recentRange";
import type { Lang, Realm } from "../types";

export type ParityTab = "overview" | "ship" | "recent" | "feed" | "rank" | "clan" | "roll";

interface Props {
  lang: Lang;
  tab: ParityTab;
  defaultRealm: Realm;
  accountId?: string;
}

interface FeedCachePayload {
  items: any[];
  nextCursor: number | null;
}

type RecentMode = RecentRange["mode"];

/** Payloads are tagged with the tab that requested them so a tab switch can never render a foreign JSON shape. */
interface TabData {
  tab: ParityTab;
  payload: any;
}

interface TabError {
  tab: ParityTab;
  message: string;
}

const DASH = "—";

/** Locale-formatted number, or an em dash for missing / non-numeric values. */
export function fmtNum(v: unknown, digits?: number): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return DASH;
  return digits === undefined
    ? v.toLocaleString()
    : v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmt(v: unknown): string {
  if (v === null || v === undefined || v === "") return DASH;
  return String(v);
}

function pct(v: unknown): string {
  return v === null || v === undefined || v === "" ? DASH : `${v}%`;
}

function detailMessage(body: any, status: number): string {
  const d = body?.detail;
  if (typeof d === "string" && d) return d;
  if (Array.isArray(d)) {
    const first = d[0];
    if (first && typeof first.msg === "string") return first.msg;
  }
  if (d && typeof d === "object") {
    try {
      return JSON.stringify(d);
    } catch {
      /* fall through */
    }
  }
  return `Error ${status}`;
}

const RANGE_ERROR_TEXT: Record<string, { zh: string; en: string }> = {
  invalid_days: { zh: `请输入 ${RECENT_MIN_DAYS}–${RECENT_MAX_DAYS} 之间的天数`, en: `Enter a day count between ${RECENT_MIN_DAYS} and ${RECENT_MAX_DAYS}` },
  invalid_date: { zh: "请选择有效的起始日期", en: "Pick a valid start date" },
  future_date: { zh: "起始日期不能晚于今天", en: "Start date can't be in the future" },
  too_old: { zh: `起始日期最多只能追溯 ${RECENT_MAX_DAYS} 天`, en: `Start date can be at most ${RECENT_MAX_DAYS} days ago` },
};

const PR_ANCHORS: Array<[number, number]> = [
  [0, 0.5],
  [400, 1.5],
  [750, 3.0],
  [1100, 5.0],
  [1350, 6.0],
  [1550, 7.0],
  [1750, 8.0],
  [2100, 9.0],
  [2450, 9.6],
  [3000, 10.0],
];

const WR_ANCHORS: Array<[number, number]> = [
  [35, 0.5],
  [43, 2.0],
  [47, 3.0],
  [49, 5.0],
  [52, 6.0],
  [54, 7.0],
  [56, 8.0],
  [60, 9.0],
  [65, 9.7],
  [72, 10.0],
];

function interpAnchors(x: number, anchors: Array<[number, number]>): number {
  if (x <= anchors[0][0]) return anchors[0][1];
  if (x >= anchors[anchors.length - 1][0]) return anchors[anchors.length - 1][1];
  for (let i = 0; i < anchors.length - 1; i++) {
    const [x0, y0] = anchors[i];
    const [x1, y1] = anchors[i + 1];
    if (x >= x0 && x <= x1) {
      return y0 + ((x - x0) / Math.max(1e-9, x1 - x0)) * (y1 - y0);
    }
  }
  return anchors[anchors.length - 1][1];
}

/** Resolve 0-10 Impact Rating from explicit backend field or calibrated PR+WR fallback. */
function resolveImpactRating(
  explicitRating: unknown,
  primaryPr: unknown,
  winRate?: unknown
): number | null {
  if (typeof explicitRating === "number" && Number.isFinite(explicitRating)) {
    return Math.max(0, Math.min(10, explicitRating));
  }
  if (typeof primaryPr === "number" && Number.isFinite(primaryPr) && primaryPr > 0) {
    const rPr = interpAnchors(primaryPr, PR_ANCHORS);
    if (typeof winRate === "number" && Number.isFinite(winRate) && winRate > 0) {
      return Math.round((0.7 * rPr + 0.3 * interpAnchors(winRate, WR_ANCHORS)) * 100) / 100;
    }
    return Math.round(rPr * 100) / 100;
  }
  return null;
}

function ratingTierColor(score: number | null | undefined, explicitColor?: string | null): string {
  if (explicitColor) return explicitColor;
  if (score === null || score === undefined || !Number.isFinite(score)) return "#64748b";
  if (score >= 9.5) return "#8b0dc5";
  if (score >= 8.5) return "#b832e6";
  if (score >= 7.5) return "#00a699";
  if (score >= 6.5) return "#2b7a0b";
  if (score >= 5.5) return "#42a800";
  if (score >= 4.5) return "#d48b00";
  if (score >= 3.0) return "#ea580c";
  return "#dc2626";
}

const SHIP_CLASS_DISPLAY: Record<string, { zh: string; en: string; dot: string }> = {
  Battleship: { zh: "战列舰 (BB)", en: "Battleship (BB)", dot: "#dc2626" },
  Cruiser: { zh: "巡洋舰 (CA/CL)", en: "Cruiser (CA/CL)", dot: "#d97706" },
  Destroyer: { zh: "驱逐舰 (DD)", en: "Destroyer (DD)", dot: "#059669" },
  AirCarrier: { zh: "航空母舰 (CV)", en: "Aircraft Carrier (CV)", dot: "#7c3aed" },
  Submarine: { zh: "潜艇 (SS)", en: "Submarine (SS)", dot: "#0284c7" },
};

function PrProvenanceBar({
  provenance,
  expectedSource,
  replayImpact,
  lang,
}: {
  provenance?: any;
  expectedSource?: string | null;
  replayImpact?: any;
  lang: Lang;
}) {
  const zh = lang === "zh";
  const [explainerOpen, setExplainerOpen] = useState(false);

  const exactCnt = typeof provenance?.exact_ships === "number" ? provenance.exact_ships : null;
  const totalCnt = typeof provenance?.total_ships === "number" ? provenance.total_ships : null;
  const fallbackCnt = typeof provenance?.fallback_ships === "number" ? provenance.fallback_ships : 0;
  const isFallback =
    Boolean(provenance?.is_fallback) ||
    fallbackCnt > 0 ||
    Boolean(expectedSource && expectedSource !== "wows_numbers_exact");

  const provLabel =
    exactCnt !== null && totalCnt !== null && totalCnt > 0
      ? zh
        ? `WoWS Numbers · ${exactCnt}/${totalCnt} 船精确`
        : `WoWS Numbers · ${exactCnt}/${totalCnt} exact`
      : expectedSource
        ? describeExpectedSource(expectedSource, isFallback, lang, true)
        : "WoWS Numbers";

  return (
    <div className="space-y-2 pt-3 border-t border-[var(--border-color)] text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-secondary)] tnum"
            title={
              provenance?.fetched_at
                ? `${zh ? "期望表同步时间" : "Expected table synced"}: ${provenance.fetched_at}`
                : undefined
            }
          >
            <ShieldCheck className="w-3 h-3 text-[var(--success)] shrink-0" />
            {provLabel}
          </span>

          {isFallback && (
            <SignalQualityBadge
              signalTier="estimated_fallback"
              expectedSource={expectedSource}
              expectedFallback
              lang={lang}
              compact
            />
          )}

          {replayImpact && typeof replayImpact.impact_pr === "number" && replayImpact.impact_pr > 0 && (
            <span
              className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-bold border tnum"
              style={{
                color: replayImpact.impact_color || prColor(replayImpact.impact_pr),
                borderColor: `color-mix(in srgb, ${replayImpact.impact_color || prColor(replayImpact.impact_pr)} 35%, transparent)`,
                background: `color-mix(in srgb, ${replayImpact.impact_color || prColor(replayImpact.impact_pr)} 10%, transparent)`,
              }}
              title={
                zh
                  ? `录像追踪融合贡献 PR（录像 ${replayImpact.replay_battles ?? 0} 场 · API ${replayImpact.api_battles ?? 0} 场）`
                  : `Tracked Replay Impact PR (${replayImpact.replay_battles ?? 0} replay · ${replayImpact.api_battles ?? 0} API battles)`
              }
              data-testid="replay-impact-chip"
            >
              <span>🎯 {zh ? "生涯贡献PR" : "Replay Impact PR"}</span>
              <span>{Math.round(replayImpact.impact_pr).toLocaleString()}</span>
              {typeof replayImpact.impact_rating === "number" && (
                <span className="opacity-85">({replayImpact.impact_rating.toFixed(1)}/10)</span>
              )}
              {replayImpact.provisional && (
                <span className="text-[9.5px] font-semibold opacity-75">
                  {zh ? "暂定" : "Prov."}
                </span>
              )}
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={() => setExplainerOpen((v) => !v)}
          aria-expanded={explainerOpen}
          data-testid="why-prs-differ-btn"
          className="inline-flex items-center gap-1 text-[11px] font-semibold text-[var(--accent-text)] hover:underline cursor-pointer"
        >
          <HelpCircle className="w-3.5 h-3.5 shrink-0" />
          {zh ? "为什么不同网站 PR 不同？" : "Why PRs Differ?"}
        </button>
      </div>

      {explainerOpen && (
        <div
          className="rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-color)] p-3.5 space-y-2 text-[11.5px] leading-relaxed text-[var(--text-secondary)] animate-in"
          data-testid="why-prs-differ-popover"
        >
          <div className="font-bold text-[var(--text-primary)]">
            {zh ? "水表口径说明：经典 PR vs 均权 PR vs 贡献 PR / 0–10 实战评分" : "Metric Guide: Classic PR vs Ship-Norm PR vs Impact PR & 0–10 Rating"}
          </div>
          <ul className="list-disc pl-4 space-y-1">
            <li>
              <b className="text-[var(--text-primary)]">{zh ? "经典 PR (WN)" : "Classic PR (WN)"}</b>:{" "}
              {zh
                ? "严格对齐 WoWS Numbers 官方公式（总伤害/总击杀/总胜场之和除以各船期望之和）。高场均战列/超战权重天然更大，单局胜负约有 ±650 PR 波动。"
                : "Matches the WoWS Numbers aggregate formula (summed damage/kills/wins over summed ship expectations). High-damage BB/superships carry heavier implicit weight, and single-battle W/L swings ~650 PR."}
            </li>
            <li>
              <b className="text-[var(--text-primary)]">{zh ? "均权 PR (Ship-Norm)" : "Ship-Norm PR"}</b>:{" "}
              {zh
                ? "先计算每艘船各自的独立 PR，再按场次加权平均，消除主玩驱逐与主玩战列之间的场均量纲偏差。"
                : "Averages each ship's standalone PR weighted strictly by battle count, removing cross-class raw-damage volume bias."}
            </li>
            <li>
              <b className="text-[var(--text-primary)]">{zh ? "贡献 PR & 0–10 评分 (Impact)" : "Impact PR & 0–10 Rating"}</b>:{" "}
              {zh
                ? "融入点亮、潜在承伤、防空，以及录像精算下的对局去胜裸经验（反映打驱逐等高血量占比贡献）与占点防御，且完全免疫高账经验加成。"
                : "Incorporates spotting, tanking/survival, AA, and (on replays) win-stripped Base XP (% target HP damage) + caps/defense, remaining 100% Premium-invariant."}
            </li>
            <li>
              <b className="text-[var(--text-primary)]">{zh ? "跨站细微差异" : "Cross-Site Differences"}</b>:{" "}
              {zh
                ? "Yuyuko、Tomato.gg、Kokomi 等平台同步 WoWS Numbers 期望表的时间窗口及新船缺失基准回退策略不同，通常会产生 15–80 分差异。"
                : "Yuyuko, Tomato.gg, and Kokomi snapshot expected tables on different schedules and handle brand-new ships differently, causing normal 15–80 PR variance."}
            </li>
          </ul>
        </div>
      )}
    </div>
  );
}

export const ParityViews: React.FC<Props> = ({ lang, tab, defaultRealm, accountId }) => {
  const zh = lang === "zh";
  const [prFocus] = usePrFocus();
  const [realm, setRealmState] = useState<Realm>(defaultRealm);
  const realmTouchedRef = useRef(false);
  const [nickname, setNickname] = useState("");
  const [shipQuery, setShipQuery] = useState("");
  const [days, setDays] = useState(7);
  const [recentMode, setRecentMode] = useState<RecentMode>("preset");
  const [customDaysInput, setCustomDaysInput] = useState("45");
  const [sinceDate, setSinceDate] = useState("");
  const [clanTag, setClanTag] = useState("");
  const [rollTier, setRollTier] = useState<string>("");
  const [rollType, setRollType] = useState<string>("");

  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [tabError, setTabError] = useState<TabError | null>(null);
  const [tabData, setTabData] = useState<TabData | null>(() => {
    if (tab === "overview") {
      const hit = readViewCache<any>(accountId, `overview:${lang}:bound`);
      return hit ? { tab: "overview", payload: hit.data } : null;
    }
    if (tab === "recent") {
      const hit = readViewCache<any>(accountId, `recent:${lang}:bound:preset:7`);
      return hit ? { tab: "recent", payload: hit.data } : null;
    }
    return null;
  });
  const data = tabData?.tab === tab ? tabData.payload : null;
  const error = tabError?.tab === tab ? tabError.message : null;

  // Feed + Follows state (hydrated synchronously from persistent cache)
  const [follows, setFollows] = useState<any[]>(() => readViewCache<any[]>(accountId, "feed:follows")?.data ?? []);
  const [feedItems, setFeedItems] = useState<any[]>(
    () => readViewCache<FeedCachePayload>(accountId, `feed:items:${lang}`)?.data?.items ?? []
  );
  const [nextCursor, setNextCursor] = useState<number | null>(
    () => readViewCache<FeedCachePayload>(accountId, `feed:items:${lang}`)?.data?.nextCursor ?? null
  );
  const [followInput, setFollowInput] = useState("");

  /**
   * Monotonic request id. Bumped on tab change, on every new fetch and on unmount;
   * a response only lands if its id is still the latest.
   */
  const reqIdRef = useRef(0);
  const activeTabRef = useRef<ParityTab>(tab);
  activeTabRef.current = tab;
  const mountedRef = useRef(true);

  function setRealm(r: Realm) {
    realmTouchedRef.current = true;
    setRealmState(r);
  }

  // Follow the app-level realm (bound account / detected client) until the user picks one here.
  useEffect(() => {
    if (!realmTouchedRef.current) setRealmState(defaultRealm);
  }, [defaultRealm]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      reqIdRef.current += 1;
    };
  }, []);

  useEffect(() => {
    reqIdRef.current += 1;
    setLoading(false);
    setRefreshing(false);
    setTabError(null);
    if (tab === "overview") {
      void fetchOverview(false);
    } else if (tab === "recent") {
      void fetchRecent(currentRecentRange(), false);
    } else if (tab === "feed") {
      void loadFeedAndFollows(undefined, false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, lang, accountId]);

  /** Runs one guarded request for `forTab`; stale completions are dropped and `loading` can't get stuck. */
  async function runGuarded(
    forTab: ParityTab,
    work: (isCurrent: () => boolean) => Promise<void>,
    options?: { background?: boolean }
  ) {
    const id = ++reqIdRef.current;
    const isCurrent = () => reqIdRef.current === id;
    const bg = Boolean(options?.background);
    if (bg) {
      setLoading(false);
      setRefreshing(true);
    } else {
      setLoading(true);
      setTabError(null);
    }
    try {
      await work(isCurrent);
    } catch (e: any) {
      if (isCurrent() && !bg) setTabError({ tab: forTab, message: String(e?.message ?? e) });
    } finally {
      if (isCurrent()) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }

  async function fetchInto(
    forTab: ParityTab,
    path: string,
    cacheOpts?: {
      cacheKey?: string;
      forceRefresh?: boolean;
      supportsServerRefresh?: boolean;
    }
  ) {
    const cacheKey = cacheOpts?.cacheKey;
    const forceRefresh = Boolean(cacheOpts?.forceRefresh);
    const cached = cacheKey ? readViewCache<any>(accountId, cacheKey) : null;

    if (cached && !forceRefresh) {
      setTabData({ tab: forTab, payload: cached.data });
      setTabError(null);
      if (!isViewCacheStale(cached)) {
        reqIdRef.current += 1;
        setLoading(false);
        setRefreshing(false);
        return;
      }
    } else if (cached && forceRefresh) {
      // Keep showing cached data while explicit refresh runs
      setTabData({ tab: forTab, payload: cached.data });
    }

    const background = Boolean(cached && !forceRefresh);
    let requestPath = path;
    if (cacheOpts?.supportsServerRefresh && (forceRefresh || background)) {
      requestPath += (requestPath.includes("?") ? "&" : "?") + "refresh=true";
    }
    const sessionGen = getViewCacheSessionGen();

    await runGuarded(
      forTab,
      async (isCurrent) => {
        const res = await apiRequest("GET", requestPath);
        if (!isCurrent() || sessionGen !== getViewCacheSessionGen()) return;
        if (res.ok) {
          const payload = res.body ?? null;
          setTabData({ tab: forTab, payload });
          setTabError(null);
          if (cacheKey && payload !== null) {
            writeViewCache(accountId, cacheKey, payload, serverSecondsToMs(payload?.cached_at), sessionGen);
          }
        } else if (res.status === 401 || res.status === 403) {
          // Lost access or profile became hidden: evict stored & displayed cache immediately.
          if (cacheKey) removeViewCache(accountId, cacheKey);
          setTabData(null);
          setTabError({ tab: forTab, message: detailMessage(res.body, res.status) });
        } else if (background && res.status === 429) {
          // Background SWR hit rate limit: keep cached data quietly.
        } else if (!background) {
          setTabError({ tab: forTab, message: detailMessage(res.body, res.status) });
        }
      },
      { background }
    );
  }

  function targetParams(qs: URLSearchParams) {
    if (nickname.trim()) {
      qs.set("realm", realm);
      qs.set("nickname", nickname.trim());
    }
  }

  function targetCacheKey(): string {
    const nick = nickname.trim().toLowerCase();
    return nick ? `${realm}:${nick}` : "bound";
  }

  async function fetchOverview(forceRefresh = false) {
    const qs = new URLSearchParams({ lang });
    targetParams(qs);
    await fetchInto("overview", `/api/v1/stats/overview?${qs.toString()}`, {
      cacheKey: `overview:${lang}:${targetCacheKey()}`,
      forceRefresh,
      supportsServerRefresh: true,
    });
  }

  async function fetchShip(forceRefresh = false) {
    if (!shipQuery.trim()) return;
    const qs = new URLSearchParams({ ship_query: shipQuery.trim(), lang });
    targetParams(qs);
    await fetchInto("ship", `/api/v1/stats/ship?${qs.toString()}`, {
      cacheKey: `ship:${lang}:${targetCacheKey()}:${shipQuery.trim().toLowerCase()}`,
      forceRefresh,
      supportsServerRefresh: true,
    });
  }

  function currentRecentRange(): RecentRange {
    if (recentMode === "custom_date") return { mode: "custom_date", sinceDate };
    if (recentMode === "custom_days") return { mode: "custom_days", days: Number(customDaysInput) };
    return { mode: "preset", days };
  }

  function recentRangeCacheKey(range: RecentRange): string {
    if (range.mode === "custom_date") return `since:${range.sinceDate}`;
    if (range.mode === "custom_days") return `days:${range.days}`;
    return `preset:${range.days}`;
  }

  async function fetchRecent(range: RecentRange = currentRecentRange(), forceRefresh = false) {
    const invalid = validateRecentRange(range);
    if (invalid) {
      reqIdRef.current += 1;
      setLoading(false);
      setRefreshing(false);
      const t = RANGE_ERROR_TEXT[invalid];
      setTabError({ tab: "recent", message: zh ? t.zh : t.en });
      return;
    }
    const qs = new URLSearchParams({ ...buildRecentParams(range), lang });
    targetParams(qs);
    await fetchInto("recent", `/api/v1/stats/recent?${qs.toString()}`, {
      cacheKey: `recent:${lang}:${targetCacheKey()}:${recentRangeCacheKey(range)}`,
      forceRefresh,
      supportsServerRefresh: true,
    });
  }

  async function fetchRank(forceRefresh = false) {
    if (!shipQuery.trim()) return;
    const qs = new URLSearchParams({ realm, ship_query: shipQuery.trim(), lang });
    await fetchInto("rank", `/api/v1/stats/ship-rank?${qs.toString()}`, {
      cacheKey: `rank:${lang}:${realm}:${shipQuery.trim().toLowerCase()}`,
      forceRefresh,
    });
  }

  async function fetchClan(forceRefresh = false) {
    if (!clanTag.trim()) return;
    const qs = new URLSearchParams({ realm, tag: clanTag.trim() });
    await fetchInto("clan", `/api/v1/stats/clan?${qs.toString()}`, {
      cacheKey: `clan:${realm}:${clanTag.trim().toUpperCase()}`,
      forceRefresh,
    });
  }

  async function doRoll() {
    const qs = new URLSearchParams({ lang });
    if (rollTier) qs.set("tier", rollTier);
    if (rollType) qs.set("ship_type", rollType);
    await fetchInto("roll", `/api/v1/ships/roll?${qs.toString()}`);
  }

  async function loadFeedAndFollows(cursor?: number, forceRefresh = false) {
    const feedCacheKey = `feed:items:${lang}`;
    const cachedFollows = !cursor ? readViewCache<any[]>(accountId, "feed:follows") : null;
    const cachedFeed = !cursor ? readViewCache<FeedCachePayload>(accountId, feedCacheKey) : null;

    if (!cursor && !forceRefresh && cachedFeed) {
      if (cachedFollows) setFollows(cachedFollows.data);
      setFeedItems(cachedFeed.data.items);
      setNextCursor(cachedFeed.data.nextCursor);
      setTabError(null);
      if (!isViewCacheStale(cachedFeed) && !isViewCacheStale(cachedFollows)) {
        reqIdRef.current += 1;
        setLoading(false);
        setRefreshing(false);
        return;
      }
    }

    const background = Boolean(!cursor && !forceRefresh && cachedFeed);
    const sessionGen = getViewCacheSessionGen();
    await runGuarded(
      "feed",
      async (isCurrent) => {
        const fRes = await apiRequest<any>("GET", "/api/v1/follows");
        if (!isCurrent() || sessionGen !== getViewCacheSessionGen()) return;
        if (fRes.ok) {
          const nextFollows = Array.isArray(fRes.body?.follows) ? fRes.body.follows : [];
          setFollows(nextFollows);
          writeViewCache(accountId, "feed:follows", nextFollows, undefined, sessionGen);
        }
        const qs = new URLSearchParams({ lang, limit: "15" });
        if (cursor) qs.set("before_group_id", String(cursor));
        const feedRes = await apiRequest<any>("GET", `/api/v1/feed?${qs.toString()}`);
        if (!isCurrent() || sessionGen !== getViewCacheSessionGen()) return;
        if (feedRes.ok) {
          const items = Array.isArray(feedRes.body?.items) ? feedRes.body.items : [];
          const nextCur = feedRes.body?.next_cursor ?? null;
          setFeedItems((prev) => (cursor ? [...prev, ...items] : items));
          setNextCursor(nextCur);
          if (!cursor) {
            writeViewCache<FeedCachePayload>(
              accountId,
              feedCacheKey,
              { items, nextCursor: nextCur },
              undefined,
              sessionGen
            );
          }
        } else if (feedRes.status === 401 || feedRes.status === 403) {
          removeViewCache(accountId, feedCacheKey);
          setFeedItems([]);
          setTabError({ tab: "feed", message: detailMessage(feedRes.body, feedRes.status) });
        } else if (!background) {
          setTabError({ tab: "feed", message: detailMessage(feedRes.body, feedRes.status) });
        }
      },
      { background }
    );
  }

  async function handleAddFollow() {
    if (!followInput.trim()) return;
    let added = false;
    await runGuarded("feed", async (isCurrent) => {
      const res = await apiRequest("POST", "/api/v1/follows", { realm, nickname: followInput.trim() });
      if (!isCurrent()) return;
      if (res.ok) {
        setFollowInput("");
        added = true;
      } else {
        setTabError({ tab: "feed", message: detailMessage(res.body, res.status) });
      }
    });
    if (added) await loadFeedAndFollows(undefined, true);
  }

  async function handleRemoveFollow(r: string, aid: number) {
    removeViewCache(accountId, "feed:follows");
    removeViewCacheByPrefix(accountId, "feed:items:");
    try {
      await apiRequest("DELETE", `/api/v1/follows/${r}/${aid}`);
    } catch {
      /* the reload below surfaces any persistent failure */
    }
    if (mountedRef.current && activeTabRef.current === "feed") {
      await loadFeedAndFollows(undefined, true);
    }
  }

  function pickPreset(d: number) {
    setRecentMode("preset");
    setDays(d);
    void fetchRecent({ mode: "preset", days: d }, false);
  }

  const TAB_META: Record<ParityTab, { icon: React.ReactNode; title: string; hint: string }> = {
    overview: {
      icon: <BarChart3 className="w-4 h-4" />,
      title: zh ? "战绩总览" : "Overview",
      hint: zh ? "输入昵称查询任意玩家，留空则查询已绑定账号。" : "Look up any player, or leave empty for your bound account.",
    },
    ship: {
      icon: <Anchor className="w-4 h-4" />,
      title: zh ? "单船查询" : "Ship Stats",
      hint: zh ? "输入战舰名称（中英文均可）查看单船战绩。" : "Enter a ship name (EN or 中文) to see per-ship stats.",
    },
    recent: {
      icon: <Clock className="w-4 h-4" />,
      title: zh ? "近期战绩" : "Recent",
      hint: zh ? "选择时间范围查看近期表现。" : "Pick a time window to see recent performance.",
    },
    feed: {
      icon: <History className="w-4 h-4" />,
      title: zh ? "战斗记录" : "Battle Feed",
      hint: zh ? "已绑定账号与关注玩家的最新战报。" : "Latest battles from bound accounts and follows.",
    },
    rank: {
      icon: <Medal className="w-4 h-4" />,
      title: zh ? "单船排行" : "Ship Rank",
      hint: zh ? "输入战舰名称查看该船排行榜。" : "Enter a ship name to see its leaderboard.",
    },
    clan: {
      icon: <Users className="w-4 h-4" />,
      title: zh ? "军团信息" : "Clan",
      hint: zh ? "输入军团 TAG 查询军团详情与成员。" : "Enter a clan TAG to view details and members.",
    },
    roll: {
      icon: <Dices className="w-4 h-4" />,
      title: zh ? "随机抽船" : "Ship Roll",
      hint: zh ? "不知道开什么？让水表警察帮你决定。" : "Can't decide? Let the Stats Police pick.",
    },
  };
  const meta = TAB_META[tab];
  const showEmpty = !data && !loading && !error && tab !== "feed" && tab !== "roll";
  const recentRange = currentRecentRange();
  const today = todayIsoDate();

  const statBlock = (label: string, value: React.ReactNode, color?: string, big = false) => (
    <div className="text-center min-w-[64px]">
      <div className="section-label !normal-case !tracking-normal !font-medium">{label}</div>
      <div
        className={`${big ? "text-2xl font-extrabold" : "text-xl font-bold"} tnum leading-tight mt-0.5`}
        style={color ? { color } : undefined}
      >
        {value}
      </div>
    </div>
  );

  const shipTable = (rows: any[]) => (
    <table className="w-full text-xs">
      <thead className="text-[10.5px] text-[var(--text-muted)] border-b border-[var(--border-color)] bg-[var(--bg-subtle)]">
        <tr>
          <th className="text-left font-semibold px-3 py-2">{zh ? "战舰" : "Ship"}</th>
          <th className="text-right font-semibold px-3 py-2">{zh ? "场次" : "Battles"}</th>
          <th className="text-right font-semibold px-3 py-2">{zh ? "胜率" : "WR"}</th>
          <th className="text-right font-semibold px-3 py-2">{zh ? "场均" : "Avg DMG"}</th>
          <th className="text-right font-semibold px-3 py-2">{zh ? "评分 (0–10)" : "Impact 0–10"}</th>
          <th className="text-right font-semibold px-3 py-2">PR</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--border-color)]">
        {rows.map((s: any, i: number) => {
          const sImpactPr = typeof s?.impact_pr === "number" && s.impact_pr > 0 ? Math.round(s.impact_pr) : null;
          const sClassicPr = typeof s?.pr === "number" && s.pr > 0 ? Math.round(s.pr) : null;
          const sRating = resolveImpactRating(s?.impact_rating, sImpactPr ?? sClassicPr, s?.win_rate);
          const sRatingCol = ratingTierColor(sRating, s?.impact_rating_color);
          const impactFirst = prFocus === "impact" && sImpactPr !== null;
          return (
            <tr key={s?.ship_id ?? i} className="row-hover">
              <td className="px-3 py-2 font-semibold">
                {formatTier(s?.tier)} {fmt(s?.name)}
                {s?.expected_source && s.expected_source !== "wows_numbers_exact" && (
                  <span className="ml-1 text-[10px] text-[var(--warning)]" title={describeExpectedSource(s.expected_source, true, lang)}>
                    ~
                  </span>
                )}
              </td>
              <td className="px-3 py-2 text-right tnum">{fmtNum(s?.battles)}</td>
              <td className="px-3 py-2 text-right font-bold tnum" style={{ color: s?.win_rate_color || winRateColor(s?.win_rate) }}>
                {pct(s?.win_rate)}
              </td>
              <td className="px-3 py-2 text-right tnum">{fmtNum(s?.avg_damage)}</td>
              <td className="px-3 py-2 text-right tnum">
                {sRating !== null ? (
                  <span
                    className="inline-block min-w-[38px] px-1.5 py-0.5 rounded-md text-center text-[11px] font-bold text-white"
                    style={{ background: sRatingCol }}
                  >
                    {sRating.toFixed(1)}
                  </span>
                ) : (
                  DASH
                )}
              </td>
              <td className="px-3 py-2 text-right font-bold tnum">
                {sImpactPr !== null && sClassicPr !== null && Math.abs(sImpactPr - sClassicPr) >= 15 ? (
                  <div className="leading-tight">
                    <div style={{ color: prColor(impactFirst ? sImpactPr : sClassicPr) }}>
                      {impactFirst ? sImpactPr : sClassicPr}
                    </div>
                    <div className="text-[10px] font-normal text-[var(--text-muted)]">
                      {impactFirst ? `WN ${sClassicPr}` : `${zh ? "贡献" : "IPR"} ${sImpactPr}`}
                    </div>
                  </div>
                ) : (
                  <span style={{ color: s?.pr_color || prColor(sImpactPr ?? sClassicPr) }}>
                    {fmt(sImpactPr ?? s?.pr)}
                  </span>
                )}
              </td>
            </tr>
          );
        })}
        {rows.length === 0 && (
          <tr>
            <td colSpan={6} className="px-3 py-6 text-center text-[var(--text-muted)]">
              {zh ? "该时间段内没有战斗记录" : "No battles in this window"}
            </td>
          </tr>
        )}
      </tbody>
    </table>
  );

  return (
    <div className="h-full overflow-y-auto p-5 space-y-4" key={tab}>
      <div className="flex items-center justify-between gap-3 animate-in" data-tauri-drag-region>
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-9 h-9 rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center shrink-0">
            {meta.icon}
          </div>
          <div className="min-w-0">
            <h1 className="text-[17px] font-bold tracking-tight leading-tight">{meta.title}</h1>
            <p className="text-xs text-[var(--text-muted)] mt-0.5">{meta.hint}</p>
          </div>
        </div>
        {(tab === "overview" || tab === "ship" || tab === "recent" || tab === "feed") && (
          <button
            type="button"
            disabled={loading || refreshing || (tab === "ship" && !shipQuery.trim())}
            onClick={() => {
              if (tab === "overview") void fetchOverview(true);
              else if (tab === "ship") void fetchShip(true);
              else if (tab === "recent") void fetchRecent(currentRecentRange(), true);
              else if (tab === "feed") void loadFeedAndFollows(undefined, true);
            }}
            className="btn text-xs flex items-center gap-1.5 shrink-0"
            title={zh ? "立即刷新最新数据" : "Refresh latest data"}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading || refreshing ? "animate-spin" : ""}`} />
            {refreshing ? (zh ? "更新中..." : "Updating...") : zh ? "刷新" : "Refresh"}
          </button>
        )}
      </div>

      {/* Shared Query Bar */}
      {tab !== "feed" && tab !== "roll" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (tab === "overview") void fetchOverview(false);
            else if (tab === "ship") void fetchShip(false);
            else if (tab === "recent") void fetchRecent(currentRecentRange(), false);
            else if (tab === "rank") void fetchRank(false);
            else if (tab === "clan") void fetchClan(false);
          }}
          noValidate
          className="card p-3 space-y-3"
        >
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={realm}
              onChange={(e) => setRealm(e.target.value as Realm)}
              className="px-2.5 py-1.5 field text-xs font-semibold"
              aria-label={zh ? "服务器" : "Realm"}
            >
              <option value="na">NA (美服)</option>
              <option value="eu">EU (欧服)</option>
              <option value="asia">ASIA (亚服)</option>
            </select>

            {(tab === "overview" || tab === "ship" || tab === "recent") && (
              <input
                value={nickname}
                onChange={(e) => setNickname(e.target.value)}
                placeholder={zh ? "玩家昵称（留空查绑定账号）" : "Player nickname (empty = bound)"}
                className="px-3 py-1.5 field text-xs w-56"
              />
            )}

            {(tab === "ship" || tab === "rank") && (
              <input
                value={shipQuery}
                onChange={(e) => setShipQuery(e.target.value)}
                placeholder={zh ? "战舰名（如 萨摩 / 大和 / Satsuma）" : "Ship name (e.g. Satsuma / 萨摩)"}
                className="px-3 py-1.5 field text-xs w-60"
              />
            )}

            {tab === "clan" && (
              <input
                value={clanTag}
                onChange={(e) => setClanTag(e.target.value)}
                placeholder={zh ? "军团 TAG（如 SQ8）" : "Clan TAG"}
                className="px-3 py-1.5 field text-xs w-44 uppercase"
              />
            )}

            <button type="submit" disabled={loading} className="btn btn-primary">
              {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
              {loading ? (zh ? "查询中..." : "Loading...") : zh ? "查询" : "Search"}
            </button>
          </div>

          {tab === "recent" && (
            <div className="pt-3 border-t border-[var(--border-color)] space-y-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="section-label mr-1">{zh ? "时间范围" : "Range"}</span>
                <div className="segmented" role="group" aria-label={zh ? "时间范围模式" : "Range mode"}>
                  <button type="button" aria-pressed={recentMode === "preset"} onClick={() => setRecentMode("preset")}>
                    {zh ? "快捷" : "Presets"}
                  </button>
                  <button
                    type="button"
                    aria-pressed={recentMode === "custom_days"}
                    onClick={() => setRecentMode("custom_days")}
                  >
                    <span className="inline-flex items-center gap-1">
                      <Hash className="w-3 h-3" />
                      {zh ? "自定义天数" : "Custom Days"}
                    </span>
                  </button>
                  <button
                    type="button"
                    aria-pressed={recentMode === "custom_date"}
                    onClick={() => {
                      setRecentMode("custom_date");
                      if (!sinceDate) {
                        const d = new Date();
                        d.setDate(d.getDate() - 7);
                        setSinceDate(todayIsoDate(d));
                      }
                    }}
                  >
                    <span className="inline-flex items-center gap-1">
                      <CalendarDays className="w-3 h-3" />
                      {zh ? "自定义日期" : "Custom Date"}
                    </span>
                  </button>
                </div>
              </div>

              {recentMode === "preset" && (
                <div className="flex flex-wrap gap-1.5" role="group" aria-label={zh ? "快捷时间范围" : "Preset ranges"}>
                  {RECENT_PRESET_DAYS.map((d) => (
                    <button
                      key={d}
                      type="button"
                      className="pill tnum"
                      aria-pressed={days === d}
                      onClick={() => pickPreset(d)}
                      disabled={loading}
                    >
                      {zh ? `${d} 天` : `${d}d`}
                    </button>
                  ))}
                </div>
              )}

              {recentMode === "custom_days" && (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <label className="flex items-center gap-2">
                    <span className="text-[var(--text-secondary)]">{zh ? "最近" : "Last"}</span>
                    <input
                      type="number"
                      min={RECENT_MIN_DAYS}
                      max={RECENT_MAX_DAYS}
                      step={1}
                      inputMode="numeric"
                      value={customDaysInput}
                      onChange={(e) => setCustomDaysInput(e.target.value)}
                      onBlur={() => {
                        const c = clampRecentDays(customDaysInput);
                        if (c !== null) setCustomDaysInput(String(c));
                      }}
                      className="field w-24 text-center tnum"
                      aria-label={zh ? "自定义天数" : "Custom days"}
                    />
                    <span className="text-[var(--text-secondary)]">{zh ? "天" : "days"}</span>
                  </label>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {zh ? `范围 ${RECENT_MIN_DAYS}–${RECENT_MAX_DAYS}，按回车或点击查询` : `${RECENT_MIN_DAYS}–${RECENT_MAX_DAYS}; press Enter or Search`}
                  </span>
                </div>
              )}

              {recentMode === "custom_date" && (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <label className="flex items-center gap-2">
                    <span className="text-[var(--text-secondary)]">{zh ? "起始日期" : "Since"}</span>
                    <input
                      type="date"
                      max={today}
                      value={sinceDate}
                      onChange={(e) => setSinceDate(e.target.value)}
                      className="field tnum"
                      aria-label={zh ? "自定义起始日期" : "Custom start date"}
                    />
                  </label>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    {zh ? `最早可追溯 ${RECENT_MAX_DAYS} 天，按回车或点击查询` : `Up to ${RECENT_MAX_DAYS} days back; press Enter or Search`}
                  </span>
                </div>
              )}
            </div>
          )}
        </form>
      )}

      {error && (
        <div className="alert alert-danger animate-in" role="alert">
          <AlertCircle className="w-4 h-4 shrink-0 mt-px" />
          <span>{error}</span>
        </div>
      )}

      {loading && !data && tab !== "feed" && tab !== "roll" && (
        <div className="space-y-3" aria-busy="true">
          <div className="card h-24 animate-pulse" />
          <div className="grid grid-cols-4 gap-3">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="card h-16 animate-pulse" />
            ))}
          </div>
        </div>
      )}

      {showEmpty && (
        <div className="card empty-state py-12">
          <div className="empty-state-icon">{meta.icon}</div>
          <div className="font-semibold text-[var(--text-secondary)]">{zh ? "等待查询" : "Ready when you are"}</div>
          <div>{meta.hint}</div>
        </div>
      )}

      {/* Player Overview */}
      {tab === "overview" && data && (
        <div className="space-y-4" data-testid="overview-result">
          <div className="card rounded-2xl p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="text-xl font-bold tracking-tight">
                  {data.clan_tag ? `[${data.clan_tag}] ` : ""}
                  {fmt(data.nickname)}
                </div>
                <div className="text-xs text-[var(--text-muted)] mt-0.5">
                  {data.realm?.toUpperCase?.() ?? DASH} · {zh ? "最后战斗" : "Last Battle"}: {fmt(data.last_battle_str)}
                </div>
              </div>
              {(() => {
                const shipNormPr =
                  typeof data.pvp?.ship_norm_pr === "number" && data.pvp.ship_norm_pr > 0
                    ? Math.round(data.pvp.ship_norm_pr)
                    : null;
                const classicPr = data.pvp?.pr ?? data.pvp?.pr_int ?? null;
                const ratingVal = resolveImpactRating(
                  data.pvp?.impact_rating,
                  shipNormPr ?? classicPr,
                  data.pvp?.win_rate
                );
                const ratingCol = ratingTierColor(ratingVal, data.pvp?.impact_rating_color);
                const prBlocks =
                  shipNormPr !== null
                    ? prFocus === "classic"
                      ? [
                          statBlock(zh ? "经典PR (WN)" : "Classic PR (WN)", fmt(classicPr), data.pvp?.pr_color || prColor(classicPr), true),
                          statBlock(zh ? "均权PR" : "Ship-Norm PR", fmtNum(shipNormPr), data.pvp?.ship_norm_pr_color || prColor(shipNormPr), true),
                        ]
                      : [
                          statBlock(zh ? "均权PR" : "Ship-Norm PR", fmtNum(shipNormPr), data.pvp?.ship_norm_pr_color || prColor(shipNormPr), true),
                          statBlock(zh ? "经典PR (WN)" : "Classic PR (WN)", fmt(classicPr), data.pvp?.pr_color || prColor(classicPr)),
                        ]
                    : [statBlock(zh ? "经典PR (WN)" : "PR (WN)", fmt(classicPr), data.pvp?.pr_color || prColor(classicPr), true)];

                return (
                  <div className="flex flex-wrap items-center gap-5">
                    {statBlock(
                      zh ? "实战评分 (0–10)" : "Impact (0–10)",
                      ratingVal !== null ? ratingVal.toFixed(2) : DASH,
                      ratingCol,
                      true
                    )}
                    {prBlocks.map((node, idx) => (
                      <React.Fragment key={idx}>{node}</React.Fragment>
                    ))}
                    {statBlock(zh ? "胜率" : "Win Rate", pct(data.pvp?.win_rate), data.pvp?.win_rate_color || winRateColor(data.pvp?.win_rate))}
                    {statBlock(zh ? "场均伤害" : "Avg DMG", fmtNum(data.pvp?.avg_damage))}
                    {statBlock(zh ? "场次" : "Battles", fmtNum(data.pvp?.battles))}
                  </div>
                );
              })()}
            </div>

            <PrProvenanceBar
              provenance={data.pr_provenance}
              replayImpact={data.replay_impact}
              lang={lang}
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {(["pvp_solo", "pvp_div2", "pvp_div3", "rank_solo"] as const).map((m) => {
              const row = data.modes?.[m];
              if (!row) return null;
              const mShipNorm = typeof row.ship_norm_pr === "number" && row.ship_norm_pr > 0 ? Math.round(row.ship_norm_pr) : null;
              const mClassic = row.pr ?? null;
              const mRating = resolveImpactRating(row.impact_rating, mShipNorm ?? mClassic, row.win_rate);
              const mRatingCol = ratingTierColor(mRating, row.impact_rating_color);
              return (
                <div key={m} className="card p-3">
                  <div className="flex items-center justify-between">
                    <span className="section-label">{m.replace("_", " ")}</span>
                    {mRating !== null && (
                      <span
                        className="px-1.5 py-0.5 rounded text-[10.5px] font-bold text-white tnum"
                        style={{ background: mRatingCol }}
                      >
                        {mRating.toFixed(1)}/10
                      </span>
                    )}
                  </div>
                  <div className="mt-1 flex items-baseline justify-between tnum">
                    <span
                      className="text-lg font-bold"
                      style={{
                        color:
                          prFocus === "impact" && mShipNorm !== null
                            ? row.ship_norm_pr_color || prColor(mShipNorm)
                            : row.pr_color || prColor(mClassic),
                      }}
                    >
                      {prFocus === "impact" && mShipNorm !== null ? mShipNorm : fmt(mClassic)} PR
                    </span>
                    <span className="text-xs font-semibold" style={{ color: row.win_rate_color || winRateColor(row.win_rate) }}>
                      {pct(row.win_rate)}
                    </span>
                  </div>
                  {mShipNorm !== null && mClassic !== null && (
                    <div className="text-[10.5px] text-[var(--text-muted)] tnum mt-0.5">
                      {prFocus === "impact"
                        ? `${zh ? "经典 WN" : "Classic WN"} ${mClassic}`
                        : `${zh ? "均权" : "Ship-Norm"} ${mShipNorm}`}
                    </div>
                  )}
                  <div className="text-[11px] text-[var(--text-muted)] mt-1 tnum">
                    {fmtNum(row.battles)} {zh ? "场" : "gms"} · {fmtNum(row.avg_damage)} {zh ? "伤" : "dmg"}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Class Summary Table (BB / CA / DD / CV / SS) */}
          {Array.isArray(data.class_summary) && data.class_summary.length > 0 && (
            <div className="card overflow-hidden" data-testid="class-summary-card">
              <div className="card-header text-xs font-bold">{zh ? "舰种表现总览" : "Ship Class Breakdown"}</div>
              <table className="w-full text-xs">
                <thead className="text-[10.5px] text-[var(--text-muted)] border-b border-[var(--border-color)] bg-[var(--bg-subtle)]">
                  <tr>
                    <th className="text-left font-semibold px-3 py-2">{zh ? "舰种" : "Class"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "场次" : "Battles"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "胜率" : "WR"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "场均伤害" : "Avg DMG"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "评分 (0–10)" : "Impact 0–10"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "均权 PR" : "Ship-Norm PR"}</th>
                    <th className="text-right font-semibold px-3 py-2">{zh ? "经典 PR (WN)" : "Classic PR (WN)"}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border-color)]">
                  {data.class_summary.map((c: any, idx: number) => {
                    const clsMeta = SHIP_CLASS_DISPLAY[c?.ship_type] ?? {
                      zh: fmt(c?.ship_type),
                      en: fmt(c?.ship_type),
                      dot: "#64748b",
                    };
                    const cShipNorm =
                      typeof c?.ship_norm_pr === "number" && c.ship_norm_pr > 0 ? Math.round(c.ship_norm_pr) : null;
                    const cClassic = typeof c?.pr === "number" && c.pr > 0 ? Math.round(c.pr) : null;
                    const cRating = resolveImpactRating(c?.impact_rating, cShipNorm ?? cClassic, c?.win_rate);
                    const cRatingCol = ratingTierColor(cRating, c?.impact_rating_color);
                    return (
                      <tr key={c?.ship_type ?? idx} className="row-hover">
                        <td className="px-3 py-2 font-semibold">
                          <span className="inline-flex items-center gap-1.5">
                            <span className="w-2 h-2 rounded-sm shrink-0" style={{ background: clsMeta.dot }} />
                            {zh ? clsMeta.zh : clsMeta.en}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right tnum">{fmtNum(c?.battles)}</td>
                        <td
                          className="px-3 py-2 text-right font-bold tnum"
                          style={{ color: c?.win_rate_color || winRateColor(c?.win_rate) }}
                        >
                          {pct(c?.win_rate)}
                        </td>
                        <td className="px-3 py-2 text-right tnum">{fmtNum(c?.avg_damage)}</td>
                        <td className="px-3 py-2 text-right tnum">
                          {cRating !== null ? (
                            <span
                              className="inline-block min-w-[38px] px-1.5 py-0.5 rounded-md text-center text-[11px] font-bold text-white"
                              style={{ background: cRatingCol }}
                            >
                              {cRating.toFixed(1)}
                            </span>
                          ) : (
                            DASH
                          )}
                        </td>
                        <td
                          className="px-3 py-2 text-right font-bold tnum"
                          style={{ color: c?.ship_norm_pr_color || prColor(cShipNorm ?? cClassic) }}
                        >
                          {cShipNorm !== null ? fmtNum(cShipNorm) : fmt(c?.pr)}
                        </td>
                        <td
                          className="px-3 py-2 text-right font-bold tnum"
                          style={{ color: c?.pr_color || prColor(cClassic) }}
                        >
                          {fmt(c?.pr)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <div className="card overflow-hidden">
            <div className="card-header text-xs font-bold">{zh ? "常用战舰" : "Top Ships"}</div>
            {shipTable(Array.isArray(data.top_ships) ? data.top_ships : [])}
          </div>
        </div>
      )}

      {/* Single Ship */}
      {tab === "ship" && data && (
        <div className="card rounded-2xl p-5 space-y-4" data-testid="ship-result">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="text-lg font-bold tracking-tight flex items-center gap-2">
                <Anchor className="w-5 h-5 text-[var(--accent-text)]" />
                {formatTier(data.ship_tier)} {fmt(data.ship_name)}
              </div>
              <div className="text-xs text-[var(--text-muted)] mt-0.5">
                {data.clan_tag ? `[${data.clan_tag}] ` : ""}
                {fmt(data.nickname)} · {data.realm?.toUpperCase?.() ?? DASH}
              </div>
            </div>
            {(() => {
              const sImpactPr =
                typeof data.pvp?.impact_pr === "number" && data.pvp.impact_pr > 0
                  ? Math.round(data.pvp.impact_pr)
                  : typeof data.impact_pr === "number" && data.impact_pr > 0
                    ? Math.round(data.impact_pr)
                    : null;
              const sClassicPr = data.pvp?.pr ?? null;
              const sRating = resolveImpactRating(
                data.pvp?.impact_rating ?? data.impact_rating,
                sImpactPr ?? sClassicPr,
                data.pvp?.win_rate
              );
              const sRatingCol = ratingTierColor(sRating, data.pvp?.impact_rating_color ?? data.impact_rating_color);
              return (
                <div className="flex flex-wrap items-center gap-5 tnum">
                  {statBlock(
                    zh ? "实战评分 (0–10)" : "Impact (0–10)",
                    sRating !== null ? sRating.toFixed(2) : DASH,
                    sRatingCol,
                    true
                  )}
                  {sImpactPr !== null && prFocus === "impact" && (
                    statBlock(zh ? "贡献 PR" : "Impact PR", fmtNum(sImpactPr), prColor(sImpactPr), true)
                  )}
                  <div className="text-right">
                    <div
                      className="text-2xl font-extrabold"
                      style={{ color: data.pvp?.pr_color || prColor(sClassicPr) }}
                    >
                      {fmt(sClassicPr)} {sImpactPr !== null ? (zh ? "经典PR" : "WN PR") : "PR"}
                    </div>
                    <div
                      className="text-xs font-semibold"
                      style={{ color: data.pvp?.win_rate_color || winRateColor(data.pvp?.win_rate) }}
                    >
                      {pct(data.pvp?.win_rate)} ({fmtNum(data.pvp?.battles)} {zh ? "场" : "gms"})
                    </div>
                  </div>
                  {sImpactPr !== null && prFocus === "classic" && (
                    statBlock(zh ? "贡献 PR" : "Impact PR", fmtNum(sImpactPr), prColor(sImpactPr))
                  )}
                </div>
              );
            })()}
          </div>

          <PrProvenanceBar
            provenance={data.pr_provenance}
            expectedSource={data.expected_source ?? data.pvp?.expected_source}
            replayImpact={data.replay_impact}
            lang={lang}
          />

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
            {[
              [zh ? "场均伤害" : "Avg DMG", fmtNum(data.pvp?.avg_damage)],
              [zh ? "最高伤害" : "Max DMG", fmtNum(data.max_damage)],
              [zh ? "场均击杀 / 最高" : "Avg / Max Frags", `${fmt(data.pvp?.avg_frags)} / ${fmt(data.max_frags)}`],
              [zh ? "主炮命中" : "Hit Ratio", pct(data.pvp?.hit_ratio)],
            ].map(([k, v]) => (
              <div key={k} className="p-3 rounded-xl bg-[var(--bg-subtle)]">
                <div className="text-[var(--text-muted)]">{k}</div>
                <div className="text-base font-bold tnum mt-0.5">{v}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Recent Stats */}
      {tab === "recent" && data && (
        <div className="space-y-4" data-testid="recent-result">
          <div className="card rounded-2xl p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="text-lg font-bold tracking-tight">
                  {fmt(data.nickname)} ·{" "}
                  {typeof data.days === "number"
                    ? zh
                      ? `最近 ${data.days} 天`
                      : `Last ${data.days} Days`
                    : describeRecentRange(recentRange, zh)}
                </div>
                <div className="text-xs text-[var(--text-muted)] mt-0.5 tnum">
                  {zh ? "对比基准日" : "Baseline"}: {fmt(data.since_date)}
                </div>
              </div>
              {(() => {
                const rShipNorm =
                  typeof data.summary?.ship_norm_pr === "number" && data.summary.ship_norm_pr > 0
                    ? Math.round(data.summary.ship_norm_pr)
                    : null;
                const rClassic = data.summary?.pr ?? null;
                const rRating = resolveImpactRating(
                  data.summary?.impact_rating,
                  rShipNorm ?? rClassic,
                  data.summary?.win_rate
                );
                const rRatingCol = ratingTierColor(rRating, data.summary?.impact_rating_color);
                return (
                  <div className="flex flex-wrap items-center gap-5">
                    {statBlock(
                      zh ? "实战评分 (0–10)" : "Impact (0–10)",
                      rRating !== null ? rRating.toFixed(2) : DASH,
                      rRatingCol,
                      true
                    )}
                    {rShipNorm !== null && prFocus === "impact" &&
                      statBlock(
                        zh ? "均权PR" : "Ship-Norm PR",
                        fmtNum(rShipNorm),
                        data.summary?.ship_norm_pr_color || prColor(rShipNorm),
                        true
                      )}
                    {statBlock(
                      rShipNorm !== null ? (zh ? "经典PR (WN)" : "Classic PR (WN)") : "PR",
                      fmt(rClassic),
                      data.summary?.pr_color || prColor(rClassic),
                      rShipNorm === null || prFocus === "classic"
                    )}
                    {rShipNorm !== null && prFocus === "classic" &&
                      statBlock(
                        zh ? "均权PR" : "Ship-Norm PR",
                        fmtNum(rShipNorm),
                        data.summary?.ship_norm_pr_color || prColor(rShipNorm)
                      )}
                    {statBlock(zh ? "胜率" : "WR", pct(data.summary?.win_rate), data.summary?.win_rate_color || winRateColor(data.summary?.win_rate))}
                    {statBlock(zh ? "场次" : "Battles", fmtNum(data.summary?.battles))}
                  </div>
                );
              })()}
            </div>

            <PrProvenanceBar
              provenance={data.pr_provenance}
              replayImpact={data.replay_impact}
              lang={lang}
            />
          </div>
          <div className="card overflow-hidden">{shipTable(Array.isArray(data.ships) ? data.ships : [])}</div>
        </div>
      )}

      {/* Battle Feed & Personal Follows */}
      {tab === "feed" && (
        <div className="grid grid-cols-12 gap-4">
          <div className="col-span-4 card p-4 space-y-3 h-fit">
            <div className="text-xs font-bold flex items-center gap-1.5">
              <History className="w-4 h-4 text-[var(--accent-text)]" />
              {zh ? "我的关注列表（独立于 Discord 频道）" : "Personal Follows"}
            </div>
            <div className="flex gap-1.5">
              <select
                value={realm}
                onChange={(e) => setRealm(e.target.value as Realm)}
                className="px-2 py-1.5 field text-xs"
              >
                <option value="na">NA</option>
                <option value="eu">EU</option>
                <option value="asia">ASIA</option>
              </select>
              <input
                value={followInput}
                onChange={(e) => setFollowInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleAddFollow();
                }}
                placeholder={zh ? "输入玩家昵称关注" : "Nickname to follow"}
                className="flex-1 min-w-0 px-2.5 py-1.5 field text-xs"
              />
              <button
                onClick={() => void handleAddFollow()}
                className="btn btn-primary px-2.5"
                aria-label={zh ? "添加关注" : "Add follow"}
              >
                <Plus className="w-4 h-4" />
              </button>
            </div>
            <div className="divide-y divide-[var(--border-color)] text-xs">
              {follows.map((f, i) => (
                <div key={`${f?.realm}-${f?.account_id ?? i}`} className="py-2 flex items-center justify-between">
                  <div>
                    <span className="font-semibold">{fmt(f?.nickname)}</span>
                    <span className="ml-1.5 text-[10px] text-[var(--text-muted)] uppercase">{fmt(f?.realm)}</span>
                  </div>
                  <button
                    onClick={() => void handleRemoveFollow(f.realm, f.account_id)}
                    className="text-[var(--danger)] opacity-60 hover:opacity-100 cursor-pointer"
                    aria-label={zh ? "取消关注" : "Unfollow"}
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              ))}
              {follows.length === 0 && (
                <div className="py-3 text-[var(--text-muted)]">
                  {zh ? "默认展示已绑定账号的战报，可添加额外关注。" : "Shows bound accounts by default; add extra follows above."}
                </div>
              )}
            </div>
          </div>

          <div className="col-span-8 space-y-3">
            {feedItems.map((g, gi) => (
              <div key={g?.id ?? gi} className="card p-4 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className="chip"
                      style={
                        g?.is_win
                          ? { color: "var(--success)", background: "color-mix(in srgb, var(--success) 14%, transparent)" }
                          : { color: "var(--danger)", background: "color-mix(in srgb, var(--danger) 12%, transparent)" }
                      }
                    >
                      {g?.is_win ? (zh ? "胜利" : "WIN") : zh ? "失败" : "LOSS"}
                    </span>
                    <span className="font-semibold uppercase">
                      {fmt(g?.realm)} · {fmt(g?.battle_type)}
                    </span>
                    <span className="text-[var(--text-muted)] tnum">Match #{fmt(g?.id)}</span>
                  </div>
                  <span className="text-[var(--text-muted)] tnum">
                    {typeof g?.battle_time === "number" ? new Date(g.battle_time * 1000).toLocaleString() : DASH}
                  </span>
                </div>
                <div className="divide-y divide-[var(--border-color)] text-xs">
                  {(Array.isArray(g?.records) ? g.records : []).map((r: any, ri: number) => {
                    const rSignal =
                      r?.signal_tier ||
                      (typeof r?.battles_delta === "number" && r.battles_delta > 1 ? "api_diluted" : "api_exact");
                    const rImpactPr =
                      typeof r?.impact_pr === "number" && r.impact_pr > 0 ? Math.round(r.impact_pr) : null;
                    const rClassicPr =
                      typeof r?.classic_pr === "number" && r.classic_pr > 0
                        ? Math.round(r.classic_pr)
                        : typeof r?.pr_value === "number" && r.pr_value > 0
                          ? Math.round(r.pr_value)
                          : null;
                    const rRating = resolveImpactRating(r?.impact_rating, rImpactPr ?? rClassicPr);
                    const rRatingCol = ratingTierColor(rRating, r?.impact_rating_color);
                    const impactFirst = prFocus === "impact" ? rImpactPr !== null : rClassicPr === null;
                    const pVal = impactFirst ? rImpactPr : rClassicPr;
                    const sVal = impactFirst ? rClassicPr : rImpactPr;
                    return (
                      <div key={r?.id ?? ri} className="py-2 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 flex-wrap min-w-0">
                          <span className="font-semibold">
                            {r?.clan_tag ? `[${r.clan_tag}] ` : ""}
                            {fmt(r?.nickname)}
                          </span>
                          <span className="text-[var(--text-secondary)]">
                            {formatTier(r?.ship_tier)} {fmt(r?.ship_name)}
                          </span>
                          <SignalQualityBadge
                            signalTier={rSignal}
                            battlesDelta={r?.battles_delta}
                            lang={lang}
                            compact
                          />
                        </div>
                        <div className="flex items-center gap-3.5 tnum">
                          <span>{fmtNum(r?.damage_delta)} DMG</span>
                          <span>{fmt(r?.frags_delta)} K</span>
                          {typeof r?.base_xp === "number" && r.base_xp > 0 && (
                            <span className="text-[var(--text-secondary)]">
                              {fmtNum(r.base_xp)} {zh ? "裸经验" : "BXP"}
                            </span>
                          )}
                          {typeof r?.potential_delta === "number" && r.potential_delta > 0 && (
                            <span className="text-[var(--text-muted)]">
                              {formatCompactNumber(r.potential_delta)} {zh ? "潜在" : "Pot"}
                            </span>
                          )}
                          {rRating !== null && (
                            <span
                              className="inline-block min-w-[36px] px-1.5 py-0.5 rounded-md text-center text-[11px] font-bold text-white"
                              style={{ background: rRatingCol }}
                              title={zh ? "实战评分 (0–10)" : "Impact Rating (0–10)"}
                            >
                              {rRating.toFixed(1)}
                            </span>
                          )}
                          <div className="text-right leading-tight min-w-[56px]">
                            <div
                              className="font-bold"
                              style={{
                                color:
                                  impactFirst && r?.impact_pr_color
                                    ? r.impact_pr_color
                                    : prColor(pVal),
                              }}
                            >
                              {pVal !== null ? pVal.toLocaleString() : DASH}{" "}
                              <span className="text-[10px] font-semibold">
                                {impactFirst ? (zh ? "贡献PR" : "IPR") : "PR"}
                              </span>
                            </div>
                            {sVal !== null && pVal !== null && Math.abs(pVal - sVal) >= 1 && (
                              <div className="text-[10px] text-[var(--text-muted)]">
                                {impactFirst ? `WN ${sVal.toLocaleString()}` : `${zh ? "贡献" : "IPR"} ${sVal.toLocaleString()}`}
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
            {feedItems.length === 0 && !loading && (
              <div className="card empty-state py-12">
                <div className="empty-state-icon">
                  <Inbox className="w-5 h-5" />
                </div>
                <div className="font-semibold text-[var(--text-secondary)]">{zh ? "暂无战报" : "No battles yet"}</div>
                {zh ? "绑定账号或关注玩家后，新的战斗会出现在这里。" : "Bind an account or follow players to see battles here."}
              </div>
            )}
            {loading && feedItems.length === 0 && [0, 1, 2].map((i) => <div key={i} className="card h-24 animate-pulse" />)}
            {nextCursor && (
              <button
                onClick={() => void loadFeedAndFollows(nextCursor)}
                disabled={loading}
                className="w-full py-2 card text-xs font-semibold cursor-pointer hover:bg-[var(--bg-subtle)] transition-colors"
              >
                {loading ? (zh ? "加载中..." : "Loading...") : zh ? "加载更多战报" : "Load Older Battles"}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Ship Rank */}
      {tab === "rank" && data && (
        <div className="card overflow-hidden" data-testid="rank-result">
          {(() => {
            const isYuyuko = data.pr_source_label === "yuyuko" || Boolean(data.is_global);
            const prColLabel = isYuyuko ? "PR (Yuyuko)" : zh ? "经典PR (WN)" : "Classic PR (WN)";
            return (
              <>
                <div className="card-header !px-4 !py-3">
                  <div className="text-sm font-bold flex items-center gap-2">
                    <Trophy className="w-4 h-4 text-[var(--warning)]" />
                    {formatTier(data.ship?.tier)} {fmt(data.ship?.name)} ({data.realm?.toUpperCase?.() ?? DASH})
                  </div>
                  <span className="text-xs text-[var(--text-muted)]">
                    {isYuyuko ? (zh ? "Yuyuko 全服榜" : "Global (Yuyuko)") : zh ? "本地追踪榜 (WoWS Numbers)" : "Local Tracked (WoWS Numbers)"}
                  </span>
                </div>
                <table className="w-full text-xs">
                  <thead className="text-[10.5px] text-[var(--text-muted)] border-b border-[var(--border-color)]">
                    <tr>
                      <th className="text-left font-semibold px-3 py-2">#</th>
                      <th className="text-left font-semibold px-3 py-2">{zh ? "玩家" : "Player"}</th>
                      <th className="text-right font-semibold px-3 py-2">{zh ? "场次" : "Battles"}</th>
                      <th className="text-right font-semibold px-3 py-2">{zh ? "胜率" : "WR"}</th>
                      <th className="text-right font-semibold px-3 py-2">{zh ? "场均" : "Avg DMG"}</th>
                      <th className="text-right font-semibold px-3 py-2">{prColLabel}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-color)]">
                    {(Array.isArray(data.entries) ? data.entries : []).map((e: any, i: number) => (
                      <tr key={i} className="row-hover">
                        <td className="px-3 py-2 tnum text-[var(--text-muted)]">{i + 1}</td>
                        <td className="px-3 py-2 font-semibold">
                          {e?.clan_tag ? `[${e.clan_tag}] ` : ""}
                          {fmt(e?.nickname)}
                        </td>
                        <td className="px-3 py-2 text-right tnum">{fmtNum(e?.battles)}</td>
                        <td className="px-3 py-2 text-right tnum" style={{ color: winRateColor(e?.win_rate) }}>
                          {pct(e?.win_rate)}
                        </td>
                        <td className="px-3 py-2 text-right tnum">
                          {typeof e?.avg_damage === "number" ? Math.round(e.avg_damage).toLocaleString() : DASH}
                        </td>
                        <td className="px-3 py-2 text-right font-bold tnum" style={{ color: prColor(e?.pr) }}>
                          {fmt(e?.pr)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            );
          })()}
        </div>
      )}

      {/* Clan Info */}
      {tab === "clan" && data && (
        <div className="card rounded-2xl p-5 space-y-4" data-testid="clan-result">
          <div>
            <div className="text-lg font-bold tracking-tight flex items-center gap-2">
              <Users className="w-5 h-5 text-[var(--accent-text)]" />[{fmt(data.tag)}] {fmt(data.name)}
            </div>
            <div className="text-xs text-[var(--text-muted)] mt-0.5 tnum">
              {zh ? "军团长" : "Leader"}: {fmt(data.leader_name)} · {zh ? "成员" : "Members"}: {fmt(data.members_count)} ·{" "}
              {zh ? "创建于" : "Created"}: {fmt(data.created_at_str)}
            </div>
          </div>
          {data.description && <p className="text-xs text-[var(--text-secondary)] leading-relaxed">{String(data.description)}</p>}
          <div className="grid grid-cols-3 gap-2 text-xs">
            {(Array.isArray(data.members) ? data.members : []).map((m: any, i: number) => (
              <div key={i} className="p-2 rounded-lg bg-[var(--bg-subtle)] flex justify-between gap-2">
                <span className="font-semibold truncate">{fmt(m?.account_name)}</span>
                <span className="text-[10px] text-[var(--text-muted)]">{fmt(m?.role)}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Random Roll */}
      {tab === "roll" && (
        <div className="max-w-lg card rounded-2xl p-5 space-y-4">
          <div className="text-base font-bold flex items-center gap-2">
            <Dices className="w-5 h-5 text-[var(--accent-text)]" />
            {zh ? "随机抽船" : "Random Ship Picker"}
          </div>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div>
              <label className="block text-[var(--text-muted)] mb-1">{zh ? "等级" : "Tier"}</label>
              <select value={rollTier} onChange={(e) => setRollTier(e.target.value)} className="w-full px-3 py-2 field">
                <option value="">{zh ? "任意等级" : "Any Tier"}</option>
                {[11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1].map((t) => (
                  <option key={t} value={String(t)}>
                    {formatTier(t)} (T{t})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[var(--text-muted)] mb-1">{zh ? "舰种" : "Class"}</label>
              <select value={rollType} onChange={(e) => setRollType(e.target.value)} className="w-full px-3 py-2 field">
                <option value="">{zh ? "任意舰种" : "Any Class"}</option>
                <option value="Battleship">{zh ? "战列舰 (BB)" : "Battleship"}</option>
                <option value="Cruiser">{zh ? "巡洋舰 (CA/CL)" : "Cruiser"}</option>
                <option value="Destroyer">{zh ? "驱逐舰 (DD)" : "Destroyer"}</option>
                <option value="AirCarrier">{zh ? "航空母舰 (CV)" : "AirCarrier"}</option>
                <option value="Submarine">{zh ? "潜艇 (SS)" : "Submarine"}</option>
              </select>
            </div>
          </div>
          <button onClick={() => void doRoll()} disabled={loading} className="btn btn-primary w-full !py-2.5 !text-sm !rounded-xl">
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Dices className="w-4 h-4" />}
            {zh ? "抽取一艘战舰" : "Roll a Random Ship"}
          </button>
          {data && (
            <div
              className="p-4 rounded-xl bg-[var(--accent-soft)] border border-[color-mix(in_srgb,var(--accent)_22%,transparent)] text-center space-y-1"
              data-testid="roll-result"
            >
              <div className="text-xl font-bold tracking-tight">
                {formatTier(data.tier)} {fmt(data.name)}
              </div>
              <div className="text-xs text-[var(--text-secondary)]">
                {fmt(data.ship_type)} · {fmt(data.nation)}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
