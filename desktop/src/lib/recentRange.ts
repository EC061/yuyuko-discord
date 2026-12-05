/** Time-window helpers for the 近期战绩 / Recent Stats view (`GET /api/v1/stats/recent`). */

export const RECENT_PRESET_DAYS = [1, 3, 7, 14, 30] as const;
export const RECENT_MIN_DAYS = 1;
/** Custom days / custom date may reach back this far (daily snapshots are retained ~60 days). */
export const RECENT_MAX_DAYS = 60;

export type RecentRange =
  | { mode: "preset"; days: number }
  | { mode: "custom_days"; days: number }
  | { mode: "custom_date"; sinceDate: string };

/** Local calendar date as `YYYY-MM-DD` (not UTC, so "today" matches the user's clock). */
export function todayIsoDate(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/** Clamp any user input to an integer day count in 1..RECENT_MAX_DAYS, or null when it isn't a number. */
export function clampRecentDays(raw: unknown): number | null {
  const n = typeof raw === "number" ? raw : Number(String(raw ?? "").trim());
  if (!Number.isFinite(n) || String(raw ?? "").trim() === "") return null;
  return Math.min(RECENT_MAX_DAYS, Math.max(RECENT_MIN_DAYS, Math.round(n)));
}

/** Whole days between `sinceDate` and today, or null for a malformed / future / >RECENT_MAX_DAYS-old date. */
export function daysSinceDate(sinceDate: string, now: Date = new Date()): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(sinceDate);
  if (!m) return null;
  const since = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (since.getFullYear() !== Number(m[1]) || since.getMonth() !== Number(m[2]) - 1 || since.getDate() !== Number(m[3])) {
    return null;
  }
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diff = Math.round((today.getTime() - since.getTime()) / 86_400_000);
  if (diff < 0 || diff > RECENT_MAX_DAYS) return null;
  return diff;
}

export type RecentRangeError = "invalid_days" | "invalid_date" | "future_date" | "too_old";

export function validateRecentRange(range: RecentRange, now: Date = new Date()): RecentRangeError | null {
  if (range.mode === "custom_date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(range.sinceDate)) return "invalid_date";
    if (range.sinceDate > todayIsoDate(now)) return "future_date";
    const d = daysSinceDate(range.sinceDate, now);
    if (d === null) return "too_old";
    return null;
  }
  if (!Number.isInteger(range.days) || range.days < RECENT_MIN_DAYS || range.days > RECENT_MAX_DAYS) {
    return "invalid_days";
  }
  return null;
}

/**
 * Query params for the recent endpoint. Custom-date mode still sends a `days` value
 * (span to the chosen date, min 1) so older backends without `since_date` degrade gracefully.
 */
export function buildRecentParams(range: RecentRange, now: Date = new Date()): Record<string, string> {
  if (range.mode === "custom_date") {
    const span = daysSinceDate(range.sinceDate, now);
    return { days: String(Math.max(RECENT_MIN_DAYS, span ?? RECENT_MIN_DAYS)), since_date: range.sinceDate };
  }
  const days = clampRecentDays(range.days) ?? 7;
  return { days: String(days) };
}

export function describeRecentRange(range: RecentRange, zh: boolean): string {
  if (range.mode === "custom_date") return zh ? `自 ${range.sinceDate} 起` : `Since ${range.sinceDate}`;
  return zh ? `最近 ${range.days} 天` : `Last ${range.days} day${range.days === 1 ? "" : "s"}`;
}
