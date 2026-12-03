import React, { useEffect, useId, useRef, useState } from "react";
import { Ban, BarChart2, Clock, Sparkles, TrendingDown, TrendingUp, Zap } from "lucide-react";
import { getPlayerPostGameSummary, isValidPostGameSummary, triggerPlayerPostGameSummary } from "../lib/bridge";
import { composeComment } from "../lib/postgameComments";
import { computeTeamBaseXpRanks, resolveBaseXp, resolveRowPrPair } from "../lib/postgameLayout";
import { TAG_META, tagsFor, type PlayerTag } from "../lib/postgameTags";
import { formatCompactNumber, formatTier, prColor, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { damageSegments, formatDuration, isReplaySourced, mainAccuracy, topRibbons } from "../lib/replayStats";
import { PlayerBreakdownDrawer, normalizeBreakdownFactors } from "./PlayerBreakdownDrawer";
import { SignalQualityBadge, isExpectedFallback, resolvePlayerSignalTier, usePrFocus } from "./SignalQualityBadge";
import type { Lang, PostGameSummaryResponse, PrFocusMode, RadarPlayer } from "../types";

const HERO_TAGS = new Set(["mvp", "svp", "xp_ace"]);

function formatModelLabel(modelId: string): string {
  if (!modelId) return "AI";
  if (modelId.toLowerCase().includes("qwen3.8-flash")) return "Qwen 3.8 Flash";
  return modelId;
}

const POLL_DELAY_MS = 3500;
const MAX_POLL_ATTEMPTS = 36; // ~126s (> 90s LLM timeout + 30s lease buffer)

export function TagPill({ tag, zh, size = "md" }: { tag: PlayerTag; zh: boolean; size?: "sm" | "md" }) {
  const m = TAG_META[tag.id];
  if (!m) return null;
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

function MiniStat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[9.5px] uppercase tracking-wide text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[12px] font-bold tnum text-[var(--text-secondary)] truncate flex items-baseline gap-1">
        <span>{value}</span>
        {sub && <span className="text-[10px] font-extrabold">{sub}</span>}
      </div>
    </div>
  );
}

const DRIVER_SHORT_LABELS: Record<string, { zh: string; en: string }> = {
  base_xp: { zh: "裸经验", en: "Base XP" },
  damage: { zh: "伤害", en: "DMG" },
  frags: { zh: "击杀", en: "Kills" },
  spotting: { zh: "点亮", en: "Spot" },
  objectives: { zh: "占防", en: "Cap/Def" },
  tanking_survival: { zh: "承伤存活", en: "Tank" },
  planes: { zh: "防空", en: "AA" },
};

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
  const [aiByLang, setAiByLang] = useState<Partial<Record<Lang, PostGameSummaryResponse>>>({});
  const [aiLoading, setAiLoading] = useState(false);
  const [aiTimedOut, setAiTimedOut] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [showTip, setShowTip] = useState(false);
  const reqGenRef = useRef(0);
  const tipPanelId = useId();

  const aiResp = aiByLang[lang] ?? null;
  const canAiReview = exact && Boolean(p.account_id) && (p.is_self || p.team === "friendly");
  const effectiveTone = aiResp?.status === "ready" && aiResp.summary?.tone ? aiResp.summary.tone : comment.tone;

  useEffect(() => {
    reqGenRef.current += 1;
    setAiByLang({});
    setAiLoading(false);
    setAiTimedOut(false);
    setAiError(null);
    setShowTip(false);
  }, [matchId, p.account_id]);

  useEffect(() => {
    setAiError(null);
    setAiTimedOut(false);
  }, [lang]);

  useEffect(() => {
    if (!aiResp || aiResp.status !== "pending" || !p.account_id) return;
    let cancelled = false;
    let timerId: number | null = null;
    const gen = reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;
    let attempts = 0;

    const pollOnce = async () => {
      attempts += 1;
      if (attempts > MAX_POLL_ATTEMPTS) {
        if (!cancelled && reqGenRef.current === gen) {
          setAiLoading(false);
          setAiTimedOut(true);
        }
        return;
      }
      try {
        const res = await getPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
        if (cancelled || reqGenRef.current !== gen) return;
        if (
          res.ok &&
          res.body &&
          res.body.match_id === targetMatch &&
          res.body.account_db_id === targetAccount &&
          res.body.lang === targetLang &&
          isValidPostGameSummary(res.body.summary)
        ) {
          setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          if (res.body.status !== "pending") {
            setAiLoading(false);
            setAiTimedOut(false);
            return;
          }
        }
      } catch {
        // ignore transient poll errors
      }
      if (!cancelled && reqGenRef.current === gen) {
        timerId = window.setTimeout(pollOnce, POLL_DELAY_MS);
      }
    };

    timerId = window.setTimeout(pollOnce, POLL_DELAY_MS);
    return () => {
      cancelled = true;
      if (timerId !== null) window.clearTimeout(timerId);
    };
  }, [aiResp?.status, matchId, p.account_id, lang]);

  const handleRequestAiReview = async (refreshOnly = false) => {
    if (!p.account_id || aiLoading) return;
    const gen = ++reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;
    setAiLoading(true);
    setAiTimedOut(false);
    setAiError(null);
    try {
      const res = refreshOnly
        ? await getPlayerPostGameSummary(targetMatch, targetAccount, targetLang)
        : await triggerPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
      if (reqGenRef.current !== gen) return;
      if (res.status === 429) {
        setAiError(zh ? "AI 复盘请求过于频繁，请稍后再试。" : "AI review quota reached — please try again later.");
        setAiLoading(false);
        return;
      }
      if (!res.ok || !res.body || !isValidPostGameSummary(res.body.summary)) {
        setAiError(zh ? "AI 复盘获取失败，请稍后重试。" : "Failed to load AI review — please retry.");
        setAiLoading(false);
        return;
      }
      if (
        res.body.match_id !== targetMatch ||
        res.body.account_db_id !== targetAccount ||
        res.body.lang !== targetLang
      ) {
        setAiLoading(false);
        return;
      }
      setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
      if (res.body.status !== "pending") setAiLoading(false);
    } catch {
      if (reqGenRef.current === gen) {
        setAiError(zh ? "网络异常，无法获取 AI 复盘。" : "Network error while loading AI review.");
        setAiLoading(false);
      }
    }
  };

  const accent =
    effectiveTone === "positive" ? "var(--success)" : effectiveTone === "negative" ? "var(--danger)" : "var(--accent)";
  const ratingColor = p.actual_color || "var(--accent)";
  const delta = exact ? p.rating_delta : null;
  const replay = exact && isReplaySourced(p);
  const segments = replay ? damageSegments(p) : [];
  const ribbons = replay ? topRibbons(p) : [];
  const accuracy = replay ? mainAccuracy(p, 10) : null;

  const signalTier = resolvePlayerSignalTier(p);
  const fallback = isExpectedFallback(p);
  const expectedSrc =
    p.expected_source ??
    (p.actual_breakdown?.expected_source as string | undefined) ??
    (p.predicted_breakdown?.expected_source as string | undefined);

  const { impactPr, classicPr, hasFlashDivergence } = resolveRowPrPair(p);
  const baseXp = resolveBaseXp(p);
  const effectiveTeamRank = p.actual_breakdown?.base_xp_team_rank ?? bxpRank;

  const topDrivers = exact
    ? [...normalizeBreakdownFactors(p)]
        .filter((f) => f.canonicalKey !== "win_adj" && f.ratio !== null && f.ratio >= 0.85)
        .sort((a, b) => b.contribution - a.contribution)
        .slice(0, 3)
    : [];

  return (
    <div
      className="@container card overflow-hidden flex flex-col animate-in min-w-0"
      style={p.is_self ? { borderColor: "color-mix(in srgb, var(--accent) 45%, var(--border-color))" } : undefined}
    >
      <div className="h-[3px]" style={{ background: `linear-gradient(90deg, ${accent}, transparent)` }} />
      <div className="p-3.5 flex-1 flex flex-col gap-2.5 min-w-0">
        {/* Identity + Dual Score Block (0-10 Rating AND PR simultaneously) */}
        <div className="flex items-start gap-2.5 min-w-0">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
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
            <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
              <SignalQualityBadge
                signalTier={signalTier}
                battlesDelta={p.actual_battles_delta}
                expectedSource={expectedSrc}
                expectedFallback={fallback}
                showFallbackPill
                lang={lang}
                compact
              />
              {resolved && (
                <button
                  type="button"
                  onClick={() => onOpenBreakdown(p)}
                  data-testid={`spotlight-why-${p.nickname}`}
                  className="inline-flex items-center gap-0.5 h-[17px] px-1.5 rounded-md text-[10px] font-bold leading-none border border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--accent-text)] hover:border-[var(--accent)] cursor-pointer transition-colors whitespace-nowrap"
                  title={zh ? "查看本局评分与 PR 因子拆解" : "Inspect score & PR factor breakdown"}
                >
                  <BarChart2 className="w-2.5 h-2.5 shrink-0" />
                  {zh ? "明细" : "Why?"}
                </button>
              )}
            </div>
          </div>

          {/* Right Score & Dual PR Hero */}
          <div className="shrink-0 text-right flex flex-col items-end">
            {resolved ? (
              <div className="flex items-stretch gap-1.5">
                {/* PR Pill(s) shown simultaneously next to 0-10 Rating */}
                {(impactPr !== null || classicPr !== null) && (
                  <div
                    onClick={() => onOpenBreakdown(p)}
                    className="px-2 py-1 rounded-xl bg-[var(--bg-subtle)] border border-[var(--border-color)] flex flex-col justify-center items-end tnum cursor-pointer hover:border-[var(--accent)] transition-colors"
                    title={
                      zh
                        ? "同时展示贡献 PR 与经典 PR (WN)，点击查看拆解"
                        : "Impact PR & Classic PR (WN) shown together; click for breakdown"
                    }
                  >
                    {(() => {
                      const primaryIsImpact = prFocus === "impact" ? impactPr !== null : classicPr === null;
                      const pVal = primaryIsImpact ? impactPr : classicPr;
                      const pLbl = primaryIsImpact ? (zh ? "贡献PR" : "Impact PR") : zh ? "经典PR" : "Classic PR";
                      const sVal = primaryIsImpact ? classicPr : impactPr;
                      const sLbl = primaryIsImpact ? "WN" : zh ? "贡献" : "IPR";
                      return (
                        <>
                          <div className="flex items-baseline gap-1 leading-none">
                            <span className="text-[9px] font-semibold text-[var(--text-muted)]">{pLbl}</span>
                            <span className="text-[13px] font-black" style={{ color: prColor(pVal) }}>
                              {pVal !== null ? pVal.toLocaleString() : "—"}
                            </span>
                            {hasFlashDivergence && (
                              <Zap className="w-2.5 h-2.5 text-[var(--warning)] shrink-0" aria-hidden="true" />
                            )}
                          </div>
                          {sVal !== null && (
                            <div className="text-[9.5px] text-[var(--text-muted)] leading-none mt-1">
                              {sLbl} <b style={{ color: prColor(sVal) }}>{sVal.toLocaleString()}</b>
                            </div>
                          )}
                        </>
                      );
                    })()}
                  </div>
                )}

                {/* 0-10 Impact Rating Badge */}
                <div
                  onClick={() => onOpenBreakdown(p)}
                  className="px-2.5 py-1 rounded-xl text-[22px] leading-none font-black tnum text-white flex items-center justify-center cursor-pointer"
                  style={{ background: ratingColor, textShadow: "0 1px 1px rgba(0,0,0,0.25)" }}
                  title={zh ? "0–10 实战影响力评分" : "0–10 Impact Rating"}
                >
                  {p.actual_rating!.toFixed(1)}
                </div>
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
              {exact
                ? zh
                  ? "本局中规中矩，暂无称号"
                  : "A steady game — no badges this time"
                : zh
                  ? "等待战后数据生成称号"
                  : "Badges appear once results sync"}
            </span>
          )}
        </div>

        {/* Top Drivers Strip (up to 3 v2 factor pills) */}
        {topDrivers.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] tnum" data-testid="spotlight-drivers">
            <span className="text-[9.5px] font-bold uppercase tracking-wider text-[var(--text-muted)]">
              {zh ? "核心驱动" : "Top Drivers"}
            </span>
            {topDrivers.map((d) => {
              const lbl = DRIVER_SHORT_LABELS[d.canonicalKey] ?? { zh: d.labelZh, en: d.labelEn };
              const isBxp = d.canonicalKey === "base_xp" && effectiveTeamRank && effectiveTeamRank <= 3;
              return (
                <span
                  key={d.canonicalKey}
                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-[var(--bg-subtle)] border border-[var(--border-color)] font-semibold text-[var(--text-secondary)] whitespace-nowrap"
                >
                  <span>{zh ? lbl.zh : lbl.en}</span>
                  {isBxp && (
                    <span className="font-black" style={{ color: "var(--warning)" }}>
                      #{effectiveTeamRank}
                    </span>
                  )}
                  <span
                    className="font-bold"
                    style={{ color: (d.ratio ?? 0) >= 1.3 ? "var(--success)" : "var(--accent-text)" }}
                  >
                    {d.ratio!.toFixed(2)}×
                  </span>
                </span>
              );
            })}
          </div>
        )}

        {/* Compact stats (Base XP strictly separated from uploader's Subtotal XP!) */}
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
                <MiniStat
                  label={zh ? "裸经验" : "Base XP"}
                  value={baseXp !== null ? baseXp.toLocaleString() : formatCompactNumber(p.actual_xp)}
                  sub={
                    effectiveTeamRank && effectiveTeamRank <= 3 ? (
                      <span style={{ color: "var(--warning)" }}>#{effectiveTeamRank}</span>
                    ) : undefined
                  }
                />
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

        {/* Ribbons + uploader earnings (`earned_xp` as Subtotal XP alongside `earned_credits`) */}
        {replay && (ribbons.length > 0 || p.earned_xp != null || p.earned_credits != null) && (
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
            {p.earned_xp != null && (
              <span
                className="inline-flex items-center gap-1 h-[18px] px-1.5 rounded-md text-[10.5px] font-semibold whitespace-nowrap"
                style={{ color: "var(--accent-text)", background: "var(--accent-soft)" }}
                title={zh ? "录像上传者含加成结算经验（不参与评分计算）" : "Uploader subtotal XP incl. modifiers (not used in rating)"}
              >
                {zh ? "结算经验" : "Subtotal XP"} <span className="tnum font-bold">{formatCompactNumber(p.earned_xp)}</span>
              </span>
            )}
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
        <div className="flex-1 min-w-0 px-3 py-2.5 space-y-1.5" aria-live="polite">
          {aiResp?.summary && aiResp.status !== "pending" ? (
            <>
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <span className="text-[12.5px] font-bold text-[var(--text-primary)] leading-snug break-words">
                  {aiResp.summary.headline}
                </span>
                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9.5px] font-semibold bg-[var(--bg-subtle)] border border-[var(--border-color)] text-[var(--text-muted)]">
                  <Sparkles className="w-2.5 h-2.5" />
                  {aiResp.status === "failed_cooldown" || aiResp.status === "unavailable"
                    ? zh
                      ? "本地回退"
                      : "Fallback"
                    : aiResp.generator_kind === "llm"
                      ? formatModelLabel(aiResp.model_id)
                      : zh
                        ? "舰船感知引擎"
                        : "Ship-Aware"}
                </span>
              </div>
              <p className="text-[12px] leading-relaxed text-[var(--text-secondary)] break-words">
                {aiResp.summary.summary}
              </p>
              {aiResp.summary.claims && aiResp.summary.claims.length > 0 && (
                <ul className="space-y-0.5 text-[11px] text-[var(--text-secondary)] list-disc pl-4">
                  {aiResp.summary.claims.slice(0, 3).map((c, idx) => (
                    <li key={idx} className="break-words">{c.text}</li>
                  ))}
                </ul>
              )}
              {aiResp.summary.role_fit?.note && (
                <p className="text-[11px] text-[var(--text-muted)] break-words">
                  <span className="font-semibold text-[var(--text-secondary)]">{zh ? "定位契合：" : "Role fit: "}</span>
                  {aiResp.summary.role_fit.note}
                </p>
              )}
              {aiResp.summary.coaching_tip && (
                <div className="pt-0.5">
                  <button
                    type="button"
                    aria-expanded={showTip}
                    aria-controls={tipPanelId}
                    onClick={() => setShowTip((v) => !v)}
                    className="text-[10.5px] font-semibold text-[var(--accent-text)] hover:underline cursor-pointer"
                  >
                    {showTip ? (zh ? "收起战术建议" : "Hide coaching tip") : zh ? "查看战术建议" : "Coaching tip"}
                  </button>
                  {showTip && (
                    <p
                      id={tipPanelId}
                      className="mt-1 text-[11px] text-[var(--text-secondary)] bg-[var(--bg-subtle)] px-2 py-1 rounded border border-[var(--border-color)] break-words"
                    >
                      {aiResp.summary.coaching_tip}
                    </p>
                  )}
                </div>
              )}
            </>
          ) : (
            <div className="space-y-1">
              <div className="flex items-start justify-between gap-2">
                <p className="flex-1 min-w-0 text-[12.5px] leading-relaxed text-[var(--text-primary)] break-words">
                  {comment.text}
                </p>
                {canAiReview && (
                  <button
                    type="button"
                    onClick={() => handleRequestAiReview(aiTimedOut)}
                    disabled={aiLoading}
                    data-testid={`spotlight-ai-review-${p.nickname}`}
                    className="shrink-0 inline-flex items-center gap-1 h-[22px] px-2 rounded-md text-[10.5px] font-bold border border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--accent-text)] hover:border-[var(--accent)] cursor-pointer transition-colors whitespace-nowrap disabled:opacity-50"
                    title={zh ? "使用战局深度数据与本地模型生成复盘" : "Generate deep ship-aware AI post-game review"}
                  >
                    <Sparkles className="w-3 h-3 shrink-0" />
                    {aiLoading
                      ? zh
                        ? "生成中…"
                        : "Generating…"
                      : aiTimedOut
                        ? zh
                          ? "刷新结果"
                          : "Refresh"
                        : zh
                          ? "AI 复盘"
                          : "AI Review"}
                  </button>
                )}
              </div>
              {aiTimedOut && (
                <p className="text-[10.5px] text-[var(--warning)]">
                  {zh ? "仍在后台生成中，请点击刷新获取结果。" : "Still generating in background — click Refresh to check."}
                </p>
              )}
              {aiError && <p className="text-[10.5px] text-[var(--danger)]">{aiError}</p>}
            </div>
          )}
        </div>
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
  onOpenBreakdown,
  hasReplay,
  justUpgraded,
  suppressReplayHint,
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
  const zh = lang === "zh";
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
      <div className="flex items-center justify-between gap-2 px-0.5 min-w-0">
        <div className="flex items-center gap-1.5 text-xs font-extrabold tracking-wide text-[var(--accent-text)] min-w-0">
          <Sparkles className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate">{title}</span>
        </div>
        {hasReplay === false && !suppressReplayHint && (
          <span className="text-[10.5px] text-[var(--text-muted)] truncate hidden @[480px]:inline">
            {zh ? "补全回放可解锁承伤、命中率、伤害构成与勋章" : "Attach replay to unlock taken DMG, accuracy, DMG split & ribbons"}
          </span>
        )}
      </div>
      <div className={`grid grid-cols-1 ${cols} gap-3 items-stretch min-w-0`}>
        {players.map((p) => (
          <SpotlightCard
            key={`${matchId}-${p.team}-${p.nickname}-${p.ship_id}`}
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
