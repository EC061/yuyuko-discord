import { describe, expect, it } from "vitest";
import type { WinEstimate } from "../types";
import { damageGoalText, formatDamageGoal, formatSigned, outlookBand, roomBand, usableEstimate } from "./winEstimate";

const base: WinEstimate = {
  model_version: "we1", preliminary: false, win_probability: 0.08, room_score: -83, self_contribution: 3.5,
  damage_state: "needed", damage_target: 0.5, damage_goal: 388_000, unknown_count: 0,
};

describe("winEstimate", () => {
  it("picks the band at every boundary", () => {
    const zh = [0, 0.1499, 0.15, 0.2999, 0.3, 0.4499, 0.45, 0.5499, 0.55, 0.6999, 0.7, 0.8499, 0.85, 1].map(
      (p) => outlookBand(p, "zh").label
    );
    expect(zh).toEqual([
      "大势已去", "大势已去", "凶多吉少", "凶多吉少", "尚可一战", "尚可一战", "五五开", "五五开",
      "略占上风", "略占上风", "胜算较大", "胜算较大", "稳了", "稳了",
    ]);
    expect(roomBand(-83, "zh")).toEqual({ side: "enemy", label: "天崩" });
    expect(roomBand(0, "en")).toEqual({ side: "even", label: "Even" });
    expect(roomBand(83, "en")).toEqual({ side: "friendly", label: "Stacked" });
  });

  it("formats signs without a negative zero", () => {
    expect([formatSigned(-83), formatSigned(12), formatSigned(-0.04, 1), formatSigned(3.5, 1)]).toEqual([
      "−83", "+12", "0.0", "+3.5",
    ]);
  });

  it("formats damage in 万 and k", () => {
    expect([9_999, 10_000, 388_000].map((v) => formatDamageGoal(v, "zh"))).toEqual(["9999", "1万", "38.8万"]);
    expect([900, 10_000, 388_000].map((v) => formatDamageGoal(v, "en"))).toEqual(["900", "10k", "388k"]);
  });

  it("describes every damage state", () => {
    expect(damageGoalText(base, "zh")).toEqual({ label: "五五开至少打", value: "38.8万" });
    expect(damageGoalText({ ...base, damage_target: 0.75 }, "en")).toEqual({ label: "Damage for 75%", value: "388k" });
    expect(damageGoalText({ ...base, damage_state: "favoured", damage_goal: null }, "zh").value).toBe("已占优");
    expect(damageGoalText({ ...base, damage_state: "stretch" }, "zh")).toEqual({
      label: "五五开至少打", value: "38.8万", note: "需超常发挥",
    });
    expect(damageGoalText({ ...base, damage_state: "out_of_reach" }, "en")).toEqual({
      label: "Damage for 50/50", value: "388k", note: "Beyond solo carry",
    });
    expect(damageGoalText({ ...base, damage_state: "unavailable", damage_goal: null }, "zh").value).toBe("-");
    const early = { ...base, win_probability: 0.62, damage_state: "unavailable" as const, damage_target: null, damage_goal: null };
    expect(damageGoalText(early, "zh")).toEqual({ label: "伤害目标", value: "-" });
  });

  it("rejects missing or broken estimates", () => {
    expect(usableEstimate(undefined)).toBeNull();
    expect(usableEstimate(null)).toBeNull();
    expect(usableEstimate({ ...base, win_probability: Number.NaN })).toBeNull();
    expect(usableEstimate(base)).toBe(base);
  });
});
