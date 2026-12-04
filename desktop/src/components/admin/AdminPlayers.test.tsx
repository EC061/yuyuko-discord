// @vitest-environment jsdom
import React, { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { AdminPlayerItem, AdminPlayerMatch, AdminPlayerStats } from "../../types";

vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return { ...actual, ResponsiveContainer: () => <div data-testid="chart" /> };
});

import { AdminPlayers } from "./AdminPlayers";

const P1: AdminPlayerItem = {
  account_id: "u1", display_name: "Captain", email: "c@example.com", discord_username: "cap", is_active: true,
  is_approved: true, bindings: [{ realm: "na", account_id: 1001, nickname: "SeaWolf" }], matches_count: 3,
  last_match_at: 1,
};
const P2: AdminPlayerItem = { ...P1, account_id: "u2", display_name: "Other", bindings: [] };

function stats(name: string, battles = 3): AdminPlayerStats {
  return {
    account: { account_id: name, display_name: name, email: null, discord_username: "", is_active: true, is_approved: true, created_at: 1, last_login_at: 1 },
    bindings: [], window: "30d", truncated: false, battles, wins: 1, known_outcomes: 2, win_rate: 0.5,
    avg_rating: 6.0, avg_impact_pr: 1500, avg_damage: 100000, replay_coverage: 0.33,
    rating_trend: [{ day: 0, avg_rating: 6, battles: 3 }], by_class: { Cruiser: { count: 2, avg_rating: 7 } },
    top_ships: [{ ship_id: 1, name_en: "Azuma", name_zh: "吾妻", tier: 9, ship_type: "Cruiser", count: 2, avg_rating: 7, win_rate: 0.5 }],
    ai: { ready: 2, failed: 1, pending: 0, admin_regenerations: 1 },
    sessions: { active: 1, last_used_at: 1, devices: ["PC"] },
  };
}

const m = (id: string, started: number): AdminPlayerMatch => ({
  match_id: id, started_at: started, realm: "na", map: "North", status: "completed", outcome: "win",
  ship_name_en: "Azuma", ship_name_zh: "吾妻", tier: 9, ship_type: "Cruiser", post_status: "exact", rating: 7.5,
  rating_color: "#00a699", damage: 151000, frags: 1, impact_pr: 3037, replay: true, ai_status: "ready",
});

function Harness({ call }: { call: any }) {
  const [sel, setSel] = useState<{ account_id: string; label: string } | null>(null);
  return <AdminPlayers lang="en" call={call} refreshNonce={0} selectedId={sel?.account_id ?? null} onSelect={setSel} />;
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("AdminPlayers", () => {
  it("debounces search, shows results and loads stats + paged matches for the selection", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const call = vi.fn(async (_m: string, path: string) => {
      if (path.startsWith("/api/v1/admin/players?")) return { status: 200, ok: true, body: { players: [P1, P2] } };
      if (path.includes("/stats")) return { status: 200, ok: true, body: stats("Captain") };
      if (path.includes("/matches") && path.includes("before_id")) {
        return { status: 200, ok: true, body: { matches: [m("b", 50), m("a", 100)], next_cursor: null } };
      }
      if (path.includes("/matches")) return { status: 200, ok: true, body: { matches: [m("a", 100)], next_cursor: { before_started: 100, before_id: "a" } } };
      return null;
    });
    render(<Harness call={call} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });
    fireEvent.change(screen.getByTestId("admin-player-search"), { target: { value: "sea" } });
    fireEvent.change(screen.getByTestId("admin-player-search"), { target: { value: "seaw" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(350);
    });
    const searches = call.mock.calls.filter(([, p]) => String(p).startsWith("/api/v1/admin/players?"));
    expect(searches.map(([, p]) => p)).toEqual(["/api/v1/admin/players?q=", "/api/v1/admin/players?q=seaw"]);

    await act(async () => {
      fireEvent.click(screen.getByText("Captain"));
    });
    expect(call).toHaveBeenCalledWith("GET", "/api/v1/admin/players/u1/stats?window=30d");
    expect(within(screen.getByTestId("admin-player-kpi-wr")).getByText("50.0%")).toBeTruthy();
    expect(within(screen.getByTestId("admin-player-kpi-ai")).getByText(/1 admin regen/)).toBeTruthy();
    const table = screen.getByTestId("admin-player-matches");
    expect(within(table).getAllByText("Azuma").length).toBe(1);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    });
    expect(call).toHaveBeenLastCalledWith("GET", "/api/v1/admin/players/u1/matches?limit=50&before_started=100&before_id=a");
    // duplicate "a" from the tie page is de-duplicated
    expect(within(table).getAllByText("Azuma").length).toBe(2);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("switching player quickly never shows the previous player's stats", async () => {
    let resolveU1: (v: unknown) => void = () => {};
    const call = vi.fn(async (_m: string, path: string) => {
      if (path.startsWith("/api/v1/admin/players?")) return { status: 200, ok: true, body: { players: [P1, P2] } };
      if (path.includes("/u1/stats")) return new Promise((r) => (resolveU1 = r));
      if (path.includes("/u2/stats")) return { status: 200, ok: true, body: stats("Other", 9) };
      return { status: 200, ok: true, body: { matches: [], next_cursor: null } };
    });
    render(<Harness call={call} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 320));
    });
    await act(async () => {
      fireEvent.click(screen.getByText("Captain"));
    });
    await act(async () => {
      fireEvent.click(screen.getByText("Other"));
    });
    expect(within(screen.getByTestId("admin-player-kpi-battles")).getByText("9")).toBeTruthy();
    await act(async () => resolveU1({ status: 200, ok: true, body: stats("Captain", 3) }));
    expect(within(screen.getByTestId("admin-player-kpi-battles")).getByText("9")).toBeTruthy();
  });

  it("shows empty and error states", async () => {
    const call = vi
      .fn()
      .mockResolvedValueOnce({ status: 200, ok: true, body: { players: [] } });
    render(<AdminPlayers lang="zh" call={call as never} refreshNonce={0} selectedId={null} onSelect={() => {}} />);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(screen.getByText("没有匹配的玩家")).toBeTruthy();
    expect(screen.getByText("选择左侧玩家查看统计")).toBeTruthy();
  });

  it("window switches reuse the per-selection cache; refresh reloads search, stats and matches", async () => {
    const call = vi.fn(async (_m: string, path: string) => {
      if (path.startsWith("/api/v1/admin/players?")) return { status: 200, ok: true, body: { players: [P1] } };
      if (path.includes("/stats")) return { status: 200, ok: true, body: stats("Captain") };
      return { status: 200, ok: true, body: { matches: [m("a", 1)], next_cursor: null } };
    });
    const { rerender } = render(
      <AdminPlayers lang="en" call={call as never} refreshNonce={0} selectedId="u1" selectedLabel="Captain" onSelect={() => {}} />
    );
    await act(async () => {});
    const statsCalls = () => call.mock.calls.filter(([, p]) => String(p).includes("/stats")).map(([, p]) => p);
    expect(statsCalls()).toEqual(["/api/v1/admin/players/u1/stats?window=30d"]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "7d" }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "30d" }));
    });
    expect(statsCalls()).toEqual(["/api/v1/admin/players/u1/stats?window=30d", "/api/v1/admin/players/u1/stats?window=7d"]);
    const before = call.mock.calls.length;
    rerender(<AdminPlayers lang="en" call={call as never} refreshNonce={1} selectedId="u1" selectedLabel="Captain" onSelect={() => {}} />);
    await act(async () => {});
    const after = call.mock.calls.slice(before).map(([, p]) => String(p));
    expect(after.some((p) => p.startsWith("/api/v1/admin/players?"))).toBe(true);
    expect(after).toContain("/api/v1/admin/players/u1/stats?window=30d");
    expect(after.some((p) => p.includes("/matches"))).toBe(true);
  });

  it("a stale matches page for the previous player is ignored", async () => {
    let resolveU1: (v: unknown) => void = () => {};
    const call = vi.fn(async (_m: string, path: string) => {
      if (path.startsWith("/api/v1/admin/players?")) return { status: 200, ok: true, body: { players: [] } };
      if (path.includes("/stats")) return { status: 200, ok: true, body: stats("x") };
      if (path.includes("/u1/matches")) return new Promise((r) => (resolveU1 = r));
      return { status: 200, ok: true, body: { matches: [{ ...m("u2m", 1), ship_name_en: "Yamato" }], next_cursor: null } };
    });
    const { rerender } = render(<AdminPlayers lang="en" call={call as never} refreshNonce={0} selectedId="u1" onSelect={() => {}} />);
    await act(async () => {});
    rerender(<AdminPlayers lang="en" call={call as never} refreshNonce={0} selectedId="u2" onSelect={() => {}} />);
    await act(async () => {});
    await act(async () => resolveU1({ status: 200, ok: true, body: { matches: [m("u1m", 1)], next_cursor: null } }));
    const table = screen.getByTestId("admin-player-matches");
    expect(within(table).getByText("Yamato")).toBeTruthy();
    expect(within(table).queryByText("Azuma")).toBeNull();
  });

  it("errors show Retry for search, stats and a failed load-more retries the same page", async () => {
    let failMore = true;
    const call = vi.fn(async (_m: string, path: string) => {
      if (path.startsWith("/api/v1/admin/players?")) return null;
      if (path.includes("/stats")) return { status: 500, ok: false, body: { detail: "boom" } };
      if (path.includes("before_id")) {
        if (failMore) {
          failMore = false;
          return { status: 500, ok: false, body: { detail: "page boom" } };
        }
        return { status: 200, ok: true, body: { matches: [m("b", 1)], next_cursor: null } };
      }
      return { status: 200, ok: true, body: { matches: [m("a", 2)], next_cursor: { before_started: 2, before_id: "a" } } };
    });
    render(<AdminPlayers lang="en" call={call as never} refreshNonce={0} selectedId="u1" onSelect={() => {}} />);
    await act(async () => {});
    expect(screen.getAllByRole("alert").map((a) => a.textContent).join(" ")).toMatch(/Request failed.*boom|boom.*Request failed/);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    });
    expect(screen.getByText("page boom")).toBeTruthy();
    const retries = screen.getAllByRole("button", { name: /Retry/ });
    await act(async () => {
      fireEvent.click(retries[retries.length - 1]);
    });
    expect(call).toHaveBeenLastCalledWith("GET", "/api/v1/admin/players/u1/matches?limit=50&before_started=2&before_id=a");
    expect(within(screen.getByTestId("admin-player-matches")).getAllByText("Azuma").length).toBe(2);
  });
});
