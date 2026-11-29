// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../lib/bridge", () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from "../lib/bridge";
import { ParityViews } from "./ParityViews";

const apiMock = vi.mocked(apiRequest);

const RECENT_PAYLOAD = {
  nickname: "Alpha",
  days: 7,
  since_date: "2026-11-22",
  summary: { pr: 1500, pr_color: "#0f0", win_rate: 55.5, win_rate_color: "#0f0", battles: 42 },
  ships: [{ ship_id: 1, tier: 10, name: "Yamato", battles: 10, win_rate: 60, avg_damage: 120000, pr: 1800 }],
};

const SHIP_PAYLOAD = {
  nickname: "Alpha",
  realm: "na",
  ship_tier: 10,
  ship_name: "Yamato",
  max_damage: 300000,
  max_frags: 6,
  pvp: { pr: 1800, win_rate: 60, battles: 10, avg_damage: 120000, avg_frags: 1.2, hit_ratio: 33 },
};

const OVERVIEW_PAYLOAD = {
  nickname: "Alpha",
  realm: "na",
  last_battle_str: "today",
  pvp: { pr: 1500, win_rate: 55, battles: 1000, avg_damage: 70000 },
  modes: {},
  top_ships: [],
};

function ok(body: unknown) {
  return { status: 200, ok: true, body };
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function searchButton() {
  return screen.getByRole("button", { name: /查询|Search|Loading|查询中/ });
}

beforeEach(() => {
  apiMock.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("ParityViews tab isolation", () => {
  it("does not render the recent payload with the ship layout after switching recent → ship", async () => {
    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/recent")) return ok(RECENT_PAYLOAD) as any;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="recent" defaultRealm="na" />);
    await screen.findByTestId("recent-result");

    // Type a nickname that must survive the tab switch (shared input).
    fireEvent.change(screen.getByPlaceholderText(/Player nickname/), { target: { value: "Bravo" } });

    rerender(<ParityViews lang="en" tab="ship" defaultRealm="na" />);

    expect(screen.queryByTestId("recent-result")).toBeNull();
    expect(screen.queryByTestId("ship-result")).toBeNull();
    expect(screen.getByText("Ready when you are")).toBeTruthy();
    expect((screen.getByPlaceholderText(/Player nickname/) as HTMLInputElement).value).toBe("Bravo");
  });

  it("does not feed a ship payload into the rank view after switching ship → rank", async () => {
    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/ship?")) return ok(SHIP_PAYLOAD) as any;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="ship" defaultRealm="na" />);
    fireEvent.change(screen.getByPlaceholderText(/Ship name/), { target: { value: "Yamato" } });
    fireEvent.click(searchButton());
    await screen.findByTestId("ship-result");

    // The old code crashed here reading `data.ship.tier` off the ship payload.
    rerender(<ParityViews lang="en" tab="rank" defaultRealm="na" />);

    expect(screen.queryByTestId("rank-result")).toBeNull();
    expect(screen.queryByTestId("ship-result")).toBeNull();
    // Shared ship query is kept across tabs.
    expect((screen.getByPlaceholderText(/Ship name/) as HTMLInputElement).value).toBe("Yamato");
  });

  it("drops a stale in-flight response that resolves after the tab changed", async () => {
    const pending = deferred<any>();
    apiMock.mockImplementation((_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return pending.promise;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="overview" defaultRealm="na" />);
    expect(apiMock).toHaveBeenCalledTimes(1);

    rerender(<ParityViews lang="en" tab="ship" defaultRealm="na" />);

    await act(async () => {
      pending.resolve(ok(OVERVIEW_PAYLOAD));
      await pending.promise;
    });

    expect(screen.queryByTestId("overview-result")).toBeNull();
    expect(screen.queryByTestId("ship-result")).toBeNull();
    // Loading must not be left stuck from the abandoned request.
    expect((searchButton() as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByText("Ready when you are")).toBeTruthy();
  });

  it("keeps the newest same-tab response when an older one resolves last (overview → ship → overview)", async () => {
    const first = deferred<any>();
    const second = deferred<any>();
    const queue = [first, second];
    apiMock.mockImplementation((_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return queue.shift()!.promise;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="overview" defaultRealm="na" />);
    rerender(<ParityViews lang="en" tab="ship" defaultRealm="na" />);
    rerender(<ParityViews lang="en" tab="overview" defaultRealm="na" />);
    expect(apiMock).toHaveBeenCalledTimes(2);

    // The stale first request resolves while the fresh one is still pending:
    // it must neither render nor clear the current request's loading state.
    await act(async () => {
      first.resolve(ok({ ...OVERVIEW_PAYLOAD, nickname: "StaleAlpha" }));
      await first.promise;
    });
    expect(screen.queryByText("StaleAlpha")).toBeNull();
    expect((searchButton() as HTMLButtonElement).disabled).toBe(true);

    await act(async () => {
      second.resolve(ok({ ...OVERVIEW_PAYLOAD, nickname: "FreshBravo" }));
      await second.promise;
    });
    expect(await screen.findByText("FreshBravo")).toBeTruthy();
    expect(screen.queryByText("StaleAlpha")).toBeNull();
    expect((searchButton() as HTMLButtonElement).disabled).toBe(false);
  });

  it("ignores a stale rejection after switching tabs and never leaves loading stuck", async () => {
    const pending = deferred<any>();
    apiMock.mockImplementation((_m, path: string) => {
      if (path.startsWith("/api/v1/stats/recent")) return pending.promise;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="recent" defaultRealm="na" />);
    rerender(<ParityViews lang="en" tab="clan" defaultRealm="na" />);

    await act(async () => {
      pending.reject(new Error("bridge exploded"));
      await pending.promise.catch(() => {});
    });

    expect(screen.queryByText(/bridge exploded/)).toBeNull();
    expect((searchButton() as HTMLButtonElement).disabled).toBe(false);
  });

  it("surfaces a rejected bridge call on the current tab and clears loading", async () => {
    apiMock.mockRejectedValue(new Error("network down"));
    render(<ParityViews lang="en" tab="recent" defaultRealm="na" />);
    await screen.findByText(/network down/);
    expect((searchButton() as HTMLButtonElement).disabled).toBe(false);
  });

  it("follows defaultRealm until the user picks a realm manually", async () => {
    apiMock.mockResolvedValue(ok(OVERVIEW_PAYLOAD) as any);
    const { rerender } = render(<ParityViews lang="en" tab="ship" defaultRealm="na" />);
    const select = () => screen.getByLabelText("Realm") as HTMLSelectElement;
    expect(select().value).toBe("na");

    rerender(<ParityViews lang="en" tab="ship" defaultRealm="eu" />);
    expect(select().value).toBe("eu");

    fireEvent.change(select(), { target: { value: "asia" } });
    rerender(<ParityViews lang="en" tab="ship" defaultRealm="na" />);
    expect(select().value).toBe("asia");
  });

  it("sends since_date for a custom start date on the recent tab", async () => {
    apiMock.mockResolvedValue(ok(RECENT_PAYLOAD) as any);
    render(<ParityViews lang="en" tab="recent" defaultRealm="na" />);
    await screen.findByTestId("recent-result");

    fireEvent.click(screen.getByRole("button", { name: /Custom Date/ }));
    const d = new Date();
    d.setDate(d.getDate() - 3);
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    fireEvent.change(screen.getByLabelText("Custom start date"), { target: { value: iso } });
    fireEvent.click(searchButton());

    await waitFor(() => {
      const last = apiMock.mock.calls.at(-1)?.[1] as string;
      expect(last).toContain(`since_date=${iso}`);
      expect(last).toContain("days=3");
    });
  });

  it("validates custom days without hitting the API", async () => {
    apiMock.mockResolvedValue(ok(RECENT_PAYLOAD) as any);
    render(<ParityViews lang="en" tab="recent" defaultRealm="na" />);
    await screen.findByTestId("recent-result");
    const callsBefore = apiMock.mock.calls.length;

    fireEvent.click(screen.getByRole("button", { name: /Custom Days/ }));
    fireEvent.change(screen.getByLabelText("Custom days"), { target: { value: "999" } });
    fireEvent.click(searchButton());

    await screen.findByText(/between 1 and 365/);
    expect(apiMock.mock.calls.length).toBe(callsBefore);
  });
});
