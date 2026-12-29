// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveMatch } from "../types";
import type { LiveBattle } from "../types/live";
import { readLiveBattle } from "./bridge";
import * as liveWin from "./liveWin";
import { loadLivePref, saveLivePref, sameBattle, useLiveBattle } from "./useLiveBattle";

vi.mock("./bridge", () => ({ readLiveBattle: vi.fn() }));
const read = vi.mocked(readLiveBattle);
const names = ["me", "ally", "foe", "foe2"];
const match = (id = "m1", roster = names, estimate: unknown = { win_probability: 0.5 }) =>
  ({
    id, summary: { win_estimate: estimate },
    players: roster.map((nickname) => ({ nickname, ship_id: 1, ship_tier: 10, ship_name_zh: nickname, ship_name_en: nickname, strength: 0 })),
  }) as unknown as LiveMatch;
const battle = (clock: number, sunk: string[] = []): LiveBattle => ({
  clock, own: { dealt: 0, spotted: 0, potential: 0 },
  players: names.map((name, i) => ({
    name: name.toUpperCase(), ship_id: 1, relation: i === 0 ? 0 : i === 1 ? 1 : 2, alive: !sunk.includes(name), hp: 100, max_hp: 100,
    died_at: sunk.includes(name) ? clock : null, killed_by: null, division: null,
  })),
});
const tick = () => act(async () => { await vi.advanceTimersByTimeAsync(1000); });

beforeEach(() => {
  vi.useFakeTimers();
  read.mockReset();
  read.mockResolvedValue(null);
  window.localStorage.clear();
});
afterEach(() => vi.useRealTimers());

describe("useLiveBattle", () => {
  it("is off by default and remembers the choice", () => {
    expect(loadLivePref()).toBe(false);
    saveLivePref(true);
    expect(loadLivePref()).toBe(true);
  });

  it("reads nothing when off, without a folder, or for battles without a forecast", async () => {
    renderHook(() => useLiveBattle(false, "C:/g", match(), "zh"));
    renderHook(() => useLiveBattle(true, null, match(), "zh"));
    renderHook(() => useLiveBattle(true, "C:/g", match("m1", names, null), "zh"));
    renderHook(() => useLiveBattle(true, "C:/g", null, "zh"));
    await tick();
    expect(read).not.toHaveBeenCalled();
  });

  it("follows a battle, keeps the last state when the file goes away, and survives read errors", async () => {
    read.mockResolvedValueOnce(battle(100)).mockRejectedValueOnce(new Error("locked")).mockResolvedValueOnce(battle(120, ["foe"]));
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const { result } = renderHook(() => useLiveBattle(true, "C:/g", match(), "zh"));
    await tick();
    expect(result.current?.view.winProbability).toBeCloseTo(0.5);
    await tick();
    await tick();
    expect(result.current?.view.alive).toEqual({ friendly: 2, enemy: 1 });
    expect(result.current?.events.map((e) => e.ship)).toEqual(["foe"]);
    expect(result.current?.curve.map((p) => p.clock)).toEqual([100, 120]);
    await tick();
    expect(result.current?.view.clock).toBe(120);
  });

  it("sets the damage goal of a ranked battle by ranked averages", async () => {
    read.mockResolvedValue(battle(60));
    const known = (group: string) => {
      const m = match(group);
      const players = m.players.map((p) => ({ ...p, strength: p.nickname === "me" ? 0.4 : 0, predicted_breakdown: { expected_damage: 100_000 } }));
      return { ...m, match_group: group, players } as unknown as LiveMatch;
    };
    const usual = vi.spyOn(liveWin, "liveView");
    for (const group of ["pvp", "ranked"]) {
      renderHook(() => useLiveBattle(true, "C:/g", known(group), "zh"));
      await tick();
      expect(usual.mock.calls.at(-1)?.[3]).toBe(group === "ranked");
    }
  });

  it("ignores another battle's stream and starts over for a new match", async () => {
    expect(sameBattle(battle(1), match("x", ["me", "p1", "p2", "p3"]))).toBe(false);
    expect(sameBattle({ ...battle(1), players: battle(1).players.slice(1) }, match())).toBe(false); // incomplete
    read.mockResolvedValue(battle(500, ["foe"]));
    const { result, rerender } = renderHook(({ m }) => useLiveBattle(true, "C:/g", m, "zh"), { initialProps: { m: match() } });
    await tick();
    expect(result.current?.view.clock).toBe(500);
    rerender({ m: match("m2", ["me", "p1", "p2", "p3"]) }); // the old stream is still on disk
    await tick();
    expect(result.current).toBeNull();
  });

  it("stops polling when unmounted", async () => {
    read.mockResolvedValue(battle(10));
    const { unmount } = renderHook(() => useLiveBattle(true, "C:/g", match(), "zh"));
    await tick();
    unmount();
    const calls = read.mock.calls.length;
    await tick();
    expect(read).toHaveBeenCalledTimes(calls);
  });
});
