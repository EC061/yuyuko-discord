// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiRequest } from "../lib/bridge";
import { luckSentence, recapPath, roomTint, sigmaText } from "../lib/recap";
import type { BattleRecap, RecapLuck, RecapMatch, RecapTotals } from "../types/recap";
import { RecapView as View, type RecapPlace } from "./RecapView";

let place: RecapPlace;
/** Holds the place like the app does, also across unmounting. */
function RecapView(props: { lang: "zh" | "en"; onOpenMatch: (id: string) => void }) {
  const [, redraw] = React.useState(0);
  return <View {...props} place={place} onChangePlace={(p) => { place = p; redraw((n) => n + 1); }} />;
}

vi.mock("../lib/bridge", () => ({ apiRequest: vi.fn() }));
const api = vi.mocked(apiRequest);

const totals: RecapTotals = {
  battles: 2, wins: 1, win_rate: 50, avg_damage: 101234, avg_frags: 1.5, avg_base_xp: 1500, avg_pr: 1700,
  avg_rating: 6, survival_rate: 50,
};
const luck: RecapLuck = {
  battles: 2, expected_wins: 0.9, wins: 1, sigma: null, net_room: -20, spread: 70, uphill: 1, uphill_wins: 1,
  favoured: 1, favoured_losses: 1,
};
const battle = (over: Partial<RecapMatch>): RecapMatch => ({
  id: "a", started_at: 1798303947, outcome: "win", ship_id: 1, ship_tier: 10, ship_name_zh: "大和", ship_name_en: "Yamato",
  room_score: -83, win_probability: 0.08, damage: 150000, frags: 2, base_xp: 2000, pr: 2000, rating: 8, survived: true,
  team_rank: 1, division_size: 1, verdict: "miracle", ...over,
});
const day = (date: string, matches: RecapMatch[]) => ({
  date, totals, luck, matches, divisions: [{ size: 1, ...totals }],
  ships: [{ ship_id: 1, ship_tier: 10, ship_name_zh: "大和", ship_name_en: "Yamato", ...totals }],
});
const recap: BattleRecap = {
  totals, luck,
  days: [
    day("2026-12-26", [battle({}), battle({ id: "b", outcome: "loss", room_score: 57, verdict: "throw", team_rank: null })]),
    day("2026-12-25", [battle({ id: "c", ship_name_zh: "蒙大拿", room_score: null, verdict: "win" })]),
  ],
};
const reply = (body: unknown, status = 200) => ({ ok: status === 200, status, body }) as never;

beforeEach(() => {
  api.mockReset();
  place = { days: 7, date: null, mode: "random" };
});
afterEach(cleanup);

describe("RecapView", () => {
  it("shows the newest day and opens a battle from the strip", async () => {
    api.mockResolvedValue(reply(recap));
    const onOpen = vi.fn();
    render(<RecapView lang="zh" onOpenMatch={onOpen} />);
    const strip = await screen.findByTestId("luck-strip");
    expect(strip.textContent).toContain("−83胜翻盘");
    expect(strip.textContent).toContain("+57负翻车");
    expect(screen.getByText("绝境翻盘")).toBeTruthy();
    expect(screen.getByText(/赛前预判该赢 0.9 局，实际赢了 1 局/)).toBeTruthy();
    fireEvent.click(strip.querySelectorAll("button")[1]);
    expect(onOpen).toHaveBeenCalledWith("b");
  });

  it("switches day and range", async () => {
    api.mockResolvedValue(reply(recap));
    render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    fireEvent.click(await screen.findByText("2026-12-25"));
    expect(screen.getByTestId("recap-day").textContent).toBe("2026-12-25");
    expect(screen.getByTestId("luck-strip").textContent).toContain("–胜");
    fireEvent.change(screen.getByLabelText("时间范围"), { target: { value: "30" } });
    await waitFor(() => expect(api.mock.calls.at(-1)?.[1]).toContain("days=30"));
  });

  it("comes back to the same range and day", async () => {
    api.mockResolvedValue(reply(recap));
    const { unmount } = render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("时间范围"), { target: { value: "30" } });
    fireEvent.click(await screen.findByText("2026-12-25"));
    unmount(); // a battle was opened
    render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    expect((await screen.findByTestId("recap-day")).textContent).toBe("2026-12-25");
    expect(api.mock.calls.at(-1)?.[1]).toContain("days=30");
  });

  it("switches to ranked battles and back to the newest day", async () => {
    api.mockResolvedValue(reply(recap));
    render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    fireEvent.click(await screen.findByText("2026-12-25"));
    api.mockResolvedValue(reply({
      ...recap, mode: "ranked",
      days: [day("2026-12-20", [battle({ id: "r", outcome: "loss", verdict: "star_kept" })])],
    }));
    fireEvent.click(screen.getByRole("button", { name: "排位战" }));
    expect((await screen.findByTestId("recap-day")).textContent).toBe("2026-12-20");
    expect(api.mock.calls.at(-1)?.[1]).toContain("mode=ranked");
    expect(screen.getByText("保星局")).toBeTruthy();
    expect(screen.queryByText("单野与组队")).toBeNull(); // ranked is solo only
  });

  it("does not show random battles as ranked when the server is older", async () => {
    place = { days: 7, date: null, mode: "ranked" };
    api.mockResolvedValue(reply(recap)); // no mode in the answer
    render(<RecapView lang="en" onOpenMatch={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("doesn't support the ranked recap");
    expect(screen.queryByTestId("luck-strip")).toBeNull();
  });

  it("explains an empty period and a failed request", async () => {
    api.mockResolvedValueOnce(reply({ totals, luck, days: [] }));
    const { unmount } = render(<RecapView lang="en" onOpenMatch={vi.fn()} />);
    expect(await screen.findByText(/recorded no random battles/)).toBeTruthy();
    unmount();
    api.mockResolvedValueOnce(reply({ detail: "nope" }, 500));
    render(<RecapView lang="en" onOpenMatch={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Try again");
  });

  it("shows loading, not an empty period, while a new range loads", async () => {
    api.mockResolvedValueOnce(reply({ totals, luck, days: [] }));
    render(<RecapView lang="en" onOpenMatch={vi.fn()} />);
    await screen.findByText(/recorded no random battles/);
    api.mockReturnValueOnce(new Promise(() => undefined) as never);
    fireEvent.change(screen.getByLabelText("Time range"), { target: { value: "30" } });
    expect(screen.getByRole("status")).toBeTruthy();
    expect(screen.queryByText(/recorded no random battles/)).toBeNull();
  });

  it("shows loading while an empty period refreshes", async () => {
    api.mockResolvedValueOnce(reply({ totals, luck, days: [] }));
    render(<RecapView lang="en" onOpenMatch={vi.fn()} />);
    await screen.findByText(/recorded no random battles/);
    api.mockReturnValueOnce(new Promise(() => undefined) as never);
    fireEvent.click(screen.getByLabelText("Refresh"));
    expect(screen.getByRole("status")).toBeTruthy();
  });

  it("drops the old range when loading the new one fails", async () => {
    api.mockResolvedValueOnce(reply(recap));
    render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    await screen.findByTestId("luck-strip");
    api.mockResolvedValueOnce(reply({}, 500));
    fireEvent.change(screen.getByLabelText("时间范围"), { target: { value: "90" } });
    await screen.findByRole("alert");
    expect(screen.queryByTestId("luck-strip")).toBeNull();
  });

  it("ignores a slow answer for a range that is no longer selected", async () => {
    let finishFirst: (v: never) => void = () => undefined;
    api.mockImplementationOnce(() => new Promise((r) => { finishFirst = r as typeof finishFirst; }));
    api.mockResolvedValue(reply(recap));
    render(<RecapView lang="zh" onOpenMatch={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("时间范围"), { target: { value: "90" } });
    await screen.findByTestId("luck-strip");
    finishFirst(reply({ totals, luck, days: [] }));
    await Promise.resolve();
    expect(screen.getByTestId("luck-strip")).toBeTruthy();
  });
});

describe("recap helpers", () => {
  it("builds text, tint and path", () => {
    expect(luckSentence(luck, "en")).toBe("1 uphill, won 1; 1 favoured, lost 1; the forecast said 0.9 wins, you got 1.");
    expect(luckSentence(luck, "zh", 5)).toContain("5 局中 2 局计入预判");
    expect(luckSentence({ ...luck, battles: 0, expected_wins: null }, "zh")).toBe("");
    expect([sigmaText(null), sigmaText(2.6), sigmaText(-0.3)]).toEqual(["-", "+2.6σ", "−0.3σ"]);
    expect(roomTint(2)).toBe("var(--bg-subtle)");
    expect(roomTint(-83)).toContain("var(--enemy) 38%");
    expect(recapPath(7, "ranked", "Asia/Shanghai")).toBe("/api/v1/radar/recap?days=7&mode=ranked&tz=Asia%2FShanghai");
  });
});
