import React, { useEffect, useState } from "react";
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
    return short ? "WoWS Numbers" : zh ? "WoWS Numbers 单船精确基准" : "WoWS Numbers Exact Ship Baseline";
  }
  if (source === "prior_fallback") {
    return short
      ? zh
        ? "舰种先验估算"
        : "Class Prior Est."
      : zh
        ? "内置同级舰种先验基准估算"
        : "Built-in Tier-Class Prior Baseline";
  }
  if (source === "tier_class_median" || fallbackFlag) {
    return short
      ? zh
        ? "同级基准估算"
        : "Tier-Class Est."
      : zh
        ? "同级同舰种中位数基准估算"
        : "Tier & Class Median Baseline Est.";
  }
  return short ? "WoWS Numbers" : zh ? "WoWS Numbers 期望基准" : "WoWS Numbers Expected Baseline";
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

  const sz = compact
    ? "h-[17px] px-1.5 text-[10px] gap-0.5 rounded-md"
    : "h-[21px] px-2 text-[11px] gap-1 rounded-full";

  let tierNode: React.ReactNode = null;

  if (signalTier === "replay_verified") {
    tierNode = (
      <span
        className={`inline-flex items-center font-bold whitespace-nowrap leading-none ${sz} ${className}`}
        style={{
          color: "var(--success)",
          background: "color-mix(in srgb, var(--success) 13%, transparent)",
          border: "1px solid color-mix(in srgb, var(--success) 32%, transparent)",
        }}
        title={
          zh
            ? "录像精算：包含去胜裸经验、占点防御、承伤存活与完整勋带，不受高账经验加成影响"
            : "Replay Verified: includes win-stripped Base XP, caps/defense, tanking & survival; Premium-invariant"
        }
      >
        <span aria-hidden="true">🎯</span>
        {compact ? (zh ? "录像精算" : "Replay") : zh ? "录像精算" : "Replay Verified"}
      </span>
    );
  } else if (signalTier === "api_exact") {
    tierNode = (
      <span
        className={`inline-flex items-center font-bold whitespace-nowrap leading-none ${sz} ${className}`}
        style={{
          color: "var(--accent-text)",
          background: "var(--accent-soft)",
          border: "1px solid color-mix(in srgb, var(--accent) 28%, transparent)",
        }}
        title={
          zh
            ? "API 单局估算：来自 WG 官方单局差值（伤害/击杀/点亮/潜在/击落），不含单局裸经验与占点"
            : "API Combat Est.: single-battle WG API delta (damage/frags/spotting/potential/planes); no raw Base XP or caps"
        }
      >
        <span aria-hidden="true">📡</span>
        {compact ? (zh ? "API单局" : "API Est.") : zh ? "API单局估算" : "API Combat Est."}
      </span>
    );
  } else if (signalTier === "api_diluted") {
    const n = battlesDelta && battlesDelta > 1 ? battlesDelta : null;
    const label = n
      ? zh
        ? `${n}局均值`
        : compact
          ? `${n}g avg`
          : `${n}-Game Avg`
      : zh
        ? "多局稀释"
        : "Diluted Avg";
    tierNode = (
      <span
        className={`inline-flex items-center font-bold whitespace-nowrap leading-none ${sz} ${className}`}
        style={{
          color: "var(--warning)",
          background: "color-mix(in srgb, var(--warning) 14%, transparent)",
          border: "1px solid color-mix(in srgb, var(--warning) 34%, transparent)",
        }}
        title={
          zh
            ? "多局均值稀释：快照间隔内包含多场同船战斗，展示场均表现，不计算单局超常/失常 Δ"
            : "Multi-battle average across snapshot interval; single-game Δ verdict suppressed"
        }
      >
        <span aria-hidden="true">⚠️</span>
        {label}
      </span>
    );
  } else if (signalTier === "estimated_fallback") {
    tierNode = (
      <span
        className={`inline-flex items-center font-bold whitespace-nowrap leading-none ${sz} ${className}`}
        style={{
          color: "var(--warning)",
          background: "color-mix(in srgb, var(--warning) 12%, transparent)",
          border: "1px solid color-mix(in srgb, var(--warning) 30%, transparent)",
        }}
        title={describeExpectedSource(expectedSource, true, lang)}
      >
        <span aria-hidden="true">📐</span>
        {compact ? (zh ? "基准估算" : "Tier Est.") : zh ? "同级基准估算" : "Tier-Class Est."}
      </span>
    );
  }

  const fallbackNode =
    showFallbackPill && hasFallback && signalTier !== "estimated_fallback" ? (
      <span
        className={`inline-flex items-center font-bold whitespace-nowrap leading-none ${sz}`}
        style={{
          color: "var(--warning)",
          background: "color-mix(in srgb, var(--warning) 12%, transparent)",
          border: "1px solid color-mix(in srgb, var(--warning) 30%, transparent)",
        }}
        title={describeExpectedSource(expectedSource, true, lang)}
      >
        <span aria-hidden="true">📐</span>
        {compact ? (zh ? "同级基准" : "Tier Est.") : zh ? "同级基准估算" : "Tier-Class Est."}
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
