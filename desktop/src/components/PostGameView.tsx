import React, { useMemo } from "react";
import { Crown, RefreshCw, TrendingUp, TrendingDown, Ban, Info, Clock, Trophy, ArrowRight, ShieldCheck, Swords, Inbox, Users } from "lucide-react";
import { formatTier, shipDisplayName } from "../lib/radarMath";
import type { Lang, LiveMatch, MatchSummaryItem, RadarPlayer } from "../types";

interface Props {
  lang: Lang;
  match: LiveMatch | null;
  history: MatchSummaryItem[];
  onSelectMatch: (id: string) => void;
  onTriggerPoll: (id: string) => void;
  polling: boolean;
}

function DeltaBadge({ p, zh, large }: { p: RadarPlayer; zh: boolean; large?: boolean }) {
  if (p.post_status !== "exact" || p.rating_delta === null) {
    return <span className="text-[11px] text-[var(--text-muted)]">—</span>;
  }
  const d = p.rating_delta;
  const sign = d >= 0 ? "+" : "";
  const size = large ? "text-sm px-2.5 py-1" : "text-[11px] px-1.5 py-0.5";
  if (p.performance_tag === "overperformer" || p.performance_tag === "underperformer") {
    const over = p.performance_tag === "overperformer";
    const c = over ? "var(--success)" : "var(--danger)";
    return (
      <span
        className={`inline-flex items-center gap-0.5 rounded-full font-bold tnum ${size}`}
        style={{ color: c, background: `color-mix(in srgb, ${c} 14%, transparent)` }}
      >
        {over ? <TrendingUp className="w-3 h-3" /> : <TrendingDown className="w-3 h-3" />}
        Δ{sign}
        {d.toFixed(1)}
        <span className="ml-0.5 text-[10px] font-semibold">{over ? (zh ? "超常" : "Over") : zh ? "失常" : "Under"}</span>
      </span>
    );
  }
  return (
    <span className={`inline-flex items-center rounded-full font-mono text-[var(--text-secondary)] bg-[var(--bg-subtle)] ${size}`}>
      Δ{sign}
      {d.toFixed(1)}
    </span>
  );
}

function ScoreBadge({ value, color, muted }: { value: number | null; color?: string | null; muted?: boolean }) {
  if (value === null) return <span className="inline-block w-9 text-center text-[var(--text-muted)]">⊘</span>;
  if (muted) {
    return (
      <span className="inline-block w-9 py-0.5 rounded-md text-center text-[11px] font-semibold tnum border border-[var(--border-color)] text-[var(--text-secondary)] bg-[var(--bg-subtle)]">
        {value.toFixed(1)}
      </span>
    );
  }
  return (
    <span
      className="inline-block w-10 py-0.5 rounded-md text-center text-white text-xs font-bold tnum"
      style={{ backgroundColor: color || "#64748b", textShadow: "0 1px 1px rgba(0,0,0,0.25)" }}
    >
      {value.toFixed(1)}
    </span>
  );
}

function CoverageStrip({ c, zh }: { c: LiveMatch["coverage"]; zh: boolean }) {
  const total = Math.max(1, c.total_humans);
  const segs = [
    { key: "exact", n: c.exact_count, color: "var(--success)", label: zh ? "精确" : "Exact" },
    { key: "diluted", n: c.diluted_count, color: "var(--warning)", label: zh ? "多局稀释" : "Diluted" },
    { key: "pending", n: c.pending_count, color: "var(--accent)", label: zh ? "等待" : "Pending" },
    { key: "hidden", n: c.hidden_count, color: "var(--text-muted)", label: zh ? "隐藏" : "Hidden" },
    { key: "unresolved", n: c.unresolved_count, color: "var(--border-color)", label: zh ? "未解析" : "Unresolved" },
  ];
  return (
    <div>
      <div className="flex h-2 rounded-full overflow-hidden bg-[var(--bg-subtle)]">
        {segs.map((s) =>
          s.n > 0 ? (
            <div
              key={s.key}
              title={`${s.label}: ${s.n}`}
              style={{ width: `${(s.n / total) * 100}%`, background: s.color }}
              className="transition-[width] duration-500"
            />
          ) : null
        )}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--text-secondary)] tnum">
        {segs.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1">
            <span className="w-2 h-2 rounded-sm" style={{ background: s.color }} />
            {s.label} <b className="text-[var(--text-primary)]">{s.n}</b>
          </span>
        ))}
      </div>
    </div>
  );
}

/** Compact battle start time for the history rail: "20:12", "昨天 20:12" / "Yday 20:12", or "11-28 20:12". */
function formatMatchTime(startedAtSec: number, zh: boolean): string {
  const d = new Date(startedAtSec * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const dayDiff = Math.round((startOfToday.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000);
  if (dayDiff <= 0) return hm;
  if (dayDiff === 1) return `${zh ? "昨天" : "Yday"} ${hm}`;
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return d.getFullYear() === startOfToday.getFullYear() ? `${md} ${hm}` : `${d.getFullYear()}-${md}`;
}

export const PostGameView: React.FC<Props> = ({
  lang,
  match,
  history,
  onSelectMatch,
  onTriggerPoll,
  polling,
}) => {
  const zh = lang === "zh";

  const selfPlayer = useMemo(
    () => (match?.players || []).find((p) => p.is_self) || null,
    [match]
  );

  const squadPlayers = useMemo(() => {
    const allies = (match?.players || []).filter(
      (p) =>
        p.team === "friendly" &&
        (p.is_self || p.is_guildmate || p.highlight_tags.includes("clanmate"))
    );
    return [...allies].sort((a, b) => {
      if (a.is_self !== b.is_self) return a.is_self ? -1 : 1;
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });
  }, [match]);

  const sortPost = (rows: RadarPlayer[]) =>
    [...rows].sort((a, b) => {
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });

  const friendly = useMemo(
    () => sortPost((match?.players || []).filter((p) => p.team === "friendly")),
    [match]
  );
  const enemy = useMemo(
    () => sortPost((match?.players || []).filter((p) => p.team === "enemy")),
    [match]
  );

  function renderTeamBoard(side: "friendly" | "enemy", rows: RadarPlayer[]) {
    const agg = side === "friendly" ? match?.summary.friendly : match?.summary.enemy;
    const title = side === "friendly" ? (zh ? "友方战后榜单" : "Friendly Post-Game") : zh ? "敌方战后榜单" : "Enemy Post-Game";
    return (
      <div className="card overflow-hidden">
        <div className="card-header" style={{ boxShadow: `inset 0 2px 0 var(--${side})` }}>
          <span className="flex items-center gap-2 text-xs font-bold" style={{ color: `var(--${side})` }}>
            <span className="w-1.5 h-1.5 rounded-full" style={{ background: `var(--${side})` }} />
            {title}
            <span className="text-[var(--text-muted)] font-semibold tnum">
              {zh ? "均分" : "Avg"} {agg?.avg_actual_rating?.toFixed(2) ?? "-"}
              {agg?.avg_predicted_rating != null && (
                <span className="ml-1 font-normal">
                  ({zh ? "预测" : "pred"} {agg.avg_predicted_rating.toFixed(2)})
                </span>
              )}
            </span>
          </span>
          <span className="text-[11px] text-[var(--text-muted)]">
            {zh ? "预测 → 实际 (0-10) · 差值 Δ" : "Predicted → Actual (0-10) · Δ"}
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="text-[10.5px] text-[var(--text-muted)] border-b border-[var(--border-color)]">
              <tr>
                <th className="text-left font-semibold px-2.5 py-1.5">{zh ? "玩家 / 战舰" : "Player / Ship"}</th>
                <th className="text-right font-semibold px-1.5 py-1.5 whitespace-nowrap">{zh ? "伤害" : "DMG"}</th>
                <th className="text-right font-semibold px-1.5 py-1.5 whitespace-nowrap">{zh ? "击杀" : "Frags"}</th>
                <th className="text-right font-semibold px-1.5 py-1.5 whitespace-nowrap">{zh ? "点亮" : "Spot"}</th>
                <th className="text-right font-semibold px-1.5 py-1.5 whitespace-nowrap">{zh ? "潜在" : "Pot"}</th>
                <th className="text-center font-semibold px-1.5 py-1.5 whitespace-nowrap">{zh ? "预测 → 实际" : "Pred → Act"}</th>
                <th className="text-center font-semibold px-1.5 py-1.5 whitespace-nowrap">Δ</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-color)]">
              {rows.map((p, idx) => {
                const isMvp = p.highlight_tags.includes("mvp");
                const isClanmate = p.highlight_tags.includes("clanmate");
                const rowStyle: React.CSSProperties = p.is_self
                  ? { boxShadow: "inset 3px 0 0 var(--accent)", background: "var(--accent-soft)" }
                  : isMvp
                    ? { boxShadow: "inset 3px 0 0 var(--warning)", background: "color-mix(in srgb, var(--warning) 7%, transparent)" }
                    : p.is_guildmate
                      ? { boxShadow: "inset 3px 0 0 #7c3aed", background: "rgba(124, 58, 237, 0.05)" }
                      : isClanmate
                        ? { boxShadow: "inset 3px 0 0 #0ea5e9", background: "rgba(14, 165, 233, 0.05)" }
                        : {};

                return (
                  <tr key={`${p.team}-${p.nickname}-${idx}`} style={rowStyle} className="row-hover">
                    <td className="px-2.5 py-1.5 min-w-[140px]">
                      <div className="flex items-center gap-1 flex-wrap">
                        {isMvp && <Crown className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--warning)" }} />}
                        <span className="font-semibold">
                          {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                          {p.nickname}
                        </span>
                        {p.is_self && (
                          <span className="chip" style={{ background: "var(--accent)", color: "var(--accent-fg)" }}>YOU</span>
                        )}
                        {p.is_guildmate && (
                          <span className="chip" style={{ color: "#7c3aed", background: "rgba(124, 58, 237, 0.12)" }}>
                            {zh ? "工会" : "Guild"}
                          </span>
                        )}
                        {isClanmate && (
                          <span className="chip" style={{ color: "#0284c7", background: "rgba(14, 165, 233, 0.12)" }}>
                            {zh ? "军团" : "Clan"}
                          </span>
                        )}
                        {p.post_status === "diluted" && (
                          <span
                            className="chip"
                            style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 14%, transparent)" }}
                          >
                            {p.actual_battles_delta > 1
                              ? zh
                                ? `${p.actual_battles_delta}局均值`
                                : `${p.actual_battles_delta}g avg`
                              : zh
                                ? "多局稀释"
                                : "Diluted"}
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                          {formatTier(p.ship_tier)}
                        </span>{" "}
                        {shipDisplayName(p, lang)}
                      </div>
                    </td>
                    <td className="px-1.5 py-1.5 text-right tnum font-semibold whitespace-nowrap">
                      {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                    </td>
                    <td className="px-1.5 py-1.5 text-right tnum whitespace-nowrap">{p.actual_frags ?? "-"}</td>
                    <td className="px-1.5 py-1.5 text-right tnum text-[var(--text-secondary)] whitespace-nowrap">
                      {p.actual_spotting !== null ? p.actual_spotting.toLocaleString() : "-"}
                    </td>
                    <td className="px-1.5 py-1.5 text-right tnum text-[var(--text-secondary)] whitespace-nowrap">
                      {p.actual_potential !== null ? `${Math.round(p.actual_potential / 1000)}k` : "-"}
                    </td>
                    <td className="px-1.5 py-1.5 whitespace-nowrap">
                      <div className="flex items-center justify-center gap-1">
                        <ScoreBadge value={p.predicted_rating} muted />
                        <ArrowRight className="w-3 h-3 text-[var(--text-muted)]" />
                        {p.post_status === "hidden" ? (
                          <span className="inline-flex w-10 justify-center items-center gap-0.5 text-[11px] text-[var(--text-muted)]">
                            <Ban className="w-3 h-3" /> {zh ? "隐藏" : "Hid"}
                          </span>
                        ) : p.post_status === "pending" ? (
                          <span className="inline-flex w-10 justify-center items-center gap-0.5 text-[11px] text-[var(--accent-text)]">
                            <Clock className="w-3 h-3 animate-pulse" /> {zh ? "等待" : "…"}
                          </span>
                        ) : p.actual_rating !== null ? (
                          <ScoreBadge value={p.actual_rating} color={p.actual_color} />
                        ) : (
                          <span className="inline-block w-10 text-center text-[11px] text-[var(--text-muted)]">N/A</span>
                        )}
                      </div>
                    </td>
                    <td className="px-1.5 py-1.5 text-center whitespace-nowrap">
                      <DeltaBadge p={p} zh={zh} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  const outcomeMeta = (outcome: string, status: string) =>
    outcome === "win"
      ? { label: zh ? "胜利" : "VICTORY", short: zh ? "胜利" : "WIN", color: "var(--success)" }
      : outcome === "loss"
        ? { label: zh ? "失败" : "DEFEAT", short: zh ? "失败" : "LOSS", color: "var(--danger)" }
        : outcome === "draw"
          ? { label: zh ? "平局" : "DRAW", short: zh ? "平局" : "DRAW", color: "var(--text-secondary)" }
          : status === "post_pending" || status === "live"
            ? { label: zh ? "等待结算" : "Awaiting Results", short: zh ? "进行中" : "Live", color: "var(--accent-text)" }
            : status === "partial"
              ? { label: zh ? "部分结算" : "Partial", short: zh ? "部分" : "Partial", color: "var(--warning)" }
              : status === "completed"
                ? { label: zh ? "已结算" : "Completed", short: zh ? "已结算" : "Done", color: "var(--accent-text)" }
                : { label: status, short: status, color: "var(--accent-text)" };

  function renderHistoryTitle(item: MatchSummaryItem) {
    const shipName =
      item.self_ship_tier && item.self_ship_tier > 0
        ? zh
          ? item.self_ship_name_zh || item.self_ship_name_en
          : item.self_ship_name_en || item.self_ship_name_zh
        : "";
    if (shipName) {
      return (
        <span className="truncate flex items-baseline gap-1 min-w-0">
          <span className="font-bold tnum shrink-0" style={{ color: "var(--warning)" }}>
            {formatTier(item.self_ship_tier!)}
          </span>
          <span className="truncate">{shipName}</span>
        </span>
      );
    }
    return <span className="truncate">{item.map_display_name || item.map_name || (zh ? "对局" : "Battle")}</span>;
  }

  return (
    <div className="flex h-full overflow-hidden">
      {/* Match History Rail */}
      <div className="w-56 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)] flex flex-col">
        <div className="px-3.5 py-3 border-b border-[var(--border-color)] flex items-center justify-between">
          <span className="text-xs font-bold">{zh ? "对局记录" : "Match History"}</span>
          <span className="text-[10.5px] text-[var(--text-muted)] tnum">{history.length}</span>
        </div>
        <div className="flex-1 overflow-y-auto p-1.5 space-y-1">
          {history.length === 0 && (
            <div className="empty-state">
              <div className="empty-state-icon">
                <Inbox className="w-5 h-5" />
              </div>
              {zh ? "暂无历史对局记录" : "No recorded matches yet"}
            </div>
          )}
          {history.map((item) => {
            const active = match?.id === item.id;
            const om = outcomeMeta(item.outcome, item.status);
            return (
              <button
                key={item.id}
                onClick={() => onSelectMatch(item.id)}
                className={`w-full text-left px-3 py-2 rounded-lg cursor-pointer transition-colors border ${
                  active
                    ? "bg-[var(--accent-soft)] border-[color-mix(in_srgb,var(--accent)_35%,transparent)]"
                    : "border-transparent hover:bg-[var(--bg-subtle)]"
                }`}
                style={{ boxShadow: `inset 3px 0 0 ${om.color}` }}
              >
                <div className="flex items-center justify-between gap-2 text-xs font-semibold">
                  {renderHistoryTitle(item)}
                  <span
                    className="chip shrink-0"
                    style={{ color: om.color, background: `color-mix(in srgb, ${om.color} 13%, transparent)` }}
                  >
                    {om.short}
                  </span>
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5 flex justify-between gap-2 tnum">
                  <span className="truncate">
                    {item.realm.toUpperCase()} · {item.match_group}
                  </span>
                  <span
                    className="shrink-0"
                    title={`${new Date(item.started_at * 1000).toLocaleString(zh ? "zh-CN" : "en-US")} · ${
                      zh
                        ? `归因 ${item.coverage.exact_count}/${item.coverage.total_humans} 精确`
                        : `${item.coverage.exact_count}/${item.coverage.total_humans} exact`
                    }`}
                  >
                    {formatMatchTime(item.started_at, zh)}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {/* Main Post-Game Dashboard */}
      <div className="chrome-safe-t flex-1 min-w-0 overflow-y-auto p-4 space-y-3.5">
        {!match ? (
          <div className="empty-state h-full">
            <div className="empty-state-icon">
              <Trophy className="w-5 h-5" />
            </div>
            <div className="font-semibold text-[var(--text-secondary)]">{zh ? "尚未选择对局" : "No match selected"}</div>
            {zh ? "请先从左侧选择一场对局，或在「实时雷达」中加载战斗。" : "Select a match from the left or load one in Live Radar."}
          </div>
        ) : (
          <>
            {/* Top Match Header with Victory/Defeat framing + Coverage Honesty Strip */}
            {(() => {
              const om = outcomeMeta(match.outcome, match.status);
              return (
                <div className="card overflow-hidden animate-in">
                  <div
                    className="px-4 py-3 flex flex-wrap items-center justify-between gap-4"
                    style={{ background: `linear-gradient(100deg, color-mix(in srgb, ${om.color} 16%, transparent), transparent 60%)` }}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <div
                        className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                        style={{ background: om.color, color: "#fff" }}
                      >
                        {match.outcome === "win" ? <Trophy className="w-5 h-5" /> : <Swords className="w-5 h-5" />}
                      </div>
                      <div className="min-w-0">
                        <div className="text-xl font-black tracking-wide leading-none" style={{ color: om.color }}>
                          {om.label}
                        </div>
                        <div className="text-xs text-[var(--text-secondary)] mt-1 truncate">
                          {selfPlayer ? (
                            <b className="text-[var(--text-primary)]">
                              <span className="tnum" style={{ color: "var(--warning)" }}>
                                {formatTier(selfPlayer.ship_tier)}
                              </span>{" "}
                              {shipDisplayName(selfPlayer, lang)}
                            </b>
                          ) : (
                            <b className="text-[var(--text-primary)]">{match.map_display_name || match.map_name}</b>
                          )}{" "}
                          · {match.realm.toUpperCase()} · {match.match_group}
                        </div>
                      </div>
                    </div>
                    <div className="flex items-center gap-4">
                      <div className="text-center">
                        <div className="text-[10px] text-[var(--text-muted)]">{zh ? "友方实际" : "Ally actual"}</div>
                        <div className="text-lg font-black tnum" style={{ color: "var(--friendly)" }}>
                          {match.summary.friendly.avg_actual_rating?.toFixed(2) ?? "-"}
                        </div>
                      </div>
                      <div className="text-[var(--text-muted)] text-xs font-bold">vs</div>
                      <div className="text-center">
                        <div className="text-[10px] text-[var(--text-muted)]">{zh ? "敌方实际" : "Enemy actual"}</div>
                        <div className="text-lg font-black tnum" style={{ color: "var(--enemy)" }}>
                          {match.summary.enemy.avg_actual_rating?.toFixed(2) ?? "-"}
                        </div>
                      </div>
                      {(match.status === "post_pending" ||
                        (match.status === "partial" &&
                          match.coverage.unresolved_count > 0 &&
                          Date.now() / 1000 - match.started_at <= 86400)) && (
                        <button onClick={() => onTriggerPoll(match.id)} disabled={polling} className="btn btn-primary ml-2">
                          <RefreshCw className={`w-3.5 h-3.5 ${polling ? "animate-spin" : ""}`} />
                          {zh ? "立即检查战后数据" : "Check Post-Game Now"}
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="px-4 py-3 border-t border-[var(--border-color)] bg-[var(--bg-card)]">
                    <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-secondary)] mb-2">
                      {match.coverage.unsupported_mode ? <Info className="w-3.5 h-3.5" /> : <ShieldCheck className="w-3.5 h-3.5" />}
                      {match.coverage.unsupported_mode
                        ? zh
                          ? "该战斗模式不受 WG /ships/stats/ 战后差值支持（仅显示局内预测）。"
                          : "This battle mode is not tracked by WG /ships/stats/ (pre-match predictions only)."
                        : zh
                          ? `归因覆盖率 ${match.coverage.exact_count}/${match.coverage.total_humans} 精确（${match.coverage.coverage_pct}%）· 评分不含高账加成经验，Δ 死区 ±1.5`
                          : `Attribution coverage ${match.coverage.exact_count}/${match.coverage.total_humans} exact (${match.coverage.coverage_pct}%) · Premium-XP invariant; Δ dead-zone ±1.5`}
                    </div>
                    {!match.coverage.unsupported_mode && <CoverageStrip c={match.coverage} zh={zh} />}
                  </div>
                </div>
              );
            })()}

            {/* Squad / Guildmates or Personal Highlight Card */}
            {squadPlayers.length > 1 ? (() => {
              const predVals = squadPlayers
                .map((p) => p.predicted_rating)
                .filter((v): v is number => v !== null);
              const exactSquad = squadPlayers.filter((p) => p.post_status === "exact");
              const actVals = exactSquad
                .map((p) => p.actual_rating)
                .filter((v): v is number => v !== null);
              const avgPred = predVals.length > 0 ? predVals.reduce((a, b) => a + b, 0) / predVals.length : null;
              const avgAct = actVals.length > 0 ? actVals.reduce((a, b) => a + b, 0) / actVals.length : null;
              const hasDmg = exactSquad.some((p) => p.actual_damage !== null);
              const totalDmg = exactSquad.reduce((sum, p) => sum + (p.actual_damage ?? 0), 0);
              const hasFrags = exactSquad.some((p) => p.actual_frags !== null);
              const totalFrags = exactSquad.reduce((sum, p) => sum + (p.actual_frags ?? 0), 0);
              const resolvedCount = exactSquad.length;
              const isSoloMode = ["pvp_solo", "rank_solo", "ranked", "rank", "ranked_solo"].includes(
                (match.match_group || "").toLowerCase()
              );
              const title =
                !isSoloMode && squadPlayers.length <= 3
                  ? zh
                    ? `同局车队 / 工会 (${squadPlayers.length} 人)`
                    : `Squad / Guildmates (${squadPlayers.length})`
                  : zh
                    ? `同局工会 / 军团 (${squadPlayers.length} 人)`
                    : `Allied Guild / Clan (${squadPlayers.length})`;

              return (
                <div
                  className="card overflow-hidden animate-in"
                  style={{
                    borderColor: "color-mix(in srgb, var(--accent) 40%, var(--border-color))",
                  }}
                >
                  <div
                    className="px-4 py-3 flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border-color)]"
                    style={{
                      background: "linear-gradient(120deg, var(--accent-soft), var(--bg-surface) 65%)",
                    }}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <Users className="w-4 h-4 shrink-0" style={{ color: "var(--accent-text)" }} />
                      <span className="text-xs font-extrabold tracking-wide" style={{ color: "var(--accent-text)" }}>
                        {title}
                      </span>
                      <span className="chip tnum text-[var(--text-secondary)] bg-[var(--bg-subtle)]">
                        {resolvedCount}/{squadPlayers.length} {zh ? "已结算" : "resolved"}
                      </span>
                    </div>
                    <div className="flex items-center gap-5 tnum">
                      <div className="text-center">
                        <div className="text-[10px] text-[var(--text-muted)]">{zh ? "车队均分" : "Squad Avg"}</div>
                        <div className="text-sm font-bold flex items-center gap-1.5">
                          <span className="text-[var(--text-secondary)]">{avgPred !== null ? avgPred.toFixed(1) : "—"}</span>
                          <ArrowRight className="w-3 h-3 text-[var(--text-muted)]" />
                          <span style={{ color: "var(--accent-text)" }} className="font-black">
                            {avgAct !== null ? avgAct.toFixed(2) : "—"}
                          </span>
                        </div>
                      </div>
                      <div className="text-center">
                        <div className="text-[10px] text-[var(--text-muted)]">{zh ? "车队总伤" : "Total DMG"}</div>
                        <div className="text-sm font-bold">{hasDmg ? totalDmg.toLocaleString() : "—"}</div>
                      </div>
                      <div className="text-center">
                        <div className="text-[10px] text-[var(--text-muted)]">{zh ? "车队总击杀" : "Total Frags"}</div>
                        <div className="text-sm font-bold">
                          {hasFrags ? (Number.isInteger(totalFrags) ? totalFrags : totalFrags.toFixed(1)) : "—"}
                        </div>
                      </div>
                    </div>
                  </div>
                  <div className="divide-y divide-[var(--border-color)]">
                    {squadPlayers.map((p, idx) => {
                      const isClan = p.highlight_tags.includes("clanmate");
                      return (
                        <div
                          key={`squad-${p.nickname}-${idx}`}
                          className="px-4 py-2.5 grid grid-cols-12 gap-3 items-center"
                          style={
                            p.is_self
                              ? { boxShadow: "inset 3px 0 0 var(--accent)", background: "var(--accent-soft)" }
                              : p.is_guildmate
                                ? { boxShadow: "inset 3px 0 0 #7c3aed", background: "rgba(124, 58, 237, 0.04)" }
                                : { boxShadow: "inset 3px 0 0 #0ea5e9", background: "rgba(14, 165, 233, 0.04)" }
                          }
                        >
                          <div className="col-span-4 min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="text-sm font-bold truncate">
                                {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                                {p.nickname}
                              </span>
                              {p.is_self && (
                                <span className="chip" style={{ background: "var(--accent)", color: "var(--accent-fg)" }}>YOU</span>
                              )}
                              {p.is_guildmate && (
                                <span className="chip" style={{ color: "#7c3aed", background: "rgba(124, 58, 237, 0.12)" }}>
                                  {zh ? "工会" : "Guild"}
                                </span>
                              )}
                              {isClan && (
                                <span className="chip" style={{ color: "#0284c7", background: "rgba(14, 165, 233, 0.12)" }}>
                                  {zh ? "军团" : "Clan"}
                                </span>
                              )}
                              {p.post_status === "diluted" && (
                                <span
                                  className="chip"
                                  style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 14%, transparent)" }}
                                >
                                  {p.actual_battles_delta > 1
                                    ? zh
                                      ? `${p.actual_battles_delta}局均值`
                                      : `${p.actual_battles_delta}g avg`
                                    : zh
                                      ? "多局稀释"
                                      : "Diluted"}
                                </span>
                              )}
                            </div>
                            <div className="text-xs text-[var(--text-secondary)]">
                              <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                                {formatTier(p.ship_tier)}
                              </span>{" "}
                              {shipDisplayName(p, lang)}
                            </div>
                          </div>
                          <div className="col-span-3 flex items-center justify-center gap-2">
                            <ScoreBadge value={p.predicted_rating} muted />
                            <ArrowRight className="w-3.5 h-3.5 text-[var(--text-muted)] shrink-0" />
                            {p.actual_rating !== null ? (
                              <ScoreBadge value={p.actual_rating} color={p.actual_color} />
                            ) : p.hidden_profile ? (
                              <span className="text-xs text-[var(--text-muted)] inline-flex items-center gap-0.5">
                                <Ban className="w-3 h-3" /> {zh ? "隐藏" : "Hidden"}
                              </span>
                            ) : p.post_status === "pending" ? (
                              <span className="text-xs font-semibold text-[var(--accent-text)] inline-flex items-center gap-1">
                                <Clock className="w-3 h-3 animate-pulse" /> {zh ? "等待" : "Pending"}
                              </span>
                            ) : (
                              <span className="text-xs text-[var(--text-muted)]">N/A</span>
                            )}
                          </div>
                          <div className="col-span-3 text-center tnum">
                            <div className="text-[10px] text-[var(--text-muted)]">{zh ? "伤害 / 击杀" : "DMG / Frags"}</div>
                            <div className="text-xs font-bold">
                              {p.actual_damage?.toLocaleString() ?? "—"} / {p.actual_frags ?? "—"}
                            </div>
                          </div>
                          <div className="col-span-2 text-right">
                            <DeltaBadge p={p} zh={zh} />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })() : selfPlayer && (
              <div
                className="card p-4 grid grid-cols-6 gap-4 items-center animate-in"
                style={{
                  borderColor: "color-mix(in srgb, var(--accent) 40%, var(--border-color))",
                  background: "linear-gradient(120deg, var(--accent-soft), var(--bg-surface) 65%)",
                }}
              >
                <div className="col-span-2 min-w-0">
                  <div className="section-label" style={{ color: "var(--accent-text)" }}>
                    {zh ? "你的本场表现" : "Your Performance"}
                  </div>
                  <div className="text-base font-bold mt-0.5 truncate">{selfPlayer.nickname}</div>
                  <div className="text-xs text-[var(--text-secondary)]">
                    <span className="font-bold" style={{ color: "var(--warning)" }}>
                      {formatTier(selfPlayer.ship_tier)}
                    </span>{" "}
                    {shipDisplayName(selfPlayer, lang)}
                  </div>
                </div>
                <div className="col-span-2 flex items-center justify-center gap-3">
                  <div className="text-center">
                    <div className="text-[10px] text-[var(--text-muted)]">{zh ? "预测评分" : "Predicted"}</div>
                    <div className="text-xl font-bold tnum text-[var(--text-secondary)]">
                      {selfPlayer.predicted_rating?.toFixed(1) ?? "—"}
                    </div>
                  </div>
                  <ArrowRight className="w-4 h-4 text-[var(--text-muted)]" />
                  <div className="text-center">
                    <div className="text-[10px] text-[var(--text-muted)]">{zh ? "实际评分" : "Actual 0-10"}</div>
                    {selfPlayer.actual_rating !== null ? (
                      <div
                        className="mt-0.5 px-3 py-1 rounded-xl text-2xl font-black tnum text-white"
                        style={{ background: selfPlayer.actual_color || "var(--accent)", textShadow: "0 1px 1px rgba(0,0,0,0.25)" }}
                      >
                        {selfPlayer.actual_rating.toFixed(1)}
                      </div>
                    ) : (
                      <div className="text-sm font-semibold text-[var(--accent-text)] flex items-center gap-1 mt-1">
                        <Clock className="w-3.5 h-3.5 animate-pulse" />
                        {zh ? "等待中" : "Pending"}
                      </div>
                    )}
                  </div>
                </div>
                <div className="text-center">
                  <div className="text-[10px] text-[var(--text-muted)]">{zh ? "伤害 / 击杀" : "DMG / Frags"}</div>
                  <div className="text-sm font-bold tnum">
                    {selfPlayer.actual_damage?.toLocaleString() ?? "—"} / {selfPlayer.actual_frags ?? "—"}
                  </div>
                </div>
                <div className="text-center">
                  <div className="text-[10px] text-[var(--text-muted)] mb-0.5">{zh ? "表现差值 Δ" : "Delta Δ"}</div>
                  <DeltaBadge p={selfPlayer} zh={zh} large />
                </div>
              </div>
            )}

            {/* Friendly & Enemy Post-Game Scoreboards (Side-by-side on desktop) */}
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3.5 items-start">
              {renderTeamBoard("friendly", friendly)}
              {renderTeamBoard("enemy", enemy)}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
