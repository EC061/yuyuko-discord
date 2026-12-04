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

function route(overviewStatus = 200) {
  vi.mocked(apiRequest).mockImplementation(async (_m: string, rawPath: string) => {
    const path = String(rawPath ?? "");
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

beforeEach(() => vi.mocked(apiRequest).mockReset());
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
});
