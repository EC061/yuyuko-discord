import { describe, expect, it } from "vitest";
import {
  buildKdeSeries,
  buildSortedComparisonSeries,
  computeRosterMetrics,
  damageRatioColor,
  formatCompactBattles,
  formatCompactNumber,
  formatTier,
  nonNegativePrOrNull,
  positivePrOrNull,
  prColor,
  ratingTierColor,
  resolveImpactRating,
  shipStatState,
  showsPrediction,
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

  it("compacts >=10k battle counts while preserving smaller counts", () => {
    expect(formatCompactBattles(null)).toBe("-");
    expect(formatCompactBattles(0)).toBe("0");
    expect(formatCompactBattles(6788)).toBe("6788");
    expect(formatCompactBattles(15533)).toBe("15.5k");
    expect(formatCompactBattles(27906)).toBe("27.9k");
  });

  it("scales roster metrics dynamically without overflowing row height across screen sizes", () => {
    const compact720 = computeRosterMetrics(312, 465, 12);
    const default860 = computeRosterMetrics(420, 605, 12);
    const full1080 = computeRosterMetrics(658, 775, 12);
    const ultrawide1440 = computeRosterMetrics(900, 1135, 12);

    for (const m of [compact720, default860, full1080, ultrawide1440]) {
      expect(m.badgeH).toBeLessThan(m.rowHeight);
      expect(m.nameFs + m.shipFs).toBeLessThan(m.rowHeight);
    }

    expect(compact720.nameFs).toBeLessThan(default860.nameFs);
    expect(default860.nameFs).toBeLessThan(full1080.nameFs);
    expect(full1080.badgeH).toBeLessThanOrEqual(48);
    expect(ultrawide1440.nameFs).toBeLessThanOrEqual(15.5);
  });
});

describe("formatCompactNumber", () => {
  it("switches units automatically", () => {
    expect(formatCompactNumber(null)).toBe("-");
    expect(formatCompactNumber(0)).toBe("0");
    expect(formatCompactNumber(950)).toBe("950");
    expect(formatCompactNumber(45_492)).toBe("45.5k");
    expect(formatCompactNumber(190_054)).toBe("190k");
    expect(formatCompactNumber(999_999)).toBe("1M");
    expect(formatCompactNumber(1_408_000)).toBe("1.41M");
    expect(formatCompactNumber(2_256_000)).toBe("2.26M");
    expect(formatCompactNumber(12_300_000)).toBe("12.3M");
  });
});

describe("prColor / showsPrediction", () => {
  it("uses the WoWS Numbers PR scale", () => {
    expect(prColor(null)).toBe("#64748b");
    expect(prColor(0)).toBe("#64748b");
    expect(prColor(500)).toBe("#dc2626");
    expect(prColor(1100)).toBe("#d48b00");
    expect(prColor(1740)).toBe("#2b7a0b");
    expect(prColor(2000)).toBe("#00a699");
    expect(prColor(3000)).toBe("#8b0dc5");
  });

  it("never shows a prediction for hidden or unresolved players", () => {
    expect(showsPrediction({ hidden_profile: false, post_status: "exact", predicted_rating: 6 })).toBe(true);
    expect(showsPrediction({ hidden_profile: true, post_status: "hidden", predicted_rating: 6 })).toBe(false);
    expect(showsPrediction({ hidden_profile: false, post_status: "hidden", predicted_rating: 6 })).toBe(false);
    expect(showsPrediction({ hidden_profile: false, post_status: "unresolved", predicted_rating: 6 })).toBe(false);
    expect(showsPrediction({ hidden_profile: false, post_status: "pending", predicted_rating: null })).toBe(false);
  });
});

describe("shipStatState", () => {
  it("distinguishes hidden, bot, retrying, unavailable, loading, first_battle, and ready", () => {
    expect(shipStatState({ hidden_profile: true, is_bot: false, ship_battles: null, stats_status: "retrying" })).toBe("hidden");
    expect(shipStatState({ hidden_profile: false, is_bot: true, ship_battles: null, stats_status: null })).toBe("bot");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: null, stats_status: "retrying" })).toBe("retrying");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 0, stats_status: "retrying" })).toBe("retrying");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: null, stats_status: "unavailable" })).toBe("unavailable");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 0, stats_status: "unavailable" })).toBe("unavailable");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: null, stats_status: null })).toBe("loading");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: null })).toBe("loading");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 0, stats_status: "ok" })).toBe("first_battle");
    // Older servers that do not send stats_status still show first_battle when ship_battles === 0
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 0 })).toBe("first_battle");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 12, stats_status: "ok" })).toBe("ready");
    expect(shipStatState({ hidden_profile: false, is_bot: false, ship_battles: 12 })).toBe("ready");
  });
});

describe("damageRatioColor", () => {
  it("colours average damage relative to the ship's expected damage on the PR scale", () => {
    expect(damageRatioColor(87_100, 60_000)).toBe("#00a699"); // 1.45x → great
    expect(damageRatioColor(74_300, 70_000)).toBe("#d48b00"); // 1.06x → average
    expect(damageRatioColor(130_000, 60_000)).toBe("#8b0dc5"); // 2.17x → super unicum
    expect(damageRatioColor(40_000, 60_000)).toBe("#dc2626"); // 0.67x → bad
  });
  it("returns null without a usable expected value or damage", () => {
    expect(damageRatioColor(80_000, undefined)).toBeNull();
    expect(damageRatioColor(80_000, 0)).toBeNull();
    expect(damageRatioColor(null, 60_000)).toBeNull();
    expect(damageRatioColor(80_000, "x")).toBeNull();
  });
});

describe("resolveImpactRating / ratingTierColor / PR normalizers", () => {
  it("prefers explicit backend rating and falls back to PR-only anchors matching backend pr_to_rating", () => {
    expect(resolveImpactRating(8.9, 3170)).toBe(8.9);
    expect(resolveImpactRating(0, 2000)).toBe(0);
    expect(resolveImpactRating(12, 2000)).toBe(10);
    expect(resolveImpactRating(null, 1100)).toBe(5.0);
    expect(resolveImpactRating(undefined, 1550)).toBe(7.0);
    expect(resolveImpactRating(null, 2450)).toBe(9.6);
    expect(resolveImpactRating(null, 0)).toBeNull();
    expect(resolveImpactRating(null, null)).toBeNull();
  });

  it("maps ratingTierColor across every server RATING_TIERS cutoff and ignores grey placeholders for fallbacks", () => {
    expect(ratingTierColor(9.5)).toBe("#8b0dc5");
    expect(ratingTierColor(9.49)).toBe("#b832e6");
    expect(ratingTierColor(8.5)).toBe("#b832e6");
    expect(ratingTierColor(8.49)).toBe("#00a699");
    expect(ratingTierColor(7.5)).toBe("#00a699");
    expect(ratingTierColor(7.49)).toBe("#2b7a0b");
    expect(ratingTierColor(6.5)).toBe("#2b7a0b");
    expect(ratingTierColor(6.49)).toBe("#42a800");
    expect(ratingTierColor(5.5)).toBe("#42a800");
    expect(ratingTierColor(5.49)).toBe("#d48b00");
    expect(ratingTierColor(4.5)).toBe("#d48b00");
    expect(ratingTierColor(4.49)).toBe("#ea580c");
    expect(ratingTierColor(3.0)).toBe("#ea580c");
    expect(ratingTierColor(2.99)).toBe("#dc2626");
    expect(ratingTierColor(null)).toBe("#64748b");
    expect(ratingTierColor(Number.NaN)).toBe("#64748b");
    // Grey server placeholder for missing rating must NOT override a fallback score's tier color
    expect(ratingTierColor(8.0, "#64748b", false)).toBe("#00a699");
    // Authoritative backend color IS honored when backend rating is finite
    expect(ratingTierColor(8.0, "#123456", true)).toBe("#123456");
  });

  it("normalizes positive PR and non-negative Impact PR (preserving 0)", () => {
    expect(positivePrOrNull(1749.6)).toBe(1750);
    expect(positivePrOrNull(0)).toBeNull();
    expect(positivePrOrNull(-5)).toBeNull();
    expect(nonNegativePrOrNull(0)).toBe(0);
    expect(nonNegativePrOrNull(2317.2)).toBe(2317);
    expect(nonNegativePrOrNull(-1)).toBeNull();
  });
});
