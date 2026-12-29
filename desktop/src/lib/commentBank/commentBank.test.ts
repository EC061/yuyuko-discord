import { describe, expect, it } from "vitest";
import { CLOSERS, HIDDEN_LINES, OPENERS, PENDING_LINES, SHIP_LINES, TAG_LINES, MIN_VARIANTS, type Line, type TagId } from ".";
import { NOT_RANKED } from "../postgameComments";

const ALL_TAGS: TagId[] = [
  "mvp", "svp", "damage_king", "scout_pro", "reaper", "tank", "sky_shield", "dark_horse",
  "overperformer", "all_rounder", "survivor", "upset", "underperformer", "passenger", "sacrifice",
  "citadel_king", "arsonist", "flood_lord", "torpedo_ace", "sharpshooter", "brawler", "cap_king", "iron_wall",
  "speedrun", "pacifist", "xp_ace", "unsung_carry", "zone_warden", "high_value_hunter",
];

const groups: Array<[string, Line[] | undefined]> = [
  ...Object.entries(OPENERS).flatMap(([o, byBucket]) =>
    Object.entries(byBucket).map(([b, lines]) => [`OPENERS.${o}.${b}`, lines] as [string, Line[]])
  ),
  ...ALL_TAGS.map((t) => [`TAG_LINES.${t}`, TAG_LINES[t]] as [string, Line[] | undefined]),
  ...Object.entries(SHIP_LINES).flatMap(([c, byTone]) =>
    Object.entries(byTone).map(([t, lines]) => [`SHIP_LINES.${c}.${t}`, lines] as [string, Line[]])
  ),
  ["CLOSERS.positive", CLOSERS.positive],
  ["CLOSERS.negative", CLOSERS.negative],
  ["PENDING_LINES", PENDING_LINES],
  ["HIDDEN_LINES", HIDDEN_LINES],
];

const PLACEHOLDER = /\{(\w+)\}/g;
const ALLOWED = new Set(["ship", "dmg", "frags", "spot", "bxp"]);

describe.each(groups)("%s", (_name, lines) => {
  it("keeps enough lines for ranked battles", () => {
    expect(lines!.filter((l) => !NOT_RANKED.test(l.zh) && !NOT_RANKED.test(l.en)).length).toBeGreaterThanOrEqual(8);
  });

  it(`has at least ${MIN_VARIANTS} unique, well-formed variants`, () => {
    expect(lines).toBeDefined();
    const arr = lines!;
    expect(arr.length).toBeGreaterThanOrEqual(MIN_VARIANTS);
    for (const l of arr) {
      expect(l.zh.trim().length).toBeGreaterThan(0);
      expect(l.en.trim().length).toBeGreaterThan(0);
      for (const s of [l.zh, l.en]) {
        for (const m of s.matchAll(PLACEHOLDER)) expect(ALLOWED.has(m[1])).toBe(true);
      }
    }
    // One sentence per line: no sentence break before the final punctuation.
    for (const l of arr) {
      expect(l.zh.trim().replace(/[。！？!?~…]+$/u, ""), l.zh).not.toMatch(/[。！？!?]/u);
      expect(l.en.trim().replace(/[.!?~…]+$/u, ""), l.en).not.toMatch(/[.!?]\s+\S/u);
    }
    expect(new Set(arr.map((l) => l.zh)).size).toBe(arr.length);
    expect(new Set(arr.map((l) => l.en)).size).toBe(arr.length);
  });
});
