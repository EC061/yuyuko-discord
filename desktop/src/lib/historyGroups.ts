/** Post-game history rail grouping: today (always open) + folded past week / month / year / older. */
import type { MatchSummaryItem } from "../types";

export const HISTORY_GROUP_KEYS = ["today", "week", "month", "year", "older"] as const;
export type HistoryGroupKey = (typeof HISTORY_GROUP_KEYS)[number];
export const FOLDED_HISTORY_GROUPS: readonly HistoryGroupKey[] = ["week", "month", "year", "older"];

/** Epoch-second boundaries, all anchored on the viewer's local midnight. */
export interface HistoryBounds {
  todayStart: number;
  weekStart: number;
  monthStart: number;
  yearStart: number;
}

const LABELS: Record<HistoryGroupKey, { zh: string; en: string }> = {
  today: { zh: "今天", en: "Today" },
  week: { zh: "过去一周", en: "Past week" },
  month: { zh: "过去一月", en: "Past month" },
  year: { zh: "过去一年", en: "Past year" },
  older: { zh: "更早", en: "Older" },
};

export function historyGroupLabel(key: HistoryGroupKey, zh: boolean): string {
  return zh ? LABELS[key].zh : LABELS[key].en;
}

function localMidnightDaysAgo(now: Date, days: number): number {
  // setDate keeps local wall-clock midnight across DST changes.
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  d.setDate(d.getDate() - days);
  return Math.floor(d.getTime() / 1000);
}

export function computeHistoryBounds(now: Date = new Date()): HistoryBounds {
  return {
    todayStart: localMidnightDaysAgo(now, 0),
    weekStart: localMidnightDaysAgo(now, 7),
    monthStart: localMidnightDaysAgo(now, 30),
    yearStart: localMidnightDaysAgo(now, 365),
  };
}

export function msUntilNextLocalMidnight(now: Date = new Date()): number {
  const next = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return Math.max(1000, next.getTime() - now.getTime() + 250);
}

/** Half-open `[since, until)` range on `started_at` for a group (missing edge = unbounded). */
export function historyGroupRange(key: HistoryGroupKey, b: HistoryBounds): { since?: number; until?: number } {
  switch (key) {
    case "today":
      return { since: b.todayStart };
    case "week":
      return { since: b.weekStart, until: b.todayStart };
    case "month":
      return { since: b.monthStart, until: b.weekStart };
    case "year":
      return { since: b.yearStart, until: b.monthStart };
    case "older":
      return { until: b.yearStart };
  }
}

export function historyGroupOf(startedAt: number, b: HistoryBounds): HistoryGroupKey {
  if (startedAt >= b.todayStart) return "today";
  if (startedAt >= b.weekStart) return "week";
  if (startedAt >= b.monthStart) return "month";
  if (startedAt >= b.yearStart) return "year";
  return "older";
}

/** Ascending bounds for `GET /radar/matches/counts`; the response counts map to `COUNT_ORDER`. */
export function historyCountBounds(b: HistoryBounds): number[] {
  return [b.yearStart, b.monthStart, b.weekStart, b.todayStart];
}
export const COUNT_ORDER: readonly HistoryGroupKey[] = ["older", "year", "month", "week", "today"];

export function countsByGroup(counts: number[] | null | undefined): Partial<Record<HistoryGroupKey, number>> {
  if (!counts || counts.length !== COUNT_ORDER.length) return {};
  const out: Partial<Record<HistoryGroupKey, number>> = {};
  COUNT_ORDER.forEach((k, i) => {
    out[k] = counts[i];
  });
  return out;
}

/** Newest first, matching the server's keyset order (`started_at DESC, id DESC`). */
export function compareHistoryItems(a: MatchSummaryItem, b: MatchSummaryItem): number {
  if (a.started_at !== b.started_at) return b.started_at - a.started_at;
  return a.id < b.id ? 1 : a.id > b.id ? -1 : 0;
}

/** Union by id; `primary` (the live, real-time list) wins over `extra` (loaded archive pages). */
export function mergeHistoryItems(primary: MatchSummaryItem[], extra: MatchSummaryItem[]): MatchSummaryItem[] {
  const seen = new Set(primary.map((i) => i.id));
  return [...primary, ...extra.filter((i) => !seen.has(i.id))].sort(compareHistoryItems);
}
