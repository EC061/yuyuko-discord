import { describe, expect, it } from "vitest";
import type { LiveMatch, RadarPlayer } from "../types";
import { isRanked, keptStar, modeLabel } from "./matchMode";

const row = (xp: number | null, over: Partial<RadarPlayer> = {}) =>
  ({ team: "friendly", is_self: false, post_status: "exact", actual_base_xp: xp, ...over }) as RadarPlayer;
const lost = (players: RadarPlayer[], over: Partial<LiveMatch> = {}) =>
  ({ match_group: "ranked", outcome: "loss", players, ...over }) as LiveMatch;

describe("battle types", () => {
  it("names the game's groups", () => {
    expect([isRanked("ranked"), isRanked("rank_solo"), isRanked("pvp"), isRanked(undefined)]).toEqual([true, true, false, false]);
    expect([modeLabel("ranked", "zh"), modeLabel("pvp_div2", "en"), modeLabel("clan", "zh")]).toEqual(["排位战", "Random", "军团战"]);
    expect([modeLabel("new_mode", "en"), modeLabel("", "zh")]).toEqual(["new_mode", "-"]);
  });

  it("keeps the star only for the single best base XP of a lost ranked battle", () => {
    const me = row(1500, { is_self: true });
    expect(keptStar(lost([me, row(1200)]), me)).toBe(true);
    expect(keptStar(lost([me, row(1500)]), me)).toBe(false);
    expect(keptStar(lost([me, row(null)]), me)).toBe(false);
    expect(keptStar(lost([me, row(900, { post_status: "unresolved" })]), me)).toBe(false);
    expect(keptStar(lost([me, row(2000, { team: "enemy" }), row(1)]), me)).toBe(true);
    expect(keptStar(lost([me, row(1200)], { outcome: "win" }), me)).toBe(false);
    expect(keptStar(lost([me, row(1200)], { match_group: "pvp" }), me)).toBe(false);
    expect(keptStar(lost([]), null)).toBe(false);
  });
});
