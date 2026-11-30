import { describe, expect, it } from "vitest";
import type { RadarPlayer } from "../types";
import { damageSegments, formatDuration, mainAccuracy, topRibbons } from "./replayStats";

const p = (o: Partial<RadarPlayer>) => o as RadarPlayer;

describe("replayStats", () => {
  it("formats time alive", () => {
    expect(formatDuration(327)).toBe("5:27");
    expect(formatDuration(59)).toBe("0:59");
    expect(formatDuration(null)).toBe("-");
  });

  it("computes accuracy with a shot floor", () => {
    expect(mainAccuracy(p({ actual_shots_main: 146, actual_hits_main: 65 }))).toBe(44.5);
    expect(mainAccuracy(p({ actual_shots_main: 5, actual_hits_main: 5 }), 10)).toBeNull();
  });

  it("orders damage segments and computes shares", () => {
    const segs = damageSegments(p({ actual_damage_breakdown: { torpedo: 12853, he: 30160, fire: 1631 } }));
    expect(segs.map((s) => s.id)).toEqual(["he", "torpedo", "fire"]);
    expect(Math.round(segs.reduce((a, s) => a + s.pct, 0))).toBe(100);
    expect(damageSegments(p({ actual_damage_breakdown: {} }))).toEqual([]);
  });

  it("surfaces known ribbons only", () => {
    const r = topRibbons(p({ actual_ribbons: { main_caliber: 65, citadel: 2, burn: 3, weird: 9 } }));
    expect(r.map((x) => x.id)).toEqual(["citadel", "burn"]);
  });
});
