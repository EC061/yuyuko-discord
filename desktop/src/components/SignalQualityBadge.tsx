import React, { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import type { ExpectedBaselineSource, Lang, PrFocusMode, RadarPlayer, SignalTier } from "../types";

export const PR_FOCUS_STORAGE_KEY = "wsp.prFocus";
const PR_FOCUS_EVENT = "wsp:pr-focus-change";

export function getPrFocus(): PrFocusMode {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      const raw = window.localStorage.getItem(PR_FOCUS_STORAGE_KEY);
      if (raw === "classic" || raw === "impact") return raw;
    }
  } catch {
    /* ignore storage errors in sandboxed/test contexts */
  }
  return "impact";
}

export function setPrFocus(mode: PrFocusMode): void {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      window.localStorage.setItem(PR_FOCUS_STORAGE_KEY, mode);
      window.dispatchEvent(new CustomEvent<PrFocusMode>(PR_FOCUS_EVENT, { detail: mode }));
    }
  } catch {
    /* ignore */
  }
}

export function usePrFocus(): [PrFocusMode, (next: PrFocusMode) => void] {
  const [focus, setFocusState] = useState<PrFocusMode>(() => getPrFocus());

  useEffect(() => {
    const onCustom = (e: Event) => {
      const detail = (e as CustomEvent<PrFocusMode>).detail;
      if (detail === "impact" || detail === "classic") setFocusState(detail);
      else setFocusState(getPrFocus());
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === PR_FOCUS_STORAGE_KEY) setFocusState(getPrFocus());
    };
    window.addEventListener(PR_FOCUS_EVENT, onCustom);
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener(PR_FOCUS_EVENT, onCustom);
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const update = (next: PrFocusMode) => {
    setFocusState(next);
    setPrFocus(next);
  };

  return [focus, update];
}

/** Derive effective signal tier from explicit v2 `signal_tier` or legacy post_status/post_source fields. */
export function resolvePlayerSignalTier(
  p: Pick<RadarPlayer, "signal_tier" | "post_status" | "post_source" | "actual_breakdown">
): SignalTier | null {
  const explicit = (p.signal_tier || p.actual_breakdown?.signal_tier) as SignalTier | undefined | null;
  if (explicit) return explicit;
  if (p.post_status === "hidden") return "hidden";
  if (p.post_status === "pending") return "pending";
  if (p.post_status === "diluted") return "api_diluted";
  if (p.post_status === "exact") {
    return p.post_source === "replay" ? "replay_verified" : "api_exact";
  }
  return null;
}

/** Determine whether a player's ship expected baseline used a tier-class or prior fallback. */
export function isExpectedFallback(
  p: Pick<RadarPlayer, "expected_source" | "predicted_breakdown" | "actual_breakdown">
): boolean {
  const src =
    p.expected_source ??
    (p.actual_breakdown?.expected_source as string | undefined) ??
    (p.predicted_breakdown?.expected_source as string | undefined);
  if (src && src !== "wows_numbers_exact") return true;
  if (p.actual_breakdown?.expected_fallback === true) return true;
  if (p.predicted_breakdown?.expected_fallback === true) return true;
  return false;
}

export function describeExpectedSource(
  source: ExpectedBaselineSource | string | null | undefined,
  fallbackFlag: boolean | undefined,
  lang: Lang,
  short = false
): string {
  const zh = lang === "zh";
  if (source === "wows_numbers_exact" && !fallbackFlag) {
    return short ? "WoWS Numbers" : zh ? "WoWS Numbers 单船基准" : "WoWS Numbers Ship Baseline";
  }
  if (source === "prior_fallback") {
    return short
      ? zh
        ? "舰种先验估算"
        : "Class Prior"
      : zh
        ? "同级舰种先验估算"
        : "Tier-Class Prior Baseline";
  }
  if (source === "tier_class_median" || fallbackFlag) {
    return short
      ? zh
        ? "同级基准估算"
        : "Tier-Class Est."
      : zh
        ? "同级同舰种中位数估算"
        : "Tier & Class Median Baseline";
  }
  return short ? "WoWS Numbers" : zh ? "WoWS Numbers 期望基准" : "WoWS Numbers Baseline";
}

export function describeSignalSource(
  signalTier: SignalTier | string | null | undefined,
  battlesDelta: number | null | undefined,
  lang: Lang
): string {
  const zh = lang === "zh";
  if (signalTier === "replay_verified") return zh ? "录像" : "Replay";
  if (signalTier === "api_exact") return zh ? "API 单局" : "API Single-Game";
  if (signalTier === "api_diluted") {
    const n = battlesDelta && battlesDelta > 1 ? battlesDelta : null;
    if (n) return zh ? `${n} 局均值` : `${n}-Game Avg`;
    return zh ? "多局稀释" : "Diluted Avg";
  }
  if (signalTier === "estimated_fallback") return zh ? "同级基准估算" : "Tier-Class Est.";
  if (signalTier === "hidden") return zh ? "隐藏" : "Hidden";
  if (signalTier === "pending") return zh ? "等待结算" : "Pending";
  return "—";
}

export interface SignalQualityBadgeProps {
  signalTier?: SignalTier | string | null;
  battlesDelta?: number | null;
  expectedSource?: ExpectedBaselineSource | string | null;
  expectedFallback?: boolean;
  showFallbackPill?: boolean;
  lang: Lang;
  compact?: boolean;
  className?: string;
}

/**
 * Restrained, emoji-free data-source tag. Normal sources render neutrally;
 * only degraded/exception sources (diluted, estimated fallback) use warning text.
 */
export const SignalQualityBadge: React.FC<SignalQualityBadgeProps> = ({
  signalTier,
  battlesDelta,
  expectedSource,
  expectedFallback,
  showFallbackPill = false,
  lang,
  compact = false,
  className = "",
}) => {
  const zh = lang === "zh";
  const hasFallback = Boolean(
    expectedFallback || (expectedSource && expectedSource !== "wows_numbers_exact")
  );

  let tierNode: React.ReactNode = null;

  if (signalTier === "replay_verified") {
    tierNode = (
      <span
        className={`chip chip-neutral ${className}`}
        title={
          zh
            ? "录像：含去胜裸经验、占点防御、承伤存活与完整勋带"
            : "Replay: includes win-stripped Base XP, caps/defense, tanking & ribbons"
        }
      >
        <ShieldCheck className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
        {zh ? "录像" : "Replay"}
      </span>
    );
  } else if (signalTier === "api_exact") {
    tierNode = (
      <span
        className={`chip chip-neutral ${className}`}
        title={
          zh
            ? "API 单局差值：含伤害、击杀、点亮、潜在与防空"
            : "WG API single-battle delta (damage, frags, spotting, potential, AA)"
        }
      >
        {compact ? "API" : zh ? "API 单局" : "API"}
      </span>
    );
  } else if (signalTier === "api_diluted") {
    const n = battlesDelta && battlesDelta > 1 ? battlesDelta : null;
    const label = n
      ? zh
        ? `${n}局均值`
        : `${n}g avg`
      : zh
        ? "多局稀释"
        : "Diluted";
    tierNode = (
      <span
        className={`chip chip-warn ${className}`}
        title={
          zh
            ? "多局均值稀释：快照间隔内包含多场同船战斗"
            : "Multi-battle average across snapshot interval"
        }
      >
        {label}
      </span>
    );
  } else if (signalTier === "estimated_fallback") {
    tierNode = (
      <span
        className={`chip chip-warn ${className}`}
        title={describeExpectedSource(expectedSource, true, lang)}
      >
        {zh ? "基准估算" : "Est."}
      </span>
    );
  }

  const fallbackNode =
    showFallbackPill && hasFallback && signalTier !== "estimated_fallback" ? (
      <span
        className="chip chip-warn"
        title={describeExpectedSource(expectedSource, true, lang)}
      >
        {zh ? "同级基准" : "Tier Est."}
      </span>
    ) : null;

  if (!tierNode && !fallbackNode) return null;
  if (tierNode && fallbackNode) {
    return (
      <span className="inline-flex flex-wrap items-center gap-1">
        {tierNode}
        {fallbackNode}
      </span>
    );
  }
  return <>{tierNode ?? fallbackNode}</>;
};
