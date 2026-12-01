import { damageSegments, formatDuration, isReplaySourced } from "./replayStats";
import type { RadarPlayer } from "../types";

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
export function maxTagsForDensity(density: BoardDensity): number {
  return density === "wide" ? 3 : 2;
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
