// @vitest-environment jsdom
import React from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LiveState } from "../lib/useLiveBattle";
import type { DamageGoal, LiveEvent, LiveView } from "../types/live";
import { LiveBattleCard, goalText } from "./LiveBattleCard";
import { BattleCurveCard } from "./BattleCurveCard";
import { MiniPanel, MiniView } from "./MiniView";
import { listenMini } from "../lib/bridge";
import type { LiveMatch } from "../types";

vi.mock("../lib/bridge", () => ({ listenMini: vi.fn() }));

afterEach(cleanup);
const view: LiveView = {
  clock: 425, winProbability: 0.46, alive: { friendly: 8, enemy: 9 },
  targets: [{ name: "x", ship: "亚特兰大", swing: 7.4 }, { name: "y", ship: "大和", swing: 6.1 }],
  protect: { name: "z", ship: "岛风", swing: -8.2 },
  goal: { target: 0.5, state: "needed", dealt: 52_000, total: 98_000 },
  ships: {},
};
const event: LiveEvent = { clock: 410, kind: "sunk", side: "friendly", ship: "蒙大拿", swing: -9.3 };
const live: LiveState = { view, events: [event], curve: [{ clock: 0, winProbability: 0.6 }, { clock: 425, winProbability: 0.46 }] };

describe("live battle card", () => {
  it("shows chance, targets, the ally to protect, goal and last event", () => {
    render(<LiveBattleCard live={live} lang="zh" />);
    const text = screen.getByTestId("live-battle-card").textContent;
    for (const part of ["46%", "五五开", "8:9 · 7:05", "亚特兰大+7.4%", "岛风−8.2%", "五五开至少打到5.2万 / 9.8万", "6:50我方 蒙大拿 沉没−9.3%"]) {
      expect(text).toContain(part);
    }
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("从 60% 到 46%");
  });

  it("drops the goal once the player has sunk", () => {
    render(<LiveBattleCard live={{ ...live, view: { ...view, goal: null } }} lang="zh" />);
    expect(screen.getByTestId("live-battle-card").textContent).not.toContain("至少打到");
  });

  it("describes every goal state", () => {
    const goal = (over: Partial<DamageGoal>) => goalText({ ...(view.goal as DamageGoal), ...over }, "en");
    expect(goal({})).toEqual({ label: "Damage for 50/50", value: "52k / 98k", progress: 52 / 98 });
    expect(goal({ target: 0.75 }).label).toBe("Damage for 75%");
    expect(goal({ state: "secure", total: null })).toEqual({ label: "Already ahead", value: "52k", progress: 1 });
    expect(goal({ state: "out_of_reach", total: null }).value).toBe("Beyond solo carry");
    expect(goal({ dealt: 0, total: 0 }).progress).toBe(1);
  });
});

describe("mini overlay", () => {
  it("waits, then shows the essentials", () => {
    const { rerender } = render(<MiniPanel payload={null} />);
    expect(screen.getByText("等待对局")).toBeTruthy();
    rerender(<MiniPanel payload={{ lang: "en", view, event, locked: true }} />);
    const text = screen.getByTestId("mini-panel").textContent;
    for (const part of ["46%", "Coin flip", "8:9", "亚特兰大+7.4 pp", "52k / 98k", "sunk−9.3 pp"]) expect(text).toContain(part);
    expect(screen.getByLabelText("Locked")).toBeTruthy();
  });

  it("listens while mounted and stops afterwards", async () => {
    const stop = vi.fn();
    vi.mocked(listenMini).mockImplementation(async (onUpdate) => {
      onUpdate({ lang: "en", view: null, event: null, locked: false });
      return stop;
    });
    const { unmount } = render(<MiniView />);
    expect(await screen.findByText("Waiting for match")).toBeTruthy(); // the first update sets the language
    unmount();
    await waitFor(() => expect(stop).toHaveBeenCalledTimes(1));
  });
});

describe("battle curve", () => {
  const match = {
    summary: { win_estimate: { win_probability: 0.5 } }, coverage: { battle_duration_sec: 600 },
    players: ["me", "foe"].map((nickname, i) => ({
      nickname, account_id: i + 1, ship_id: 1, ship_tier: 10, ship_name_zh: nickname, ship_name_en: nickname, strength: 0,
      team: i ? "enemy" : "friendly", is_self: !i,
    })),
    sinkings: [{ t: 100, victim_account_id: 2, killer_account_id: 1 }],
  } as unknown as LiveMatch;

  it("draws the curve with its turning points, and nothing without sinkings", () => {
    const { rerender } = render(<BattleCurveCard match={match} lang="zh" />);
    expect(screen.getByTestId("battle-curve").textContent).toContain("1:40敌方 foe 沉没+50.0%");
    // The mark spans the jump from 50% to 100%: half of the 64 units high chart.
    const mark = screen.getByRole("img").querySelector("line:last-of-type");
    expect([mark?.getAttribute("y1"), mark?.getAttribute("y2")]).toEqual(["32", "0"]);
    rerender(<BattleCurveCard match={{ ...match, sinkings: null }} lang="zh" />);
    expect(screen.queryByTestId("battle-curve")).toBeNull();
  });
});
