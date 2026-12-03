import React, { useState } from "react";
import {
  AlertTriangle,
  Anchor,
  Award,
  Ban,
  Clock,
  Crosshair,
  Crown,
  Eye,
  Flag,
  Flame,
  Shield,
  Skull,
  TrendingDown,
  TrendingUp,
  Waves,
  Zap,
} from "lucide-react";
import { composeComment } from "../lib/postgameComments";
import { computeTeamBaseXpRanks, resolveBaseXp, resolveRowPrPair } from "../lib/postgameLayout";
import { TAG_META, tagsFor, type PlayerTag, type TagId } from "../lib/postgameTags";
import { formatCompactNumber, formatTier, prColor, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { damageSegments, formatDuration, isReplaySourced, mainAccuracy, topRibbons } from "../lib/replayStats";
import { PlayerBreakdownDrawer } from "./PlayerBreakdownDrawer";
import { isExpectedFallback, resolvePlayerSignalTier, usePrFocus } from "./SignalQualityBadge";
import type { Lang, PrFocusMode, RadarPlayer } from "../types";

const HERO_TAGS = new Set<TagId>(["mvp", "svp", "xp_ace"]);

function TagIcon({ id, className }: { id: TagId; className: string }) {
  switch (id) {
    case "mvp":
      return <Crown className={className} />;
    case "svp":
    case "xp_ace":
      return <Award className={className} />;
    case "damage_king":
    case "citadel_king":
    case "sharpshooter":
    case "high_value_hunter":
    case "brawler":
      return <Crosshair className={className} />;
    case "scout_pro":
      return <Eye className={className} />;
    case "reaper":
      return <Skull className={className} />;
    case "tank":
    case "sky_shield":
    case "iron_wall":
      return <Shield className={className} />;
    case "arsonist":
      return <Flame className={className} />;
    case "flood_lord":
    case "torpedo_ace":
      return <Waves className={className} />;
    case "cap_king":
    case "zone_warden":
      return <Flag className={className} />;
    case "dark_horse":
    case "overperformer":
      return <TrendingUp className={className} />;
    case "survivor":
    case "all_rounder":
    case "unsung_carry":
      return <Anchor className={className} />;
    case "underperformer":
    case "upset":
      return <TrendingDown className={className} />;
    default:
      return <AlertTriangle className={className} />;
  }
}

/**
 * Visually consistent tag pill: uniform neutral border/surface across every tag,
 * crisp 11px Lucide icon, and restrained 3-tier semantic accents (hero gold, positive teal, negative muted/red).
 */
export function TagPill({ tag, zh, size = "md" }: { tag: PlayerTag; zh: boolean; size?: "sm" | "md" }) {
  const m = TAG_META[tag.id];
  if (!m) return null;
  const isHero = HERO_TAGS.has(tag.id);
  const isNeg = tag.tone === "negative";
  const sz = size === "sm" ? "h-[18px] px-1.5 text-[11px] gap-1" : "h-[20px] px-2 text-[11px] gap-1";

  const iconColor = isHero
    ? "var(--warning)"
    : isNeg
      ? "var(--danger)"
      : "var(--friendly)";
  const textColor = isHero
    ? "var(--warning)"
    : isNeg
      ? "var(--text-muted)"
      : "var(--text-primary)";
  const borderColor = isHero
    ? "color-mix(in srgb, var(--warning) 42%, var(--border-color))"
    : "var(--border-color)";

  return (
    <span
      title={zh ? m.descZh : m.descEn}
      className={`inline-flex items-center rounded-[4px] font-medium whitespace-nowrap leading-none border ${sz}`}
      style={{ borderColor, color: textColor, background: "transparent" }}
    >
      <span style={{ color: iconColor }} className="inline-flex shrink-0" aria-hidden="true">
        <TagIcon id={tag.id} className="w-3 h-3" />
      </span>
      {zh ? m.zh : m.en}
    </span>
  );
}

function MiniStat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[12px] font-semibold num text-[var(--text-primary)] truncate flex items-baseline gap-1">
        <span>{value}</span>
        {sub && <span className="text-[11px] font-medium text-[var(--text-muted)]">{sub}</span>}
      </div>
    </div>
  );
}

function SpotlightCard({
  p,
  tags,
  outcome,
  matchId,
  lang,
  prFocus,
  bxpRank,
  onOpenBreakdown,
  justUpgraded,
}: {
  p: RadarPlayer;
  tags: PlayerTag[];
  outcome: string;
  matchId: string;
  lang: Lang;
  prFocus: PrFocusMode;
  bxpRank?: number;
  onOpenBreakdown: (p: RadarPlayer) => void;
  justUpgraded?: boolean;
}) {
  const zh = lang === "zh";
  const exact = p.post_status === "exact" && p.actual_rating !== null;
  const resolved = (p.post_status === "exact" || p.post_status === "diluted") && p.actual_rating !== null;
  const comment = composeComment(p, tags, outcome, matchId, lang);
  const ratingColor = p.actual_color || "var(--text-primary)";
  const delta = exact ? p.rating_delta : null;
  const replay = exact && isReplaySourced(p);
  const segments = replay ? damageSegments(p) : [];
  const ribbons = replay ? topRibbons(p) : [];
  const accuracy = replay ? mainAccuracy(p, 10) : null;

  const signalTier = resolvePlayerSignalTier(p);
  const fallback = isExpectedFallback(p);
  const { impactPr, classicPr, hasFlashDivergence } = resolveRowPrPair(p);
  const baseXp = resolveBaseXp(p);
  const effectiveTeamRank = p.actual_breakdown?.base_xp_team_rank ?? bxpRank;

  // Only show a per-card warning chip when this player's data is degraded relative to the match.
  const showDilutedWarn = signalTier === "api_diluted";
  const showFallbackWarn = fallback;

  return (
    <div
      role={resolved ? "button" : undefined}
      tabIndex={resolved ? 0 : undefined}
      onClick={resolved ? () => onOpenBreakdown(p) : undefined}
      onKeyDown={
        resolved
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onOpenBreakdown(p);
              }
            }
          : undefined
      }
      data-testid={`spotlight-why-${p.nickname}`}
      className={`@container card overflow-hidden flex flex-col animate-in min-w-0 transition-colors ${
        resolved ? "cursor-pointer hover:border-[var(--text-muted)]" : ""
      }`}
      style={p.is_self ? { boxShadow: "inset 2px 0 0 var(--accent)" } : undefined}
    >
      <div className="p-3.5 flex-1 flex flex-col gap-2.5 min-w-0">
        {/* Identity + Right Hero Rating & PR */}
        <div className="flex items-start justify-between gap-3 min-w-0">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
              <span
                className="text-[14px] font-semibold text-[var(--text-primary)] min-w-0 break-words [overflow-wrap:anywhere]"
                title={`${p.clan_tag ? `[${p.clan_tag}] ` : ""}${p.nickname}`}
              >
                {p.clan_tag && <span className="text-[var(--text-muted)] font-normal">[{p.clan_tag}] </span>}
                {p.nickname}
              </span>
              {showDilutedWarn && (
                <span className="chip chip-warn">
                  {p.actual_battles_delta > 1
                    ? zh
                      ? `${p.actual_battles_delta}局均值`
                      : `${p.actual_battles_delta}g avg`
                    : zh
                      ? "多局稀释"
                      : "Diluted"}
                </span>
              )}
              {showFallbackWarn && (
                <span className="chip chip-warn">{zh ? "基准估算" : "Est."}</span>
              )}
            </div>
            <div className="meta mt-0.5 truncate">
              <span className="font-semibold num">{formatTier(p.ship_tier)}</span>{" "}
              <span className="text-[var(--text-secondary)]">{shipDisplayName(p, lang)}</span>
            </div>
          </div>

          {/* Right: PR pair + colored 0-10 numeral (no filled tile) */}
          <div className="shrink-0 text-right flex items-start gap-3">
            {resolved && (impactPr !== null || classicPr !== null) && (
              <div className="flex flex-col items-end justify-center pt-0.5 num">
                {(() => {
                  const primaryIsImpact = prFocus === "impact" ? impactPr !== null : classicPr === null;
                  const pVal = primaryIsImpact ? impactPr : classicPr;
                  const pLbl = primaryIsImpact ? (zh ? "贡献PR" : "IPR") : "WN";
                  const sVal = primaryIsImpact ? classicPr : impactPr;
                  const sLbl = primaryIsImpact ? "WN" : zh ? "贡献" : "IPR";
                  return (
                    <>
                      <div className="flex items-baseline gap-1 leading-none">
                        <span className="text-[11px] text-[var(--text-muted)]">{pLbl}</span>
                        <span className="text-[13px] font-semibold" style={{ color: prColor(pVal) }}>
                          {pVal !== null ? pVal.toLocaleString() : "—"}
                        </span>
                        {hasFlashDivergence && (
                          <Zap className="w-3 h-3 text-[var(--warning)] shrink-0" aria-hidden="true" />
                        )}
                      </div>
                      {sVal !== null && (
                        <div className="text-[11px] text-[var(--text-muted)] leading-none mt-1">
                          {sLbl} <span style={{ color: prColor(sVal) }}>{sVal.toLocaleString()}</span>
                        </div>
                      )}
                    </>
                  );
                })()}
              </div>
            )}

            <div className="flex flex-col items-end">
              {resolved ? (
                <div
                  className="text-[26px] font-bold leading-none num"
                  style={{ color: ratingColor }}
                  title={zh ? "0–10 实战评分" : "0–10 Impact Rating"}
                >
                  {p.actual_rating!.toFixed(1)}
                </div>
              ) : p.hidden_profile || p.post_status === "hidden" ? (
                <div className="inline-flex items-center gap-1 text-[12px] text-[var(--text-muted)]">
                  <Ban className="w-3.5 h-3.5" /> {zh ? "隐藏" : "Hidden"}
                </div>
              ) : p.post_status === "unresolved" || p.post_status === "unsupported_mode" ? (
                <div className="text-[12px] text-[var(--text-muted)]">{zh ? "无数据" : "N/A"}</div>
              ) : (
                <div className="inline-flex items-center gap-1 text-[12px] text-[var(--text-muted)]">
                  <Clock className="w-3.5 h-3.5" /> {zh ? "等待" : "Pending"}
                </div>
              )}

              <div className="mt-1 text-[11px] num text-[var(--text-muted)] whitespace-nowrap">
                {zh ? "预测" : "pred"} {showsPrediction(p) ? (p.predicted_rating?.toFixed(1) ?? "—") : "—"}
                {delta !== null && delta !== undefined && (
                  <span
                    className="ml-1 font-medium"
                    style={{ color: delta >= 0 ? "var(--success)" : "var(--danger)" }}
                  >
                    {delta >= 0 ? "+" : ""}
                    {delta.toFixed(1)}
                  </span>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Tags (render nothing when empty) */}
        {tags.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {tags.slice(0, 5).map((t) => (
              <TagPill key={t.id} tag={t} zh={zh} />
            ))}
          </div>
        )}

        {/* Compact stats grid (includes uploader XP & credits neutrally when present) */}
        {exact && (
          <div className="grid grid-cols-2 @[320px]:grid-cols-4 gap-x-3 gap-y-1.5 py-2 border-t border-[var(--border-color)] min-w-0">
            <MiniStat label={zh ? "伤害" : "DMG"} value={formatCompactNumber(p.actual_damage)} />
            <MiniStat label={zh ? "击杀" : "Kills"} value={String(p.actual_frags ?? "-")} />
            <MiniStat label={zh ? "点亮" : "Spot"} value={formatCompactNumber(p.actual_spotting)} />
            <MiniStat label={zh ? "潜在" : "Pot"} value={formatCompactNumber(p.actual_potential)} />
            {replay && (
              <>
                <MiniStat label={zh ? "承伤" : "Taken"} value={formatCompactNumber(p.actual_damage_received)} />
                <MiniStat
                  label={zh ? "存活" : "Alive"}
                  value={p.actual_survived ? (zh ? "存活" : "Survived") : formatDuration(p.actual_life_time_sec)}
                />
                <MiniStat label={zh ? "命中率" : "Acc"} value={accuracy !== null ? `${accuracy}%` : "-"} />
                <MiniStat
                  label={zh ? "裸经验" : "Base XP"}
                  value={baseXp !== null ? baseXp.toLocaleString() : formatCompactNumber(p.actual_xp)}
                  sub={effectiveTeamRank === 1 ? "#1" : undefined}
                />
                {p.earned_xp != null && (
                  <MiniStat label={zh ? "结算经验" : "Subtotal XP"} value={formatCompactNumber(p.earned_xp)} />
                )}
                {p.earned_credits != null && (
                  <MiniStat label={zh ? "银币" : "Credits"} value={formatCompactNumber(p.earned_credits)} />
                )}
              </>
            )}
          </div>
        )}

        {/* Damage by type (replay only, muted palette) */}
        {replay && segments.length > 0 && (
          <div className={`space-y-1.5 ${justUpgraded ? "replay-unlock" : ""}`}>
            <div className="flex h-1.5 rounded-full overflow-hidden bg-[var(--bg-subtle)]">
              {segments.map((seg) => (
                <div
                  key={seg.id}
                  style={{ width: `${seg.pct}%`, background: seg.color }}
                  title={`${zh ? seg.zh : seg.en} ${seg.value.toLocaleString()} (${seg.pct.toFixed(0)}%)`}
                />
              ))}
            </div>
            <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 text-[11px] num text-[var(--text-secondary)]">
              {segments.map((seg) => (
                <span key={seg.id} className="inline-flex items-center gap-1 whitespace-nowrap">
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: seg.color }} />
                  {zh ? seg.zh : seg.en} {formatCompactNumber(seg.value)}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Ribbons */}
        {replay && ribbons.length > 0 && (
          <div className={`flex flex-wrap gap-1 ${justUpgraded ? "replay-unlock" : ""}`}>
            {ribbons.map((r) => (
              <span key={r.id} className="chip chip-neutral num">
                {zh ? r.zh : r.en}
                <span className="font-semibold text-[var(--text-primary)]">×{r.count}</span>
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Quiet match comment line */}
      {comment.text && (
        <div className="mt-auto px-3.5 py-2 border-t border-[var(--border-color)] text-[12px] leading-relaxed text-[var(--text-secondary)] break-words">
          {comment.text}
        </div>
      )}
    </div>
  );
}

/** Squad spotlight: badges + match review for you and up to two squadmates. */
export function SquadSpotlight({
  players,
  tagMap,
  outcome,
  matchId,
  lang,
  title,
  onOpenBreakdown,
  justUpgraded,
}: {
  players: RadarPlayer[];
  tagMap: Map<string, PlayerTag[]>;
  outcome: string;
  matchId: string;
  lang: Lang;
  title: string;
  onOpenBreakdown?: (p: RadarPlayer) => void;
  hasReplay?: boolean;
  justUpgraded?: boolean;
  suppressReplayHint?: boolean;
}) {
  const [prFocus] = usePrFocus();
  const [fallbackDrawerPlayer, setFallbackDrawerPlayer] = useState<RadarPlayer | null>(null);

  if (players.length === 0) return null;
  const bxpRanks = computeTeamBaseXpRanks(players);
  const handleBreakdown = (p: RadarPlayer) => {
    if (onOpenBreakdown) onOpenBreakdown(p);
    else setFallbackDrawerPlayer(p);
  };
  const cols =
    players.length >= 3
      ? "@[660px]:grid-cols-2 @[960px]:grid-cols-3"
      : players.length === 2
        ? "@[660px]:grid-cols-2"
        : "";
  return (
    <section className="@container space-y-2 min-w-0">
      <div className="section-label px-0.5 truncate">{title}</div>
      <div className={`grid grid-cols-1 ${cols} gap-3 items-stretch min-w-0`}>
        {players.map((p) => (
          <SpotlightCard
            key={`${p.team}-${p.nickname}-${p.ship_id}`}
            p={p}
            tags={tagsFor(tagMap, p)}
            outcome={outcome}
            matchId={matchId}
            lang={lang}
            prFocus={prFocus}
            bxpRank={bxpRanks.get(`${p.team}:${p.nickname}`)}
            onOpenBreakdown={handleBreakdown}
            justUpgraded={justUpgraded}
          />
        ))}
      </div>
      {!onOpenBreakdown && (
        <PlayerBreakdownDrawer
          player={fallbackDrawerPlayer}
          mode="postgame"
          lang={lang}
          onClose={() => setFallbackDrawerPlayer(null)}
        />
      )}
    </section>
  );
}
