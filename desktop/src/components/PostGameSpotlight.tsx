import React, { useEffect, useRef, useState } from "react";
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
  Loader2,
  RefreshCw,
  Shield,
  Skull,
  TrendingDown,
  TrendingUp,
  Waves,
  Zap,
} from "lucide-react";
import { getPlayerPostGameSummary, isValidPostGameSummary, triggerPlayerPostGameSummary } from "../lib/bridge";
import { composeComment } from "../lib/postgameComments";
import { computeTeamBaseXpRanks, resolveBaseXp, resolveRowPrPair } from "../lib/postgameLayout";
import { TAG_META, tagsFor, type PlayerTag, type TagId } from "../lib/postgameTags";
import { formatCompactNumber, formatTier, prColor, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { damageSegments, formatDuration, isReplaySourced, mainAccuracy, topRibbons } from "../lib/replayStats";
import { PlayerBreakdownDrawer } from "./PlayerBreakdownDrawer";
import { StatHover } from "./postgame/StatHover";
import {
  creditsBreakdown,
  damageBreakdown,
  freeXpBreakdown,
  receivedBreakdown,
  xpBreakdown,
} from "./postgame/statBreakdowns";
import { avgTooltip, killsRatio, statBaselines, statRatioColor } from "./postgame/statTone";
import { isExpectedFallback, resolvePlayerSignalTier, usePrFocus } from "./SignalQualityBadge";
import type { Lang, PostGameSummaryResponse, PrFocusMode, RadarPlayer } from "../types";

const HERO_TAGS = new Set<TagId>(["mvp", "svp", "xp_ace"]);
const POLL_DELAY_MS = 3500;
// ~630s: covers the server's queued-review deadline (LLM_JOB_DEADLINE_SECONDS, default 600s = queue wait
// + transient retries + 180s LLM call), so a pending review is never abandoned before the server settles it.
const MAX_POLL_ATTEMPTS = 180;

export interface SummaryReadySignal {
  match_id: string;
  account_db_id: number;
  lang: string;
  status: string;
  nonce: number;
}

function formatModelLabel(modelId: string): string {
  if (!modelId) return "AI";
  if (modelId.toLowerCase().includes("qwen3.8-flash")) return "Qwen 3.8 Flash";
  return modelId;
}

/**
 * Only display a review when it comes from the LLM, or when the LLM endpoint actually failed
 * (`failed_cooldown`) and returned a valid fallback summary. Never show non-LLM feedback when
 * the LLM backend is simply disabled/unavailable.
 */
function hasDisplayableReview(resp: PostGameSummaryResponse | null): boolean {
  if (!resp || resp.status === "pending" || resp.status === "unavailable") return false;
  if (!isValidPostGameSummary(resp.summary)) return false;
  return resp.generator_kind === "llm" || resp.status === "failed_cooldown";
}

function isLlmUnavailableResponse(resp: PostGameSummaryResponse): boolean {
  if (resp.status === "unavailable") return true;
  if (resp.llm_enabled === false && resp.generator_kind !== "llm") return true;
  if (resp.status === "ready" && resp.generator_kind !== "llm") return true;
  return false;
}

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

function MiniStat({
  label,
  value,
  sub,
  breakdown,
  testId,
  className,
  valueColor,
  valueTitle,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  /** Hover / focus / tap popover content; stats without one render exactly as before. */
  breakdown?: React.ReactNode | null;
  testId?: string;
  className?: string;
  /** Colour of the value vs its average (`statRatioColor`); default text colour when undefined. */
  valueColor?: string;
  /** Native tooltip, e.g. the average the value is compared with. */
  valueTitle?: string;
}) {
  // With a breakdown popover the average goes into the popover: a native title inside the hover trigger
  // would stack a second (browser) tooltip on top of it.
  const title = breakdown ? undefined : valueTitle;
  const shown = valueColor ? (
    <span style={{ color: valueColor }} title={title}>
      {value}
    </span>
  ) : (
    <span title={title}>{value}</span>
  );
  const popover =
    breakdown && valueTitle ? (
      <>
        {breakdown}
        <div className="mt-1.5 pt-1.5 border-t border-[var(--border-color)] text-[11px] text-[var(--text-muted)] num">
          {valueTitle}
        </div>
      </>
    ) : (
      breakdown
    );
  return (
    <div className={`min-w-0 ${className ?? ""}`}>
      <div className="text-[11px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[12px] font-semibold num text-[var(--text-primary)] truncate flex items-baseline gap-1">
        {breakdown ? (
          <StatHover content={popover} ariaLabel={`${label} ${typeof value === "string" ? value : ""}`.trim()} testId={testId}>
            {shown}
          </StatHover>
        ) : (
          shown
        )}
        {sub && <span className="text-[11px] font-medium text-[var(--text-muted)] truncate">{sub}</span>}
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
  autoGenerateSelf,
  summaryReadySignal,
  isAdmin = false,
  freshPostGame = false,
  ranked = false,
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
  autoGenerateSelf?: boolean;
  summaryReadySignal?: SummaryReadySignal | null;
  isAdmin?: boolean;
  ranked?: boolean;
  /** Fresh post-game (incl. while the local replay is still being attached): hold for the LLM review. */
  freshPostGame?: boolean;
}) {
  const zh = lang === "zh";
  const exact = p.post_status === "exact" && p.actual_rating !== null;
  const resolved = (p.post_status === "exact" || p.post_status === "diluted") && p.actual_rating !== null;
  const comment = composeComment(p, tags, outcome, matchId, lang, ranked);

  const [aiByLang, setAiByLang] = useState<Partial<Record<Lang, PostGameSummaryResponse>>>({});
  const [reviewView, setReviewView] = useState<"short" | "ai">("short");
  const [pollNonce, setPollNonce] = useState(0);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiTimedOut, setAiTimedOut] = useState(false);
  const [aiUnavailable, setAiUnavailable] = useState<null | "disabled" | "temporarily_unavailable">(null);
  const [aiError, setAiError] = useState<string | null>(null);
  const [regenState, setRegenState] = useState<null | "running" | "failed">(null);
  // Fresh post-game (auto-generate) mode: the user opted back to the short comment.
  const [autoDismissed, setAutoDismissed] = useState(false);
  const regenInFlightRef = useRef(false);
  const reqGenRef = useRef(0);
  const cacheCheckedKeyRef = useRef<string | null>(null);
  const autoTriggeredKeyRef = useRef<string | null>(null);

  const aiResp = aiByLang[lang] ?? null;
  const canAiReview = exact && Boolean(p.account_id) && (p.is_self || p.team === "friendly");
  const replay = exact && isReplaySourced(p);
  const reviewReady = hasDisplayableReview(aiResp);
  const showAiView = reviewView === "ai" && reviewReady && aiResp?.summary != null;

  useEffect(
    () => () => {
      reqGenRef.current += 1; // stop any in-flight poll loop on unmount
    },
    []
  );

  useEffect(() => {
    reqGenRef.current += 1;
    cacheCheckedKeyRef.current = null;
    autoTriggeredKeyRef.current = null;
    setAiByLang({});
    setReviewView("short");
    setAiLoading(false);
    setAiTimedOut(false);
    setAiUnavailable(null);
    setAiError(null);
    setRegenState(null);
    setAutoDismissed(false);
  }, [matchId, p.account_id]);

  useEffect(() => {
    reqGenRef.current += 1;
    setAiByLang((prev) => {
      const next: Partial<Record<Lang, PostGameSummaryResponse>> = {};
      for (const [k, v] of Object.entries(prev) as Array<[Lang, PostGameSummaryResponse | undefined]>) {
        if (v && v.status !== "pending") next[k] = v;
      }
      return next;
    });
    setAiLoading(false);
    setAiTimedOut(false);
    setAiUnavailable(null);
    setAiError(null);
    setRegenState(null);
  }, [lang]);

  // Automatic cache lookup on mount/upgrade + auto-trigger generation for fresh matches (self only).
  // Historic battles only load already-cached LLM summaries and remain on-click when uncached.
  useEffect(() => {
    if (!canAiReview || !p.account_id) return;
    const key = `${matchId}:${p.account_id}:${lang}:${replay ? "r" : "w"}`;
    const shouldAuto = Boolean(autoGenerateSelf && p.is_self);
    const needCacheCheck = cacheCheckedKeyRef.current !== key;
    const needAutoTrigger = shouldAuto && autoTriggeredKeyRef.current !== key && !aiByLang[lang];
    if (!needCacheCheck && !needAutoTrigger) return;
    cacheCheckedKeyRef.current = key;

    let cancelled = false;
    const gen = ++reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;

    (async () => {
      try {
        const res = await getPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
        if (cancelled || reqGenRef.current !== gen) return;
        if (!res || !res.ok || !res.body) {
          if (shouldAuto) setAiUnavailable("temporarily_unavailable");
          return;
        }
        if (
          res.body.match_id !== targetMatch ||
          res.body.account_db_id !== targetAccount ||
          res.body.lang !== targetLang
        ) {
          return;
        }
        if (res.body.status === "ready" && hasDisplayableReview(res.body)) {
          autoTriggeredKeyRef.current = key;
          setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          setReviewView("ai");
          setAiLoading(false);
          setAiTimedOut(false);
          setAiUnavailable(null);
          return;
        }
        if (res.body.status === "pending") {
          autoTriggeredKeyRef.current = key;
          setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          setAiLoading(true);
          setAiTimedOut(false);
          setPollNonce((n) => n + 1);
          return;
        }
        if (res.body.status === "failed_cooldown" && hasDisplayableReview(res.body)) {
          autoTriggeredKeyRef.current = key;
          setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          if (shouldAuto) setReviewView("ai");
          setAiLoading(false);
          return;
        }
        if (res.body.llm_enabled === false) {
          autoTriggeredKeyRef.current = key;
          if (shouldAuto) setAiUnavailable("disabled");
          return;
        }
        if (shouldAuto && autoTriggeredKeyRef.current !== key) {
          autoTriggeredKeyRef.current = key;
          setAiLoading(true);
          setAiTimedOut(false);
          setAiUnavailable(null);
          setAiError(null);
          const postRes = await triggerPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
          if (cancelled || reqGenRef.current !== gen) return;
          if (!postRes || !postRes.ok || !postRes.body) {
            setAiLoading(false);
            setAiUnavailable("temporarily_unavailable");
            return;
          }
          if (
            postRes.body.match_id !== targetMatch ||
            postRes.body.account_db_id !== targetAccount ||
            postRes.body.lang !== targetLang
          ) {
            setAiLoading(false);
            return;
          }
          if (postRes.body.status === "pending") {
            setAiByLang((prev) => ({ ...prev, [targetLang]: postRes.body }));
            setPollNonce((n) => n + 1);
            return;
          }
          if (isLlmUnavailableResponse(postRes.body)) {
            setAiUnavailable(postRes.body.llm_enabled === false ? "disabled" : "temporarily_unavailable");
            setAiLoading(false);
            return;
          }
          if (hasDisplayableReview(postRes.body)) {
            setAiByLang((prev) => ({ ...prev, [targetLang]: postRes.body }));
            setReviewView("ai");
          }
          setAiLoading(false);
        }
      } catch {
        if (!cancelled && reqGenRef.current === gen) {
          setAiLoading(false);
          if (shouldAuto) setAiUnavailable("temporarily_unavailable");
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [canAiReview, matchId, p.account_id, p.is_self, lang, replay, autoGenerateSelf]);

  // Immediate refresh when WebSocket pushes `radar.summary_ready` for this player/match/lang.
  useEffect(() => {
    if (
      !summaryReadySignal ||
      !canAiReview ||
      !p.account_id ||
      summaryReadySignal.match_id !== matchId ||
      summaryReadySignal.account_db_id !== p.account_id ||
      summaryReadySignal.lang !== lang
    ) {
      return;
    }
    let cancelled = false;
    const gen = ++reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;
    let settled = false;
    (async () => {
      try {
        const res = await getPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
        if (cancelled || reqGenRef.current !== gen || !res || !res.ok || !res.body) return;
        if (
          res.body.match_id !== targetMatch ||
          res.body.account_db_id !== targetAccount ||
          res.body.lang !== targetLang
        ) {
          return;
        }
        if (hasDisplayableReview(res.body)) {
          settled = true;
          setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          setReviewView("ai");
          setAiLoading(false);
          setAiTimedOut(false);
          setAiUnavailable(null);
          setAiError(null);
          setRegenState((st) => (st === "running" ? null : st));
        } else if (isLlmUnavailableResponse(res.body)) {
          settled = true;
          setAiByLang((prev) => {
            const next = { ...prev };
            delete next[targetLang];
            return next;
          });
          setAiUnavailable(res.body.llm_enabled === false ? "disabled" : "temporarily_unavailable");
          setAiLoading(false);
          setAiTimedOut(false);
        }
      } catch {
        // ignore transient fetch errors
      } finally {
        // This handler bumped reqGenRef, which stops the pending poll loop: if the push did not
        // settle the card (fetch error, still pending on this replica, ...), restart polling so it
        // is not left on the skeleton until the safety-net timeout.
        if (!settled && !cancelled && reqGenRef.current === gen) setPollNonce((n) => n + 1);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [summaryReadySignal?.nonce, canAiReview, matchId, p.account_id, lang]);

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
          res.body.lang === targetLang
        ) {
          if (res.body.status === "pending") {
            setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
          } else if (isLlmUnavailableResponse(res.body)) {
            setAiByLang((prev) => {
              const next = { ...prev };
              delete next[targetLang];
              return next;
            });
            setAiUnavailable(res.body.llm_enabled === false ? "disabled" : "temporarily_unavailable");
            setAiLoading(false);
            setAiTimedOut(false);
            return;
          } else if (hasDisplayableReview(res.body)) {
            setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
            setReviewView("ai");
            setAiLoading(false);
            setAiTimedOut(false);
            return;
          } else {
            setAiByLang((prev) => {
              const next = { ...prev };
              delete next[targetLang];
              return next;
            });
            setAiError(targetLang === "zh" ? "AI 复盘获取失败，请稍后重试。" : "Failed to load AI review — please retry.");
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
  }, [aiResp?.status, pollNonce, matchId, p.account_id, lang]);

  const handleSwitchView = (next: "short" | "ai") => {
    if (next === "short") setAutoDismissed(true);
    setReviewView(next);
  };

  /**
   * Admin-only forced regenerate. The current review stays on screen while the server works;
   * it is only replaced once a new displayable review arrives, and kept if regeneration fails.
   */
  const handleAdminRegenerate = async () => {
    if (!p.account_id || aiLoading || regenInFlightRef.current) return;
    regenInFlightRef.current = true;
    const gen = ++reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;
    setRegenState("running");
    setAiError(null);
    const prevSummaryJson = JSON.stringify(aiByLang[targetLang]?.summary ?? null);
    const sameTarget = (b: PostGameSummaryResponse) =>
      b.match_id === targetMatch && b.account_db_id === targetAccount && b.lang === targetLang;
    try {
      const res = await triggerPlayerPostGameSummary(targetMatch, targetAccount, targetLang, { force: true });
      if (reqGenRef.current !== gen) return;
      if (res.status === 403) {
        setAiError(zh ? "仅管理员可重新生成 AI 复盘。" : "Only admins can regenerate AI reviews.");
        setRegenState(null);
        return;
      }
      if (res.status === 429) {
        setAiError(zh ? "重新生成过于频繁，请稍后再试。" : "Regenerate limit reached — try again later.");
        setRegenState(null);
        return;
      }
      if (!res.ok || !res.body || !sameTarget(res.body)) {
        setRegenState("failed");
        return;
      }
      const applyResult = (body: PostGameSummaryResponse) => {
        if (hasDisplayableReview(body)) {
          // An unchanged review means the server kept/restored the previous one.
          const unchanged = JSON.stringify(body.summary) === prevSummaryJson;
          setAiByLang((prev) => ({ ...prev, [targetLang]: body }));
          setReviewView("ai");
          setRegenState(unchanged ? "failed" : null);
        } else {
          setRegenState("failed");
        }
      };
      if (res.body.status !== "pending" && !res.body.regenerating) {
        applyResult(res.body);
        return;
      }
      for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
        await new Promise((r) => window.setTimeout(r, POLL_DELAY_MS));
        if (reqGenRef.current !== gen) return;
        let poll;
        try {
          poll = await getPlayerPostGameSummary(targetMatch, targetAccount, targetLang);
        } catch {
          continue;
        }
        if (reqGenRef.current !== gen) return;
        if (!poll.ok || !poll.body || !sameTarget(poll.body)) continue;
        if (poll.body.status === "pending" || poll.body.regenerating) continue;
        applyResult(poll.body);
        return;
      }
      setRegenState("failed");
    } catch {
      if (reqGenRef.current === gen) setRegenState("failed");
    } finally {
      regenInFlightRef.current = false;
      // Superseded (WS push applied the new review, another request, ...): never leave it spinning.
      if (reqGenRef.current !== gen) setRegenState((st) => (st === "running" ? null : st));
    }
  };

  const handleRequestAiReview = async (refreshOnly = false) => {
    if (!p.account_id || aiLoading) return;
    const gen = ++reqGenRef.current;
    const targetMatch = matchId;
    const targetAccount = p.account_id;
    const targetLang = lang;
    setAiLoading(true);
    setAiTimedOut(false);
    setAiUnavailable(null);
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
      if (!res.ok || !res.body) {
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
      if (res.body.status === "pending") {
        setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
        setPollNonce((n) => n + 1);
        return;
      }
      if (isLlmUnavailableResponse(res.body)) {
        setAiByLang((prev) => {
          const next = { ...prev };
          delete next[targetLang];
          return next;
        });
        setAiUnavailable(res.body.llm_enabled === false ? "disabled" : "temporarily_unavailable");
        setAiLoading(false);
        return;
      }
      if (!hasDisplayableReview(res.body)) {
        setAiError(zh ? "AI 复盘获取失败，请稍后重试。" : "Failed to load AI review — please retry.");
        setAiLoading(false);
        return;
      }
      setAiByLang((prev) => ({ ...prev, [targetLang]: res.body }));
      setReviewView("ai");
      setAiLoading(false);
    } catch {
      if (reqGenRef.current === gen) {
        setAiError(zh ? "网络异常，无法获取 AI 复盘。" : "Network error while loading AI review.");
        setAiLoading(false);
      }
    }
  };

  const ratingColor = p.actual_color || "var(--text-primary)";
  const delta = exact ? p.rating_delta : null;
  const segments = replay ? damageSegments(p) : [];
  const ribbons = replay ? topRibbons(p) : [];
  const accuracy = replay ? mainAccuracy(p, 10) : null;

  const signalTier = resolvePlayerSignalTier(p);
  const fallback = isExpectedFallback(p);
  const { impactPr, classicPr, hasFlashDivergence } = resolveRowPrPair(p);
  const baseXp = resolveBaseXp(p);
  const earned = p.is_self ? (p.earned_breakdown ?? null) : null;
  const effectiveTeamRank = p.actual_breakdown?.base_xp_team_rank ?? bxpRank;

  // Only show a per-card warning chip when this player's data is degraded relative to the match.
  const showDilutedWarn = signalTier === "api_diluted";
  const showFallbackWarn = fallback;
  const showFooter = Boolean(comment.text) || canAiReview || showAiView;
  // Fresh post-game: hide the programmatic comment until the LLM answers; on failure show it as a fallback.
  const autoMode = Boolean((autoGenerateSelf || freshPostGame) && p.is_self && canAiReview);
  const llmFailed =
    aiUnavailable !== null || aiError !== null || aiTimedOut || aiResp?.status === "failed_cooldown";
  const awaitingLlm = autoMode && !showAiView && !llmFailed && !autoDismissed;
  const showFallbackNote = autoMode && llmFailed && !showAiView && !autoDismissed;

  // Safety net: never leave a fresh card on the skeleton forever (pending polls time out separately).
  useEffect(() => {
    if (!awaitingLlm) return;
    const t = window.setTimeout(() => setAiTimedOut(true), POLL_DELAY_MS * (MAX_POLL_ATTEMPTS + 2));
    return () => window.clearTimeout(t);
  }, [awaitingLlm]);

  const baselines = statBaselines(p);
  const kRatio = killsRatio(p.actual_frags, baselines.frags);
  /** Tooltip: the single-ship average this value is coloured against, plus the ratio (colour is never the only cue). */
  const avgTitle = (
    actual: number | null | undefined,
    avg: number | null,
    opts?: { decimals?: boolean; exactInt?: boolean; withRatio?: boolean }
  ) => {
    const decimals = opts?.decimals ?? false;
    const exactInt = opts?.exactInt ?? false;
    const withRatio = opts?.withRatio ?? true;
    const avgLabel =
      avg !== null
        ? `${zh ? "平均" : "Avg"} ${
            decimals
              ? avg.toFixed(2)
              : exactInt
                ? Math.round(avg).toLocaleString()
                : formatCompactNumber(Math.round(avg))
          }`
        : null;
    return avgTooltip(
      avgLabel,
      withRatio && avg !== null && actual !== null && actual !== undefined ? actual / avg : null
    );
  };

  const handleTopClick = resolved
    ? (e: React.MouseEvent<HTMLDivElement>) => {
        if ((e.target as HTMLElement | null)?.closest?.("[data-stat-trigger]")) return;
        onOpenBreakdown(p);
      }
    : undefined;
  const topInteractiveCls = resolved
    ? "cursor-pointer group-has-[[data-spotlight-top]:hover]/card:bg-[color-mix(in_srgb,var(--bg-subtle)_45%,transparent)]"
    : "";

  return (
    <div
      // No `@container` here: container-type implies layout containment, which turns a subgrid back into an
      // independent grid (CSS Grid 2), so header / tags / stats / review rows would stop lining up across cards.
      data-testid={`spotlight-card-${p.nickname}`}
      className="group/card card overflow-hidden grid grid-rows-subgrid row-span-4 animate-in min-w-0"
      style={p.is_self ? { boxShadow: "inset 2px 0 0 var(--accent)" } : undefined}
    >
      {/* Row 1: Identity + Ship + Right Hero Rating & PR */}
      <div
        onClick={handleTopClick}
        data-spotlight-top=""
        data-testid={`spotlight-why-${p.nickname}`}
        className={`px-3.5 pt-3.5 ${exact || tags.length > 0 ? "pb-2" : "pb-3.5"} min-w-0 transition-colors ${topInteractiveCls}`}
      >
        <div className="flex items-start justify-between gap-2.5 min-w-0">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 min-w-0">
              <span
                className="text-[14px] font-semibold text-[var(--text-primary)] truncate min-w-0"
                title={`${p.clan_tag ? `[${p.clan_tag}] ` : ""}${p.nickname}`}
              >
                {p.clan_tag && <span className="text-[var(--text-muted)] font-normal">[{p.clan_tag}] </span>}
                {p.nickname}
              </span>
              {showDilutedWarn && (
                <span className="chip chip-warn shrink-0">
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
                <span className="chip chip-warn shrink-0">{zh ? "基准估算" : "Est."}</span>
              )}
            </div>
            <div className="meta mt-0.5 truncate">
              <span className="font-semibold num">{formatTier(p.ship_tier)}</span>{" "}
              <span className="text-[var(--text-secondary)]">{shipDisplayName(p, lang)}</span>
            </div>
          </div>

          {/* Right: PR pair + colored 0-10 numeral (no filled tile) */}
          <div className="shrink-0 text-right flex items-start gap-2.5">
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
                <button
                  type="button"
                  className="text-[26px] font-bold leading-none num bg-transparent border-0 p-0 cursor-pointer"
                  style={{ color: ratingColor }}
                  title={zh ? "0–10 实战评分" : "0–10 Impact Rating"}
                  aria-label={zh ? `查看 ${p.nickname} 评分明细` : `Open ${p.nickname} breakdown`}
                  data-testid={`spotlight-rating-${p.nickname}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenBreakdown(p);
                  }}
                >
                  {p.actual_rating!.toFixed(1)}
                </button>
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
      </div>

      {/* Row 2: Tags (shared subgrid track so the stats divider aligns across the squad) */}
      <div
        onClick={handleTopClick}
        data-spotlight-top=""
        className={`min-w-0 transition-colors ${topInteractiveCls} ${
          tags.length > 0 ? "px-3.5 pb-2.5 flex flex-wrap items-start content-start gap-1.5" : ""
        }`}
      >
        {tags.slice(0, 5).map((t) => (
          <TagPill key={t.id} tag={t} zh={zh} />
        ))}
      </div>

      {/* Row 3: Compact stats grid + Damage by type + Ribbons */}
      <div
        onClick={handleTopClick}
        data-spotlight-top=""
        className={`@container min-w-0 transition-colors ${topInteractiveCls} ${
          exact ? "px-3.5 pb-3.5 flex flex-col gap-2.5" : ""
        }`}
      >
        {exact && (
          <div className="grid grid-cols-2 @[232px]:grid-cols-4 gap-x-3 gap-y-1.5 pt-2 border-t border-[var(--border-color)] min-w-0">
            {replay && (
              <MiniStat
                label={zh ? "裸经验" : "Base XP"}
                value={baseXp !== null ? baseXp.toLocaleString() : formatCompactNumber(p.actual_xp)}
                sub={effectiveTeamRank === 1 ? "#1" : undefined}
                valueColor={statRatioColor(baseXp, baselines.baseXp)}
                valueTitle={avgTitle(baseXp, baselines.baseXp, { exactInt: true })}
              />
            )}
            <MiniStat
              label={zh ? "击杀" : "Kills"}
              value={String(p.actual_frags ?? "-")}
              valueColor={statRatioColor(kRatio, 1)}
              valueTitle={avgTitle(p.actual_frags, baselines.frags, { decimals: true, withRatio: false })}
            />
            <MiniStat
              label={zh ? "伤害" : "DMG"}
              value={formatCompactNumber(p.actual_damage)}
              breakdown={replay ? damageBreakdown(p, zh) : null}
              testId={`stat-damage-${p.nickname}`}
              valueColor={statRatioColor(p.actual_damage, baselines.damage)}
              valueTitle={avgTitle(p.actual_damage, baselines.damage)}
            />
            <MiniStat
              label={zh ? "点亮" : "Spot"}
              value={formatCompactNumber(p.actual_spotting)}
              valueColor={statRatioColor(p.actual_spotting, baselines.spotting)}
              valueTitle={avgTitle(p.actual_spotting, baselines.spotting)}
            />
            <MiniStat
              label={zh ? "潜在" : "Pot"}
              value={formatCompactNumber(p.actual_potential)}
              valueColor={statRatioColor(p.actual_potential, baselines.potential)}
              valueTitle={avgTitle(p.actual_potential, baselines.potential)}
            />
            {replay && (
              <>
                <MiniStat
                  label={zh ? "承伤" : "Taken"}
                  value={formatCompactNumber(p.actual_damage_received)}
                  breakdown={receivedBreakdown(p, zh)}
                  testId={`stat-taken-${p.nickname}`}
                />
                <MiniStat
                  label={zh ? "存活" : "Alive"}
                  value={p.actual_survived ? (zh ? "存活" : "Survived") : formatDuration(p.actual_life_time_sec)}
                />
                <MiniStat label={zh ? "命中率" : "Acc"} value={accuracy !== null ? `${accuracy}%` : "-"} />
                {p.earned_xp != null && (
                  <MiniStat
                    label={zh ? "结算经验" : "Ship XP"}
                    value={p.earned_xp.toLocaleString()}
                    breakdown={earned ? xpBreakdown(earned, zh, p.earned_source_names) : null}
                    testId={`stat-xp-${p.nickname}`}
                  />
                )}
                {p.earned_free_xp != null && (
                  <MiniStat
                    label={zh ? "全局经验" : "Free XP"}
                    value={p.earned_free_xp.toLocaleString()}
                    breakdown={earned ? freeXpBreakdown(earned, zh, p.earned_source_names) : null}
                    testId={`stat-freexp-${p.nickname}`}
                  />
                )}
                {p.earned_credits != null &&
                  (earned?.credits ? (
                    <MiniStat
                      label={zh ? "银币（原始）" : "Credits (raw)"}
                      value={earned.credits.base.toLocaleString()}
                      sub={`${zh ? "净" : "net"} ${formatCompactNumber(p.earned_credits)}`}
                      breakdown={creditsBreakdown(earned, zh, p.earned_source_names)}
                      testId={`stat-credits-${p.nickname}`}
                      className="@[232px]:col-span-2"
                    />
                  ) : (
                    <MiniStat label={zh ? "银币" : "Credits"} value={formatCompactNumber(p.earned_credits)} />
                  ))}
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

      {/* Row 4: Sibling match review footer */}
      {showFooter ? (
        <div
          className="px-3.5 py-2.5 border-t border-[var(--border-color)] space-y-1.5"
          aria-live="polite"
        >
          {showAiView && aiResp?.summary ? (
            <>
              <div className="flex items-center justify-between gap-1.5 flex-wrap">
                <div className="flex items-center gap-1.5 min-w-0">
                  {aiResp.status === "failed_cooldown" ? (
                    <>
                      <span className="chip chip-warn">{zh ? "接口失败 · 本地回退" : "Fallback"}</span>
                      {!isAdmin && (
                        <button
                          type="button"
                          onClick={() => handleRequestAiReview(false)}
                          disabled={aiLoading}
                          data-testid={`spotlight-ai-retry-${p.nickname}`}
                          className="inline-flex items-center h-[20px] px-1.5 rounded-[4px] text-[11px] font-medium border border-[var(--border-color)] text-[var(--accent-text)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap disabled:opacity-50"
                        >
                          {aiLoading ? (zh ? "重试中…" : "Retrying…") : zh ? "重试" : "Retry"}
                        </button>
                      )}
                    </>
                  ) : (
                    <span className="chip chip-neutral">{formatModelLabel(aiResp.model_id)}</span>
                  )}
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  {isAdmin && canAiReview && (
                    <button
                      type="button"
                      onClick={() => void handleAdminRegenerate()}
                      disabled={aiLoading || regenState === "running"}
                      aria-busy={regenState === "running"}
                      data-testid={`spotlight-ai-regenerate-${p.nickname}`}
                      title={zh ? "管理员：忽略缓存重新生成 AI 复盘" : "Admin: regenerate AI review (bypass cache)"}
                      className="inline-flex items-center gap-1 h-[20px] px-1.5 rounded-[4px] text-[11px] font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3 h-3 ${regenState === "running" ? "animate-spin" : ""}`} aria-hidden="true" />
                      {regenState === "running" ? (zh ? "生成中…" : "Regenerating…") : zh ? "重新生成" : "Regenerate"}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => handleSwitchView("short")}
                    data-testid={`spotlight-ai-back-${p.nickname}`}
                    className="inline-flex items-center h-[20px] px-1.5 rounded-[4px] text-[11px] font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap"
                  >
                    {zh ? "返回" : "Short"}
                  </button>
                </div>
              </div>
              <h4 className="text-[13px] font-semibold text-[var(--text-primary)] leading-snug break-words">
                {aiResp.summary.headline}
              </h4>
              <p className="text-[12.5px] leading-relaxed text-[var(--text-primary)] break-words">
                {aiResp.summary.summary}
              </p>
              {regenState === "failed" && (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {zh ? "重新生成失败，已保留原复盘。" : "Regenerate failed — kept the previous review."}
                </p>
              )}
              {aiError && <p className="text-[11px] text-[var(--danger)]">{aiError}</p>}
            </>
          ) : awaitingLlm ? (
            <div className="space-y-1.5" data-testid={`spotlight-ai-loading-${p.nickname}`} aria-busy="true">
              <div className="flex items-center gap-1.5 text-[11.5px] text-[var(--text-muted)]">
                <Loader2 className="w-3.5 h-3.5 animate-spin" aria-hidden="true" />
                {zh ? "AI 复盘生成中…" : "Generating AI review…"}
              </div>
              <div className="h-3 w-2/3 rounded bg-[var(--bg-subtle)] animate-pulse" />
              <div className="h-3 w-full rounded bg-[var(--bg-subtle)] animate-pulse" />
              <div className="h-3 w-5/6 rounded bg-[var(--bg-subtle)] animate-pulse" />
            </div>
          ) : (
            <div className="space-y-1">
              {showFallbackNote && (
                <span className="chip chip-warn" data-testid={`spotlight-ai-fallback-${p.nickname}`}>
                  {zh ? "AI 生成失败 · 本地点评" : "AI failed · local comment"}
                </span>
              )}
              <div className="flex items-start justify-between gap-2.5">
                {comment.text ? (
                  <p className="flex-1 min-w-0 text-[12px] leading-relaxed text-[var(--text-secondary)] break-words">
                    {comment.text}
                  </p>
                ) : (
                  <span className="flex-1" />
                )}
                {canAiReview && (
                  reviewReady ? (
                    <button
                      type="button"
                      onClick={() => handleSwitchView("ai")}
                      data-testid={`spotlight-ai-view-${p.nickname}`}
                      className="shrink-0 inline-flex items-center h-[22px] px-2 rounded-[4px] text-[11px] font-medium border border-[var(--border-color)] text-[var(--accent-text)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap"
                    >
                      {zh ? "查看复盘" : "View review"}
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => handleRequestAiReview(aiTimedOut)}
                      disabled={aiLoading}
                      data-testid={`spotlight-ai-review-${p.nickname}`}
                      className="shrink-0 inline-flex items-center h-[22px] px-2 rounded-[4px] text-[11px] font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap disabled:opacity-50"
                      title={zh ? "使用战局深度数据生成 AI 复盘" : "Generate AI post-game review"}
                    >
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
                  )
                )}
              </div>
              {aiUnavailable === "disabled" && (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {zh ? "AI 复盘未启用" : "AI review not enabled"}
                </p>
              )}
              {aiUnavailable === "temporarily_unavailable" && (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {zh ? "AI 复盘暂不可用，请稍后重试。" : "AI review temporarily unavailable — please retry later."}
                </p>
              )}
              {regenState === "failed" && (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {zh ? "重新生成失败，已保留原复盘。" : "Regenerate failed — kept the previous review."}
                </p>
              )}
              {aiTimedOut && (
                <p className="text-[11px] text-[var(--text-muted)]">
                  {zh ? "仍在后台生成中，请点击刷新获取结果。" : "Still generating in background — click Refresh to check."}
                </p>
              )}
              {aiError && <p className="text-[11px] text-[var(--danger)]">{aiError}</p>}
            </div>
          )}
        </div>
      ) : (
        <div />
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
  ranked = false,
  lang,
  title,
  onOpenBreakdown,
  justUpgraded,
  autoGenerateSelf,
  summaryReadySignal,
  isAdmin = false,
  freshPostGame = false,
}: {
  players: RadarPlayer[];
  tagMap: Map<string, PlayerTag[]>;
  outcome: string;
  matchId: string;
  ranked?: boolean;
  lang: Lang;
  title: string;
  onOpenBreakdown?: (p: RadarPlayer) => void;
  hasReplay?: boolean;
  justUpgraded?: boolean;
  autoGenerateSelf?: boolean;
  summaryReadySignal?: SummaryReadySignal | null;
  suppressReplayHint?: boolean;
  /** Shows the admin-only forced AI regenerate control (server still enforces admin). */
  isAdmin?: boolean;
  /** Fresh post-game: self card shows a loading state until the LLM review (or a fallback). */
  freshPostGame?: boolean;
}) {
  const [prFocus] = usePrFocus();
  const [fallbackDrawerPlayer, setFallbackDrawerPlayer] = useState<RadarPlayer | null>(null);

  if (players.length === 0) return null;
  const bxpRanks = computeTeamBaseXpRanks(players);
  const handleBreakdown = (p: RadarPlayer) => {
    if (onOpenBreakdown) onOpenBreakdown(p);
    else setFallbackDrawerPlayer(p);
  };
  // Whole squad on one row (max 3). Cards are subgrid items spanning all four rows (header, tags, stats,
  // review footer), so every band and divider lines up across cards regardless of nickname or tag counts.
  const cols = players.length >= 3 ? "grid-cols-3" : players.length === 2 ? "grid-cols-2" : "grid-cols-1";
  return (
    <section className="@container space-y-2 min-w-0">
      <div className="section-label px-0.5 truncate">{title}</div>
      <div className={`grid ${cols} grid-rows-[auto_auto_auto_auto] gap-x-3 gap-y-0 items-stretch min-w-0`}>
        {players.map((p) => (
          <SpotlightCard
            key={`${matchId}-${p.team}-${p.nickname}-${p.ship_id}`}
            p={p}
            tags={tagsFor(tagMap, p)}
            outcome={outcome}
            matchId={matchId}
            ranked={ranked}
            lang={lang}
            prFocus={prFocus}
            bxpRank={bxpRanks.get(`${p.team}:${p.nickname}`)}
            onOpenBreakdown={handleBreakdown}
            justUpgraded={justUpgraded}
            autoGenerateSelf={autoGenerateSelf}
            summaryReadySignal={summaryReadySignal}
            isAdmin={isAdmin}
            freshPostGame={freshPostGame}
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
