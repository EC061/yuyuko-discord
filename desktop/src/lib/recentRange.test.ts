import { describe, expect, it } from "vitest";
import {
  RECENT_PRESET_DAYS,
  buildRecentParams,
  clampRecentDays,
  daysSinceDate,
  todayIsoDate,
  validateRecentRange,
} from "./recentRange";

const NOW = new Date(2026, 10, 29, 15, 30); // 2026-11-29 local

describe("recentRange", () => {
  it("offers the expected presets", () => {
    expect([...RECENT_PRESET_DAYS]).toEqual([1, 3, 7, 14, 30]);
  });

  it("formats today as a local YYYY-MM-DD", () => {
    expect(todayIsoDate(NOW)).toBe("2026-11-29");
  });

  it("clamps custom day input to 1..60", () => {
    expect(clampRecentDays("0")).toBe(1);
    expect(clampRecentDays("999")).toBe(60);
    expect(clampRecentDays("45.6")).toBe(46);
    expect(clampRecentDays("")).toBeNull();
    expect(clampRecentDays("abc")).toBeNull();
  });

  it("computes whole days since a date and rejects future / too-old / malformed dates", () => {
    expect(daysSinceDate("2026-11-29", NOW)).toBe(0);
    expect(daysSinceDate("2026-11-22", NOW)).toBe(7);
    expect(daysSinceDate("2026-09-30", NOW)).toBe(60);
    expect(daysSinceDate("2026-09-29", NOW)).toBeNull();
    expect(daysSinceDate("2026-11-30", NOW)).toBeNull();
    expect(daysSinceDate("2024-01-01", NOW)).toBeNull();
    expect(daysSinceDate("2026-02-30", NOW)).toBeNull();
    expect(daysSinceDate("nope", NOW)).toBeNull();
  });

  it("validates ranges", () => {
    expect(validateRecentRange({ mode: "preset", days: 7 }, NOW)).toBeNull();
    expect(validateRecentRange({ mode: "custom_days", days: 0 }, NOW)).toBe("invalid_days");
    expect(validateRecentRange({ mode: "custom_days", days: 61 }, NOW)).toBe("invalid_days");
    expect(validateRecentRange({ mode: "custom_days", days: 1.5 }, NOW)).toBe("invalid_days");
    expect(validateRecentRange({ mode: "custom_date", sinceDate: "" }, NOW)).toBe("invalid_date");
    expect(validateRecentRange({ mode: "custom_date", sinceDate: "2026-12-01" }, NOW)).toBe("future_date");
    expect(validateRecentRange({ mode: "custom_date", sinceDate: "2025-01-01" }, NOW)).toBe("too_old");
    expect(validateRecentRange({ mode: "custom_date", sinceDate: "2026-11-01" }, NOW)).toBeNull();
  });

  it("builds query params, including since_date with a matching days span", () => {
    expect(buildRecentParams({ mode: "preset", days: 30 }, NOW)).toEqual({ days: "30" });
    expect(buildRecentParams({ mode: "custom_days", days: 45 }, NOW)).toEqual({ days: "45" });
    expect(buildRecentParams({ mode: "custom_date", sinceDate: "2026-11-19" }, NOW)).toEqual({
      days: "10",
      since_date: "2026-11-19",
    });
    // Same-day start still sends a valid days >= 1.
    expect(buildRecentParams({ mode: "custom_date", sinceDate: "2026-11-29" }, NOW)).toEqual({
      days: "1",
      since_date: "2026-11-29",
    });
  });
});
