import React, { useEffect } from "react";
import { AlertTriangle, ArrowRight, Ban, Clock, X, Zap } from "lucide-react";
import {
  formatCompactNumber,
  formatTier,
  prColor,
  shipDisplayName,
  shipStatState,
  showsPrediction,
  winRateColor,
} from "../lib/radarMath";
import { formatDuration, isReplaySourced } from "../lib/replayStats";
import {
  describeExpectedSource,
  describeSignalSource,
  isExpectedFallback,
  resolvePlayerSignalTier,
  usePrFocus,
} from "./SignalQualityBadge";
import { PlayerNoteEditor } from "./PlayerNoteEditor";
import type { ActualBreakdownV2, Lang, RadarPlayer, ScoreFactorItem, Realm } from "../types";

export interface PlayerBreakdownDrawerProps {
  player: RadarPlayer | null;
  mode: "pregame" | "postgame";
  lang: Lang;
  onClose: () => void;
  /** Battle on screen: enables the notebook, and is saved with new remarks. */
  noteContext?: { realm: Realm; mapName: string };
  /** Everyone in the match; lets older ratings show a capture-less lobby as neutral rather than 0×. */
  lobbyPlayers?: RadarPlayer[];
}

interface NormalizedFactor {
  canonicalKey: string;
  labelZh: string;
  labelEn: string;
  weight: number;
  ratio: number | null;
  contribution: number;
  detailZh: string;
  detailEn: string;
  /** No expectation for this factor in this match (e.g. nobody captured): zero is normal, not a failure. */
  neutral: boolean;
}

/** True only when every player's capture/defence points are known and all zero. */
export function lobbyHadNoObjectives(players: RadarPlayer[] | undefined): boolean {
  if (!players || players.length === 0) return false;
  return players.every((p) => {
    const cap = p.actual_capture_points;
    const def = p.actual_dropped_capture_points;
    return typeof cap === "number" && typeof def === "number" && cap <= 0 && def <= 0;
  });
}

const FACTOR_LABELS: Record<string, { canonical: string; zh: string; en: string }> = {
  base_xp: { canonical: "base_xp", zh: "裸经验贡献", en: "Base XP Share" },
  X: { canonical: "base_xp", zh: "裸经验贡献", en: "Base XP Share" },
  xp: { canonical: "base_xp", zh: "裸经验贡献", en: "Base XP Share" },
  damage: { canonical: "damage", zh: "伤害输出", en: "Damage Dealt" },
  D: { canonical: "damage", zh: "伤害输出", en: "Damage Dealt" },
  frags: { canonical: "frags", zh: "击沉终结", en: "Kills (Frags)" },
  K: { canonical: "frags", zh: "击沉终结", en: "Kills (Frags)" },
  spotting: { canonical: "spotting", zh: "点亮侦察", en: "Spotting Damage" },
  S: { canonical: "spotting", zh: "点亮侦察", en: "Spotting Damage" },
  objectives: { canonical: "objectives", zh: "占点与防御", en: "Objectives (Cap/Def)" },
  O: { canonical: "objectives", zh: "占点与防御", en: "Objectives (Cap/Def)" },
  tanking_survival: { canonical: "tanking_survival", zh: "承伤与存活", en: "Tanking & Survival" },
  tanking: { canonical: "tanking_survival", zh: "承伤与存活", en: "Tanking & Survival" },
  T: { canonical: "tanking_survival", zh: "承伤与存活", en: "Tanking & Survival" },
  planes: { canonical: "planes", zh: "防空击落", en: "Planes Shot Down" },
  anti_air: { canonical: "planes", zh: "防空击落", en: "Planes Shot Down" },
  A: { canonical: "planes", zh: "防空击落", en: "Planes Shot Down" },
  win_adj: { canonical: "win_adj", zh: "胜负微调", en: "Outcome Adj." },
};

function numOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function buildFactorDetail(
  canonical: string,
  item: ScoreFactorItem,
  p: RadarPlayer,
  bd: ActualBreakdownV2 | null | undefined
): { zh: string; en: string } {
  const raw = item.raw ?? {};
  if (canonical === "base_xp") {
    const bxp =
      numOrNull(raw.base_xp) ?? p.actual_base_xp ?? numOrNull(bd?.base_xp) ?? (isReplaySourced(p) ? p.actual_xp : null);
    const rxp = numOrNull(raw.raw_xp) ?? p.actual_raw_xp ?? numOrNull(bd?.raw_xp);
    const teamRank = numOrNull(raw.team_rank) ?? numOrNull(bd?.base_xp_team_rank);
    const lobbyMed = numOrNull(raw.lobby_median_raw_xp) ?? numOrNull(bd?.lobby_median_raw_xp);
    const zhParts: string[] = [];
    const enParts: string[] = [];
    if (bxp !== null) {
      zhParts.push(`裸经验 ${Math.round(bxp).toLocaleString()}`);
      enParts.push(`Base XP ${Math.round(bxp).toLocaleString()}`);
    }
    if (teamRank !== null && teamRank > 0) {
      zhParts.push(`队内 #${teamRank}`);
      enParts.push(`Team #${teamRank}`);
    }
    if (rxp !== null && lobbyMed !== null && lobbyMed > 0) {
      zhParts.push(`去胜 ${Math.round(rxp)} / 中位 ${Math.round(lobbyMed)}`);
      enParts.push(`Raw ${Math.round(rxp)} / Med ${Math.round(lobbyMed)}`);
    }
    return {
      zh: zhParts.join(" · "),
      en: enParts.join(" · "),
    };
  }
  if (canonical === "damage") {
    const dmg = numOrNull(raw.damage) ?? p.actual_damage;
    const exp = numOrNull(raw.expected_damage) ?? numOrNull(bd?.expected_damage);
    return {
      zh: `${dmg !== null ? dmg.toLocaleString() : "—"}${exp ? ` / 期望 ${Math.round(exp).toLocaleString()}` : ""}`,
      en: `${dmg !== null ? dmg.toLocaleString() : "—"}${exp ? ` / Exp ${Math.round(exp).toLocaleString()}` : ""}`,
    };
  }
  if (canonical === "frags") {
    const frags = numOrNull(raw.frags) ?? p.actual_frags;
    const exp = numOrNull(raw.expected_frags) ?? numOrNull(bd?.expected_frags);
    return {
      zh: `${frags ?? "—"} 杀${exp ? ` / 期望 ${exp.toFixed(2)}` : ""}`,
      en: `${frags ?? "—"} kills${exp ? ` / Exp ${exp.toFixed(2)}` : ""}`,
    };
  }
  if (canonical === "spotting") {
    const spot = numOrNull(raw.spotting) ?? p.actual_spotting;
    const exp = numOrNull(raw.expected_spotting);
    return {
      zh: `点亮 ${formatCompactNumber(spot)}${exp ? ` / 基准 ${formatCompactNumber(exp)}` : ""}`,
      en: `Spot ${formatCompactNumber(spot)}${exp ? ` / Base ${formatCompactNumber(exp)}` : ""}`,
    };
  }
  if (canonical === "objectives") {
    const cap = numOrNull(raw.capture_points) ?? p.actual_capture_points ?? 0;
    const def = numOrNull(raw.dropped_capture_points) ?? p.actual_dropped_capture_points ?? 0;
    const capRib = (p.actual_ribbons?.base_capture ?? 0) + (p.actual_ribbons?.base_capture_assist ?? 0);
    const defRib = p.actual_ribbons?.base_defense ?? 0;
    if (cap > 0 || def > 0) {
      return {
        zh: `占领 ${Math.round(cap)} · 防御 ${Math.round(def)}`,
        en: `Cap ${Math.round(cap)} · Def ${Math.round(def)}`,
      };
    }
    return {
      zh: `占领勋带 ${capRib} · 防御勋带 ${defRib}`,
      en: `Caps ${capRib} · Defends ${defRib}`,
    };
  }
  if (canonical === "tanking_survival") {
    const pot = numOrNull(raw.potential) ?? p.actual_potential;
    const surv = typeof raw.survived === "boolean" ? raw.survived : p.actual_survived;
    const survZh = surv === true ? "存活" : surv === false ? `阵亡 (${formatDuration(p.actual_life_time_sec)})` : "";
    const survEn = surv === true ? "Survived" : surv === false ? `Sunk (${formatDuration(p.actual_life_time_sec)})` : "";
    return {
      zh: `潜在 ${formatCompactNumber(pot)}${survZh ? ` · ${survZh}` : ""}`,
      en: `Pot ${formatCompactNumber(pot)}${survEn ? ` · ${survEn}` : ""}`,
    };
  }
  if (canonical === "planes") {
    const pl = numOrNull(raw.planes) ?? p.actual_planes;
    return {
      zh: `击落 ${pl ?? 0} 架`,
      en: `${pl ?? 0} planes`,
    };
  }
  return { zh: "", en: "" };
}

export function normalizeBreakdownFactors(p: RadarPlayer, lobbyPlayers?: RadarPlayer[]): NormalizedFactor[] {
  const bd = p.actual_breakdown;
  const rawFactors = Array.isArray(bd?.factors) ? bd!.factors! : [];
  if (rawFactors.length === 0) return [];
  return rawFactors
    .filter((f) => f && (f.weight > 0 || f.key === "win_adj"))
    .map((f) => {
      const meta =
        FACTOR_LABELS[f.key] ??
        (f.name ? FACTOR_LABELS[f.name] : undefined) ?? {
          canonical: f.key,
          zh: f.name || f.key,
          en: f.name || f.key,
        };
      const ratio = numOrNull(f.ratio);
      const contribution =
        numOrNull(f.score_contribution) ??
        numOrNull(f.contribution) ??
        (ratio !== null ? f.weight * ratio : 0);
      const detail = buildFactorDetail(meta.canonical, f, p, bd);
      const neutral =
        meta.canonical === "objectives" &&
        (f.neutral_reason === "no_lobby_objectives" || ((ratio ?? 0) <= 0 && lobbyHadNoObjectives(lobbyPlayers)));
      if (neutral) {
        detail.zh = "本场无人占点 · 按正常表现计";
        detail.en = "No one captured this match · counted as normal";
      }
      return {
        canonicalKey: meta.canonical,
        labelZh: meta.zh,
        labelEn: meta.en,
        weight: f.weight,
        ratio,
        contribution,
        detailZh: detail.zh,
        detailEn: detail.en,
        neutral,
      };
    });
}

function confidenceLabel(conf: string | undefined, zh: boolean): string {
  if (conf === "high") return zh ? "高置信度" : "High Conf.";
  if (conf === "medium") return zh ? "中置信度" : "Med Conf.";
  if (conf === "low") return zh ? "低置信度" : "Low Conf.";
  if (conf === "hidden") return zh ? "隐藏" : "Hidden";
  return conf || "-";
}

function shipClassLabel(shipType: string, zh: boolean): string {
  const map: Record<string, [string, string]> = {
    Destroyer: ["驱逐舰", "DD"],
    Cruiser: ["巡洋舰", "CA/CL"],
    Battleship: ["战列舰", "BB"],
    AirCarrier: ["航空母舰", "CV"],
    Submarine: ["潜艇", "SS"],
  };
  const pair = map[shipType];
  return pair ? (zh ? pair[0] : pair[1]) : shipType;
}

export const PlayerBreakdownDrawer: React.FC<PlayerBreakdownDrawerProps> = ({
  player,
  mode,
  lang,
  onClose,
  lobbyPlayers,
  noteContext,
}) => {
  const zh = lang === "zh";
  const [prFocus] = usePrFocus();

  useEffect(() => {
    if (!player) return;
    const onKey = (e: KeyboardEvent) => {
      // Escape also cancels Chinese input composition, which must not close the drawer.
      if (e.key === "Escape" && !e.isComposing) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [player, onClose]);

  if (!player) return null;

  const signalTier = resolvePlayerSignalTier(player);
  const fallback = isExpectedFallback(player);
  const expectedSrc =
    player.expected_source ??
    (player.actual_breakdown?.expected_source as string | undefined) ??
    (player.predicted_breakdown?.expected_source as string | undefined);

  const classicPr =
    numOrNull(player.actual_classic_pr) ??
    numOrNull(player.actual_breakdown?.classic_pr) ??
    numOrNull(player.actual_pr);
  const impactPr =
    numOrNull(player.actual_impact_pr) ?? numOrNull(player.actual_breakdown?.impact_pr);

  const prDiff =
    impactPr !== null && classicPr !== null && classicPr > 0 ? Math.round(impactPr - classicPr) : null;
  const showDivergence = prDiff !== null && Math.abs(prDiff) >= 300;

  const factors = mode === "postgame" ? normalizeBreakdownFactors(player, lobbyPlayers) : [];
  const bd = player.actual_breakdown;

  const divergenceTooltip =
    prDiff !== null
      ? prDiff > 0
        ? zh
          ? "经典 WN PR 仅统计总伤害、击杀数与约 ±650 分胜负奖惩；贡献 PR 额外计入裸经验占比、占点防御与点亮侦察。"
          : "Classic WN PR counts damage, kills, and win/loss swing; Impact PR also credits Base XP share, objectives, and spotting."
        : zh
          ? "经典 WN PR 受总伤害刷取或胜方加成拉高；结合裸经验占比、占防与功能性来看，实际控场贡献较低。"
          : "Classic WN PR is lifted by raw damage or win bonus, while Base XP, objectives, and utility indicate lower match impact."
      : "";

  return (
    <div
      className="fixed inset-0 bg-black/40 flex justify-end z-50"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={zh ? "玩家评分明细" : "Player Score Breakdown"}
      data-testid="player-breakdown-drawer"
    >
      <div
        className="drawer-in w-[420px] max-w-full bg-[var(--bg-app)] border-l border-[var(--border-color)] h-full overflow-y-auto flex flex-col"
        style={{ boxShadow: "var(--shadow-popover)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="p-4 space-y-3.5 flex-1">
          {/* Clean Identity Header */}
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 flex-wrap">
                <span
                  className="text-[11px] font-semibold uppercase tracking-wide"
                  style={{ color: `var(--${player.team})` }}
                >
                  {player.team === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy"}
                </span>
                {player.is_guildmate && <span className="chip chip-neutral">{zh ? "工会" : "Guild"}</span>}
                {bd?.short_game && <span className="chip chip-warn">{zh ? "短局校准" : "Short-Game"}</span>}
                {bd?.is_afk && <span className="chip chip-warn">AFK</span>}
              </div>

              <div className="text-[16px] font-semibold mt-0.5 break-words [overflow-wrap:anywhere] text-[var(--text-primary)]">
                {player.clan_tag ? <span className="text-[var(--text-muted)] font-normal">[{player.clan_tag}] </span> : null}
                {player.nickname}
              </div>

              <div className="meta mt-0.5">
                <span className="font-semibold num">{formatTier(player.ship_tier)}</span>{" "}
                <span className="text-[var(--text-secondary)]">{shipDisplayName(player, lang)}</span> ·{" "}
                {shipClassLabel(player.ship_type, zh)}
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label={zh ? "关闭明细" : "Close breakdown"}
              className="p-1.5 rounded-md hover:bg-[var(--bg-subtle)] cursor-pointer text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {noteContext && player.account_id && !player.is_self && !player.is_bot && (
            <PlayerNoteEditor
              key={player.account_id}
              target={{ realm: noteContext.realm, account_id: player.account_id, nickname: player.nickname }}
              lang={lang}
              battle={{
                map_name: noteContext.mapName,
                ship_name_zh: player.ship_name_zh,
                ship_name_en: player.ship_name_en,
              }}
            />
          )}

          {mode === "postgame" ? (
            <>
              {/* Triple Score Hero (clean numerals, no verbose sub-captions) */}
              <div className="card p-3.5">
                {player.post_status === "hidden" ? (
                  <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)] py-1">
                    <Ban className="w-4 h-4 shrink-0" />
                    <span>{zh ? "隐藏战绩" : "Hidden profile"}</span>
                  </div>
                ) : player.post_status === "pending" ? (
                  <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)] py-1">
                    <Clock className="w-4 h-4 shrink-0" />
                    <span>{zh ? "等待结算" : "Pending results"}</span>
                  </div>
                ) : (
                  <div className="grid grid-cols-3 gap-2 text-center num">
                    <div className="py-1.5 flex flex-col items-center justify-between">
                      <div className="text-[11px] text-[var(--text-muted)]">{zh ? "实战评分" : "Rating"}</div>
                      <div
                        className="text-[22px] font-bold leading-none my-1.5"
                        style={{ color: player.actual_color || "var(--text-primary)" }}
                      >
                        {player.actual_rating !== null ? player.actual_rating.toFixed(2) : "—"}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)] flex items-center justify-center gap-0.5">
                        {showsPrediction(player) ? (
                          <>
                            <span>{player.predicted_rating?.toFixed(1)}</span>
                            <ArrowRight className="w-2.5 h-2.5" />
                            {player.rating_delta !== null ? (
                              <span
                                className="font-medium"
                                style={{ color: player.rating_delta >= 0 ? "var(--success)" : "var(--danger)" }}
                              >
                                {player.rating_delta >= 0 ? "+" : ""}
                                {player.rating_delta.toFixed(1)}
                              </span>
                            ) : (
                              <span>—</span>
                            )}
                          </>
                        ) : (
                          <span>—</span>
                        )}
                      </div>
                    </div>

                    {(prFocus === "classic" ? (["classic", "impact"] as const) : (["impact", "classic"] as const)).map(
                      (kind) => {
                        const isImpact = kind === "impact";
                        const val = isImpact ? impactPr : classicPr;
                        const label = isImpact ? (zh ? "贡献 PR" : "Impact PR") : zh ? "经典 PR" : "Classic PR";
                        return (
                          <div
                            key={kind}
                            className="py-1.5 border-l border-[var(--border-color)] flex flex-col items-center justify-center"
                          >
                            <div className="text-[11px] text-[var(--text-muted)] truncate">{label}</div>
                            <div
                              className="text-[22px] font-bold leading-none my-1.5"
                              style={{ color: val && val > 0 ? prColor(val) : "var(--text-muted)" }}
                            >
                              {val !== null && val > 0 ? Math.round(val).toLocaleString() : "—"}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)]">{isImpact ? "IPR" : "WN"}</div>
                          </div>
                        );
                      }
                    )}
                  </div>
                )}
              </div>

              {/* Concise 1-line PR divergence alert (full explanation in tooltip) */}
              {showDivergence && prDiff !== null && (
                <div
                  className={`alert ${prDiff > 0 ? "alert-success" : "alert-warning"} items-center`}
                  title={divergenceTooltip}
                  data-testid="pr-divergence-banner"
                >
                  {prDiff > 0 ? <Zap className="w-3.5 h-3.5 shrink-0" /> : <AlertTriangle className="w-3.5 h-3.5 shrink-0" />}
                  <span className="text-[12px] font-medium num">
                    {zh
                      ? `贡献 PR 比经典 PR ${prDiff > 0 ? `高 ${prDiff}` : `低 ${Math.abs(prDiff)}`}`
                      : `Impact PR is ${Math.abs(prDiff)} ${prDiff > 0 ? "above" : "below"} Classic PR`}
                  </span>
                </div>
              )}

              {/* Factor Contribution Bars */}
              {factors.length > 0 ? (
                <div className="card p-3.5 space-y-2.5" data-testid="factor-bars">
                  <div className="flex items-center justify-between">
                    <span className="section-label">{zh ? "评分因子" : "Score Factors"}</span>
                    <span className="meta num">{zh ? "竖线 1.0×" : "Tick 1.0×"}</span>
                  </div>

                  <div className="space-y-2.5">
                    {factors.map((f) => {
                      // A neutral factor (no expectation this match) reads as "normal": bar at the 1.0× tick.
                      const r = f.neutral ? Math.max(1, f.ratio ?? 0) : (f.ratio ?? 0);
                      const barPct = Math.max(2, Math.min(100, (r / 2.5) * 100));
                      const barColor = f.neutral
                        ? "var(--text-muted)"
                        : r >= 1.35
                          ? "var(--success)"
                          : r >= 0.9
                            ? "var(--accent)"
                            : r >= 0.6
                              ? "var(--warning)"
                              : "var(--danger)";
                      return (
                        <div key={f.canonicalKey} className="space-y-1 text-[12px]">
                          <div className="flex items-baseline justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-medium text-[var(--text-primary)] truncate">
                                {zh ? f.labelZh : f.labelEn}
                              </span>
                              <span className="meta num shrink-0">{Math.round(f.weight * 100)}%</span>
                            </div>
                            <div className="text-right num shrink-0 flex items-center gap-1.5">
                              {f.ratio !== null && (
                                <span
                                  className="font-semibold"
                                  style={{ color: barColor }}
                                  data-testid={f.neutral ? `factor-neutral-${f.canonicalKey}` : undefined}
                                >
                                  {f.neutral && f.ratio <= 0 ? (zh ? "正常" : "Normal") : `${f.ratio.toFixed(2)}×`}
                                </span>
                              )}
                              <span className="meta">
                                ({f.contribution >= 0 ? "+" : ""}
                                {f.contribution.toFixed(2)})
                              </span>
                            </div>
                          </div>

                          <div className="relative h-1.5 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
                            <div
                              className="h-full rounded-full transition-[width] duration-300"
                              style={{ width: `${barPct}%`, background: barColor }}
                            />
                            <div
                              className="absolute top-0 bottom-0 w-[1.5px] bg-[var(--text-primary)] opacity-35"
                              style={{ left: "40%" }}
                              title={zh ? "1.0× 期望值" : "1.0× Expected"}
                            />
                          </div>

                          {(zh ? f.detailZh : f.detailEn) && (
                            <div className="meta num">{zh ? f.detailZh : f.detailEn}</div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                player.post_status !== "hidden" &&
                player.post_status !== "pending" && (
                  <div className="card px-3.5 py-2 num" data-testid="v1-fallback-summary">
                    {[
                      [zh ? "伤害" : "Damage", player.actual_damage !== null ? player.actual_damage.toLocaleString() : "—"],
                      [zh ? "击杀" : "Kills", String(player.actual_frags ?? "—")],
                      [zh ? "点亮" : "Spotting", formatCompactNumber(player.actual_spotting)],
                      [zh ? "潜在" : "Potential", formatCompactNumber(player.actual_potential)],
                      [zh ? "防空" : "Planes", String(player.actual_planes ?? "—")],
                      ...(player.actual_base_xp != null || isReplaySourced(player)
                        ? [[zh ? "裸经验" : "Base XP", (player.actual_base_xp ?? player.actual_xp)?.toLocaleString() ?? "—"]]
                        : []),
                    ].map(([k, v]) => (
                      <div key={k} className="kv">
                        <span className="kv-label">{k}</span>
                        <span className="kv-value">{v}</span>
                      </div>
                    ))}
                  </div>
                )
              )}

              {/* Canonical Per-Player Provenance KV Block */}
              <div className="card px-3.5 py-1.5 num">
                <div className="kv">
                  <span className="kv-label">{zh ? "数据来源" : "Source"}</span>
                  <span className="kv-value">
                    {describeSignalSource(signalTier, player.actual_battles_delta, lang)}
                  </span>
                </div>
                <div className="kv">
                  <span className="kv-label">{zh ? "期望基准" : "Baseline"}</span>
                  <span className="kv-value" style={fallback ? { color: "var(--warning)" } : undefined}>
                    {describeExpectedSource(expectedSrc, fallback, lang, true)}
                    {bd?.expected_damage ? ` · ${Math.round(bd.expected_damage).toLocaleString()}` : ""}
                  </span>
                </div>
                {bd?.composite_ratio != null && (
                  <div className="kv">
                    <span className="kv-label">{zh ? "综合倍率" : "Composite"}</span>
                    <span className="kv-value">{Number(bd.composite_ratio).toFixed(2)}×</span>
                  </div>
                )}
              </div>
            </>
          ) : (
            /* Pre-Game Mode */
            <>
              <div className="card p-3.5 space-y-2 text-[12px] num">
                {(() => {
                  const selState = shipStatState(player);
                  const statusNote =
                    selState === "retrying"
                      ? zh
                        ? "重试中…"
                        : "Retrying…"
                      : selState === "unavailable"
                        ? zh
                          ? "API 不可用"
                          : "API unavailable"
                        : null;
                  const shipRowValue =
                    statusNote ??
                    (selState === "loading"
                      ? "…"
                      : selState === "first_battle"
                        ? player.ranked_ship_battles
                          ? "0"
                          : zh
                            ? "首战 (0)"
                            : "First Battle (0)"
                        : `${player.ship_battles ?? "-"} / ${player.ship_wr ?? "-"}% / ${player.ship_avg_damage?.toLocaleString() ?? "-"}`);

                  const shipNormPr = numOrNull(player.account_ship_norm_pr);
                  const acctClassicPr = numOrNull(player.account_pr);

                  return (
                    <>
                      <div className="flex items-center justify-between gap-3 pb-2.5 border-b border-[var(--border-color)]">
                        <div>
                          <div className="text-[11px] text-[var(--text-muted)]">{zh ? "预测评分" : "Predicted"}</div>
                          <div className="meta mt-0.5">{confidenceLabel(player.predicted_confidence, zh)}</div>
                        </div>
                        <span
                          className="text-[24px] font-bold leading-none"
                          style={{ color: player.predicted_color || "var(--text-muted)" }}
                        >
                          {fallback && player.predicted_rating !== null ? "~" : ""}
                          {player.predicted_rating !== null ? player.predicted_rating.toFixed(2) : statusNote ?? "N/A"}
                        </span>
                      </div>

                      <div>
                        <div className="kv">
                          <span className="kv-label">{zh ? "账号 场次 / 胜率 / 加权" : "Acct Games / WR / W-WR"}</span>
                          <span className="kv-value">
                            {player.account_battles?.toLocaleString() ?? "-"} /{" "}
                            <span style={{ color: winRateColor(player.account_wr) }}>{player.account_wr ?? "-"}%</span> /{" "}
                            <span style={{ color: winRateColor(player.weighted_wr) }}>{player.weighted_wr ?? "-"}%</span>
                          </span>
                        </div>

                        <div className="kv">
                          <span className="kv-label">
                            {shipNormPr !== null ? (zh ? "账号均权 / 经典 PR" : "Norm / Classic PR") : zh ? "账号 PR" : "Account PR"}
                          </span>
                          <span className="kv-value">
                            {shipNormPr !== null ? (
                              <>
                                <span style={{ color: prColor(shipNormPr) }}>{Math.round(shipNormPr)}</span>
                                <span className="text-[var(--text-muted)] font-normal"> · WN </span>
                                <span style={{ color: prColor(acctClassicPr) }}>{acctClassicPr ?? "-"}</span>
                              </>
                            ) : (
                              <span style={{ color: prColor(acctClassicPr) }}>{acctClassicPr ?? statusNote ?? "-"}</span>
                            )}
                          </span>
                        </div>

                        <div className="kv">
                          <span className="kv-label">{zh ? "本船 场次 / 胜率 / 场均" : "Ship Games / WR / DMG"}</span>
                          <span className="kv-value">{shipRowValue}</span>
                        </div>

                        {typeof player.ranked_battles === "number" && (
                          <>
                            <div className="kv" data-testid="drawer-ranked">
                              <span className="kv-label">{zh ? "排位 场次 / 胜率" : "Ranked Games / WR"}</span>
                              <span className="kv-value">
                                {player.ranked_battles.toLocaleString()} /{" "}
                                <span style={{ color: winRateColor(player.ranked_wr ?? null) }}>
                                  {player.ranked_wr != null ? `${player.ranked_wr}%` : "-"}
                                </span>
                              </span>
                            </div>
                            <div className="kv">
                              <span className="kv-label">{zh ? "本船排位 场次 / 胜率 / 场均" : "Ranked in Ship / WR / DMG"}</span>
                              <span className="kv-value">
                                {player.ranked_ship_battles ?? "-"} /{" "}
                                {player.ranked_ship_wr != null ? `${player.ranked_ship_wr}%` : "-"} /{" "}
                                {player.ranked_ship_avg_damage?.toLocaleString() ?? "-"}
                              </span>
                            </div>
                          </>
                        )}

                        {player.ship_pr != null && player.ship_pr > 0 && (
                          <div className="kv">
                            <span className="kv-label">{zh ? "本船 PR" : "Ship PR"}</span>
                            <span className="kv-value" style={{ color: prColor(player.ship_pr) }}>
                              {player.ship_pr}
                            </span>
                          </div>
                        )}
                      </div>
                    </>
                  );
                })()}
              </div>

              {player.predicted_breakdown && Object.keys(player.predicted_breakdown).length > 0 && (
                <div className="card p-3.5 space-y-2 text-[12px] num" data-testid="pregame-model-breakdown">
                  <div className="section-label">{zh ? "预测因子" : "Model Factors"}</div>
                  {(() => {
                    const pb = player.predicted_breakdown;
                    if (pb.reason === "hidden_or_no_battles") {
                      return <div className="meta">{zh ? "隐藏战绩或无历史场次" : "Hidden or zero battles"}</div>;
                    }
                    const acctScore = numOrNull(pb.account_score);
                    const ctxScore = numOrNull(pb.context_score);
                    const shipScore = numOrNull(pb.ship_score);
                    const shipWeight = numOrNull(pb.ship_weight);
                    const recentAdj = numOrNull(pb.recent_adj);
                    const expDmg = numOrNull(pb.expected_damage);
                    const expFrags = numOrNull(pb.expected_frags);

                    const rows: Array<{ label: string; value: React.ReactNode }> = [];
                    if (acctScore !== null) rows.push({ label: zh ? "账号底子" : "Account", value: `${acctScore.toFixed(2)}` });
                    if (ctxScore !== null) rows.push({ label: zh ? "同级同舰种" : "Tier & Class", value: `${ctxScore.toFixed(2)}` });
                    if (shipScore !== null) {
                      rows.push({
                        label: shipWeight !== null ? `${zh ? "本船历史" : "Ship"} (${Math.round(shipWeight * 100)}%)` : zh ? "本船历史" : "Ship",
                        value: `${shipScore.toFixed(2)}`,
                      });
                    }
                    if (recentAdj !== null) {
                      rows.push({
                        label: zh ? "近期修正" : "Recent Adj.",
                        value: (
                          <span
                            style={{
                              color:
                                recentAdj > 0 ? "var(--success)" : recentAdj < 0 ? "var(--danger)" : "var(--text-secondary)",
                            }}
                          >
                            {recentAdj > 0 ? "+" : ""}
                            {recentAdj.toFixed(2)}
                          </span>
                        ),
                      });
                    }
                    rows.push({
                      label: zh ? "期望基准" : "Baseline",
                      value: (
                        <span style={fallback ? { color: "var(--warning)" } : undefined}>
                          {describeExpectedSource(expectedSrc, fallback, lang, true)}
                          {expDmg !== null
                            ? ` · ${Math.round(expDmg).toLocaleString()}${expFrags !== null ? ` / ${expFrags.toFixed(2)}` : ""}`
                            : ""}
                        </span>
                      ),
                    });

                    const ratioChips: Array<[string, number | null]> = [
                      [zh ? "伤害" : "DMG", numOrNull(pb.damage_ratio)],
                      [zh ? "击杀" : "Kills", numOrNull(pb.frags_ratio)],
                      [zh ? "点亮" : "Spot", numOrNull(pb.spotting_ratio)],
                    ].filter(([, v]) => v !== null) as Array<[string, number]>;

                    return (
                      <div>
                        {rows.map((r) => (
                          <div key={r.label} className="kv">
                            <span className="kv-label">{r.label}</span>
                            <span className="kv-value">{r.value}</span>
                          </div>
                        ))}
                        {ratioChips.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 pt-2">
                            {ratioChips.map(([k, v]) => (
                              <span key={k} className="chip chip-neutral num">
                                {k} {v!.toFixed(2)}×
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })()}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
};
