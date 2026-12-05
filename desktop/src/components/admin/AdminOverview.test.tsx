// @vitest-environment jsdom
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { AdminOverviewResponse } from "../../types";
import type { ApiEnvelope } from "../../lib/bridge";

vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactElement }) => (
      <div style={{ width: 600, height: 180 }}>{React.cloneElement(children, { width: 600, height: 180 } as never)}</div>
    ),
  };
});

import { AdminOverview } from "./AdminOverview";

const kpis = (over: Partial<AdminOverviewResponse["kpis"]["current"]> = {}) => ({
  session_activity: 10,
  matches: 40,
  finished_matches: 30,
  replay_matches: 15,
  replay_attach_rate: 0.5,
  ai_ready: 20,
  ai_failed: 5,
  ai_pending: 1,
  ai_fallback_state_ratio: 0.2,
  new_accounts: 2,
  ...over,
});

function payload(over: Partial<AdminOverviewResponse> = {}): AdminOverviewResponse {
  return {
    window: "7d",
    since: 0,
    until: 86400 * 2,
    scope: null,
    kpis: { current: kpis(), previous: kpis({ matches: 20, ai_fallback_state_ratio: 0.1, session_activity: 0 }) },
    series: [
      { day: 0, by_realm: { na: 3, eu: 1 }, matches: 4, finished: 4, replay: 2, replay_attach_rate: 0.5, ai_ready: 2, ai_failed: 1 },
      { day: 86400, by_realm: { na: 2 }, matches: 2, finished: 2, replay: 1, replay_attach_rate: 0.5, ai_ready: 1, ai_failed: 0 },
    ],
    wg_auth: { active: 3, expiring_7d: 1 },
    postgame_backlog: 2,
    db_bytes: 5 * 1024 * 1024,
    health: { process_local: true, llm: { enabled: true, model: "m", circuit_open: false, consecutive_failures: 0 }, worker: "ok", discord: "degraded" },
    ...over,
  };
}

const ok = (body: AdminOverviewResponse): ApiEnvelope<AdminOverviewResponse> => ({ status: 200, ok: true, body });

afterEach(() => cleanup());

describe("AdminOverview", () => {
  it("all-time window shows KPIs without deltas and weekly chart captions", async () => {
    const call = vi.fn().mockResolvedValue(
      ok(payload({ window: "all", bucket_sec: 7 * 86400, kpis: { current: kpis(), previous: null } }))
    );
    render(<AdminOverview lang="en" call={call as never} refreshNonce={0} />);
    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    await act(async () => {});
    expect(call).toHaveBeenLastCalledWith("GET", "/api/v1/admin/stats/overview?window=all");
    const matches = screen.getByTestId("admin-kpi-matches");
    expect(within(matches).getByText("40")).toBeTruthy();
    expect(matches.textContent).not.toContain("%");
    expect(screen.getAllByTestId(/^admin-kpi-/)).toHaveLength(6);
    expect(screen.getByRole("figure", { name: "Matches per week by realm" })).toBeTruthy();
    for (const label of ["90d", "1y"]) expect(screen.getByRole("button", { name: label })).toBeTruthy();
  });

  it("renders KPIs with direction-aware deltas, charts and health", async () => {
    const call = vi.fn().mockResolvedValue(ok(payload()));
    render(<AdminOverview lang="en" call={call as never} refreshNonce={0} />);
    await act(async () => {});
    expect(call).toHaveBeenCalledWith("GET", "/api/v1/admin/stats/overview?window=7d");
    const matches = screen.getByTestId("admin-kpi-matches");
    expect(within(matches).getByText("40")).toBeTruthy();
    expect(matches.textContent).toContain("+100%");
    expect(matches.textContent).toContain("increase, better");
    // Fallback ratio went up: shown as a regression (danger colour), with points not %
    const fbTile = screen.getByTestId("admin-kpi-fallback");
    expect(fbTile.textContent).toContain("+10.0 pts");
    expect(fbTile.textContent).toContain("increase, worse");
    expect(fbTile.querySelector("span[style*='var(--danger)']")).toBeTruthy();
    // Previous 0 → absolute delta, no divide-by-zero
    expect(screen.getByTestId("admin-kpi-sessions").textContent).toContain("+10");
    expect(screen.getByRole("figure", { name: "Matches per day by realm" })).toBeTruthy();
    const health = screen.getByTestId("admin-health");
    expect(within(health).getByText("2 matches")).toBeTruthy();
    expect(within(health).getByText("5.0 MB")).toBeTruthy();
    expect(screen.getByText("(this server process)")).toBeTruthy();
  });

  it("switching the window refetches and ignores a slower earlier response", async () => {
    let resolveFirst: (v: ApiEnvelope<AdminOverviewResponse>) => void = () => {};
    const call = vi
      .fn()
      .mockImplementationOnce(() => new Promise((r) => (resolveFirst = r)))
      .mockResolvedValueOnce(ok(payload({ window: "30d", kpis: { current: kpis({ matches: 999 }), previous: kpis() } })));
    render(<AdminOverview lang="en" call={call as never} refreshNonce={0} />);
    fireEvent.click(screen.getByRole("button", { name: "30d" }));
    await act(async () => {});
    expect(call).toHaveBeenLastCalledWith("GET", "/api/v1/admin/stats/overview?window=30d");
    expect(within(screen.getByTestId("admin-kpi-matches")).getByText("999")).toBeTruthy();
    await act(async () => resolveFirst(ok(payload())));
    expect(within(screen.getByTestId("admin-kpi-matches")).getByText("999")).toBeTruthy();
  });

  it("shows an error with retry, and empty states without data", async () => {
    const call = vi
      .fn()
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(ok(payload({ series: [{ day: 0, by_realm: {}, matches: 0, finished: 0, replay: 0, replay_attach_rate: null, ai_ready: 0, ai_failed: 0 }] })));
    render(<AdminOverview lang="zh" call={call as never} refreshNonce={0} />);
    await act(async () => {});
    expect(screen.getByRole("alert").textContent).toContain("请求失败");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /重试/ }));
    });
    expect(screen.getAllByText("此时间段内没有数据").length).toBeGreaterThan(0);
  });

  it("scoped view passes account_id and labels the scope", async () => {
    const scope = { account_id: "acc1", binding_owner_id: "app:acc1", label: "Captain", bindings: [] };
    const call = vi.fn().mockResolvedValue(ok(payload({ scope })));
    render(<AdminOverview lang="en" call={call as never} accountId="acc1" refreshNonce={0} />);
    await act(async () => {});
    expect(call).toHaveBeenCalledWith("GET", "/api/v1/admin/stats/overview?window=7d&account_id=acc1");
    expect(screen.getByText("Scoped to: Captain")).toBeTruthy();
    expect(screen.queryByRole("figure", { name: "AI review outcome per day" })).toBeNull();
  });

  it("refresh keeps numbers (dimmed) while refetching; language switch doesn't refetch", async () => {
    let resolve2: (v: ApiEnvelope<AdminOverviewResponse>) => void = () => {};
    const call = vi
      .fn()
      .mockResolvedValueOnce(ok(payload()))
      .mockImplementationOnce(() => new Promise((r) => (resolve2 = r)));
    const { rerender } = render(<AdminOverview lang="en" call={call as never} refreshNonce={0} />);
    await act(async () => {});
    rerender(<AdminOverview lang="en" call={call as never} refreshNonce={1} />);
    await act(async () => {});
    expect(call).toHaveBeenCalledTimes(2);
    expect(within(screen.getByTestId("admin-kpi-matches")).getByText("40")).toBeTruthy();
    await act(async () => resolve2(ok(payload({ kpis: { current: kpis({ matches: 41 }), previous: kpis() } }))));
    expect(within(screen.getByTestId("admin-kpi-matches")).getByText("41")).toBeTruthy();
    rerender(<AdminOverview lang="zh" call={call as never} refreshNonce={1} />);
    await act(async () => {});
    expect(call).toHaveBeenCalledTimes(2);
  });

  it("decrease of a down-is-good metric reads as better; 404 shows the old-server text", async () => {
    const call = vi
      .fn()
      .mockResolvedValueOnce(ok(payload({ kpis: { current: kpis({ ai_fallback_state_ratio: 0.1 }), previous: kpis({ ai_fallback_state_ratio: 0.3 }) } })))
      .mockResolvedValueOnce({ status: 404, ok: false, body: { detail: "Not Found" } });
    const { rerender } = render(<AdminOverview lang="en" call={call as never} refreshNonce={0} />);
    await act(async () => {});
    const tile = screen.getByTestId("admin-kpi-fallback");
    expect(tile.textContent).toContain("decrease, better");
    expect(tile.querySelector("span[style*='var(--success)']")).toBeTruthy();
    rerender(<AdminOverview lang="en" call={call as never} refreshNonce={1} />);
    await act(async () => {});
    expect(screen.getByRole("alert").textContent).toContain("Not available on this server");
  });

  it("health shows disabled LLM / open circuit, localised worker states; scoped WG tile has no delta", async () => {
    const health = { process_local: true, llm: { enabled: true, model: "m", circuit_open: true, consecutive_failures: 3 }, worker: "disabled", discord: "ok" };
    const scope = { account_id: "a", binding_owner_id: "app:a", label: "A", bindings: [] };
    const call = vi.fn().mockResolvedValue(ok(payload({ health, scope })));
    render(<AdminOverview lang="zh" call={call as never} accountId="a" refreshNonce={0} />);
    await act(async () => {});
    const h = screen.getByTestId("admin-health");
    expect(within(h).getByText("已熔断")).toBeTruthy();
    expect(within(h).getByText("未启用")).toBeTruthy();
    expect(within(h).getByText("正常")).toBeTruthy();
    const wg = screen.getByTestId("admin-kpi-wg");
    expect(wg.textContent).not.toContain("较上期");
  });
});
