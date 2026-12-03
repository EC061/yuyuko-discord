import { damageSegments, formatDuration, isReplaySourced } from "./replayStats";
import type { MatchCoverage, RadarPlayer } from "../types";

export type BoardDensity = "wide" | "medium" | "narrow";

/**
 * Container width thresholds (in CSS px).
 * Kept in sync with the Tailwind `@[...px]:` classes in PostGameView.tsx.
 */
export const SIDE_BY_SIDE_MIN_WIDTH = 1400;
export const HISTORY_RAIL_MIN_WIDTH = 820;

export const BOARD_BREAKPOINTS = {
  /** Replay boards carry two extra columns (damage taken + survival). */
  replay: { wide: 680, medium: 480 },
  /** WG-API boards omit replay-only columns and fit full density sooner. */
  standard: { wide: 580, medium: 440 },
} as const;

/** Determine which board density applies at a given board container width. */
export function resolveBoardDensity(widthPx: number, hasReplay: boolean): BoardDensity {
  const bp = hasReplay ? BOARD_BREAKPOINTS.replay : BOARD_BREAKPOINTS.standard;
  if (widthPx >= bp.wide) return "wide";
  if (widthPx >= bp.medium) return "medium";
  return "narrow";
}

/** Whether the two-board container is wide enough to place Friendly & Enemy side-by-side. */
export function shouldSideBySide(containerWidthPx: number): boolean {
  return containerWidthPx >= SIDE_BY_SIDE_MIN_WIDTH;
}

/** Whether the outer PostGameView container is wide enough to show the persistent history rail. */
export function shouldShowHistoryRail(containerWidthPx: number): boolean {
  return containerWidthPx >= HISTORY_RAIL_MIN_WIDTH;
}

/** Maximum TagPills shown before collapsing the remainder behind a "+N" chip. */
export function maxTagsForDensity(_density: BoardDensity): number {
  return 2;
}

export interface CoverageExceptionItem {
  key: "diluted" | "pending" | "hidden" | "unresolved";
  label: string;
  n: number;
}

/**
 * Return only non-zero, non-exact coverage counts so normal 24/24 matches render no clutter.
 */
export function coverageExceptions(c: MatchCoverage | null | undefined, zh: boolean): CoverageExceptionItem[] {
  if (!c) return [];
  const candidates: CoverageExceptionItem[] = [
    { key: "diluted", label: zh ? "多局稀释" : "diluted", n: c.diluted_count },
    { key: "pending", label: zh ? "等待" : "pending", n: c.pending_count },
    { key: "hidden", label: zh ? "隐藏" : "hidden", n: c.hidden_count },
    { key: "unresolved", label: zh ? "未解析" : "unresolved", n: c.unresolved_count },
  ];
  return candidates.filter((item) => item.n > 0);
}

export interface VisibleTagsResult<T> {
  visible: T[];
  hiddenCount: number;
  canExpand: boolean;
  canCollapse: boolean;
}

/** Slice a player's tags according to the current density and per-row expansion state. */
export function sliceVisibleTags<T>(
  tags: readonly T[],
  density: BoardDensity,
  expanded: boolean
): VisibleTagsResult<T> {
  const limit = maxTagsForDensity(density);
  if (tags.length <= limit) {
    return {
      visible: [...tags],
      hiddenCount: 0,
      canExpand: false,
      canCollapse: false,
    };
  }
  if (expanded) {
    return {
      visible: [...tags],
      hiddenCount: 0,
      canExpand: false,
      canCollapse: true,
    };
  }
  return {
    visible: tags.slice(0, limit),
    hiddenCount: tags.length - limit,
    canExpand: true,
    canCollapse: false,
  };
}

/** Stable key identifying a player row within a team board. */
export function playerRowKey(p: Pick<RadarPlayer, "team" | "nickname">, index: number): string {
  return `${p.team}-${p.nickname}-${index}`;
}

export function areAllRowsExpanded(rowKeys: readonly string[], expanded: ReadonlySet<string>): boolean {
  return rowKeys.length > 0 && rowKeys.every((k) => expanded.has(k));
}

export function toggleKeyInSet(keys: ReadonlySet<string>, key: string): Set<string> {
  const next = new Set(keys);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  return next;
}

export function toggleAllKeysInSet(allKeys: readonly string[], current: ReadonlySet<string>): Set<string> {
  return areAllRowsExpanded(allKeys, current) ? new Set() : new Set(allKeys);
}

/** Format frags for stacked medium cells and narrow card rows (e.g. "3 杀" / "3 kills"). */
export function formatFragsLabel(frags: number | null, zh: boolean): string {
  if (frags === null) return "-";
  if (zh) return `${frags} 杀`;
  return `${frags} ${frags === 1 ? "kill" : "kills"}`;
}

/** Tooltip text breaking down replay damage by source, or undefined when unavailable. */
export function damageBreakdownTitle(p: RadarPlayer, zh: boolean): string | undefined {
  if (!isReplaySourced(p)) return undefined;
  const text = damageSegments(p)
    .map((seg) => `${zh ? seg.zh : seg.en} ${seg.value.toLocaleString()}`)
    .join(" · ");
  return text || undefined;
}

/** Format the replay survival cell ("✓" / "14:32" / "-"), optionally verbose for fold-out panels. */
export function formatSurvivalCell(p: RadarPlayer, zh: boolean, verbose = false): string {
  if (!isReplaySourced(p)) return "-";
  if (p.actual_survived) return verbose ? (zh ? "✓ 存活" : "✓ Survived") : "✓";
  return formatDuration(p.actual_life_time_sec);
}

/** Resolve Premium-invariant Base XP when replay-backed or explicitly provided by Rating v2. */
export function resolveBaseXp(p: RadarPlayer): number | null {
  if (typeof p.actual_base_xp === "number" && Number.isFinite(p.actual_base_xp)) {
    return Math.round(p.actual_base_xp);
  }
  const bdBxp = p.actual_breakdown?.base_xp;
  if (typeof bdBxp === "number" && Number.isFinite(bdBxp)) {
    return Math.round(bdBxp);
  }
  if (isReplaySourced(p) && typeof p.actual_xp === "number" && Number.isFinite(p.actual_xp)) {
    return Math.round(p.actual_xp);
  }
  return null;
}

/**
 * Compute 1-based tie-aware team Base XP ranks (`team:nickname` -> rank) for replay rows,
 * preferring server-supplied `actual_breakdown.base_xp_team_rank` when available.
 */
export function computeTeamBaseXpRanks(rows: readonly RadarPlayer[]): Map<string, number> {
  const result = new Map<string, number>();
  const scored: Array<{ key: string; bxp: number; explicitRank: number | null }> = [];
  for (const p of rows) {
    const key = `${p.team}:${p.nickname}`;
    const explicit = p.actual_breakdown?.base_xp_team_rank;
    const bxp = resolveBaseXp(p);
    if (typeof explicit === "number" && explicit > 0) {
      result.set(key, explicit);
    } else if (bxp !== null && bxp > 0) {
      scored.push({ key, bxp, explicitRank: null });
    }
  }
  if (scored.length > 0 && result.size === 0) {
    const sortedVals = [...scored.map((s) => s.bxp)].sort((a, b) => b - a);
    const firstPos = new Map<number, number>();
    sortedVals.forEach((v, idx) => {
      if (!firstPos.has(v)) firstPos.set(v, idx + 1);
    });
    for (const s of scored) {
      const r = firstPos.get(s.bxp);
      if (r !== undefined) result.set(s.key, r);
    }
  }
  return result;
}

export interface RowPrPair {
  impactPr: number | null;
  classicPr: number | null;
  divergence: number | null;
  hasFlashDivergence: boolean;
}

/** Extract Impact PR and Classic PR (with v1 `actual_pr` fallback) plus divergence flags. */
export function resolveRowPrPair(p: RadarPlayer): RowPrPair {
  const rawImpact = p.actual_impact_pr ?? p.actual_breakdown?.impact_pr ?? null;
  const rawClassic = p.actual_classic_pr ?? p.actual_breakdown?.classic_pr ?? p.actual_pr ?? null;
  const impactPr =
    typeof rawImpact === "number" && Number.isFinite(rawImpact) && rawImpact >= 0 ? Math.round(rawImpact) : null;
  const classicPr =
    typeof rawClassic === "number" && Number.isFinite(rawClassic) && rawClassic >= 0 ? Math.round(rawClassic) : null;
  const divergence = impactPr !== null && classicPr !== null ? impactPr - classicPr : null;
  return {
    impactPr,
    classicPr,
    divergence,
    hasFlashDivergence: divergence !== null && Math.abs(divergence) >= 350,
  };
}
