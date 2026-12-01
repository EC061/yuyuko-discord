import React from "react";
import { Ban, Clock, TrendingDown, TrendingUp, Sparkles } from "lucide-react";
import { composeComment } from "../lib/postgameComments";
import { TAG_META, tagsFor, type PlayerTag } from "../lib/postgameTags";
import { formatCompactNumber, formatTier, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { damageSegments, formatDuration, isReplaySourced, mainAccuracy, topRibbons } from "../lib/replayStats";
import type { Lang, RadarPlayer } from "../types";

const HERO_TAGS = new Set(["mvp", "svp"]);

export function TagPill({ tag, zh, size = "md" }: { tag: PlayerTag; zh: boolean; size?: "sm" | "md" }) {
  const m = TAG_META[tag.id];
  const hero = HERO_TAGS.has(tag.id);
  const sz = size === "sm" ? "h-[17px] px-1.5 text-[10px] gap-0.5" : "h-[22px] px-2 text-[11px] gap-1";
  return (
    <span
      title={zh ? m.descZh : m.descEn}
      className={`inline-flex items-center rounded-full font-bold whitespace-nowrap leading-none ${sz}`}
      style={
        hero
          ? {
              color: "#fff",
              background: `linear-gradient(135deg, ${m.color}, color-mix(in srgb, ${m.color} 60%, #000))`,
              boxShadow: `0 1px 6px color-mix(in srgb, ${m.color} 45%, transparent)`,
              textShadow: "0 1px 1px rgba(0,0,0,0.25)",
            }
          : {
              color: m.color,
              background: `color-mix(in srgb, ${m.color} 13%, transparent)`,
              border: `1px solid color-mix(in srgb, ${m.color} 32%, transparent)`,
            }
      }
    >
      <span aria-hidden="true">{m.emoji}</span>
      {zh ? m.zh : m.en}
    </span>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <div className="text-[9.5px] uppercase tracking-wide text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[12px] font-bold tnum text-[var(--text-secondary)] truncate">{value}</div>
    </div>
  );
}

function SpotlightCard({
  p,
  tags,
  outcome,
  matchId,
  lang,
  justUpgraded,
}: {
  p: RadarPlayer;
  tags: PlayerTag[];
  outcome: string;
  matchId: string;
  lang: Lang;
  justUpgraded?: boolean;
}) {
  const zh = lang === "zh";
  const exact = p.post_status === "exact" && p.actual_rating !== null;
  const comment = composeComment(p, tags, outcome, matchId, lang);
  const accent =
    comment.tone === "positive" ? "var(--success)" : comment.tone === "negative" ? "var(--danger)" : "var(--accent)";
  const ratingColor = p.actual_color || "var(--accent)";
  const delta = exact ? p.rating_delta : null;
  const replay = exact && isReplaySourced(p);
  const segments = replay ? damageSegments(p) : [];
  const ribbons = replay ? topRibbons(p) : [];
  const accuracy = replay ? mainAccuracy(p, 10) : null;

  return (
    <div
      className="@container card overflow-hidden flex flex-col animate-in min-w-0"
      style={p.is_self ? { borderColor: "color-mix(in srgb, var(--accent) 45%, var(--border-color))" } : undefined}
    >
      <div className="h-[3px]" style={{ background: `linear-gradient(90deg, ${accent}, transparent)` }} />
      <div className="p-3.5 flex-1 flex flex-col gap-3 min-w-0">
        {/* Identity + score */}
        <div className="flex items-start gap-2.5 min-w-0">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 min-w-0">
              <span
                className="text-[14px] font-extrabold min-w-0 break-words [overflow-wrap:anywhere]"
                title={`${p.clan_tag ? `[${p.clan_tag}] ` : ""}${p.nickname}`}
              >
                {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                {p.nickname}
              </span>
              {p.is_self && (
                <span className="chip shrink-0" style={{ background: "var(--accent)", color: "var(--accent-fg)" }}>
                  YOU
                </span>
              )}
            </div>
            <div className="text-[12px] text-[var(--text-secondary)] truncate mt-0.5">
              <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                {formatTier(p.ship_tier)}
              </span>{" "}
              {shipDisplayName(p, lang)}
            </div>
          </div>
          <div className="shrink-0 text-right">
            {exact ? (
              <div
                className="px-2.5 py-1 rounded-xl text-[22px] leading-none font-black tnum text-white"
                style={{ background: ratingColor, textShadow: "0 1px 1px rgba(0,0,0,0.25)" }}
              >
                {p.actual_rating!.toFixed(1)}
              </div>
            ) : p.hidden_profile || p.post_status === "hidden" ? (
              <div className="inline-flex items-center gap-1 text-[12px] font-semibold text-[var(--text-muted)]">
                <Ban className="w-3.5 h-3.5" /> {zh ? "隐藏" : "Hidden"}
              </div>
            ) : p.post_status === "diluted" ? (
              <div
                className="inline-flex items-center gap-1 text-[12px] font-semibold"
                style={{ color: "var(--warning)" }}
              >
                {zh ? "多局稀释" : "Diluted"}
              </div>
            ) : p.post_status === "unresolved" || p.post_status === "unsupported_mode" ? (
              <div className="inline-flex items-center gap-1 text-[12px] font-semibold text-[var(--text-muted)]">
                {zh ? "需回放补全" : "Needs Replay"}
              </div>
            ) : (
              <div className="inline-flex items-center gap-1 text-[12px] font-semibold text-[var(--accent-text)]">
                <Clock className="w-3.5 h-3.5 animate-pulse" /> {zh ? "结算中" : "Syncing"}
              </div>
            )}
            <div className="mt-1 text-[10.5px] tnum text-[var(--text-muted)] whitespace-nowrap">
              {zh ? "预测" : "pred"} {showsPrediction(p) ? (p.predicted_rating?.toFixed(1) ?? "—") : "—"}
              {delta !== null && delta !== undefined && (
                <span
                  className="ml-1 inline-flex items-center gap-0.5 font-bold"
                  style={{ color: delta >= 0 ? "var(--success)" : "var(--danger)" }}
                >
                  {delta >= 0 ? <TrendingUp className="w-3 h-3" /> : <TrendingDown className="w-3 h-3" />}
                  {delta >= 0 ? "+" : ""}
                  {delta.toFixed(1)}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Badges */}
        <div className="flex flex-wrap gap-1.5 min-h-[22px]">
          {tags.length > 0 ? (
            tags.slice(0, 5).map((t) => <TagPill key={t.id} tag={t} zh={zh} />)
          ) : (
            <span className="text-[11px] text-[var(--text-muted)]">
              {exact ? (zh ? "本局中规中矩，暂无称号" : "A steady game — no badges this time") : zh ? "等待战后数据生成称号" : "Badges appear once results sync"}
            </span>
          )}
        </div>

        {/* Compact stats */}
        {exact && (
          <div className="grid grid-cols-2 @[320px]:grid-cols-4 gap-x-2 gap-y-1.5 px-2.5 py-2 rounded-lg bg-[var(--bg-subtle)] min-w-0">
            <MiniStat label={zh ? "伤害" : "DMG"} value={formatCompactNumber(p.actual_damage)} />
            <MiniStat label={zh ? "击杀" : "Kills"} value={String(p.actual_frags ?? "-")} />
            <MiniStat label={zh ? "点亮" : "Spot"} value={formatCompactNumber(p.actual_spotting)} />
            <MiniStat label={zh ? "潜在" : "Tank"} value={formatCompactNumber(p.actual_potential)} />
            {replay && (
              <>
                <MiniStat label={zh ? "承伤" : "Taken"} value={formatCompactNumber(p.actual_damage_received)} />
                <MiniStat
                  label={zh ? "存活" : "Alive"}
                  value={p.actual_survived ? (zh ? "存活" : "Survived") : formatDuration(p.actual_life_time_sec)}
                />
                <MiniStat label={zh ? "命中率" : "Accuracy"} value={accuracy !== null ? `${accuracy}%` : "-"} />
                <MiniStat label={zh ? "经验" : "XP"} value={formatCompactNumber(p.earned_xp ?? p.actual_xp)} />
              </>
            )}
          </div>
        )}

        {/* Damage by type (replay only) */}
        {replay && segments.length > 0 && (
          <div className={`space-y-1.5 ${justUpgraded ? "replay-unlock" : ""}`}>
            <div className="flex h-2 rounded-full overflow-hidden bg-[var(--bg-subtle)]">
              {segments.map((seg) => (
                <div
                  key={seg.id}
                  style={{ width: `${seg.pct}%`, background: seg.color }}
                  title={`${zh ? seg.zh : seg.en} ${seg.value.toLocaleString()} (${seg.pct.toFixed(0)}%)`}
                />
              ))}
            </div>
            <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 text-[10.5px] tnum text-[var(--text-secondary)]">
              {segments.map((seg) => (
                <span key={seg.id} className="inline-flex items-center gap-1 whitespace-nowrap">
                  <span className="w-1.5 h-1.5 rounded-full" style={{ background: seg.color }} />
                  {zh ? seg.zh : seg.en} {formatCompactNumber(seg.value)}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Ribbons + earnings (replay only) */}
        {replay && (ribbons.length > 0 || p.earned_credits != null) && (
          <div className={`flex flex-wrap gap-1 ${justUpgraded ? "replay-unlock" : ""}`}>
            {ribbons.map((r) => (
              <span
                key={r.id}
                className="inline-flex items-center gap-1 h-[18px] px-1.5 rounded-md text-[10.5px] font-semibold bg-[var(--bg-subtle)] text-[var(--text-secondary)] whitespace-nowrap"
              >
                {zh ? r.zh : r.en}
                <span className="tnum font-bold text-[var(--text-primary)]">×{r.count}</span>
              </span>
            ))}
            {p.earned_credits != null && (
              <span
                className="inline-flex items-center gap-1 h-[18px] px-1.5 rounded-md text-[10.5px] font-semibold whitespace-nowrap"
                style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 12%, transparent)" }}
                title={zh ? "基础银币收入（未计维护费与加成）" : "Base credits earned (before service costs and boosts)"}
              >
                {zh ? "银币" : "Credits"} <span className="tnum font-bold">{formatCompactNumber(p.earned_credits)}</span>
              </span>
            )}
          </div>
        )}
      </div>

      {/* Match review strip */}
      <div className="mt-auto flex items-stretch border-t border-[var(--border-color)] bg-[color-mix(in_srgb,var(--bg-subtle)_70%,transparent)]">
        <div className="shrink-0 w-[46px] flex flex-col items-center justify-center border-r border-[var(--border-color)] py-2">
          <span
            className="text-[12px] font-black leading-[1.15] text-center bg-clip-text text-transparent"
            style={{ backgroundImage: `linear-gradient(180deg, var(--accent-text), ${accent})` }}
          >
            {zh ? (
              <>
                对局
                <br />
                评价
              </>
            ) : (
              <>
                MATCH
                <br />
                <span className="text-[10px]">REVIEW</span>
              </>
            )}
          </span>
        </div>
        <p className="flex-1 min-w-0 px-3 py-2.5 text-[12.5px] leading-relaxed text-[var(--text-primary)] break-words">
          {comment.text}
        </p>
      </div>
    </div>
  );
}

/** Creative squad spotlight: badges + generated match review for you and up to two squadmates. */
export function SquadSpotlight({
  players,
  tagMap,
  outcome,
  matchId,
  lang,
  title,
  hasReplay,
  justUpgraded,
}: {
  players: RadarPlayer[];
  tagMap: Map<string, PlayerTag[]>;
  outcome: string;
  matchId: string;
  lang: Lang;
  title: string;
  hasReplay?: boolean;
  justUpgraded?: boolean;
}) {
  if (players.length === 0) return null;
  const zh = lang === "zh";
  const cols =
    players.length >= 3
      ? "@[660px]:grid-cols-2 @[960px]:grid-cols-3"
      : players.length === 2
        ? "@[660px]:grid-cols-2"
        : "";
  return (
    <section className="@container space-y-2 min-w-0">
      <div className="flex items-center justify-between gap-2 px-0.5 min-w-0">
        <div className="flex items-center gap-1.5 text-xs font-extrabold tracking-wide text-[var(--accent-text)] min-w-0">
          <Sparkles className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">{title}</span>
        </div>
        {hasReplay === false && (
          <span className="text-[10.5px] text-[var(--text-muted)] truncate hidden @[480px]:inline">
            {zh ? "补全回放可解锁承伤、命中率、伤害构成与勋章" : "Attach replay to unlock taken DMG, accuracy, DMG split & ribbons"}
          </span>
        )}
      </div>
      <div className={`grid grid-cols-1 ${cols} gap-3 items-stretch min-w-0`}>
        {players.map((p) => (
          <SpotlightCard
            key={`${p.team}-${p.nickname}-${p.ship_id}`}
            p={p}
            tags={tagsFor(tagMap, p)}
            outcome={outcome}
            matchId={matchId}
            lang={lang}
            justUpgraded={justUpgraded}
          />
        ))}
      </div>
    </section>
  );
}
