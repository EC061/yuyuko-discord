import { describe, expect, it } from "vitest";
import type { RadarPlayer } from "../../types";
import { avgTooltip, killsRatio, statBaselines, statRatioColor } from "./statTone";

describe("statRatioColor", () => {
  it("follows the PR palette around an average of 1.0", () => {
    expect(statRatioColor(50, 100)).toBe("#dc2626");
    expect(statRatioColor(70, 100)).toBe("#ea580c");
    expect(statRatioColor(90, 100)).toBe("#d48b00");
    expect(statRatioColor(100, 100)).toBe("#42a800");
    expect(statRatioColor(130, 100)).toBe("#2b7a0b");
    expect(statRatioColor(150, 100)).toBe("#00a699");
    expect(statRatioColor(180, 100)).toBe("#b832e6");
    expect(statRatioColor(250, 100)).toBe("#8b0dc5");
  });

  it("keeps the default colour without a usable baseline or value", () => {
    expect(statRatioColor(100, null)).toBeUndefined();
    expect(statRatioColor(100, 0)).toBeUndefined();
    expect(statRatioColor(null, 100)).toBeUndefined();
  });
});

describe("statBaselines", () => {
  it("scales ship baselines by the short-game time factor and floors expected kills", () => {
    const p = {
      actual_win: true,
      actual_breakdown: {
        expected_damage: 60000,
        expected_frags: 0.05,
        expected_spotting: 20000,
        expected_potential: 400000,
        expected_raw_xp: 1000,
        time_factor: 0.5,
        x_lobby: 0.9,
        factors: [{ key: "X", ratio: 1.12, weight: 0.3 }],
      },
    } as unknown as RadarPlayer;
    expect(statBaselines(p)).toEqual({
      damage: 30000,
      frags: 0.15,
      spotting: 10000,
      potential: 200000,
      baseXp: 750, // 1000 * 0.5 (tf) * 1.5 (win)
    });
  });

  it("uses 1.0x expected Base XP on losses and ignores class-adjusted x_lobby when expected_raw_xp is absent", () => {
    const loss = statBaselines({
      actual_win: false,
      actual_breakdown: { expected_raw_xp: 1100, time_factor: 1 },
    } as unknown as RadarPlayer);
    expect(loss.baseXp).toBe(1100);

    const noShipXp = statBaselines({
      actual_win: false,
      actual_breakdown: {
        x_lobby: 0.55,
        factors: [{ key: "X", ratio: 0.55, weight: 0.3 }],
      },
    } as unknown as RadarPlayer);
    expect(noShipXp.baseXp).toBeNull();
  });

  it("returns nulls for matches stored before the baselines existed", () => {
    const b = statBaselines({ actual_breakdown: null } as unknown as RadarPlayer);
    expect(b.damage).toBeNull();
    expect(b.spotting).toBeNull();
    expect(b.potential).toBeNull();
    expect(b.frags).toBeNull();
    expect(b.baseXp).toBeNull();
  });
});

describe("killsRatio", () => {
  it("uses the rating's log scale and leaves 0 kills uncoloured", () => {
    expect(killsRatio(0, 0.8)).toBeNull();
    expect(killsRatio(1, 1)).toBeCloseTo(1);
    expect(killsRatio(3, 1)).toBeCloseTo(2);
    expect(statRatioColor(killsRatio(1, 0.8), 1)).toBe("#42a800"); // log1p(1.25)/ln2 ≈ 1.17
  });
});

describe("avgTooltip", () => {
  it("adds the ratio so the colour is not the only signal", () => {
    expect(avgTooltip("Avg 100", 1.32)).toBe("Avg 100 · 1.32×");
    expect(avgTooltip(null, 1.32)).toBeUndefined();
  });
});
