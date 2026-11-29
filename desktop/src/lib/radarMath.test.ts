import { describe, expect, it } from "vitest";
import {
  buildKdeSeries,
  buildSortedComparisonSeries,
  formatTier,
  sortTeamPlayers,
} from "./radarMath";
import type { RadarPlayer } from "../types";

function makePlayer(overrides: Partial<RadarPlayer>): RadarPlayer {
  return {
    team: "friendly",
    relation: 1,
    is_self: false,
    is_bot: false,
    is_guildmate: false,
    account_id: 1,
    nickname: "Test",
    clan_tag: "",
    ship_id: 1,
    ship_name_zh: "萨摩",
    ship_name_en: "Satsuma",
    ship_tier: 11,
    ship_type: "Battleship",
    ship_icon: "",
    hidden_profile: false,
    last_battle_time: 0,
    last_battle_days: 1,
    account_battles: 2000,
    account_wr: 55,
    account_pr: 1600,
    weighted_wr: 54.5,
    ship_battles: 50,
    ship_wr: 58,
    ship_avg_damage: 130000,
    ship_pr: 1700,
    predicted_rating: 7.4,
    predicted_tier: "very_good",
    predicted_color: "#2b7a0b",
    predicted_confidence: "high",
    predicted_breakdown: {},
    post_status: "pending",
    actual_battles_delta: 0,
    actual_damage: null,
    actual_frags: null,
    actual_xp: null,
    actual_spotting: null,
    actual_potential: null,
    actual_planes: null,
    actual_survived: null,
    actual_win: null,
    actual_pr: null,
    actual_rating: null,
    actual_tier: null,
    actual_color: null,
    rating_delta: null,
    performance_tag: null,
    highlight_tags: [],
    ...overrides,
  };
}

describe("radarMath", () => {
  it("formats tier XI as star and unknown as ??", () => {
    expect(formatTier(11)).toBe("★");
    expect(formatTier(10)).toBe("X");
    expect(formatTier(0)).toBe("??");
  });

  it("sorts by class -> tier -> weighted WR descending", () => {
    const sorted = sortTeamPlayers(
      [
        makePlayer({ nickname: "DD", ship_type: "Destroyer", ship_tier: 10, weighted_wr: 60 }),
        makePlayer({ nickname: "BB_low", ship_type: "Battleship", ship_tier: 11, weighted_wr: 48 }),
        makePlayer({ nickname: "BB_high", ship_type: "Battleship", ship_tier: 11, weighted_wr: 57 }),
      ],
      "class_tier_wr"
    );
    expect(sorted.map((p) => p.nickname)).toEqual(["BB_high", "BB_low", "DD"]);
  });

  it("excludes hidden profiles from comparison line and KDE curves", () => {
    const players = [
      makePlayer({ team: "friendly", weighted_wr: 55, predicted_rating: 7.5 }),
      makePlayer({ team: "friendly", hidden_profile: true, weighted_wr: null, predicted_rating: null }),
      makePlayer({ team: "enemy", weighted_wr: 46, predicted_rating: 3.4 }),
    ];
    const line = buildSortedComparisonSeries(players, "wr");
    expect(line).toHaveLength(1);
    expect(line[0]).toEqual({ index: 1, friendly: 55, enemy: 46 });

    const kde = buildKdeSeries(players, "rating");
    expect(kde.length).toBeGreaterThan(10);
    expect(kde.some((pt) => pt.friendly > 0)).toBe(true);
    expect(kde.some((pt) => pt.enemy > 0)).toBe(true);
  });
});
