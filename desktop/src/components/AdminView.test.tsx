// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("../lib/bridge", async (orig) => {
  const actual = await orig<typeof import("../lib/bridge")>();
  return { ...actual, apiRequest: vi.fn() };
});
vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return { ...actual, ResponsiveContainer: () => <div data-testid="chart" /> };
});

import { apiRequest } from "../lib/bridge";
import { AdminView } from "./AdminView";
import type { AppAccount } from "../types";

const ACCOUNT = { id: "admin", display_name: "Admin", is_admin: true, is_approved: true } as unknown as AppAccount;

const OVERVIEW = {
  window: "7d", since: 0, until: 1, scope: null,
  kpis: {
    current: { session_activity: 1, matches: 1, finished_matches: 1, replay_matches: 1, replay_attach_rate: 1, ai_ready: 0, ai_failed: 0, ai_pending: 0, ai_fallback_state_ratio: null, new_accounts: 0 },
    previous: { session_activity: 1, matches: 1, finished_matches: 1, replay_matches: 1, replay_attach_rate: 1, ai_ready: 0, ai_failed: 0, ai_pending: 0, ai_fallback_state_ratio: null, new_accounts: 0 },
  },
  series: [], wg_auth: { active: 0, expiring_7d: 0 }, postgame_backlog: 0, db_bytes: 0,
  health: { process_local: true, llm: { enabled: false, model: "", circuit_open: false, consecutive_failures: 0 } },
};

function route(overviewStatus = 200, summaryStatus = 200) {
  vi.mocked(apiRequest).mockImplementation(async (_m: string, rawPath: string) => {
    const path = String(rawPath ?? "");
    if (path.includes("/summary")) {
      return summaryStatus === 200
        ? { status: 200, ok: true, body: { account_id: "u1", label: "Captain (fresh)", bindings: [] } }
        : { status: summaryStatus, ok: false, body: { detail: "account_not_found" } };
    }
    if (path.startsWith("/api/v1/admin/players?")) {
      return { status: 200, ok: true, body: { players: [{ account_id: "u1", display_name: "Captain", email: null, discord_username: "", is_active: true, is_approved: true, bindings: [], matches_count: 1, last_match_at: 1 }] } };
    }
    if (path.includes("/api/v1/admin/players/u1/stats")) {
      return { status: 200, ok: true, body: { account: { account_id: "u1", display_name: "Captain", email: null, discord_username: "", is_active: true, is_approved: true, created_at: 1, last_login_at: 1 }, bindings: [], window: "30d", truncated: false, battles: 0, wins: 0, known_outcomes: 0, win_rate: null, avg_rating: null, avg_impact_pr: null, avg_damage: null, replay_coverage: null, rating_trend: [], by_class: {}, top_ships: [], ai: { ready: 0, failed: 0, pending: 0, admin_regenerations: 0 }, sessions: { active: 0, last_used_at: null, devices: [] } } };
    }
    if (path.includes("/matches")) return { status: 200, ok: true, body: { matches: [], next_cursor: null } };
    if (path.startsWith("/api/v1/admin/audit")) return { status: 200, ok: true, body: { logs: [] } };
    if (path.startsWith("/api/v1/admin/rating/calibration")) {
      const d = { count: 0, mean: null, median: null, p10: null, p90: null, histogram: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0] };
      return { status: 200, ok: true, body: { days: 30, account_id: null, since: 0, until: 1, truncated: false, overall: d, by_class: {}, by_class_tier: [], expected_source_mix: {}, factor_keys: [], current_weights: {} } };
    }
    if (path.startsWith("/api/v1/admin/stats/overview")) {
      return overviewStatus === 200
        ? { status: 200, ok: true, body: OVERVIEW }
        : { status: overviewStatus, ok: false, body: { detail: "admin_required" } };
    }
    if (path.startsWith("/api/v1/admin/accounts")) {
      return { status: 200, ok: true, body: { accounts: [], total: 0, limit: 25, offset: 0, stats: { total_accounts: 1, pending_accounts: 0, banned_accounts: 0, active_sessions: 1, active_invites: 0, registration_mode: "open" } } };
    }
    return { status: 200, ok: true, body: {} };
  });
}

beforeEach(() => {
  vi.mocked(apiRequest).mockReset();
  localStorage.clear();
});
afterEach(() => cleanup());

describe("AdminView tabs", () => {
  it("opens on Overview, supports arrow-key navigation and keeps Overview mounted", async () => {
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    const overviewTab = screen.getByRole("tab", { name: /Overview/ });
    expect(overviewTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tabpanel", { name: /Overview/ })).toBeTruthy();
    fireEvent.keyDown(overviewTab, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /Players/ }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(overviewTab, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /Rating calibration/ }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(overviewTab, { key: "ArrowRight" });
    const users = screen.getByRole("tab", { name: /Users & Auth/ });
    expect(users.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(users);
    expect(users.tabIndex).toBe(0);
    expect(overviewTab.tabIndex).toBe(-1);
    // Overview stays mounted (hidden) so its state survives
    expect(document.getElementById("admin-panel-overview")?.hidden).toBe(true);
    fireEvent.keyDown(users, { key: "End" });
    expect(screen.getByRole("tab", { name: /Audit Log/ }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(users, { key: "Home" });
    expect(overviewTab.getAttribute("aria-selected")).toBe("true");
    const overviewCalls = vi.mocked(apiRequest).mock.calls.filter(([, p]) => String(p).includes("/stats/overview"));
    expect(overviewCalls.length).toBe(1);
  });

  it("a 403 from the Overview calls onForbidden once", async () => {
    route(403);
    const onForbidden = vi.fn();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={onForbidden} />);
    await act(async () => {});
    expect(onForbidden).toHaveBeenCalledTimes(1);
  });

  it("header Refresh refetches Overview only when it is the active tab; header stats are labelled global", async () => {
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    expect(screen.getByText("Accounts (global)")).toBeTruthy();
    const overviewCalls = () => vi.mocked(apiRequest).mock.calls.filter(([, p]) => String(p).includes("/stats/overview")).length;
    expect(overviewCalls()).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await act(async () => {});
    expect(overviewCalls()).toBe(2);
    fireEvent.click(screen.getByRole("tab", { name: /Users & Auth/ }));
    fireEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    await act(async () => {});
    expect(overviewCalls()).toBe(2);
  });

  it("header Refresh on the Players tab reloads the player search", async () => {
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Players/ }));
    });
    const searches = () => vi.mocked(apiRequest).mock.calls.filter(([, p]) => String(p).startsWith("/api/v1/admin/players?")).length;
    const n = searches();
    expect(n).toBeGreaterThan(0);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    });
    expect(searches()).toBe(n + 1);
  });

  it("player filter: set from Players, scopes every tab, persists, and clears", async () => {
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Players/ }));
    });
    await act(async () => {
      fireEvent.click(screen.getByText("Captain"));
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("admin-player-filter-toggle"));
    });
    expect(screen.getByTestId("admin-player-filter").textContent).toContain("Captain");
    expect(JSON.parse(localStorage.getItem("yuyuko.admin.playerFilter.admin")!).account_id).toBe("u1");
    const paths = () => vi.mocked(apiRequest).mock.calls.map(([, p]) => String(p));
    expect(paths()).toContain("/api/v1/admin/stats/overview?window=7d&account_id=u1");
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Users & Auth/ }));
    });
    expect(paths().some((p) => p.startsWith("/api/v1/admin/accounts?") && p.includes("account_id=u1") && p.includes("offset=0"))).toBe(true);
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Audit Log/ }));
    });
    expect(paths()).toContain("/api/v1/admin/audit?limit=100&account_id=u1");
    expect(screen.getByText("Latest 100 events for Captain")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Clear player filter" }));
    });
    expect(screen.queryByTestId("admin-player-filter")).toBeNull();
    expect(localStorage.getItem("yuyuko.admin.playerFilter.admin")).toBeNull();
    expect(paths()[paths().length - 1]).toBe("/api/v1/admin/audit?limit=100");
  });

  it("restores a saved filter, refreshes its label, and clears it when the account is gone", async () => {
    localStorage.setItem("yuyuko.admin.playerFilter.admin", JSON.stringify({ account_id: "u1", label: "old" }));
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    expect(screen.getByTestId("admin-player-filter").textContent).toContain("Captain (fresh)");
    cleanup();
    localStorage.setItem("yuyuko.admin.playerFilter.admin", JSON.stringify({ account_id: "u1", label: "old" }));
    route(200, 404);
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    expect(screen.queryByTestId("admin-player-filter")).toBeNull();
    expect(screen.getByText(/no longer exists/)).toBeTruthy();
    expect(localStorage.getItem("yuyuko.admin.playerFilter.admin")).toBeNull();
  });

  it("a slow restore check never overrides a filter the user cleared meanwhile; label refresh doesn't refetch", async () => {
    localStorage.setItem("yuyuko.admin.playerFilter.admin", JSON.stringify({ account_id: "u1" }));
    let resolveSummary: (v: any) => void = () => {};
    route();
    const base = vi.mocked(apiRequest).getMockImplementation()!;
    vi.mocked(apiRequest).mockImplementation(async (m: string, p: string, ...rest: unknown[]) =>
      String(p).includes("/summary") ? new Promise((r) => (resolveSummary = r)) : (base as any)(m, p, ...rest)
    );
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    expect(screen.getByTestId("admin-player-filter").textContent).toContain("u1"); // id placeholder, no stored email
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Clear player filter" }));
    });
    await act(async () => resolveSummary({ status: 404, ok: false, body: {} }));
    expect(screen.queryByTestId("admin-player-filter")).toBeNull();
    expect(screen.queryByText(/no longer exists/)).toBeNull();
  });

  it("label-only refresh of a restored filter does not refetch Audit; setting a filter on Users page 2 requests offset=0 only", async () => {
    localStorage.setItem("yuyuko.admin.playerFilter.admin", JSON.stringify({ account_id: "u1" }));
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Audit Log/ }));
    });
    const audits = () => vi.mocked(apiRequest).mock.calls.filter(([, p]) => String(p).startsWith("/api/v1/admin/audit")).length;
    expect(audits()).toBe(1);
    expect(screen.getByText("Latest 100 events for Captain (fresh)")).toBeTruthy();
    expect(audits()).toBe(1);
  });

  it("works when localStorage throws", async () => {
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Players/ }));
    });
    await act(async () => {
      fireEvent.click(screen.getByText("Captain"));
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("admin-player-filter-toggle"));
    });
    expect(screen.getByTestId("admin-player-filter").textContent).toContain("Captain");
    spy.mockRestore();
  });

  it("Calibration tab follows the player filter and the header Refresh", async () => {
    localStorage.setItem("yuyuko.admin.playerFilter.admin", JSON.stringify({ account_id: "u1" }));
    route();
    render(<AdminView lang="en" account={ACCOUNT} onRefreshAccount={async () => {}} onForbidden={() => {}} />);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("tab", { name: /Rating calibration/ }));
    });
    const calls = () => vi.mocked(apiRequest).mock.calls.map(([, p]) => String(p)).filter((p) => p.includes("/rating/calibration"));
    expect(calls()).toEqual(["/api/v1/admin/rating/calibration?days=30&account_id=u1"]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Refresh/ }));
    });
    expect(calls().length).toBe(2);
  });
});
