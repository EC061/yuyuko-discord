import { describe, expect, it } from "vitest";
import type { RadarPlayer } from "../types";
import { computeMatchTags, tagsFor } from "./postgameTags";
import { composeComment, ratingBucket } from "./postgameComments";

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

const exact = (o: Partial<RadarPlayer>) =>
  makePlayer({ post_status: "exact", actual_survived: true, actual_planes: 0, ...o });

const roster = (): RadarPlayer[] => [
  exact({ nickname: "Carry", is_self: true, actual_rating: 8.2, predicted_rating: 4.0, actual_damage: 190000, actual_frags: 3, actual_spotting: 45000, actual_potential: 1_400_000, performance_tag: "overperformer", rating_delta: 4.2 }),
  exact({ nickname: "Scout", ship_type: "Destroyer", actual_rating: 6.0, actual_damage: 80000, actual_frags: 1, actual_spotting: 62000, actual_potential: 300000 }),
  exact({ nickname: "Potato", actual_rating: 2.1, predicted_rating: 7.0, actual_damage: 12000, actual_frags: 0, actual_spotting: 0, actual_potential: 200000, actual_survived: false, performance_tag: "underperformer", rating_delta: -4.9 }),
  exact({ nickname: "Mid", actual_rating: 5.0, actual_damage: 70000, actual_frags: 1, actual_spotting: 9000, actual_potential: 500000 }),
  exact({ team: "enemy", nickname: "EnemyBest", actual_rating: 6.8, actual_damage: 120000, actual_frags: 2, actual_spotting: 20000, actual_potential: 900000 }),
  exact({ team: "enemy", nickname: "EnemyB", actual_rating: 3.1, actual_damage: 40000, actual_frags: 0, actual_spotting: 1000, actual_potential: 200000 }),
  makePlayer({ nickname: "Hidden", hidden_profile: true, post_status: "hidden" }),
];

describe("ranked comments", () => {
  const carry = exact({ nickname: "Solo", is_self: true, actual_rating: 9, actual_damage: 200_000, actual_frags: 3 });
  const tags = computeMatchTags([carry], "win");
  const texts = (outcome: string, ranked: boolean) =>
    Array.from({ length: 400 }, (_, i) => (["zh", "en"] as const).map((l) => composeComment(carry, tagsFor(tags, carry), outcome, `m${i}`, l, ranked).text)).flat();

  it("never mention random battles or teams of twelve", () => {
    const wrong = /\dv\d\d|\d-player|divmate|排位|十一|十二|二十四|随机战|野队|eleven|twelve|twenty-four|randoms|random battle/i;
    for (const outcome of ["win", "loss", "draw"]) {
      expect(texts(outcome, true).filter((t) => wrong.test(t))).toEqual([]);
    }
    expect(texts("win", false).some((t) => wrong.test(t))).toBe(true);
  });
});

describe("computeMatchTags", () => {
  it("expects less spotting in ranked before calling a player a passenger", () => {
    const players = Array.from({ length: 7 }, (_, i) =>
      exact({ nickname: `P${i}`, actual_rating: i === 6 ? 3 : 6, actual_damage: i === 6 ? 15_000 : 80_000, actual_frags: i === 6 ? 0 : 1,
        actual_base_xp: 1500 - i * 200, actual_spotting: 20_000 }));
    const negative = (ranked: boolean) =>
      tagsFor(computeMatchTags(players, "win", ranked), players[6]).some((t) => t.id === "passenger");
    expect([negative(false), negative(true)]).toEqual([true, false]);
  });

  it("asks for a top-two place in ranked, top three in random battles", () => {
    const team = (size: number) =>
      Array.from({ length: size }, (_, i) =>
        exact({ account_id: i + 1, nickname: `P${i}`, actual_rating: 6, actual_damage: 100_000 - i * 5_000, actual_spotting: 60_000 - i * 3_000, actual_frags: 1 }));
    const allRounders = (players: RadarPlayer[], ranked = false) => {
      const tags = computeMatchTags(players, "win", ranked);
      return players.filter((p) => tagsFor(tags, p).some((t) => t.id === "all_rounder")).map((p) => p.nickname);
    };
    expect(allRounders(team(7), true)).toEqual(["P0", "P1"]);
    expect(allRounders(team(12))).toEqual(["P0", "P1", "P2"]);
  });

  it("assigns MVP to the winning side and SVP to the losing side", () => {
    const players = roster();
    const tags = computeMatchTags(players, "win");
    const ids = (n: string) => tagsFor(tags, players.find((p) => p.nickname === n)!).map((t) => t.id);
    expect(ids("Carry")).toContain("mvp");
    expect(ids("Carry")).toContain("damage_king");
    expect(ids("Carry")).toContain("reaper");
    expect(ids("Carry")).toContain("dark_horse");
    expect(ids("Carry")).toContain("tank");
    expect(ids("EnemyBest")).toContain("svp");
    expect(ids("Scout")).toContain("scout_pro");
    expect(ids("Potato")).toEqual(expect.arrayContaining(["upset", "passenger"]));
    expect(ids("Hidden")).toEqual([]);
  });

  it("flips MVP/SVP on a loss and orders tags by weight", () => {
    const players = roster();
    const tags = computeMatchTags(players, "loss");
    const carry = tagsFor(tags, players[0]);
    expect(carry[0].id).toBe("svp");
    expect(tagsFor(tags, players[4]).map((t) => t.id)).toContain("mvp");
  });

  it("ignores diluted/pending rows", () => {
    const players = [makePlayer({ post_status: "diluted", actual_rating: 9, actual_damage: 500000 })];
    expect(computeMatchTags(players, "win").size).toBe(0);
  });
});

describe("composeComment", () => {
  it("is deterministic per match + player and fills placeholders", () => {
    const players = roster();
    const tags = computeMatchTags(players, "win");
    const a = composeComment(players[0], tagsFor(tags, players[0]), "win", "m1", "zh");
    const b = composeComment(players[0], tagsFor(tags, players[0]), "win", "m1", "zh");
    expect(a).toEqual(b);
    expect(a.tone).toBe("positive");
    expect(a.text.length).toBeGreaterThan(0);
    expect(a.text).not.toMatch(/\{(ship|dmg|frags|spot)\}/);
    const en = composeComment(players[2], tagsFor(tags, players[2]), "win", "m1", "en");
    expect(en.tone).toBe("negative");
    expect(en.text).not.toMatch(/\{(ship|dmg|frags|spot)\}/);
  });

  it("varies across matches", () => {
    const players = roster();
    const tags = computeMatchTags(players, "win");
    const texts = new Set(
      Array.from({ length: 20 }, (_, i) => composeComment(players[0], tagsFor(tags, players[0]), "win", `m${i}`, "zh").text)
    );
    expect(texts.size).toBeGreaterThan(10);
  });

  it("uses neutral pending / hidden copy", () => {
    expect(composeComment(makePlayer({}), [], "win", "m", "zh").tone).toBe("neutral");
    expect(composeComment(makePlayer({ hidden_profile: true, post_status: "hidden" }), [], "win", "m", "en").tone).toBe("neutral");
  });

  it("buckets ratings", () => {
    expect(ratingBucket(8)).toBe("carry");
    expect(ratingBucket(6.5)).toBe("good");
    expect(ratingBucket(5)).toBe("average");
    expect(ratingBucket(3.2)).toBe("poor");
    expect(ratingBucket(1)).toBe("bad");
  });
});

describe("replay-sourced badges", () => {
  const rp = (o: Partial<RadarPlayer>) =>
    exact({
      post_source: "replay",
      actual_rating: 5,
      actual_damage: 50000,
      actual_frags: 0,
      actual_life_time_sec: 771,
      actual_ribbons: {},
      actual_damage_breakdown: { ap: 50000 },
      actual_shots_main: 50,
      actual_hits_main: 15,
      actual_damage_received: 20000,
      ...o,
    });

  it("awards ribbon, damage-type and accuracy leaders", () => {
    const players = [
      rp({ nickname: "Cit", actual_ribbons: { citadel: 4, burn: 1 } }),
      rp({ nickname: "Fire", actual_ribbons: { burn: 7, base_capture: 2, base_capture_assist: 1 } }),
      rp({ nickname: "Torp", actual_damage_breakdown: { torpedo: 60000, he: 5000 }, actual_ribbons: { flood: 3 } }),
      rp({ nickname: "Sec", actual_damage_breakdown: { ap: 30000, secondary: 25000 } }),
      rp({ nickname: "Aim", actual_shots_main: 100, actual_hits_main: 60 }),
      rp({ nickname: "Wall", actual_damage_received: 150000, actual_survived: true }),
      rp({ team: "enemy", nickname: "Early", actual_survived: false, actual_life_time_sec: 95 }),
      rp({ team: "enemy", nickname: "Zero", actual_damage: 0, actual_damage_breakdown: {}, actual_shots_main: 0 }),
    ];
    const tags = computeMatchTags(players, "win");
    const ids = (name: string) => tagsFor(tags, players.find((p) => p.nickname === name)!).map((t) => t.id);
    expect(ids("Cit")).toContain("citadel_king");
    expect(ids("Fire")).toContain("arsonist");
    expect(ids("Fire")).toContain("cap_king");
    expect(ids("Torp")).toContain("torpedo_ace");
    expect(ids("Torp")).toContain("flood_lord");
    expect(ids("Sec")).toContain("brawler");
    expect(ids("Aim")).toContain("sharpshooter");
    expect(ids("Wall")).toContain("iron_wall");
    expect(ids("Early")).toContain("speedrun");
    expect(ids("Zero")).toContain("pacifist");
  });

  it("never awards replay badges to WG-API rows", () => {
    const players = [exact({ nickname: "Api", actual_rating: 6, actual_damage: 0, actual_ribbons: { citadel: 9 } })];
    const ids = tagsFor(computeMatchTags(players, "win"), players[0]).map((t) => t.id);
    expect(ids).not.toContain("citadel_king");
    expect(ids).not.toContain("pacifist");
  });

  it("hidden players with replay data get a real review", () => {
    const p = rp({ nickname: "Ghost", hidden_profile: true, predicted_rating: null, actual_rating: 7.8 });
    const c = composeComment(p, [], "win", "m1", "zh");
    expect(c.tone).not.toBe("neutral");
  });

  it("never slaps passenger/sacrifice on high-utility DDs and awards v2 impact tags", () => {
    const players = [
      rp({
        nickname: "UtilityDD",
        ship_type: "Destroyer",
        actual_rating: 8.1,
        actual_damage: 22000,
        actual_frags: 0,
        actual_spotting: 115000,
        actual_xp: 2350,
        actual_base_xp: 2350,
        actual_capture_points: 120,
        actual_dropped_capture_points: 45,
        actual_survived: false,
        actual_ribbons: { base_capture: 2, base_defense: 5 },
      }),
      rp({
        nickname: "VipKiller",
        ship_type: "Cruiser",
        actual_rating: 8.4,
        actual_damage: 78000,
        actual_frags: 3,
        actual_xp: 2480,
        actual_base_xp: 2480,
        actual_classic_pr: 1350,
        actual_impact_pr: 2050,
      }),
      rp({
        nickname: "BacklineBB",
        ship_type: "Battleship",
        actual_rating: 6.2,
        actual_damage: 145000,
        actual_frags: 1,
        actual_xp: 1620,
        actual_base_xp: 1620,
      }),
      rp({
        nickname: "TruePotato",
        ship_type: "Battleship",
        actual_rating: 2.3,
        actual_damage: 15000,
        actual_frags: 0,
        actual_spotting: 2000,
        actual_xp: 420,
        actual_base_xp: 420,
        actual_survived: false,
      }),
    ];
    const tags = computeMatchTags(players, "win");
    const ids = (name: string) => tagsFor(tags, players.find((p) => p.nickname === name)!).map((t) => t.id);

    // UtilityDD had low damage & 0 kills & died, but high rating/spotting/caps/BXP -> NO passenger or sacrifice!
    expect(ids("UtilityDD")).not.toContain("passenger");
    expect(ids("UtilityDD")).not.toContain("sacrifice");
    expect(ids("UtilityDD")).toContain("unsung_carry");
    expect(ids("UtilityDD")).toContain("zone_warden");

    // VipKiller topped Base XP and had large Impact PR jump on high-value frags
    expect(ids("VipKiller")).toContain("xp_ace");
    expect(ids("VipKiller")).toContain("high_value_hunter");

    // TruePotato with low rating AND low utility still gets passenger
    expect(ids("TruePotato")).toContain("passenger");

    // High-impact carry never gets negative ship-class jab unless they earned a negative tag, and {bxp} fills cleanly
    const negativeDdPhrases = new Set(
      // Check across 40 seeds that composeComment stays purely positive and replaces {bxp}
      Array.from({ length: 40 }, (_, i) =>
        composeComment(players[0], tagsFor(tags, players[0]), "win", `seed-${i}`, "en")
      )
    );
    for (const c of negativeDdPhrases) {
      expect(c.tone).toBe("positive");
      expect(c.text).not.toMatch(/\{bxp\}/);
    }
  });
});
