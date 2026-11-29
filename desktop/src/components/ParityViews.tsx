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
} from "lucide-react";
import { apiRequest } from "../lib/bridge";
import { formatTier } from "../lib/radarMath";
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

export const ParityViews: React.FC<Props> = ({ lang, tab, defaultRealm }) => {
  const zh = lang === "zh";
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
  const [tabError, setTabError] = useState<TabError | null>(null);
  const [tabData, setTabData] = useState<TabData | null>(null);
  const data = tabData?.tab === tab ? tabData.payload : null;
  const error = tabError?.tab === tab ? tabError.message : null;

  // Feed + Follows state
  const [follows, setFollows] = useState<any[]>([]);
  const [feedItems, setFeedItems] = useState<any[]>([]);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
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
    setTabError(null);
    if (tab === "overview") {
      void fetchOverview();
    } else if (tab === "recent") {
      void fetchRecent();
    } else if (tab === "feed") {
      void loadFeedAndFollows();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  /** Runs one guarded request for `forTab`; stale completions are dropped and `loading` can't get stuck. */
  async function runGuarded(forTab: ParityTab, work: (isCurrent: () => boolean) => Promise<void>) {
    const id = ++reqIdRef.current;
    const isCurrent = () => reqIdRef.current === id;
    setLoading(true);
    setTabError(null);
    try {
      await work(isCurrent);
    } catch (e: any) {
      if (isCurrent()) setTabError({ tab: forTab, message: String(e?.message ?? e) });
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }

  async function fetchInto(forTab: ParityTab, path: string) {
    await runGuarded(forTab, async (isCurrent) => {
      const res = await apiRequest("GET", path);
      if (!isCurrent()) return;
      if (res.ok) setTabData({ tab: forTab, payload: res.body ?? null });
      else setTabError({ tab: forTab, message: detailMessage(res.body, res.status) });
    });
  }

  function targetParams(qs: URLSearchParams) {
    if (nickname.trim()) {
      qs.set("realm", realm);
      qs.set("nickname", nickname.trim());
    }
  }

  async function fetchOverview() {
    const qs = new URLSearchParams({ lang });
    targetParams(qs);
    await fetchInto("overview", `/api/v1/stats/overview?${qs.toString()}`);
  }

  async function fetchShip() {
    if (!shipQuery.trim()) return;
    const qs = new URLSearchParams({ ship_query: shipQuery.trim(), lang });
    targetParams(qs);
    await fetchInto("ship", `/api/v1/stats/ship?${qs.toString()}`);
  }

  function currentRecentRange(): RecentRange {
    if (recentMode === "custom_date") return { mode: "custom_date", sinceDate };
    if (recentMode === "custom_days") return { mode: "custom_days", days: Number(customDaysInput) };
    return { mode: "preset", days };
  }

  async function fetchRecent(range: RecentRange = currentRecentRange()) {
    const invalid = validateRecentRange(range);
    if (invalid) {
      reqIdRef.current += 1;
      setLoading(false);
      const t = RANGE_ERROR_TEXT[invalid];
      setTabError({ tab: "recent", message: zh ? t.zh : t.en });
      return;
    }
    const qs = new URLSearchParams({ ...buildRecentParams(range), lang });
    targetParams(qs);
    await fetchInto("recent", `/api/v1/stats/recent?${qs.toString()}`);
  }

  async function fetchRank() {
    if (!shipQuery.trim()) return;
    const qs = new URLSearchParams({ realm, ship_query: shipQuery.trim(), lang });
    await fetchInto("rank", `/api/v1/stats/ship-rank?${qs.toString()}`);
  }

  async function fetchClan() {
    if (!clanTag.trim()) return;
    const qs = new URLSearchParams({ realm, tag: clanTag.trim() });
    await fetchInto("clan", `/api/v1/stats/clan?${qs.toString()}`);
  }

  async function doRoll() {
    const qs = new URLSearchParams({ lang });
    if (rollTier) qs.set("tier", rollTier);
    if (rollType) qs.set("ship_type", rollType);
    await fetchInto("roll", `/api/v1/ships/roll?${qs.toString()}`);
  }

  async function loadFeedAndFollows(cursor?: number) {
    await runGuarded("feed", async (isCurrent) => {
      const fRes = await apiRequest<any>("GET", "/api/v1/follows");
      if (!isCurrent()) return;
      if (fRes.ok) setFollows(Array.isArray(fRes.body?.follows) ? fRes.body.follows : []);
      const qs = new URLSearchParams({ lang, limit: "15" });
      if (cursor) qs.set("before_group_id", String(cursor));
      const feedRes = await apiRequest<any>("GET", `/api/v1/feed?${qs.toString()}`);
      if (!isCurrent()) return;
      if (feedRes.ok) {
        const items = Array.isArray(feedRes.body?.items) ? feedRes.body.items : [];
        setFeedItems((prev) => (cursor ? [...prev, ...items] : items));
        setNextCursor(feedRes.body?.next_cursor ?? null);
      } else {
        setTabError({ tab: "feed", message: detailMessage(feedRes.body, feedRes.status) });
      }
    });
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
    if (added) await loadFeedAndFollows();
  }

  async function handleRemoveFollow(r: string, aid: number) {
    try {
      await apiRequest("DELETE", `/api/v1/follows/${r}/${aid}`);
    } catch {
      /* the reload below surfaces any persistent failure */
    }
    if (mountedRef.current && activeTabRef.current === "feed") {
      await loadFeedAndFollows();
    }
  }

  function pickPreset(d: number) {
    setRecentMode("preset");
    setDays(d);
    void fetchRecent({ mode: "preset", days: d });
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
          <th className="text-right font-semibold px-3 py-2">PR</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-[var(--border-color)]">
        {rows.map((s: any, i: number) => (
          <tr key={s?.ship_id ?? i} className="row-hover">
            <td className="px-3 py-2 font-semibold">
              {formatTier(s?.tier)} {fmt(s?.name)}
            </td>
            <td className="px-3 py-2 text-right tnum">{fmtNum(s?.battles)}</td>
            <td className="px-3 py-2 text-right font-bold tnum" style={{ color: s?.win_rate_color }}>
              {pct(s?.win_rate)}
            </td>
            <td className="px-3 py-2 text-right tnum">{fmtNum(s?.avg_damage)}</td>
            <td className="px-3 py-2 text-right font-bold tnum" style={{ color: s?.pr_color }}>
              {fmt(s?.pr)}
            </td>
          </tr>
        ))}
        {rows.length === 0 && (
          <tr>
            <td colSpan={5} className="px-3 py-6 text-center text-[var(--text-muted)]">
              {zh ? "该时间段内没有战斗记录" : "No battles in this window"}
            </td>
          </tr>
        )}
      </tbody>
    </table>
  );

  return (
    <div className="h-full overflow-y-auto p-5 space-y-4" key={tab}>
      <div className="flex items-center gap-3 animate-in" data-tauri-drag-region>
        <div className="w-9 h-9 rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center">
          {meta.icon}
        </div>
        <div>
          <h1 className="text-[17px] font-bold tracking-tight leading-tight">{meta.title}</h1>
          <p className="text-xs text-[var(--text-muted)] mt-0.5">{meta.hint}</p>
        </div>
      </div>

      {/* Shared Query Bar */}
      {tab !== "feed" && tab !== "roll" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (tab === "overview") void fetchOverview();
            else if (tab === "ship") void fetchShip();
            else if (tab === "recent") void fetchRecent();
            else if (tab === "rank") void fetchRank();
            else if (tab === "clan") void fetchClan();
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
          <div className="card rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="text-xl font-bold tracking-tight">
                {data.clan_tag ? `[${data.clan_tag}] ` : ""}
                {fmt(data.nickname)}
              </div>
              <div className="text-xs text-[var(--text-muted)] mt-0.5">
                {data.realm?.toUpperCase?.() ?? DASH} · {zh ? "最后战斗" : "Last Battle"}: {fmt(data.last_battle_str)}
              </div>
            </div>
            <div className="flex items-center gap-6">
              {statBlock("PR", fmt(data.pvp?.pr), data.pvp?.pr_color, true)}
              {statBlock(zh ? "胜率" : "Win Rate", pct(data.pvp?.win_rate), data.pvp?.win_rate_color)}
              {statBlock(zh ? "场均伤害" : "Avg DMG", fmtNum(data.pvp?.avg_damage))}
              {statBlock(zh ? "场次" : "Battles", fmtNum(data.pvp?.battles))}
            </div>
          </div>

          <div className="grid grid-cols-4 gap-3">
            {(["pvp_solo", "pvp_div2", "pvp_div3", "rank_solo"] as const).map((m) => {
              const row = data.modes?.[m];
              if (!row) return null;
              return (
                <div key={m} className="card p-3">
                  <div className="section-label">{m.replace("_", " ")}</div>
                  <div className="mt-1 flex items-baseline justify-between tnum">
                    <span className="text-lg font-bold" style={{ color: row.pr_color }}>
                      {fmt(row.pr)} PR
                    </span>
                    <span className="text-xs font-semibold" style={{ color: row.win_rate_color }}>
                      {pct(row.win_rate)}
                    </span>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] mt-1 tnum">
                    {fmtNum(row.battles)} {zh ? "场" : "gms"} · {fmtNum(row.avg_damage)} {zh ? "伤" : "dmg"}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="card overflow-hidden">
            <div className="card-header text-xs font-bold">{zh ? "常用战舰" : "Top Ships"}</div>
            {shipTable(Array.isArray(data.top_ships) ? data.top_ships : [])}
          </div>
        </div>
      )}

      {/* Single Ship */}
      {tab === "ship" && data && (
        <div className="card rounded-2xl p-5 space-y-4" data-testid="ship-result">
          <div className="flex items-center justify-between gap-4">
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
            <div className="text-right tnum">
              <div className="text-2xl font-extrabold" style={{ color: data.pvp?.pr_color }}>
                {fmt(data.pvp?.pr)} PR
              </div>
              <div className="text-xs font-semibold" style={{ color: data.pvp?.win_rate_color }}>
                {pct(data.pvp?.win_rate)} ({fmtNum(data.pvp?.battles)} {zh ? "场" : "gms"})
              </div>
            </div>
          </div>
          <div className="grid grid-cols-4 gap-3 text-xs">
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
          <div className="card rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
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
            <div className="flex items-center gap-6">
              {statBlock("PR", fmt(data.summary?.pr), data.summary?.pr_color, true)}
              {statBlock(zh ? "胜率" : "WR", pct(data.summary?.win_rate), data.summary?.win_rate_color)}
              {statBlock(zh ? "场次" : "Battles", fmtNum(data.summary?.battles))}
            </div>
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
                  {(Array.isArray(g?.records) ? g.records : []).map((r: any, ri: number) => (
                    <div key={r?.id ?? ri} className="py-1.5 flex items-center justify-between">
                      <div>
                        <span className="font-semibold">
                          {r?.clan_tag ? `[${r.clan_tag}] ` : ""}
                          {fmt(r?.nickname)}
                        </span>
                        <span className="ml-2 text-[var(--text-secondary)]">
                          {formatTier(r?.ship_tier)} {fmt(r?.ship_name)}
                        </span>
                      </div>
                      <div className="flex items-center gap-4 tnum">
                        <span>{fmtNum(r?.damage_delta)} DMG</span>
                        <span>{fmt(r?.frags_delta)} K</span>
                        <span className="font-bold text-[var(--accent-text)]">
                          {typeof r?.pr_value === "number" ? Math.round(r.pr_value) : DASH} PR
                        </span>
                      </div>
                    </div>
                  ))}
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
          <div className="card-header !px-4 !py-3">
            <div className="text-sm font-bold flex items-center gap-2">
              <Trophy className="w-4 h-4 text-[var(--warning)]" />
              {formatTier(data.ship?.tier)} {fmt(data.ship?.name)} ({data.realm?.toUpperCase?.() ?? DASH})
            </div>
            <span className="text-xs text-[var(--text-muted)]">
              {data.is_global ? (zh ? "Yuyuko 全服榜" : "Global (Yuyuko)") : zh ? "本地追踪榜" : "Local Tracked"}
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
                <th className="text-right font-semibold px-3 py-2">PR</th>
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
                  <td className="px-3 py-2 text-right tnum">{pct(e?.win_rate)}</td>
                  <td className="px-3 py-2 text-right tnum">
                    {typeof e?.avg_damage === "number" ? Math.round(e.avg_damage).toLocaleString() : DASH}
                  </td>
                  <td className="px-3 py-2 text-right font-bold tnum">{fmt(e?.pr)}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
