import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Search } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartTooltipStyle, seriesColors } from "../../lib/chartStyle";
import { useTheme } from "../../lib/themes";
import type {
  AdminPlayerItem,
  AdminPlayerMatch,
  AdminPlayerMatchesResponse,
  AdminPlayerStats,
  AdminWindow,
  Lang,
} from "../../types";
import { adminWindowOptions, bucketWord, errorText, fmtPct, PanelState, utcDayLabel, type AdminCall } from "./adminShared";

const CLASS_LABEL: Record<string, [string, string]> = {
  Destroyer: ["驱逐", "DD"],
  Cruiser: ["巡洋", "CA"],
  Battleship: ["战列", "BB"],
  AirCarrier: ["航母", "CV"],
  Submarine: ["潜艇", "SS"],
};

function fmtTime(ts: number | null | undefined, zh: boolean): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString(zh ? "zh-CN" : "en-US", { hour12: false });
}

export function AdminPlayers({
  lang,
  call,
  refreshNonce,
  selectedId,
  selectedLabel,
  onSelect,
  filterId,
  onFilter,
}: {
  lang: Lang;
  call: AdminCall;
  refreshNonce: number;
  /** Selected player (owned by AdminView so it survives tab switches). */
  selectedId: string | null;
  /** Label of the selection, shown while its stats load. */
  selectedLabel?: string | null;
  onSelect: (p: { account_id: string; label: string } | null) => void;
  /** Current global player filter (PR 3) and its setter. */
  filterId?: string | null;
  onFilter?: (p: { account_id: string; label: string } | null) => void;
}) {
  const zh = lang === "zh";
  const { tokens } = useTheme();

  // ---------- search ----------
  const [input, setInput] = useState("");
  const [q, setQ] = useState("");
  const [results, setResults] = useState<AdminPlayerItem[] | null>(null);
  const [searchFailed, setSearchFailed] = useState<{ res: Parameters<typeof errorText>[0] } | null>(null);
  const [searching, setSearching] = useState(false);
  const searchReq = useRef(0);

  useEffect(() => {
    const t = window.setTimeout(() => setQ(input.trim()), 300);
    return () => window.clearTimeout(t);
  }, [input]);

  const runSearch = useCallback(async () => {
    const id = ++searchReq.current;
    setSearching(true);
    setSearchFailed(null);
    const res = await call<{ players: AdminPlayerItem[] }>("GET", `/api/v1/admin/players?${new URLSearchParams({ q }).toString()}`);
    if (id !== searchReq.current) return;
    setSearching(false);
    if (!res || !res.ok || !res.body) {
      setSearchFailed({ res });
      return;
    }
    setResults(Array.isArray(res.body.players) ? res.body.players : []);
  }, [call, q]);

  useEffect(() => {
    void runSearch();
  }, [runSearch, refreshNonce]);

  // ---------- detail ----------
  const [win, setWin] = useState<AdminWindow>("30d");
  // Stats are keyed by player so a previous player's numbers can never render under a new selection.
  const [statsState, setStatsState] = useState<{ id: string; data: AdminPlayerStats } | null>(null);
  const stats = statsState && statsState.id === selectedId ? statsState.data : null;
  const [statsFailed, setStatsFailed] = useState<{ res: Parameters<typeof errorText>[0] } | null>(null);
  const [statsLoading, setStatsLoading] = useState(false);
  const statsReq = useRef(0);
  // Per-selection cache: switching windows back and forth reuses responses (one audited read per window).
  const statsCache = useRef(new Map<string, AdminPlayerStats>());

  const [matches, setMatches] = useState<AdminPlayerMatch[]>([]);
  const cursorRef = useRef<AdminPlayerMatchesResponse["next_cursor"]>(null);
  const [hasMore, setHasMore] = useState(false);
  const [matchesLoading, setMatchesLoading] = useState(false);
  const [matchesFailed, setMatchesFailed] = useState<{ res: Parameters<typeof errorText>[0]; more: boolean } | null>(null);
  const matchesReq = useRef(0);
  const [expanded, setExpanded] = useState<string | null>(null);

  const loadStats = useCallback(
    async (force = false) => {
      const id = ++statsReq.current;
      if (!selectedId) {
        setStatsLoading(false);
        return;
      }
      const cacheKey = `${selectedId}:${win}`;
      const cached = force ? undefined : statsCache.current.get(cacheKey);
      if (cached) {
        setStatsFailed(null);
        setStatsLoading(false);
        setStatsState({ id: selectedId, data: cached });
        return;
      }
      setStatsLoading(true);
      setStatsFailed(null);
      const res = await call<AdminPlayerStats>(
        "GET",
        `/api/v1/admin/players/${encodeURIComponent(selectedId)}/stats?window=${win}`
      );
      if (id !== statsReq.current) return;
      setStatsLoading(false);
      if (!res || !res.ok || !res.body) {
        setStatsFailed({ res });
        return;
      }
      statsCache.current.set(cacheKey, res.body);
      setStatsState({ id: selectedId, data: res.body });
    },
    [call, selectedId, win]
  );

  const loadMatches = useCallback(
    async (more: boolean) => {
      const id = ++matchesReq.current;
      if (!selectedId) {
        setMatchesLoading(false);
        return;
      }
      setMatchesLoading(true);
      setMatchesFailed(null);
      const qs = new URLSearchParams({ limit: "50" });
      const cur = cursorRef.current;
      if (more && cur) {
        qs.set("before_started", String(cur.before_started));
        qs.set("before_id", cur.before_id);
      }
      const res = await call<AdminPlayerMatchesResponse>(
        "GET",
        `/api/v1/admin/players/${encodeURIComponent(selectedId)}/matches?${qs.toString()}`
      );
      if (id !== matchesReq.current) return;
      setMatchesLoading(false);
      if (!res || !res.ok || !res.body) {
        setMatchesFailed({ res, more });
        return;
      }
      const page = Array.isArray(res.body.matches) ? res.body.matches : [];
      setMatches((prev) => {
        const base = more ? prev : [];
        const seen = new Set(base.map((m) => m.match_id));
        return [...base, ...page.filter((m) => !seen.has(m.match_id))];
      });
      cursorRef.current = res.body.next_cursor ?? null;
      setHasMore(Boolean(res.body.next_cursor));
    },
    [call, selectedId]
  );

  // New selection: drop the previous player's rows and cached windows.
  useEffect(() => {
    statsCache.current.clear();
    setMatches([]);
    cursorRef.current = null;
    setHasMore(false);
    setExpanded(null);
  }, [selectedId]);

  const lastRefresh = useRef(refreshNonce);
  useEffect(() => {
    const forced = lastRefresh.current !== refreshNonce;
    lastRefresh.current = refreshNonce;
    if (forced) statsCache.current.clear();
    void loadStats(forced);
  }, [loadStats, refreshNonce]);

  useEffect(() => {
    void loadMatches(false);
  }, [loadMatches, refreshNonce]);

  const tooltip = chartTooltipStyle(tokens);
  const axisTick = { fill: tokens.chartAxis, fontSize: 10 };
  const colors = seriesColors(tokens);
  const trendRows = useMemo(() => {
    const pts = stats?.rating_trend ?? [];
    if (!pts.length) return [];
    const byDay = new Map(pts.map((d) => [d.day, d]));
    const step = stats?.bucket_sec && stats.bucket_sec > 0 ? stats.bucket_sec : 86400;
    const withYear = pts[pts.length - 1].day - pts[0].day > 330 * 86400;
    const out: Array<{ label: string; rating: number | null; battles: number }> = [];
    for (let d = pts[0].day; d <= pts[pts.length - 1].day; d += step) {
      const p = byDay.get(d);
      out.push({ label: utcDayLabel(d, withYear), rating: p?.avg_rating ?? null, battles: p?.battles ?? 0 });
    }
    return out;
  }, [stats]);
  const trendSummary = useMemo(() => {
    const vals = (stats?.rating_trend ?? []).map((d) => d.avg_rating).filter((v): v is number => v !== null);
    if (!vals.length) return "";
    return zh
      ? `${vals.length} 天有对局，日均评分 ${Math.min(...vals).toFixed(1)}–${Math.max(...vals).toFixed(1)}`
      : `${vals.length} days with battles; daily average ${Math.min(...vals).toFixed(1)}–${Math.max(...vals).toFixed(1)}`;
  }, [stats, zh]);
  const classRows = useMemo(
    () =>
      Object.entries(stats?.by_class ?? {}).map(([k, v]) => ({
        label: CLASS_LABEL[k] ? (zh ? CLASS_LABEL[k][0] : CLASS_LABEL[k][1]) : k,
        avg: v.avg_rating,
        count: v.count,
      })),
    [stats, zh]
  );

  const windows = adminWindowOptions(zh);
  const trendBucket = bucketWord(stats?.bucket_sec, zh);

  return (
    <div className="grid grid-cols-1 md:grid-cols-[240px_minmax(0,1fr)] lg:grid-cols-[280px_minmax(0,1fr)] gap-3" data-testid="admin-players">
      {/* ---------- search / list ---------- */}
      <div className="card p-3 space-y-2 min-w-0">
        <label className="relative block">
          <span className="sr-only">{zh ? "搜索玩家" : "Search players"}</span>
          <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" aria-hidden="true" />
          <input
            type="search"
            className="field w-full !pl-8"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={zh ? "昵称 / WG ID / 邮箱 / Discord" : "Nickname / WG id / email / Discord"}
            data-testid="admin-player-search"
          />
        </label>
        <div className="sr-only" aria-live="polite">
          {results && !searching ? (zh ? `${results.length} 个结果` : `${results.length} results`) : ""}
        </div>
        {searchFailed || (searching && !results) ? (
          <PanelState loading={searching} error={searchFailed ? errorText(searchFailed.res, zh) : null} empty={false} zh={zh} onRetry={() => void runSearch()} height={80} />
        ) : results && results.length === 0 ? (
          <div className="text-[12px] text-[var(--text-muted)] py-4 text-center">{zh ? "没有匹配的玩家" : "No matching players"}</div>
        ) : (
          <ul className={`space-y-0.5 ${searching ? "opacity-60" : ""}`} aria-label={zh ? "玩家" : "Players"} aria-busy={searching}>
            {(results ?? []).map((p) => {
              const label = p.display_name || p.email || p.discord_username || p.account_id;
              const on = p.account_id === selectedId;
              return (
                <li key={p.account_id}>
                  <button
                    type="button"
                    aria-current={on ? "true" : undefined}
                    onClick={() => onSelect({ account_id: p.account_id, label })}
                    className={`w-full text-left rounded-[6px] px-2 py-1.5 cursor-pointer ${on ? "bg-[var(--bg-subtle)]" : "hover:bg-[var(--bg-subtle)]"}`}
                  >
                    <div className="flex items-baseline justify-between gap-2">
                      <span className={`text-[12.5px] truncate ${on ? "font-semibold" : ""}`}>{label}</span>
                      <span className="text-[11px] text-[var(--text-muted)] num shrink-0">{p.matches_count.toLocaleString()}</span>
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)] truncate">
                      {p.bindings.length ? p.bindings.map((b) => `${b.nickname} (${b.realm.toUpperCase()})`).join(" · ") : zh ? "未绑定 WG 账号" : "No WG account bound"}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* ---------- detail ---------- */}
      <div className="space-y-3 min-w-0">
        {!selectedId ? (
          <div className="card p-6 text-center text-[12px] text-[var(--text-muted)]">{zh ? "选择左侧玩家查看统计" : "Pick a player to see their statistics"}</div>
        ) : (
          <>
            <div className="card p-3.5 space-y-2 min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <div className="min-w-0">
                  <div className="text-[14px] font-semibold truncate">{stats?.account.display_name || stats?.account.email || selectedLabel || selectedId}</div>
                  {stats && (
                    <div className="text-[11px] text-[var(--text-muted)] flex flex-wrap gap-x-3">
                      {stats.account.email && <span>{stats.account.email}</span>}
                      {stats.account.discord_username && <span>Discord: {stats.account.discord_username}</span>}
                      <span>{zh ? "注册" : "Joined"} {fmtTime(stats.account.created_at, zh)}</span>
                      <span>{zh ? "最近登录" : "Last login"} {fmtTime(stats.account.last_login_at, zh)}</span>
                      <span>
                        {zh ? "会话" : "Sessions"} {stats.sessions.active}
                        {stats.sessions.devices.length ? ` (${stats.sessions.devices.join(", ")})` : ""}
                      </span>
                      <span>
                        {stats.bindings.length
                          ? stats.bindings.map((b) => `${b.nickname} · ${b.realm.toUpperCase()} · ${b.account_id}`).join(" | ")
                          : zh ? "未绑定 WG 账号" : "No WG account bound"}
                      </span>
                    </div>
                  )}
                </div>
                {onFilter && (
                  <button
                    type="button"
                    className="btn ml-auto"
                    data-testid="admin-player-filter-toggle"
                    onClick={() =>
                      filterId === selectedId
                        ? onFilter(null)
                        : onFilter({
                            account_id: selectedId,
                            label:
                              stats?.account.display_name ||
                              stats?.account.email ||
                              stats?.account.discord_username ||
                              selectedLabel ||
                              selectedId,
                          })
                    }
                  >
                    {filterId === selectedId
                      ? zh ? "取消全局筛选" : "Stop filtering"
                      : zh ? "按此玩家筛选全部标签页" : "Filter all tabs by this player"}
                  </button>
                )}
                <div className={`${onFilter ? "" : "ml-auto "}inline-flex rounded-[6px] border border-[var(--border-color)] overflow-hidden`} role="group" aria-label={zh ? "时间范围" : "Time window"}>
                  {windows.map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={win === id}
                      onClick={() => setWin(id)}
                      className={`px-2.5 py-1 text-[12px] whitespace-nowrap cursor-pointer ${win === id ? "bg-[var(--bg-subtle)] font-semibold" : "text-[var(--text-secondary)]"}`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              {stats?.truncated && (
                <div className="text-[11px] text-[var(--warning)]">{zh ? "对局过多，仅统计最近 2000 局。" : "Only the latest 2,000 matches are counted."}</div>
              )}
            </div>

            {statsFailed || (statsLoading && !stats) ? (
              <div className="card p-3.5">
                <PanelState loading={statsLoading} error={statsFailed ? errorText(statsFailed.res, zh) : null} empty={false} zh={zh} onRetry={() => void loadStats(true)} height={120} />
              </div>
            ) : stats ? (
              <div className={`space-y-3 ${statsLoading ? "opacity-60" : ""}`}>
                <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
                  {[
                    { k: "battles", l: zh ? "对局" : "Battles", v: stats.battles.toLocaleString() },
                    { k: "wr", l: zh ? "胜率" : "Win rate", v: fmtPct(stats.win_rate), n: zh ? `${stats.known_outcomes} 局已知结果` : `${stats.known_outcomes} known outcomes` },
                    { k: "rating", l: zh ? "平均评分" : "Avg rating", v: stats.avg_rating?.toFixed(1) ?? "—" },
                    { k: "pr", l: zh ? "平均贡献PR" : "Avg Impact PR", v: stats.avg_impact_pr?.toLocaleString() ?? "—" },
                    { k: "replay", l: zh ? "回放覆盖" : "Replay coverage", v: fmtPct(stats.replay_coverage) },
                    {
                      k: "ai",
                      l: zh ? "AI 复盘" : "AI reviews",
                      v: stats.ai.ready.toLocaleString(),
                      n: zh ? `回退 ${stats.ai.failed} · 管理员重生成 ${stats.ai.admin_regenerations}` : `${stats.ai.failed} fallback · ${stats.ai.admin_regenerations} admin regen`,
                    },
                  ].map((t) => (
                    <div key={t.k} className="card p-3.5 flex flex-col gap-1 min-w-0" data-testid={`admin-player-kpi-${t.k}`}>
                      <span className="meta truncate" title={t.l}>{t.l}</span>
                      <span className="kpi-value num">{t.v}</span>
                      {t.n && <span className="text-[11px] text-[var(--text-muted)] truncate" title={t.n}>{t.n}</span>}
                    </div>
                  ))}
                </div>

                <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
                  <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-player-trend">
                    <figcaption id="admin-player-trend" className="text-[12px] font-semibold mb-2">
                      {zh ? `${trendBucket.adj}平均评分` : `Average rating ${trendBucket.adj}`}
                      <span className="sr-only">. {trendSummary}</span>
                    </figcaption>
                    {trendRows.length === 0 ? (
                      <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void loadStats()} />
                    ) : (
                      <div className="h-[170px] w-full">
                        <ResponsiveContainer width="100%" height="100%">
                          <LineChart data={trendRows} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                            <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                            <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                            <YAxis domain={[0, 10]} tick={axisTick} axisLine={false} tickLine={false} />
                            <ReferenceLine y={5} stroke={tokens.textMuted} strokeDasharray="4 4" />
                            <Tooltip {...tooltip} />
                            <Line dataKey="rating" name={zh ? "评分" : "Rating"} stroke={colors[0]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </figure>
                  <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-player-class">
                    <figcaption id="admin-player-class" className="text-[12px] font-semibold mb-2">{zh ? "各舰种平均评分" : "Average rating by class"}</figcaption>
                    {classRows.length === 0 ? (
                      <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void loadStats()} />
                    ) : (
                      <div className="h-[170px] w-full">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart data={classRows} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
                            <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                            <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                            <YAxis domain={[0, 10]} tick={axisTick} axisLine={false} tickLine={false} />
                            <ReferenceLine y={5} stroke={tokens.textMuted} strokeDasharray="4 4" />
                            <Tooltip {...tooltip} cursor={{ fill: tokens.bgSubtle }} />
                            <Bar dataKey="avg" name={zh ? "平均评分" : "Avg rating"} fill={colors[1]} isAnimationActive={false} />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </figure>
                </div>

                <div className="card overflow-x-auto">
                  <table className="w-full text-[12px]">
                    <caption className="text-left text-[12px] font-semibold px-3.5 pt-3 pb-1">{zh ? "常用舰船" : "Top ships"}</caption>
                    <thead>
                      <tr className="text-[var(--text-muted)] text-left">
                        <th className="px-3.5 py-1.5 font-medium">{zh ? "舰船" : "Ship"}</th>
                        <th className="px-2 py-1.5 font-medium text-right">{zh ? "对局" : "Battles"}</th>
                        <th className="px-2 py-1.5 font-medium text-right">{zh ? "平均评分" : "Avg rating"}</th>
                        <th className="px-3.5 py-1.5 font-medium text-right">{zh ? "胜率" : "Win rate"}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.top_ships.length === 0 ? (
                        <tr>
                          <td colSpan={4} className="px-3.5 py-3 text-center text-[var(--text-muted)]">{zh ? "此时间段内没有对局" : "No battles in this window"}</td>
                        </tr>
                      ) : (
                        stats.top_ships.map((s) => (
                          <tr key={s.ship_id} className="border-t border-[var(--border-color)]">
                            <td className="px-3.5 py-1.5">
                              <span className="num font-semibold mr-1">{s.tier ?? ""}</span>
                              {(zh ? s.name_zh : s.name_en) || s.name_en || s.ship_id}
                            </td>
                            <td className="px-2 py-1.5 text-right num">{s.count}</td>
                            <td className="px-2 py-1.5 text-right num">{s.avg_rating?.toFixed(1) ?? "—"}</td>
                            <td className="px-3.5 py-1.5 text-right num">{fmtPct(s.win_rate)}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            <div className="card overflow-x-auto">
              <table className="w-full text-[12px]" data-testid="admin-player-matches">
                <caption className="text-left text-[12px] font-semibold px-3.5 pt-3 pb-1">{zh ? "对局记录（全部时间）" : "Matches (all time)"}</caption>
                <thead>
                  <tr className="text-[var(--text-muted)] text-left">
                    <th className="px-3.5 py-1.5 font-medium">{zh ? "时间" : "When"}</th>
                    <th className="px-2 py-1.5 font-medium">{zh ? "舰船" : "Ship"}</th>
                    <th className="px-2 py-1.5 font-medium">{zh ? "地图" : "Map"}</th>
                    <th className="px-2 py-1.5 font-medium">{zh ? "结果" : "Result"}</th>
                    <th className="px-2 py-1.5 font-medium text-right">{zh ? "评分" : "Rating"}</th>
                    <th className="px-2 py-1.5 font-medium">{zh ? "回放" : "Replay"}</th>
                    <th className="px-3.5 py-1.5 font-medium">AI</th>
                  </tr>
                </thead>
                <tbody>
                  {matches.map((m) => {
                    const open = expanded === m.match_id;
                    return (
                      <React.Fragment key={m.match_id}>
                        <tr className="border-t border-[var(--border-color)]">
                          <td className="px-3.5 py-1.5 whitespace-nowrap">
                            <button
                              type="button"
                              aria-expanded={open}
                              aria-controls={`admin-match-detail-${m.match_id}`}
                              aria-label={`${zh ? "详情" : "Details for"} ${(zh ? m.ship_name_zh : m.ship_name_en) || m.ship_name_en || ""} ${fmtTime(m.started_at, zh)}`}
                              onClick={() => setExpanded(open ? null : m.match_id)}
                              className="cursor-pointer text-[var(--accent-text)] hover:underline"
                            >
                              {fmtTime(m.started_at, zh)}
                            </button>
                          </td>
                          <td className="px-2 py-1.5 whitespace-nowrap">
                            <span className="num font-semibold mr-1">{m.tier ?? ""}</span>
                            {(zh ? m.ship_name_zh : m.ship_name_en) || m.ship_name_en || "—"}
                          </td>
                          <td className="px-2 py-1.5 truncate max-w-[140px]">{m.map || "—"}</td>
                          <td className="px-2 py-1.5">{outcomeText(m.outcome, zh)}</td>
                          <td className="px-2 py-1.5 text-right num font-semibold text-[var(--text-primary)] whitespace-nowrap">
                            {m.rating !== null && m.rating_color && (
                              <span className="inline-block w-2 h-2 rounded-full mr-1.5 align-middle" style={{ background: m.rating_color }} aria-hidden="true" />
                            )}
                            {m.rating !== null ? m.rating.toFixed(1) : "—"}
                          </td>
                          <td className="px-2 py-1.5">{m.replay ? "✓" : "—"}</td>
                          <td className="px-3.5 py-1.5">{aiText(m.ai_status, zh)}</td>
                        </tr>
                        {open && (
                          <tr id={`admin-match-detail-${m.match_id}`}>
                            <td colSpan={7} className="px-3.5 pb-2 text-[11.5px] text-[var(--text-secondary)]">
                              {zh ? "伤害" : "Damage"} {m.damage?.toLocaleString() ?? "—"} · {zh ? "击杀" : "Kills"} {m.frags ?? "—"} ·{" "}
                              {zh ? "贡献PR" : "Impact PR"} {m.impact_pr?.toLocaleString() ?? "—"} · {m.realm.toUpperCase()} · {m.status} ·{" "}
                              <span className="font-mono">{m.match_id}</span>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
              {matchesFailed ? (
                <PanelState loading={false} error={errorText(matchesFailed.res, zh)} empty={false} zh={zh} onRetry={() => void loadMatches(matchesFailed.more)} height={80} />
              ) : matches.length === 0 && matchesLoading ? (
                <div className="p-3"><PanelState loading empty={false} error={null} zh={zh} onRetry={() => {}} height={60} /></div>
              ) : matches.length === 0 ? (
                <div className="px-3.5 py-3 text-center text-[12px] text-[var(--text-muted)]">{zh ? "没有对局记录" : "No matches"}</div>
              ) : null}
              {hasMore && matches.length > 0 && !matchesFailed && (
                <div className="p-2 text-center">
                  <button type="button" className="btn" disabled={matchesLoading} onClick={() => void loadMatches(true)}>
                    {matchesLoading ? (zh ? "加载中…" : "Loading…") : zh ? "加载更多" : "Load more"}
                  </button>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function outcomeText(o: string, zh: boolean): string {
  if (o === "win") return zh ? "胜" : "Win";
  if (o === "loss") return zh ? "负" : "Loss";
  if (o === "draw") return zh ? "平" : "Draw";
  return "—";
}

function aiText(s: AdminPlayerMatch["ai_status"], zh: boolean): string {
  if (s === "ready") return zh ? "已生成" : "ready";
  if (s === "failed") return zh ? "回退" : "fallback";
  if (s === "pending") return zh ? "生成中" : "pending";
  return "—";
}
