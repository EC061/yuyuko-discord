import { describe, expect, it } from "vitest";
import type { RadarPlayer } from "../types";
import {
  BOARD_BREAKPOINTS,
  HISTORY_RAIL_MIN_WIDTH,
  SIDE_BY_SIDE_MIN_WIDTH,
  areAllRowsExpanded,
  coverageExceptions,
  damageBreakdownTitle,
  formatFragsLabel,
  formatSurvivalCell,
  maxTagsForDensity,
  playerRowKey,
  resolveBoardDensity,
  shouldShowHistoryRail,
  shouldSideBySide,
  sliceVisibleTags,
  toggleAllKeysInSet,
  toggleKeyInSet,
} from "./postgameLayout";

function makePlayer(overrides: Partial<RadarPlayer> = {}): RadarPlayer {
  return {
    team: "friendly",
    relation: 1,
    is_self: false,
    is_bot: false,
    is_guildmate: false,
    account_id: 1,
    nickname: "Player1",
    clan_tag: "",
    ship_id: 1,
    ship_name_zh: "大和",
    ship_name_en: "Yamato",
    ship_tier: 10,
    ship_type: "Battleship",
    ship_icon: "",
    hidden_profile: false,
    last_battle_time: 0,
    last_battle_days: 1,
    account_battles: 1000,
    account_wr: 52,
    account_pr: 1400,
    weighted_wr: 52,
    ship_battles: 40,
    ship_wr: 55,
    ship_avg_damage: 110000,
    ship_pr: 1500,
    predicted_rating: 6.5,
    predicted_tier: "good",
    predicted_color: "#2b7a0b",
    predicted_confidence: "high",
    predicted_breakdown: {},
    post_status: "exact",
    actual_battles_delta: 1,
    actual_damage: 145806,
    actual_frags: 3,
    actual_xp: 2100,
    actual_spotting: 35000,
    actual_potential: 1_200_000,
    actual_planes: 4,
    actual_survived: true,
    actual_win: true,
    actual_pr: 1850,
    actual_rating: 8.1,
    actual_tier: "great",
    actual_color: "#059669",
    rating_delta: 1.6,
    performance_tag: "overperformer",
    highlight_tags: [],
    ...overrides,
  };
}

describe("resolveBoardDensity & container thresholds", () => {
  it("switches replay board density at replay breakpoints", () => {
    const { wide, medium } = BOARD_BREAKPOINTS.replay;
    expect(resolveBoardDensity(wide, true)).toBe("wide");
    expect(resolveBoardDensity(wide + 50, true)).toBe("wide");
    expect(resolveBoardDensity(wide - 1, true)).toBe("medium");
    expect(resolveBoardDensity(medium, true)).toBe("medium");
    expect(resolveBoardDensity(medium - 1, true)).toBe("narrow");
    expect(resolveBoardDensity(360, true)).toBe("narrow");
  });

  it("switches non-replay board density at standard breakpoints", () => {
    const { wide, medium } = BOARD_BREAKPOINTS.standard;
    expect(resolveBoardDensity(wide, false)).toBe("wide");
    expect(resolveBoardDensity(wide - 1, false)).toBe("medium");
    expect(resolveBoardDensity(medium, false)).toBe("medium");
    expect(resolveBoardDensity(medium - 1, false)).toBe("narrow");
  });

  it("only places boards side-by-side when both fit at full replay density", () => {
    expect(shouldSideBySide(SIDE_BY_SIDE_MIN_WIDTH - 1)).toBe(false);
    expect(shouldSideBySide(SIDE_BY_SIDE_MIN_WIDTH)).toBe(true);
    // Subtract 14px gap (gap-3.5) and split across two columns.
    const perBoardAtThreshold = (SIDE_BY_SIDE_MIN_WIDTH - 14) / 2;
    expect(resolveBoardDensity(perBoardAtThreshold, true)).toBe("wide");
  });

  it("collapses the history rail below its threshold", () => {
    expect(shouldShowHistoryRail(HISTORY_RAIL_MIN_WIDTH - 1)).toBe(false);
    expect(shouldShowHistoryRail(HISTORY_RAIL_MIN_WIDTH)).toBe(true);
  });
});

describe("sliceVisibleTags", () => {
  const tags = ["mvp", "damage_king", "reaper", "tank", "survivor"];

  it("caps tags at 2 across all densities", () => {
    expect(maxTagsForDensity("wide")).toBe(2);
    expect(maxTagsForDensity("medium")).toBe(2);
    expect(maxTagsForDensity("narrow")).toBe(2);

    expect(sliceVisibleTags(tags, "wide", false)).toEqual({
      visible: ["mvp", "damage_king"],
      hiddenCount: 3,
      canExpand: true,
      canCollapse: false,
    });

    expect(sliceVisibleTags(tags, "medium", false)).toEqual({
      visible: ["mvp", "damage_king"],
      hiddenCount: 3,
      canExpand: true,
      canCollapse: false,
    });

    expect(sliceVisibleTags(tags, "narrow", false)).toEqual({
      visible: ["mvp", "damage_king"],
      hiddenCount: 3,
      canExpand: true,
      canCollapse: false,
    });
  });

  it("returns all tags and allows collapsing when expanded", () => {
    expect(sliceVisibleTags(tags, "medium", true)).toEqual({
      visible: tags,
      hiddenCount: 0,
      canExpand: false,
      canCollapse: true,
    });
  });

  it("does not show expand or collapse controls when tag count is within limit", () => {
    expect(sliceVisibleTags(["mvp", "reaper"], "narrow", false)).toEqual({
      visible: ["mvp", "reaper"],
      hiddenCount: 0,
      canExpand: false,
      canCollapse: false,
    });
    expect(sliceVisibleTags(["mvp", "reaper"], "narrow", true)).toEqual({
      visible: ["mvp", "reaper"],
      hiddenCount: 0,
      canExpand: false,
      canCollapse: false,
    });
    expect(sliceVisibleTags([], "medium", false)).toEqual({
      visible: [],
      hiddenCount: 0,
      canExpand: false,
      canCollapse: false,
    });
  });
});

describe("row expansion set helpers", () => {
  const keys = [
    playerRowKey({ team: "friendly", nickname: "A" }, 0),
    playerRowKey({ team: "friendly", nickname: "B" }, 1),
  ];

  it("toggles individual rows without mutating the input set", () => {
    const empty = new Set<string>();
    const one = toggleKeyInSet(empty, keys[0]);
    expect(empty.size).toBe(0);
    expect(one.has(keys[0])).toBe(true);
    expect(areAllRowsExpanded(keys, one)).toBe(false);

    const both = toggleKeyInSet(one, keys[1]);
    expect(areAllRowsExpanded(keys, both)).toBe(true);

    const backToOne = toggleKeyInSet(both, keys[0]);
    expect(backToOne.has(keys[0])).toBe(false);
    expect(backToOne.has(keys[1])).toBe(true);
  });

  it("expands all when none or some are open, and collapses all when every row is open", () => {
    expect(areAllRowsExpanded([], new Set())).toBe(false);

    const expandedAll = toggleAllKeysInSet(keys, new Set([keys[0]]));
    expect(areAllRowsExpanded(keys, expandedAll)).toBe(true);

    const collapsedAll = toggleAllKeysInSet(keys, expandedAll);
    expect(collapsedAll.size).toBe(0);
  });
});

describe("cell formatting helpers", () => {
  it("formats frags in zh and en", () => {
    expect(formatFragsLabel(null, true)).toBe("-");
    expect(formatFragsLabel(0, true)).toBe("0 杀");
    expect(formatFragsLabel(3, true)).toBe("3 杀");
    expect(formatFragsLabel(0, false)).toBe("0 kills");
    expect(formatFragsLabel(1, false)).toBe("1 kill");
    expect(formatFragsLabel(3, false)).toBe("3 kills");
  });

  it("builds replay damage breakdown tooltip only for replay-sourced rows", () => {
    const wgPlayer = makePlayer({ post_source: "wg_api", actual_damage_breakdown: { ap: 50000 } });
    expect(damageBreakdownTitle(wgPlayer, true)).toBeUndefined();

    const replayPlayer = makePlayer({
      post_source: "replay",
      actual_damage_breakdown: { ap: 85000, fire: 24500 },
    });
    expect(damageBreakdownTitle(replayPlayer, true)).toBe("穿甲 85,000 · 火灾 24,500");
    expect(damageBreakdownTitle(replayPlayer, false)).toBe("AP 85,000 · Fire 24,500");
  });

  it("formats replay survival status in compact and verbose forms", () => {
    const wgPlayer = makePlayer({ post_source: "wg_api" });
    expect(formatSurvivalCell(wgPlayer, true)).toBe("-");

    const survived = makePlayer({ post_source: "replay", actual_survived: true });
    expect(formatSurvivalCell(survived, true)).toBe("✓");
    expect(formatSurvivalCell(survived, true, true)).toBe("✓ 存活");
    expect(formatSurvivalCell(survived, false, true)).toBe("✓ Survived");

    const sunk = makePlayer({ post_source: "replay", actual_survived: false, actual_life_time_sec: 485 });
    expect(formatSurvivalCell(sunk, true)).toBe("8:05");
    expect(formatSurvivalCell(sunk, false, true)).toBe("8:05");
  });
});

describe("coverageExceptions", () => {
  it("returns empty array for a 24/24 exact match and only non-zero exceptions otherwise", () => {
    expect(
      coverageExceptions(
        {
          total_humans: 24,
          exact_count: 24,
          diluted_count: 0,
          hidden_count: 0,
          pending_count: 0,
          unresolved_count: 0,
          unsupported_mode: false,
          coverage_pct: 100,
        },
        true
      )
    ).toEqual([]);

    expect(
      coverageExceptions(
        {
          total_humans: 24,
          exact_count: 20,
          diluted_count: 1,
          hidden_count: 2,
          pending_count: 1,
          unresolved_count: 0,
          unsupported_mode: false,
          coverage_pct: 83,
        },
        true
      )
    ).toEqual([
      { key: "diluted", label: "多局稀释", n: 1 },
      { key: "pending", label: "等待", n: 1 },
      { key: "hidden", label: "隐藏", n: 2 },
    ]);
  });
});
