import { describe, expect, it } from "vitest";
import type { MatchSummaryItem } from "../types";
import {
  computeHistoryBounds,
  countsByGroup,
  historyCountBounds,
  historyGroupOf,
  historyGroupRange,
  mergeHistoryItems,
  msUntilNextLocalMidnight,
} from "./historyGroups";

const NOW = new Date(2026, 11, 4, 15, 30); // 2026-12-04 15:30 local
const sec = (d: Date) => Math.floor(d.getTime() / 1000);
const item = (id: string, started_at: number, extra: Partial<MatchSummaryItem> = {}) =>
  ({ id, started_at, outcome: "win", status: "completed" }) as MatchSummaryItem & typeof extra;

describe("historyGroups", () => {
  it("anchors every bound on local midnight", () => {
    const b = computeHistoryBounds(NOW);
    expect(b.todayStart).toBe(sec(new Date(2026, 11, 4)));
    expect(b.weekStart).toBe(sec(new Date(2026, 10, 27)));
    expect(b.monthStart).toBe(sec(new Date(2026, 10, 4)));
    expect(b.yearStart).toBe(sec(new Date(2025, 11, 4)));
    expect(historyCountBounds(b)).toEqual([b.yearStart, b.monthStart, b.weekStart, b.todayStart]);
  });

  it("assigns disjoint half-open groups", () => {
    const b = computeHistoryBounds(NOW);
    expect(historyGroupOf(b.todayStart, b)).toBe("today");
    expect(historyGroupOf(b.todayStart - 1, b)).toBe("week");
    expect(historyGroupOf(b.weekStart - 1, b)).toBe("month");
    expect(historyGroupOf(b.monthStart - 1, b)).toBe("year");
    expect(historyGroupOf(b.yearStart - 1, b)).toBe("older");
    expect(historyGroupRange("week", b)).toEqual({ since: b.weekStart, until: b.todayStart });
    expect(historyGroupRange("older", b)).toEqual({ until: b.yearStart });
  });

  it("maps server counts and merges with live rows winning", () => {
    expect(countsByGroup([1, 2, 3, 4, 5])).toEqual({ older: 1, year: 2, month: 3, week: 4, today: 5 });
    expect(countsByGroup(null)).toEqual({});
    const live = [item("b", 100, { outcome: "loss" })];
    const merged = mergeHistoryItems(live, [item("a", 100), item("b", 100), item("c", 200)]);
    expect(merged.map((m) => m.id)).toEqual(["c", "b", "a"]);
    expect(merged[1]).toBe(live[0]);
  });

  it("schedules the next midnight", () => {
    expect(msUntilNextLocalMidnight(NOW)).toBe(8.5 * 3600 * 1000 + 250);
  });
});
