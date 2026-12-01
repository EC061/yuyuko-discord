import React, { useEffect } from "react";
import { AlertTriangle, ArrowRight, Ban, Clock, Info, TrendingDown, TrendingUp, X, Zap } from "lucide-react";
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
  SignalQualityBadge,
  describeExpectedSource,
  isExpectedFallback,
  resolvePlayerSignalTier,
  usePrFocus,
} from "./SignalQualityBadge";
import type { ActualBreakdownV2, Lang, RadarPlayer, ScoreFactorItem } from "../types";

export interface PlayerBreakdownDrawerProps {
  player: RadarPlayer | null;
  mode: "pregame" | "postgame";
  lang: Lang;
  onClose: () => void;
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
    const bxp = numOrNull(raw.base_xp) ?? p.actual_base_xp ?? numOrNull(bd?.base_xp) ?? (isReplaySourced(p) ? p.actual_xp : null);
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
      zhParts.push(`去胜 ${Math.round(rxp)} / 全场中位 ${Math.round(lobbyMed)}`);
      enParts.push(`Raw ${Math.round(rxp)} vs Lobby Med ${Math.round(lobbyMed)}`);
    }
    return {
      zh: zhParts.join(" · ") || "按对局裸经验中位数校准",
      en: enParts.join(" · ") || "Calibrated vs lobby median raw XP",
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
        zh: `占领分 ${Math.round(cap)} · 防御分 ${Math.round(def)}`,
        en: `Cap pts ${Math.round(cap)} · Def pts ${Math.round(def)}`,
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
      en: `${pl ?? 0} planes shot down`,
    };
  }
  return { zh: "", en: "" };
}

export function normalizeBreakdownFactors(p: RadarPlayer): NormalizedFactor[] {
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
      return {
        canonicalKey: meta.canonical,
        labelZh: meta.zh,
        labelEn: meta.en,
        weight: f.weight,
        ratio,
        contribution,
        detailZh: detail.zh,
        detailEn: detail.en,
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
}) => {
  const zh = lang === "zh";
  const [prFocus] = usePrFocus();

  useEffect(() => {
    if (!player) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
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

  const factors = mode === "postgame" ? normalizeBreakdownFactors(player) : [];
  const bd = player.actual_breakdown;

  return (
    <div
      className="fixed inset-0 bg-black/45 backdrop-blur-[1.5px] flex justify-end z-50"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={zh ? "玩家评分明细" : "Player Score Breakdown"}
      data-testid="player-breakdown-drawer"
    >
      <div
        className="drawer-in w-[430px] max-w-full bg-[var(--bg-card)] border-l border-[var(--border-color)] h-full overflow-y-auto shadow-2xl flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="h-1 shrink-0" style={{ background: `var(--${player.team})` }} />

        <div className="p-4 space-y-3.5 flex-1">
          {/* Identity Header */}
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span
                  className="text-[10.5px] font-bold uppercase tracking-wider"
                  style={{ color: `var(--${player.team})` }}
                >
                  {player.team === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy"}
                </span>
                {player.is_self && (
                  <span className="chip" style={{ background: "var(--accent)", color: "var(--accent-fg)" }}>
                    YOU
                  </span>
                )}
                {player.is_guildmate && (
                  <span className="chip" style={{ color: "#7c3aed", background: "rgba(124, 58, 237, 0.12)" }}>
                    {zh ? "工会" : "Guild"}
                  </span>
                )}
                {player.highlight_tags?.includes("clanmate") && (
                  <span className="chip" style={{ color: "#0284c7", background: "rgba(14, 165, 233, 0.12)" }}>
                    {zh ? "军团" : "Clan"}
                  </span>
                )}
              </div>

              <div className="text-base font-extrabold mt-0.5 break-words [overflow-wrap:anywhere]">
                {player.clan_tag ? <span className="text-[var(--accent-text)]">[{player.clan_tag}] </span> : null}
                {player.nickname}
              </div>

              <div className="text-xs text-[var(--text-secondary)] mt-0.5">
                <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                  {formatTier(player.ship_tier)}
                </span>{" "}
                <span className="font-semibold text-[var(--text-primary)]">{shipDisplayName(player, lang)}</span> ·{" "}
                {shipClassLabel(player.ship_type, zh)}
              </div>

              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                {mode === "postgame" ? (
                  <SignalQualityBadge
                    signalTier={signalTier}
                    battlesDelta={player.actual_battles_delta}
                    expectedSource={expectedSrc}
                    expectedFallback={fallback}
                    showFallbackPill
                    lang={lang}
                  />
                ) : (
                  <SignalQualityBadge
                    signalTier={fallback ? "estimated_fallback" : undefined}
                    expectedSource={expectedSrc}
                    expectedFallback={fallback}
                    showFallbackPill
                    lang={lang}
                  />
                )}
                {bd?.short_game && (
                  <span
                    className="chip"
                    style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 13%, transparent)" }}
                  >
                    {zh ? "短局时间校准" : "Short-Game Scaled"}
                  </span>
                )}
                {bd?.is_afk && (
                  <span
                    className="chip"
                    style={{ color: "var(--danger)", background: "color-mix(in srgb, var(--danger) 13%, transparent)" }}
                  >
                    AFK
                  </span>
                )}
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              aria-label={zh ? "关闭明细" : "Close breakdown"}
              className="p-1.5 rounded-lg hover:bg-[var(--bg-subtle)] cursor-pointer text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors shrink-0"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {mode === "postgame" ? (
            <>
              {/* Dual / Triple Score Hero: Impact Rating (0-10) + Impact PR + Classic PR */}
              <div className="card p-3.5 space-y-3">
                {player.post_status === "hidden" ? (
                  <div className="flex items-center gap-2 text-xs text-[var(--text-muted)] py-2">
                    <Ban className="w-4 h-4 shrink-0" />
                    <span>{zh ? "该玩家已隐藏战绩，无法获取单局结算数据。" : "Player profile is hidden; post-game stats unavailable."}</span>
                  </div>
                ) : player.post_status === "pending" ? (
                  <div className="flex items-center gap-2 text-xs text-[var(--accent-text)] py-2">
                    <Clock className="w-4 h-4 shrink-0 animate-pulse" />
                    <span>{zh ? "正在等待战后 API 或录像结算数据同步…" : "Waiting for post-game API or replay results…"}</span>
                  </div>
                ) : (
                  <>
                    <div className="grid grid-cols-3 gap-2 text-center tnum">
                      {/* 1. Impact Rating 0-10 */}
                      <div className="p-2.5 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-color)] flex flex-col justify-between">
                        <div className="text-[10px] font-semibold text-[var(--text-muted)]">
                          {zh ? "实战评分 (0–10)" : "Impact 0–10"}
                        </div>
                        <div
                          className="text-2xl font-black leading-none my-1"
                          style={{ color: player.actual_color || "var(--text-primary)" }}
                        >
                          {player.actual_rating !== null ? player.actual_rating.toFixed(2) : "—"}
                        </div>
                        <div className="text-[10px] text-[var(--text-muted)] flex items-center justify-center gap-0.5">
                          {showsPrediction(player) ? (
                            <>
                              <span>{player.predicted_rating?.toFixed(1)}</span>
                              <ArrowRight className="w-2.5 h-2.5" />
                              {player.rating_delta !== null ? (
                                <span
                                  className="font-bold inline-flex items-center"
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
                            <span>{zh ? "无预测基准" : "No pred"}</span>
                          )}
                        </div>
                      </div>

                      {/* 2 & 3. Impact PR + Classic PR ordered by user preference */}
                      {(prFocus === "classic" ? (["classic", "impact"] as const) : (["impact", "classic"] as const)).map(
                        (kind) => {
                          const isImpact = kind === "impact";
                          const val = isImpact ? impactPr : classicPr;
                          const label = isImpact
                            ? zh
                              ? "贡献 PR"
                              : "Impact PR"
                            : zh
                              ? "经典 PR (WN)"
                              : "Classic PR (WN)";
                          const sub = isImpact
                            ? signalTier === "replay_verified"
                              ? zh
                                ? "含裸经验·占防"
                                : "XP + Utility"
                              : zh
                                ? "多维战功校准"
                                : "Combat Utility"
                            : zh
                              ? "纯伤·杀·胜负"
                              : "DMG · Kills · W/L";
                          return (
                            <div
                              key={kind}
                              className="p-2.5 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-color)] flex flex-col justify-between"
                            >
                              <div className="text-[10px] font-semibold text-[var(--text-muted)] truncate">{label}</div>
                              <div
                                className="text-2xl font-black leading-none my-1"
                                style={{ color: val && val > 0 ? prColor(val) : "var(--text-muted)" }}
                              >
                                {val !== null && val > 0 ? Math.round(val).toLocaleString() : "—"}
                              </div>
                              <div className="text-[10px] text-[var(--text-muted)] truncate">{sub}</div>
                            </div>
                          );
                        }
                      )}
                    </div>

                    {bd?.composite_ratio != null && (
                      <div className="flex items-center justify-between text-[11px] text-[var(--text-secondary)] pt-1 border-t border-[var(--border-color)] tnum">
                        <span>{zh ? "综合战功倍率 (1.00× = 同船平均)" : "Composite Ratio (1.00× = Expected)"}</span>
                        <span className="font-bold text-[var(--text-primary)]">{Number(bd.composite_ratio).toFixed(2)}×</span>
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* Automatic Divergence Callout Banner when |Impact PR - Classic PR| >= 300 */}
              {showDivergence && prDiff !== null && (
                <div
                  className="rounded-xl p-3 text-xs space-y-1 border"
                  style={{
                    background:
                      prDiff > 0
                        ? "color-mix(in srgb, var(--success) 9%, transparent)"
                        : "color-mix(in srgb, var(--warning) 10%, transparent)",
                    borderColor:
                      prDiff > 0
                        ? "color-mix(in srgb, var(--success) 32%, transparent)"
                        : "color-mix(in srgb, var(--warning) 35%, transparent)",
                  }}
                  data-testid="pr-divergence-banner"
                >
                  <div
                    className="font-bold flex items-center gap-1.5"
                    style={{ color: prDiff > 0 ? "var(--success)" : "var(--warning)" }}
                  >
                    {prDiff > 0 ? <Zap className="w-3.5 h-3.5 shrink-0" /> : <AlertTriangle className="w-3.5 h-3.5 shrink-0" />}
                    <span>
                      {zh
                        ? `贡献 PR 与经典 PR 相差 ${prDiff > 0 ? "+" : ""}${prDiff}`
                        : `Impact PR vs Classic PR Divergence (${prDiff > 0 ? "+" : ""}${prDiff})`}
                    </span>
                  </div>
                  <p className="text-[11.5px] leading-relaxed text-[var(--text-secondary)]">
                    {prDiff > 0
                      ? zh
                        ? "经典 WN PR 仅统计总伤害、击杀数与约 ±650 分的胜负奖惩；本局你在高价值目标血量占比（反映在裸经验排名）、占点防御、点亮侦察或败方尽力局中打出了远超纸面总伤的实战贡献。"
                        : "Classic WN PR only counts raw damage, kills, and a ~650-PR win/loss swing. Impact PR credits your high-value target HP% (via Base XP), caps/defends, spotting, and carry effort regardless of team outcome."
                      : zh
                        ? "经典 WN PR 受总伤害刷取与胜方约 +650 分加成拉高；但结合本局对局裸经验占比、占防与团队功能性来看，实际控场贡献低于传统纸面 PR。"
                        : "Classic WN PR is boosted here by raw damage volume or the ~650-PR win bonus, whereas lobby-relative Base XP, objectives, and team utility indicate lower net match impact."}
                  </p>
                </div>
              )}

              {/* Factor Contribution Bars (v2) OR Legacy v1 Fallback Summary */}
              {factors.length > 0 ? (
                <div className="card p-3.5 space-y-2.5" data-testid="factor-bars">
                  <div className="flex items-center justify-between">
                    <span className="section-label">
                      {zh ? "评分因子贡献拆解" : "Factor Contribution Breakdown"}
                    </span>
                    <span className="text-[10px] text-[var(--text-muted)] tnum">
                      {zh ? "竖线 = 1.0× 期望基准" : "Tick = 1.0× Expected"}
                    </span>
                  </div>

                  <div className="space-y-2.5">
                    {factors.map((f) => {
                      const r = f.ratio ?? 0;
                      // Scale bar across 0..2.5x so 1.0x sits cleanly at 40%
                      const barPct = Math.max(2, Math.min(100, (r / 2.5) * 100));
                      const barColor =
                        r >= 1.35
                          ? "var(--success)"
                          : r >= 0.9
                            ? "var(--accent)"
                            : r >= 0.6
                              ? "var(--warning)"
                              : "var(--danger)";
                      return (
                        <div key={f.canonicalKey} className="space-y-1 text-xs">
                          <div className="flex items-baseline justify-between gap-2">
                            <div className="flex items-center gap-1.5 min-w-0">
                              <span className="font-bold text-[var(--text-primary)] truncate">
                                {zh ? f.labelZh : f.labelEn}
                              </span>
                              <span className="text-[10px] text-[var(--text-muted)] tnum shrink-0">
                                {Math.round(f.weight * 100)}%
                              </span>
                            </div>
                            <div className="text-right tnum shrink-0 flex items-center gap-1.5">
                              {f.ratio !== null && (
                                <span className="font-bold" style={{ color: barColor }}>
                                  {f.ratio.toFixed(2)}×
                                </span>
                              )}
                              <span className="text-[10.5px] text-[var(--text-muted)]">
                                ({f.contribution >= 0 ? "+" : ""}
                                {f.contribution.toFixed(2)})
                              </span>
                            </div>
                          </div>

                          <div className="relative h-2 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
                            <div
                              className="h-full rounded-full transition-[width] duration-300"
                              style={{ width: `${barPct}%`, background: barColor }}
                            />
                            {/* 1.0x expected marker at 40% of 2.5x */}
                            <div
                              className="absolute top-0 bottom-0 w-[2px] bg-[var(--text-primary)] opacity-45"
                              style={{ left: "40%" }}
                              title={zh ? "1.0× 同船期望值" : "1.0× Ship Expected"}
                            />
                          </div>

                          {(zh ? f.detailZh : f.detailEn) && (
                            <div className="text-[10.5px] text-[var(--text-muted)] tnum">
                              {zh ? f.detailZh : f.detailEn}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : (
                player.post_status !== "hidden" &&
                player.post_status !== "pending" && (
                  <div className="card p-3.5 space-y-2 text-xs tnum" data-testid="v1-fallback-summary">
                    <div className="section-label">{zh ? "单局核心战绩汇总" : "Combat Performance Summary"}</div>
                    {[
                      [
                        zh ? "造成伤害" : "Damage Dealt",
                        player.actual_damage !== null ? player.actual_damage.toLocaleString() : "—",
                      ],
                      [zh ? "击沉敌舰" : "Kills (Frags)", String(player.actual_frags ?? "—")],
                      [zh ? "点亮伤害" : "Spotting Damage", formatCompactNumber(player.actual_spotting)],
                      [zh ? "潜在伤害" : "Potential Damage", formatCompactNumber(player.actual_potential)],
                      [zh ? "击落飞机" : "Planes Shot Down", String(player.actual_planes ?? "—")],
                      ...(player.actual_base_xp != null || isReplaySourced(player)
                        ? [
                            [
                              zh ? "裸经验 (不含加成)" : "Base XP (Raw)",
                              (player.actual_base_xp ?? player.actual_xp)?.toLocaleString() ?? "—",
                            ],
                          ]
                        : []),
                    ].map(([k, v]) => (
                      <div key={k} className="flex justify-between gap-3">
                        <span className="text-[var(--text-muted)]">{k}</span>
                        <span className="font-semibold text-[var(--text-primary)]">{v}</span>
                      </div>
                    ))}
                  </div>
                )
              )}

              {/* Baseline Provenance Footer Note */}
              <div className="rounded-xl bg-[var(--bg-subtle)] px-3 py-2.5 text-[11px] text-[var(--text-muted)] flex items-start gap-2">
                <Info className="w-3.5 h-3.5 shrink-0 mt-0.5 text-[var(--accent-text)]" />
                <span>
                  {describeExpectedSource(expectedSrc, fallback, lang)}
                  {bd?.expected_damage
                    ? zh
                      ? `（期望伤害 ${Math.round(bd.expected_damage).toLocaleString()} · 期望击杀 ${Number(bd.expected_frags ?? 0).toFixed(2)}）`
                      : ` (Exp. DMG ${Math.round(bd.expected_damage).toLocaleString()} · Exp. Kills ${Number(bd.expected_frags ?? 0).toFixed(2)})`
                    : ""}
                </span>
              </div>
            </>
          ) : (
            /* Pre-Game Mode (replaces raw Object.entries dump in LiveRadarView) */
            <>
              <div className="card p-3.5 space-y-2.5 text-xs tnum">
                {(() => {
                  const selState = shipStatState(player);
                  const statusNote =
                    selState === "retrying"
                      ? zh
                        ? "重试中…"
                        : "Retrying…"
                      : selState === "unavailable"
                        ? zh
                          ? "WG API 暂时不可用"
                          : "WG API temporarily unavailable"
                        : null;
                  const shipRowValue =
                    statusNote ??
                    (selState === "loading"
                      ? "…"
                      : selState === "first_battle"
                        ? zh
                          ? "首次出战 (0 场)"
                          : "First Battle (0 gms)"
                        : `${player.ship_battles ?? "-"} / ${player.ship_wr ?? "-"}% / ${player.ship_avg_damage?.toLocaleString() ?? "-"}`);

                  const shipNormPr = numOrNull(player.account_ship_norm_pr);
                  const acctClassicPr = numOrNull(player.account_pr);

                  return (
                    <>
                      <div className="flex items-center justify-between gap-3 pb-2 border-b border-[var(--border-color)]">
                        <div>
                          <div className="text-[10.5px] font-semibold text-[var(--text-muted)]">
                            {zh ? "赛前预测评分 (0–10)" : "Predicted Rating (0–10)"}
                          </div>
                          <div className="text-[11px] text-[var(--text-secondary)] mt-0.5">
                            {confidenceLabel(player.predicted_confidence, zh)}
                          </div>
                        </div>
                        <div className="text-right">
                          <span
                            className="inline-block px-3 py-1 rounded-xl text-xl font-black text-white"
                            style={{ backgroundColor: player.predicted_color || "#64748b" }}
                          >
                            {fallback && player.predicted_rating !== null ? "~" : ""}
                            {player.predicted_rating !== null ? player.predicted_rating.toFixed(2) : statusNote ?? "N/A"}
                          </span>
                        </div>
                      </div>

                      <div className="space-y-2 pt-0.5">
                        <div className="flex justify-between gap-3">
                          <span className="text-[var(--text-muted)]">{zh ? "账号场次 / 胜率 / 加权" : "Acct Battles / WR / W-WR"}</span>
                          <span className="font-semibold text-right">
                            {player.account_battles?.toLocaleString() ?? "-"} /{" "}
                            <span style={{ color: winRateColor(player.account_wr) }}>{player.account_wr ?? "-"}%</span> /{" "}
                            <span style={{ color: winRateColor(player.weighted_wr) }}>{player.weighted_wr ?? "-"}%</span>
                          </span>
                        </div>

                        <div className="flex justify-between gap-3">
                          <span className="text-[var(--text-muted)]">
                            {shipNormPr !== null
                              ? zh
                                ? "账号均权 PR / 经典 PR"
                                : "Acct Ship-Norm / Classic PR"
                              : zh
                                ? "账号经典 PR (WN)"
                                : "Account PR (WN)"}
                          </span>
                          <span className="font-bold text-right">
                            {shipNormPr !== null ? (
                              <>
                                <span style={{ color: prColor(shipNormPr) }}>{Math.round(shipNormPr)}</span>
                                <span className="text-[var(--text-muted)] font-normal"> · WN </span>
                                <span style={{ color: prColor(acctClassicPr) }}>{acctClassicPr ?? "-"}</span>
                              </>
                            ) : (
                              <span style={{ color: prColor(acctClassicPr) }}>
                                {acctClassicPr ?? statusNote ?? "-"}
                              </span>
                            )}
                          </span>
                        </div>

                        <div className="flex justify-between gap-3">
                          <span className="text-[var(--text-muted)]">{zh ? "本船场次 / 胜率 / 场均" : "Ship Battles / WR / DMG"}</span>
                          <span className="font-semibold text-right">{shipRowValue}</span>
                        </div>

                        {player.ship_pr != null && player.ship_pr > 0 && (
                          <div className="flex justify-between gap-3">
                            <span className="text-[var(--text-muted)]">{zh ? "本船历史 PR" : "Ship Career PR"}</span>
                            <span className="font-bold text-right" style={{ color: prColor(player.ship_pr) }}>
                              {player.ship_pr}
                            </span>
                          </div>
                        )}
                      </div>
                    </>
                  );
                })()}
              </div>

              {/* Human-readable localized Prediction Model Breakdown (never raw snake_case!) */}
              {player.predicted_breakdown && Object.keys(player.predicted_breakdown).length > 0 && (
                <div className="card p-3.5 space-y-2.5 text-xs tnum" data-testid="pregame-model-breakdown">
                  <div className="section-label">{zh ? "预测模型因子分解" : "Prediction Model Factors"}</div>
                  {(() => {
                    const pb = player.predicted_breakdown;
                    if (pb.reason === "hidden_or_no_battles") {
                      return (
                        <div className="text-[var(--text-muted)]">
                          {zh ? "隐藏战绩或无可用历史场次，不参与均值计算。" : "Hidden profile or zero battles; excluded from team means."}
                        </div>
                      );
                    }
                    const acctScore = numOrNull(pb.account_score);
                    const ctxScore = numOrNull(pb.context_score);
                    const shipScore = numOrNull(pb.ship_score);
                    const shipWeight = numOrNull(pb.ship_weight);
                    const recentAdj = numOrNull(pb.recent_adj);
                    const expDmg = numOrNull(pb.expected_damage);
                    const expFrags = numOrNull(pb.expected_frags);

                    const rows: Array<{ label: string; value: React.ReactNode; sub?: string }> = [];
                    if (acctScore !== null) {
                      rows.push({
                        label: zh ? "账号底子" : "Account Baseline",
                        value: `${acctScore.toFixed(2)} / 10`,
                        sub: zh ? "70% 账号PR + 30% 胜率锚定" : "70% PR + 30% WR prior",
                      });
                    }
                    if (ctxScore !== null) {
                      rows.push({
                        label: zh ? "同级同舰种" : "Tier & Class Context",
                        value: `${ctxScore.toFixed(2)} / 10`,
                        sub: zh ? "平滑新船样本噪声" : "Smoothed class-tier prior",
                      });
                    }
                    if (shipScore !== null) {
                      rows.push({
                        label: zh ? "本船历史" : "Ship History",
                        value: `${shipScore.toFixed(2)} / 10`,
                        sub:
                          shipWeight !== null
                            ? zh
                              ? `融合权重 ${Math.round(shipWeight * 100)}%`
                              : `Blend weight ${Math.round(shipWeight * 100)}%`
                            : undefined,
                      });
                    }
                    if (recentAdj !== null) {
                      rows.push({
                        label: zh ? "近期修正" : "Recent Form Adj.",
                        value: (
                          <span
                            style={{
                              color:
                                recentAdj > 0
                                  ? "var(--success)"
                                  : recentAdj < 0
                                    ? "var(--danger)"
                                    : "var(--text-secondary)",
                            }}
                          >
                            {recentAdj > 0 ? "+" : ""}
                            {recentAdj.toFixed(2)}
                          </span>
                        ),
                      });
                    }
                    rows.push({
                      label: zh ? "期望基准来源" : "Expected Baseline",
                      value: describeExpectedSource(expectedSrc, fallback, lang, true),
                      sub:
                        expDmg !== null
                          ? zh
                            ? `期望场均 ${Math.round(expDmg).toLocaleString()}${expFrags !== null ? ` · 击杀 ${expFrags.toFixed(2)}` : ""}`
                            : `Exp DMG ${Math.round(expDmg).toLocaleString()}${expFrags !== null ? ` · Kills ${expFrags.toFixed(2)}` : ""}`
                          : undefined,
                    });

                    const ratioChips: Array<[string, number | null]> = [
                      [zh ? "伤害比" : "DMG", numOrNull(pb.damage_ratio)],
                      [zh ? "击杀比" : "Kills", numOrNull(pb.frags_ratio)],
                      [zh ? "点亮比" : "Spot", numOrNull(pb.spotting_ratio)],
                      [zh ? "潜在比" : "Pot", numOrNull(pb.potential_ratio)],
                      [zh ? "防空比" : "AA", numOrNull(pb.planes_ratio)],
                    ].filter(([, v]) => v !== null) as Array<[string, number | null]>;

                    return (
                      <>
                        <div className="space-y-2">
                          {rows.map((r) => (
                            <div key={r.label} className="flex items-start justify-between gap-3">
                              <div className="min-w-0">
                                <div className="text-[var(--text-secondary)] font-medium">{r.label}</div>
                                {r.sub && <div className="text-[10px] text-[var(--text-muted)]">{r.sub}</div>}
                              </div>
                              <div className="font-bold text-right text-[var(--text-primary)] shrink-0">{r.value}</div>
                            </div>
                          ))}
                        </div>
                        {ratioChips.length > 0 && (player.ship_battles ?? 0) > 0 && (
                          <div className="pt-2 border-t border-[var(--border-color)] flex flex-wrap gap-1.5">
                            {ratioChips.map(([lbl, val]) => (
                              <span
                                key={lbl}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-[var(--bg-subtle)] text-[10.5px]"
                              >
                                <span className="text-[var(--text-muted)]">{lbl}</span>
                                <span className="font-bold text-[var(--text-primary)]">{val!.toFixed(2)}×</span>
                              </span>
                            ))}
                          </div>
                        )}
                      </>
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
