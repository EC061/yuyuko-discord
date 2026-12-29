import { describe, expect, it } from "vitest";
import type { LiveMatch, RadarPlayer } from "../types";
import type { LiveBattle, LiveShip } from "../types/live";
import { battleCurve, clockText, damageGoal, eventText, liveEvents, liveView, rateShips, usualDamageLeft, winChance } from "./liveWin";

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

  it("has the same limit as the forecast before anyone sinks", () => {
    expect(chance(battle(), [player("a1", 5)])).toBeCloseTo(1 / (1 + Math.exp(-3)), 6);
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
    const roster = liveView(battle(9, { a1: { division: 77 }, a2: { division: 77 }, e1: { division: 99, ...sunk(5) } }), [], "zh").ships;
    expect([roster["a1:1"], roster["a2:1"], roster["e1:1"], roster["me:1"]]).toEqual([
      { alive: true, division: 1 }, { alive: true, division: 1 }, { alive: false, division: 2 }, { alive: true, division: null },
    ]);
  });

  it("sets a goal that shrinks with progress, then becomes secure or impossible", () => {
    const goal = (b: LiveBattle) => {
      const ships = rateShips(b, [], "zh");
      return damageGoal(ships, b.own.dealt, winChance(ships));
    };
    const behind = goal(battle(300, { a1: sunk(250) }, 20_000));
    expect(behind).toEqual({ target: 0.5, state: "needed", dealt: 20_000, total: 70_000 }); // sink one ship of 50k
    expect(goal(battle(300, {}, 0)).target).toBe(0.75);
    expect(goal(battle(300, { e1: sunk(1), e2: sunk(2) })).state).toBe("secure");
    // Six ships behind against healthy enemies is more than one player can do.
    const many = (n: string, k: number, over: Partial<LiveShip> = {}) =>
      Array.from({ length: k }, (_, i) => ship(`${n}${i}`, n === "e" ? 2 : i === 0 ? 0 : 1, over));
    const lost = rateShips({ ...battle(), players: [...many("a", 2), ...many("e", 8)] }, [], "zh");
    expect(damageGoal(lost, 0, winChance(lost))).toMatchObject({ state: "out_of_reach", total: null });
    // Finishing a nearly sunk ship is the cheap way back.
    expect(goal(battle(300, { a1: sunk(1), e3: { hp: 900 } })).total).toBeLessThan(25_000);
  });

  it("gives a goal that really reaches its target in the model", () => {
    const changes: Array<Record<string, Partial<LiveShip>>> = [
      { a1: sunk(1) }, { a1: { hp: 10_000 } }, { a1: sunk(1), a2: sunk(2), e1: { hp: 20_000 } },
    ];
    for (const change of changes) {
      const ships = rateShips(battle(300, change), [player("e2", 0.3)], "zh");
      const total = damageGoal(ships, 0, winChance(ships)).total ?? 0;
      // Some way of spending that damage on whole ships and one wounded ship reaches 50%...
      const enemies = ships.map((s, i) => ({ s, i })).filter(({ s }) => s.relation === 2);
      const best = (budget: number) =>
        Math.max(
          ...enemies.flatMap(({ i: last }) =>
            Array.from({ length: 16 }, (_, set) => {
              const next = ships.map((s) => ({ ...s }));
              let left = budget;
              enemies.forEach(({ i }, bit) => {
                if (i !== last && set & (1 << bit) && left >= (next[i].hp ?? 0)) {
                  left -= next[i].hp ?? 0;
                  next[i] = { ...next[i], hp: 0, alive: false };
                }
              });
              const hp = Math.max(0, (next[last].hp ?? 0) - left);
              next[last] = { ...next[last], hp, alive: next[last].alive && hp > 0 };
              return winChance(next);
            })
          )
        );
      expect(best(total)).toBeGreaterThanOrEqual(0.4999);
      expect(best(total - 1500)).toBeLessThan(0.5); // ...and noticeably less does not
    }
    // The cheapest target per point of health is not always the way: one strong ship beats a bit of two.
    const pair = rateShips(
      { ...battle(), players: [ship("me", 0), ship("a1", 1), ship("e1", 2, { hp: 40_000, max_hp: 40_000 }), ship("e2", 2)] },
      [player("me", -0.35), player("a1", -0.35), player("e2", 0.15)], "zh"
    );
    expect(damageGoal(pair, 0, winChance(pair)).total).toBe(50_000);
    // One against one: sinking the last enemy wins, whatever the ship alone is worth.
    const duel = rateShips({ ...battle(), players: [ship("me", 0), ship("e1", 2)] }, [], "zh");
    expect(damageGoal(duel, 0, winChance(duel))).toEqual({ target: 0.75, state: "needed", dealt: 0, total: 50_000 });
    // ...and usual damage never asks for more than the enemy has left.
    const last = { ...battle(300, {}, 7_000), players: [ship("me", 0), ship("e1", 2)] };
    expect(liveView(last, [], "zh").goal?.total).toBe(57_000);
    expect(liveView(battle(300, { me: sunk(5) }), [], "zh").goal).toBeNull();
  });

  it("adds the extra damage to what the player usually still deals", () => {
    const me = { ...player("me", 0.1), predicted_breakdown: { expected_damage: 60_000 } } as RadarPlayer;
    const usual = 60_000 * (0.975 + 0.134);
    expect(usualDamageLeft(rateShips(battle(), [me], "zh"), [me])).toBeCloseTo(usual);
    const ranked = usualDamageLeft(rateShips(battle(), [me], "zh"), [me], true);
    expect(ranked).toBeCloseTo(60_000 * (1.03 + 0.083)); // same line as the ranked goal in win_estimate.py
    // One enemy of four sunk and one at half health: 2.5 of 4 ships of health are left.
    const later = battle(400, { e1: sunk(300), e2: { hp: 25_000 } });
    expect(usualDamageLeft(rateShips(later, [me], "zh"), [me])).toBeCloseTo((usual * 2.5) / 4);
    expect(usualDamageLeft(rateShips(battle(), [], "zh"), [])).toBe(50_000); // nothing known about the ship
    const behind = battle(300, { a1: sunk(250) }, 10_000);
    expect(liveView(behind, [me], "zh").goal?.total).toBeGreaterThan(10_000 + usual);
    const strong = { ...me, strength: 0.4 } as RadarPlayer; // averages 1.51 times the expectation, but 1.36 in ranked
    const goal = (ranked: boolean) => liveView(battle(60), [strong], "zh", ranked).goal?.total ?? 0;
    expect(goal(true)).toBeLessThan(goal(false));
  });

  it("never asks for more damage than the enemy has left, in any battle state", () => {
    let seed = 7;
    const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647; // same states on every run
    let needed = 0;
    for (let n = 0; n < 400; n++) {
      const side = (letter: string, relation: number) =>
        Array.from({ length: 1 + Math.floor(random() * 6) }, (_, i) => {
          const max_hp = 12_000 + Math.round(random() * 90_000);
          return ship(`${letter}${i}`, relation && !i && letter === "a" ? 0 : relation, { max_hp, hp: Math.ceil(random() * max_hp) });
        });
      const players = [...side("a", 1), ...side("e", 2)];
      const b: LiveBattle = { ...battle(300, {}, Math.round(random() * 90_000)), players };
      const known = players.map((s) => player(s.name, random() - 0.5));
      const view = liveView(b, known, "zh");
      if (view.goal?.state !== "needed") continue;
      needed += 1;
      const left = players.filter((s) => s.relation === 2).reduce((t, s) => t + (s.hp ?? 0), 0);
      expect(view.goal.total).toBeLessThanOrEqual(b.own.dealt + left);
      expect(view.goal.total).toBeGreaterThan(b.own.dealt);
    }
    expect(needed).toBeGreaterThan(100);
    const last = { ...battle(300, {}, 7_000), players: [ship("me", 0), ship("e1", 2, { hp: 49_100 })] };
    expect(liveView(last, [], "zh").goal?.total).toBe(56_100);
  });

  it("still ranks targets when the win chance is at its limit", () => {
    const hopeless = battle(600, { a1: sunk(1), a2: sunk(2), a3: sunk(3) });
    const players = [player("me", -3), player("e2", 0.2), player("e4", 0.5)];
    expect(liveView(hopeless, players, "zh").targets.map((t) => t.name)).toEqual(["e4", "e2"]);
  });

  it("reports sinkings, big hits and streaks once", () => {
    const before = battle(200, { a3: sunk(150, "e1") });
    const after = battle(205, { a3: sunk(150, "e1"), a1: sunk(204, "e1"), e2: { hp: 30_000 }, e3: { hp: 45_000 } });
    const events = liveEvents(before, after, [player("e1", 0)], "zh");
    expect(events.map((e) => [e.kind, e.side])).toEqual([["streak", "enemy"], ["sunk", "friendly"], ["big_hit", "enemy"]]);
    expect(eventText(events[0], "zh")).toBe("敌方 船e1 连续击沉 2 艘");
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
    // An even trade in one second is no turning point.
    const trade = battleCurve({ ...match, sinkings: match.sinkings!.slice(0, 2).map((k) => ({ ...k, t: 100 })) }, "en");
    expect(trade?.points.map((p) => Math.round(p.winProbability * 100))).toEqual([50, 50, 50, 50]);
    expect(trade?.turningPoints).toEqual([]);
    expect(battleCurve({ ...match, sinkings: null }, "en")).toBeNull();
    expect(battleCurve({ ...match, summary: { win_estimate: null } } as unknown as LiveMatch, "en")).toBeNull();
    expect(clockText(605.9)).toBe("10:05");
  });
});
