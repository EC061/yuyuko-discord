// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LiveState } from "../lib/useLiveBattle";
import type { DamageGoal, LiveEvent, LiveView } from "../types/live";
import { LiveBattleCard, goalText } from "./LiveBattleCard";
import { MiniPanel } from "./MiniView";

afterEach(cleanup);
const view: LiveView = {
  clock: 425, winProbability: 0.46, alive: { friendly: 8, enemy: 9 },
  targets: [{ name: "x", ship: "亚特兰大", swing: 7.4 }, { name: "y", ship: "大和", swing: 6.1 }],
  protect: { name: "z", ship: "岛风", swing: -8.2 },
  goal: { target: 0.5, state: "needed", dealt: 52_000, total: 98_000 },
};
const event: LiveEvent = { clock: 410, kind: "sunk", side: "friendly", ship: "蒙大拿", swing: -9.3 };
const live: LiveState = { view, events: [event], curve: [{ clock: 0, winProbability: 0.6 }, { clock: 425, winProbability: 0.46 }] };

describe("live battle card", () => {
  it("shows chance, targets, the ally to protect, goal and last event", () => {
    render(<LiveBattleCard live={live} lang="zh" />);
    const text = screen.getByTestId("live-battle-card").textContent;
    for (const part of ["46%", "五五开", "8:9 · 7:05", "亚特兰大+7.4%", "岛风−8.2%", "五五开需打到5.2万 / 9.8万", "6:50我方 蒙大拿 沉没−9.3%"]) {
      expect(text).toContain(part);
    }
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("从 60% 到 46%");
    expect(screen.queryByLabelText("打开小窗")).toBeNull(); // no overlay outside the desktop app
  });

  it("opens, closes and locks the overlay", () => {
    const [onToggle, onToggleLock] = [vi.fn(), vi.fn()];
    const { rerender } = render(<LiveBattleCard live={live} lang="en" mini={{ open: false, locked: false, onToggle, onToggleLock }} />);
    expect(screen.queryByLabelText("Lock overlay")).toBeNull();
    fireEvent.click(screen.getByLabelText("Open overlay"));
    rerender(<LiveBattleCard live={live} lang="en" mini={{ open: true, locked: true, onToggle, onToggleLock }} />);
    fireEvent.click(screen.getByLabelText("Unlock overlay"));
    expect([onToggle.mock.calls.length, onToggleLock.mock.calls.length]).toEqual([1, 1]);
  });

  it("describes every goal state", () => {
    const goal = (over: Partial<DamageGoal>) => goalText({ ...view.goal, ...over }, "en");
    expect(goal({})).toEqual({ label: "Damage for 50/50", value: "52k / 98k", progress: 52 / 98 });
    expect(goal({ target: 0.75 }).label).toBe("Damage for 75%");
    expect(goal({ state: "secure", total: null })).toEqual({ label: "Well ahead", value: "52k", progress: 1 });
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
    for (const part of ["46%", "Coin flip", "8:9", "亚特兰大+7.4%", "52k / 98k", "sunk−9.3%"]) expect(text).toContain(part);
    expect(screen.getByLabelText("Locked")).toBeTruthy();
  });
});
