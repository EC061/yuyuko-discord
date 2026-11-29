import React, { useEffect, useState } from "react";
import { Search, Dices, Plus, Trash2, Trophy, Users, History, Anchor, BarChart3, Clock, Medal, Loader2, Inbox } from "lucide-react";
import { apiRequest } from "../lib/bridge";
import { formatTier } from "../lib/radarMath";
import type { Lang, Realm } from "../types";

export type ParityTab = "overview" | "ship" | "recent" | "feed" | "rank" | "clan" | "roll";

interface Props {
  lang: Lang;
  tab: ParityTab;
  defaultRealm: Realm;
}

export const ParityViews: React.FC<Props> = ({ lang, tab, defaultRealm }) => {
  const zh = lang === "zh";
  const [realm, setRealm] = useState<Realm>(defaultRealm);
  const [nickname, setNickname] = useState("");
  const [shipQuery, setShipQuery] = useState("");
  const [days, setDays] = useState(7);
  const [clanTag, setClanTag] = useState("");
  const [rollTier, setRollTier] = useState<string>("");
  const [rollType, setRollType] = useState<string>("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<any>(null);

  // Feed + Follows state
  const [follows, setFollows] = useState<any[]>([]);
  const [feedItems, setFeedItems] = useState<any[]>([]);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [followInput, setFollowInput] = useState("");

  useEffect(() => {
    setError(null);
    setData(null);
    if (tab === "overview") {
      void fetchOverview();
    } else if (tab === "recent") {
      void fetchRecent(days);
    } else if (tab === "feed") {
      void loadFeedAndFollows();
    }
  }, [tab]);

  async function fetchOverview() {
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ lang });
    if (nickname.trim()) {
      qs.set("realm", realm);
      qs.set("nickname", nickname.trim());
    }
    const res = await apiRequest("GET", `/api/v1/stats/overview?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(String(res.body?.detail || `Error ${res.status}`));
    setLoading(false);
  }

  async function fetchShip() {
    if (!shipQuery.trim()) return;
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ ship_query: shipQuery.trim(), lang });
    if (nickname.trim()) {
      qs.set("realm", realm);
      qs.set("nickname", nickname.trim());
    }
    const res = await apiRequest("GET", `/api/v1/stats/ship?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(typeof res.body?.detail === "string" ? res.body.detail : JSON.stringify(res.body?.detail));
    setLoading(false);
  }

  async function fetchRecent(d: number) {
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ days: String(d), lang });
    if (nickname.trim()) {
      qs.set("realm", realm);
      qs.set("nickname", nickname.trim());
    }
    const res = await apiRequest("GET", `/api/v1/stats/recent?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(String(res.body?.detail || `Error ${res.status}`));
    setLoading(false);
  }

  async function fetchRank() {
    if (!shipQuery.trim()) return;
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ realm, ship_query: shipQuery.trim(), lang });
    const res = await apiRequest("GET", `/api/v1/stats/ship-rank?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(typeof res.body?.detail === "string" ? res.body.detail : JSON.stringify(res.body?.detail));
    setLoading(false);
  }

  async function fetchClan() {
    if (!clanTag.trim()) return;
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ realm, tag: clanTag.trim() });
    const res = await apiRequest("GET", `/api/v1/stats/clan?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(String(res.body?.detail || `Error ${res.status}`));
    setLoading(false);
  }

  async function doRoll() {
    setLoading(true);
    setError(null);
    const qs = new URLSearchParams({ lang });
    if (rollTier) qs.set("tier", rollTier);
    if (rollType) qs.set("ship_type", rollType);
    const res = await apiRequest("GET", `/api/v1/ships/roll?${qs.toString()}`);
    if (res.ok) setData(res.body);
    else setError(String(res.body?.detail || `Error ${res.status}`));
    setLoading(false);
  }

  async function loadFeedAndFollows(cursor?: number) {
    setLoading(true);
    setError(null);
    const fRes = await apiRequest<any>("GET", "/api/v1/follows");
    if (fRes.ok) setFollows(fRes.body.follows || []);
    const qs = new URLSearchParams({ lang, limit: "15" });
    if (cursor) qs.set("before_group_id", String(cursor));
    const feedRes = await apiRequest<any>("GET", `/api/v1/feed?${qs.toString()}`);
    if (feedRes.ok) {
      setFeedItems((prev) => (cursor ? [...prev, ...(feedRes.body.items || [])] : feedRes.body.items || []));
      setNextCursor(feedRes.body.next_cursor ?? null);
    }
    setLoading(false);
  }

  async function handleAddFollow() {
    if (!followInput.trim()) return;
    const res = await apiRequest("POST", "/api/v1/follows", { realm, nickname: followInput.trim() });
    if (res.ok) {
      setFollowInput("");
      await loadFeedAndFollows();
    } else {
      setError(String(res.body?.detail || "Follow failed"));
    }
  }

  async function handleRemoveFollow(r: string, aid: number) {
    await apiRequest("DELETE", `/api/v1/follows/${r}/${aid}`);
    await loadFeedAndFollows();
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

  return (
    <div className="h-full overflow-y-auto p-5 space-y-4" key={tab}>
      <div className="flex items-center gap-2.5 animate-in">
        <div className="w-8 h-8 rounded-lg bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center">
          {meta.icon}
        </div>
        <div>
          <h1 className="text-base font-extrabold tracking-tight leading-tight">{meta.title}</h1>
          <p className="text-[11px] text-[var(--text-muted)]">{meta.hint}</p>
        </div>
      </div>

      {/* Shared Query Bar */}
      {tab !== "feed" && tab !== "roll" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (tab === "overview") void fetchOverview();
            else if (tab === "ship") void fetchShip();
            else if (tab === "recent") void fetchRecent(days);
            else if (tab === "rank") void fetchRank();
            else if (tab === "clan") void fetchClan();
          }}
          className="flex flex-wrap items-center gap-2 card p-3"
        >
          <select
            value={realm}
            onChange={(e) => setRealm(e.target.value as Realm)}
            className="px-2.5 py-1.5 field text-xs font-semibold"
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

          {tab === "recent" && (
            <select
              value={days}
              onChange={(e) => {
                const d = Number(e.target.value);
                setDays(d);
                void fetchRecent(d);
              }}
              className="px-2.5 py-1.5 field text-xs"
            >
              {[1, 7, 14, 30, 90].map((d) => (
                <option key={d} value={d}>
                  {zh ? `最近 ${d} 天` : `Last ${d}d`}
                </option>
              ))}
            </select>
          )}

          {tab === "clan" && (
            <input
              value={clanTag}
              onChange={(e) => setClanTag(e.target.value)}
              placeholder={zh ? "军团 TAG（如 SQ8）" : "Clan TAG"}
              className="px-3 py-1.5 field text-xs w-44 uppercase"
            />
          )}

          <button
            type="submit"
            disabled={loading}
            className="px-4 py-1.5 rounded-lg bg-[var(--accent)] hover:brightness-110 active:translate-y-px text-[var(--accent-fg)] transition text-xs font-semibold flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
          >
            {!loading && <Search className="w-3.5 h-3.5" />}
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : null}
            {loading ? (zh ? "查询中..." : "Loading...") : zh ? "查询" : "Search"}
          </button>
        </form>
      )}

      {error && (
        <div className="alert alert-danger animate-in">
          {error}
        </div>
      )}

      {loading && !data && tab !== "feed" && (
        <div className="space-y-3">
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
        <div className="space-y-4">
          <div className="card rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="text-xl font-extrabold">
                {data.clan_tag ? `[${data.clan_tag}] ` : ""}
                {data.nickname}
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                {data.realm?.toUpperCase()} · {zh ? "最后战斗" : "Last Battle"}: {data.last_battle_str}
              </div>
            </div>
            <div className="flex items-center gap-6">
              <div className="text-center">
                <div className="text-[10px] text-[var(--text-muted)]">PR</div>
                <div className="text-2xl font-black" style={{ color: data.pvp.pr_color }}>
                  {data.pvp.pr}
                </div>
              </div>
              <div className="text-center">
                <div className="text-[10px] text-[var(--text-muted)]">{zh ? "胜率" : "Win Rate"}</div>
                <div className="text-xl font-bold" style={{ color: data.pvp.win_rate_color }}>
                  {data.pvp.win_rate}%
                </div>
              </div>
              <div className="text-center">
                <div className="text-[10px] text-[var(--text-muted)]">{zh ? "场均伤害" : "Avg DMG"}</div>
                <div className="text-xl font-bold">{data.pvp.avg_damage.toLocaleString()}</div>
              </div>
              <div className="text-center">
                <div className="text-[10px] text-[var(--text-muted)]">{zh ? "场次" : "Battles"}</div>
                <div className="text-xl font-bold">{data.pvp.battles.toLocaleString()}</div>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-4 gap-3">
            {(["pvp_solo", "pvp_div2", "pvp_div3", "rank_solo"] as const).map((m) => {
              const row = data.modes?.[m];
              if (!row) return null;
              return (
                <div key={m} className="card p-3">
                  <div className="text-xs font-bold text-[var(--text-secondary)] uppercase">{m}</div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="text-lg font-extrabold" style={{ color: row.pr_color }}>
                      {row.pr} PR
                    </span>
                    <span className="text-xs font-semibold" style={{ color: row.win_rate_color }}>
                      {row.win_rate}%
                    </span>
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] mt-1">
                    {row.battles} {zh ? "场" : "gms"} · {row.avg_damage.toLocaleString()} {zh ? "伤" : "dmg"}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="card overflow-hidden">
            <div className="px-4 py-2.5 bg-[var(--bg-subtle)] border-b border-[var(--border-color)] text-xs font-bold">
              {zh ? "常用战舰" : "Top Ships"}
            </div>
            <table className="w-full text-xs">
              <thead className="text-[10px] text-[var(--text-muted)] border-b border-[var(--border-color)]">
                <tr>
                  <th className="text-left px-3 py-2">{zh ? "战舰" : "Ship"}</th>
                  <th className="text-right px-3 py-2">{zh ? "场次" : "Battles"}</th>
                  <th className="text-right px-3 py-2">{zh ? "胜率" : "WR"}</th>
                  <th className="text-right px-3 py-2">{zh ? "场均" : "Avg DMG"}</th>
                  <th className="text-right px-3 py-2">PR</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-color)]">
                {(data.top_ships || []).map((s: any) => (
                  <tr key={s.ship_id} className="row-hover">
                    <td className="px-3 py-2 font-semibold">
                      {formatTier(s.tier)} {s.name}
                    </td>
                    <td className="px-3 py-2 text-right font-mono">{s.battles}</td>
                    <td className="px-3 py-2 text-right font-bold" style={{ color: s.win_rate_color }}>
                      {s.win_rate}%
                    </td>
                    <td className="px-3 py-2 text-right font-mono">{s.avg_damage.toLocaleString()}</td>
                    <td className="px-3 py-2 text-right font-bold" style={{ color: s.pr_color }}>
                      {s.pr}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Single Ship */}
      {tab === "ship" && data && (
        <div className="card rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <div className="text-lg font-extrabold flex items-center gap-2">
                <Anchor className="w-5 h-5 text-[var(--accent-text)]" />
                {formatTier(data.ship_tier)} {data.ship_name}
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                {data.clan_tag ? `[${data.clan_tag}] ` : ""}
                {data.nickname} · {data.realm?.toUpperCase()}
              </div>
            </div>
            <div className="text-right">
              <div className="text-2xl font-black" style={{ color: data.pvp.pr_color }}>
                {data.pvp.pr} PR
              </div>
              <div className="text-xs font-semibold" style={{ color: data.pvp.win_rate_color }}>
                {data.pvp.win_rate}% ({data.pvp.battles} {zh ? "场" : "gms"})
              </div>
            </div>
          </div>
          <div className="grid grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded-xl bg-[var(--bg-subtle)]">
              <div className="text-[var(--text-muted)]">{zh ? "场均伤害" : "Avg DMG"}</div>
              <div className="text-base font-bold">{data.pvp.avg_damage.toLocaleString()}</div>
            </div>
            <div className="p-3 rounded-xl bg-[var(--bg-subtle)]">
              <div className="text-[var(--text-muted)]">{zh ? "最高伤害" : "Max DMG"}</div>
              <div className="text-base font-bold">{data.max_damage.toLocaleString()}</div>
            </div>
            <div className="p-3 rounded-xl bg-[var(--bg-subtle)]">
              <div className="text-[var(--text-muted)]">{zh ? "场均击杀 / 最高" : "Avg / Max Frags"}</div>
              <div className="text-base font-bold">
                {data.pvp.avg_frags} / {data.max_frags}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-[var(--bg-subtle)]">
              <div className="text-[var(--text-muted)]">{zh ? "主炮命中" : "Hit Ratio"}</div>
              <div className="text-base font-bold">{data.pvp.hit_ratio}%</div>
            </div>
          </div>
        </div>
      )}

      {/* Recent Stats */}
      {tab === "recent" && data && (
        <div className="space-y-4">
          <div className="card rounded-2xl p-5 flex items-center justify-between">
            <div>
              <div className="text-lg font-bold">
                {data.nickname} · {zh ? `最近 ${data.days} 天` : `Last ${data.days} Days`}
              </div>
              <div className="text-xs text-[var(--text-muted)]">
                {zh ? "对比基准日" : "Since"}: {data.since_date}
              </div>
            </div>
            <div className="flex items-center gap-6">
              <div>
                <div className="text-[10px] text-[var(--text-muted)]">PR</div>
                <div className="text-2xl font-black" style={{ color: data.summary.pr_color }}>
                  {data.summary.pr}
                </div>
              </div>
              <div>
                <div className="text-[10px] text-[var(--text-muted)]">{zh ? "胜率" : "WR"}</div>
                <div className="text-xl font-bold" style={{ color: data.summary.win_rate_color }}>
                  {data.summary.win_rate}%
                </div>
              </div>
              <div>
                <div className="text-[10px] text-[var(--text-muted)]">{zh ? "场次" : "Battles"}</div>
                <div className="text-xl font-bold">{data.summary.battles}</div>
              </div>
            </div>
          </div>
          <div className="card overflow-hidden">
            <table className="w-full text-xs">
              <thead className="bg-[var(--bg-subtle)] text-[10px] text-[var(--text-muted)]">
                <tr>
                  <th className="text-left px-3 py-2">{zh ? "战舰" : "Ship"}</th>
                  <th className="text-right px-3 py-2">{zh ? "场次" : "Battles"}</th>
                  <th className="text-right px-3 py-2">{zh ? "胜率" : "WR"}</th>
                  <th className="text-right px-3 py-2">{zh ? "场均" : "Avg DMG"}</th>
                  <th className="text-right px-3 py-2">PR</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-color)]">
                {(data.ships || []).map((s: any) => (
                  <tr key={s.ship_id} className="row-hover">
                    <td className="px-3 py-2 font-semibold">
                      {formatTier(s.tier)} {s.name}
                    </td>
                    <td className="px-3 py-2 text-right font-mono">{s.battles}</td>
                    <td className="px-3 py-2 text-right font-bold" style={{ color: s.win_rate_color }}>
                      {s.win_rate}%
                    </td>
                    <td className="px-3 py-2 text-right font-mono">{s.avg_damage.toLocaleString()}</td>
                    <td className="px-3 py-2 text-right font-bold" style={{ color: s.pr_color }}>
                      {s.pr}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
                placeholder={zh ? "输入玩家昵称关注" : "Nickname to follow"}
                className="flex-1 px-2.5 py-1.5 field text-xs"
              />
              <button
                onClick={handleAddFollow}
                className="px-2.5 py-1.5 rounded-lg bg-[var(--accent)] hover:brightness-110 text-[var(--accent-fg)] transition cursor-pointer"
              >
                <Plus className="w-4 h-4" />
              </button>
            </div>
            <div className="divide-y divide-[var(--border-color)] text-xs">
              {follows.map((f) => (
                <div key={`${f.realm}-${f.account_id}`} className="py-2 flex items-center justify-between">
                  <div>
                    <span className="font-semibold">{f.nickname}</span>
                    <span className="ml-1.5 text-[10px] text-[var(--text-muted)] uppercase">{f.realm}</span>
                  </div>
                  <button
                    onClick={() => handleRemoveFollow(f.realm, f.account_id)}
                    className="text-[var(--danger)] opacity-60 hover:opacity-100 cursor-pointer"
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
            {feedItems.map((g) => (
              <div
                key={g.id}
                className="card p-4 space-y-2"
              >
                <div className="flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2">
                    <span
                      className={`px-2 py-0.5 rounded-full font-bold ${
                        g.is_win ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : "bg-red-500/15 text-red-700 dark:text-red-300"
                      }`}
                    >
                      {g.is_win ? (zh ? "胜利" : "WIN") : zh ? "失败" : "LOSS"}
                    </span>
                    <span className="font-semibold uppercase">
                      {g.realm} · {g.battle_type}
                    </span>
                    <span className="text-[var(--text-muted)]">Match #{g.id}</span>
                  </div>
                  <span className="text-[var(--text-muted)] font-mono">
                    {new Date(g.battle_time * 1000).toLocaleString()}
                  </span>
                </div>
                <div className="divide-y divide-[var(--border-color)] text-xs">
                  {g.records.map((r: any) => (
                    <div key={r.id} className="py-1.5 flex items-center justify-between">
                      <div>
                        <span className="font-semibold">
                          {r.clan_tag ? `[${r.clan_tag}] ` : ""}
                          {r.nickname}
                        </span>
                        <span className="ml-2 text-[var(--text-secondary)]">
                          {formatTier(r.ship_tier)} {r.ship_name}
                        </span>
                      </div>
                      <div className="flex items-center gap-4 font-mono">
                        <span>{r.damage_delta.toLocaleString()} DMG</span>
                        <span>{r.frags_delta} K</span>
                        <span className="font-bold text-[var(--accent-text)]">{Math.round(r.pr_value)} PR</span>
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
                onClick={() => loadFeedAndFollows(nextCursor)}
                className="w-full py-2 card text-xs font-semibold cursor-pointer"
              >
                {zh ? "加载更多战报" : "Load Older Battles"}
              </button>
            )}
          </div>
        </div>
      )}

      {/* Ship Rank */}
      {tab === "rank" && data && (
        <div className="card overflow-hidden">
          <div className="px-4 py-3 bg-[var(--bg-subtle)] border-b border-[var(--border-color)] flex items-center justify-between">
            <div className="text-sm font-bold flex items-center gap-2">
              <Trophy className="w-4 h-4 text-amber-500" />
              {formatTier(data.ship.tier)} {data.ship.name} ({data.realm.toUpperCase()})
            </div>
            <span className="text-xs text-[var(--text-muted)]">
              {data.is_global ? (zh ? "Yuyuko 全服榜" : "Global (Yuyuko)") : zh ? "本地追踪榜" : "Local Tracked"}
            </span>
          </div>
          <table className="w-full text-xs">
            <thead className="text-[10px] text-[var(--text-muted)] border-b border-[var(--border-color)]">
              <tr>
                <th className="text-left px-3 py-2">#</th>
                <th className="text-left px-3 py-2">{zh ? "玩家" : "Player"}</th>
                <th className="text-right px-3 py-2">{zh ? "场次" : "Battles"}</th>
                <th className="text-right px-3 py-2">{zh ? "胜率" : "WR"}</th>
                <th className="text-right px-3 py-2">{zh ? "场均" : "Avg DMG"}</th>
                <th className="text-right px-3 py-2">PR</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-color)]">
              {(data.entries || []).map((e: any, i: number) => (
                <tr key={i} className="row-hover">
                  <td className="px-3 py-2 font-mono">{i + 1}</td>
                  <td className="px-3 py-2 font-semibold">
                    {e.clan_tag ? `[${e.clan_tag}] ` : ""}
                    {e.nickname}
                  </td>
                  <td className="px-3 py-2 text-right font-mono">{e.battles}</td>
                  <td className="px-3 py-2 text-right font-mono">{e.win_rate}%</td>
                  <td className="px-3 py-2 text-right font-mono">{Math.round(e.avg_damage).toLocaleString()}</td>
                  <td className="px-3 py-2 text-right font-bold">{e.pr}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Clan Info */}
      {tab === "clan" && data && (
        <div className="card rounded-2xl p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <div className="text-lg font-extrabold flex items-center gap-2">
                <Users className="w-5 h-5 text-[var(--accent-text)]" />[{data.tag}] {data.name}
              </div>
              <div className="text-xs text-[var(--text-muted)] mt-0.5">
                {zh ? "军团长" : "Leader"}: {data.leader_name} · {zh ? "成员" : "Members"}: {data.members_count} ·{" "}
                {zh ? "创建于" : "Created"}: {data.created_at_str}
              </div>
            </div>
          </div>
          {data.description && <p className="text-xs text-[var(--text-secondary)]">{data.description}</p>}
          <div className="grid grid-cols-3 gap-2 text-xs">
            {(data.members || []).map((m: any, i: number) => (
              <div key={i} className="p-2 rounded-lg bg-[var(--bg-subtle)] flex justify-between">
                <span className="font-semibold truncate">{m.account_name}</span>
                <span className="text-[10px] text-[var(--text-muted)]">{m.role}</span>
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
              <select
                value={rollTier}
                onChange={(e) => setRollTier(e.target.value)}
                className="w-full px-3 py-2 field"
              >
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
              <select
                value={rollType}
                onChange={(e) => setRollType(e.target.value)}
                className="w-full px-3 py-2 field"
              >
                <option value="">{zh ? "任意舰种" : "Any Class"}</option>
                <option value="Battleship">{zh ? "战列舰 (BB)" : "Battleship"}</option>
                <option value="Cruiser">{zh ? "巡洋舰 (CA/CL)" : "Cruiser"}</option>
                <option value="Destroyer">{zh ? "驱逐舰 (DD)" : "Destroyer"}</option>
                <option value="AirCarrier">{zh ? "航空母舰 (CV)" : "AirCarrier"}</option>
                <option value="Submarine">{zh ? "潜艇 (SS)" : "Submarine"}</option>
              </select>
            </div>
          </div>
          <button
            onClick={doRoll}
            className="w-full py-2.5 rounded-xl bg-[var(--accent)] hover:brightness-110 active:translate-y-px text-[var(--accent-fg)] transition font-semibold text-sm cursor-pointer"
          >
            {zh ? "🎲 抽取一艘战舰" : "🎲 Roll a Random Ship"}
          </button>
          {data && (
            <div className="p-4 rounded-xl bg-[var(--accent-soft)] border border-[color-mix(in_srgb,var(--accent)_22%,transparent)] text-center space-y-1">
              <div className="text-xl font-extrabold">
                {formatTier(data.tier)} {data.name}
              </div>
              <div className="text-xs text-[var(--text-secondary)]">
                {data.ship_type} · {data.nation}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
