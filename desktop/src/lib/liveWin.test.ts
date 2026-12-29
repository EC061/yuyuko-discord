import { describe, expect, it } from "vitest";
import type { LiveMatch, RadarPlayer } from "../types";
import type { LiveBattle, LiveShip } from "../types/live";
import { battleCurve, clockText, damageGoal, eventText, liveEvents, liveView, rateShips, winChance } from "./liveWin";

const ship = (name: string, relation: number, over: Partial<LiveShip> = {}): LiveShip => ({
  name, ship_id: 1, relation, alive: true, hp: 50_000, max_hp: 50_000, died_at: null, killed_by: null, division: null, ...over,
});
const battle = (clock = 200, change: Record<string, Partial<LiveShip>> = {}, dealt = 0): LiveBattle => ({
  clock,
  own: { dealt, spotted: 0, potential: 0 },
  players: ["me", "a1", "a2", "a3", "e1", "e2", "e3", "e4"].map((n) =>
    ship(n, n === "me" ? 0 : n[0] === "a" ? 1 : 2, change[n])
  ),
});
const sunk = (died_at: number, killed_by: string | null = null) => ({ alive: false, hp: 0, died_at, killed_by });
const player = (nickname: string, strength: number | null): RadarPlayer =>
  ({ nickname, ship_id: 1, ship_tier: 10, ship_name_zh: `船${nickname}`, ship_name_en: `Ship ${nickname}`, strength }) as RadarPlayer;
const chance = (b: LiveBattle, players: RadarPlayer[] = []) => winChance(rateShips(b, players, "zh"));

describe("live win chance", () => {
  it("equals the pre-match model at full strength and is symmetric", () => {
    expect(chance(battle())).toBeCloseTo(0.5, 6);
    // 1.3 is the pre-match slope: strength 0.3 on one side gives logit 0.39.
    expect(chance(battle(), [player("A1", 0.3)])).toBeCloseTo(1 / (1 + Math.exp(-0.39)), 6);
    expect(chance(battle(), [player("e1", 0.3)])).toBeCloseTo(1 - 1 / (1 + Math.exp(-0.39)), 6);
  });

  it("moves with sinkings and damage, and is certain when a side is gone", () => {
    const hurt = chance(battle(200, { e1: { hp: 5_000 } }));
    const gone = chance(battle(200, { e1: sunk(190) }));
    expect(0.5 < hurt && hurt < gone).toBe(true);
    expect(gone).toBeCloseTo(1 / (1 + Math.exp(-1)), 6);
    const allSunk = Object.fromEntries(["e1", "e2", "e3", "e4"].map((n) => [n, sunk(1)]));
    expect(chance(battle(300, allSunk))).toBe(1);
  });

  it("picks the strongest enemies as targets and never names the player as the one to protect", () => {
    const players = [player("e3", 0.6), player("e2", 0.4), player("me", 0.9), player("a2", 0.5)];
    const view = liveView(battle(), players, "zh");
    expect(view.targets.map((t) => t.name)).toEqual(["e3", "e2"]);
    expect(view.targets[0].swing).toBeGreaterThan(view.targets[1].swing);
    expect(view.protect?.name).toBe("a2");
    expect(view.protect?.swing).toBeLessThan(0);
    expect(view.alive).toEqual({ friendly: 4, enemy: 4 });
  });

  it("sets a goal that shrinks with progress, then becomes secure or impossible", () => {
    const goal = (b: LiveBattle) => {
      const ships = rateShips(b, [], "zh");
      return damageGoal(ships, b.own.dealt, winChance(ships));
    };
    const behind = goal(battle(300, { a1: sunk(250) }, 20_000));
    expect(behind).toEqual({ target: 0.5, state: "needed", dealt: 20_000, total: 70_000 }); // one ship of 50k behind
    expect(goal(battle(300, {}, 0)).target).toBe(0.75);
    expect(goal(battle(300, { e1: sunk(1), e2: sunk(2) })).state).toBe("secure");
    const lost = goal(battle(300, { a1: sunk(1), a2: sunk(2), a3: sunk(3), e1: { hp: 100 }, e2: { hp: 100 }, e3: { hp: 100 } }));
    expect([lost.state, lost.total]).toEqual(["out_of_reach", null]);
  });

  it("reports sinkings, big hits and streaks once", () => {
    const before = battle(200, { a3: sunk(150, "e1") });
    const after = battle(205, { a3: sunk(150, "e1"), a1: sunk(204, "e1"), e2: { hp: 30_000 }, e3: { hp: 45_000 } });
    const events = liveEvents(before, after, [player("e1", 0)], "zh");
    expect(events.map((e) => [e.kind, e.side])).toEqual([["streak", "enemy"], ["sunk", "friendly"], ["big_hit", "enemy"]]);
    expect(eventText(events[0], "zh")).toBe("敌方 船e1 连沉 2 艘");
    expect(events[1].swing).toBeLessThan(0);
    expect(events[2].swing).toBeGreaterThan(0);
    expect(liveEvents(after, after, [], "zh")).toEqual([]);
  });

  it("builds the curve of a finished battle from its sinkings", () => {
    const names = ["me", "a1", "e1", "e2"];
    const match = {
      summary: { win_estimate: { win_probability: 0.5 } }, coverage: { battle_duration_sec: 600 },
      players: names.map((n, i) => ({
        ...player(n, 0), account_id: i + 1, team: n[0] === "e" ? "enemy" : "friendly", is_self: n === "me",
      })),
      sinkings: [
        { t: 100, victim_account_id: 3, killer_account_id: 1 }, { t: 400, victim_account_id: 2, killer_account_id: 4 },
        { t: 450, victim_account_id: 99, killer_account_id: null },
      ],
    } as unknown as LiveMatch;
    const curve = battleCurve(match, "en");
    expect(curve?.points.map((p) => [p.clock, Math.round(p.winProbability * 100)])).toEqual([
      [0, 50], [100, 50], [100, 73], [400, 73], [400, 50], [600, 50],
    ]);
    expect(curve?.turningPoints.map((e) => [e.clock, e.side, Math.round(e.swing)])).toEqual([[100, "enemy", 23], [400, "friendly", -23]]);
    expect(battleCurve({ ...match, sinkings: null }, "en")).toBeNull();
    expect(battleCurve({ ...match, summary: { win_estimate: null } } as unknown as LiveMatch, "en")).toBeNull();
    expect(clockText(605.9)).toBe("10:05");
  });
});
