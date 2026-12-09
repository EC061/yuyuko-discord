// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../lib/bridge", () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from "../lib/bridge";
import { VIEW_CACHE_REFRESH_MS, writeViewCache } from "../lib/viewCache";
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
  window.localStorage.clear();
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

    await screen.findByText(/between 1 and 60/);
    expect(apiMock.mock.calls.length).toBe(callsBefore);
  });

  it("renders dual Rating + Ship-Norm/Classic PR, Class Summary, Provenance explainer, and Yuyuko rank header", async () => {
    const richOverview = {
      ...OVERVIEW_PAYLOAD,
      pvp: {
        pr: 1520,
        ship_norm_pr: 1790,
        impact_rating: 8.15,
        win_rate: 56.8,
        battles: 1200,
        avg_damage: 84000,
      },
      class_summary: [
        { ship_type: "Destroyer", battles: 420, win_rate: 59.5, avg_damage: 62000, pr: 1680, ship_norm_pr: 1910, impact_rating: 8.6 },
      ],
      pr_provenance: { source: "wows_numbers", exact_ships: 138, total_ships: 142, fallback_ships: 4 },
      replay_impact: { impact_pr: 1980, impact_rating: 8.7, replay_battles: 12, api_battles: 30, provisional: true },
    };

    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return ok(richOverview) as any;
      if (path.startsWith("/api/v1/stats/ship-rank")) {
        return ok({
          ship: { tier: 10, name: "Yamato" },
          realm: "na",
          is_global: true,
          pr_source_label: "yuyuko",
          entries: [{ nickname: "TopAce", clan_tag: "YYK", battles: 200, win_rate: 65, avg_damage: 148000, pr: 2700 }],
        }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="overview" defaultRealm="na" />);
    await screen.findByTestId("overview-result");

    expect(screen.getByText("8.15")).toBeTruthy();
    expect(screen.getByText("1,790")).toBeTruthy();
    expect(screen.getByText("1520")).toBeTruthy();
    expect(screen.getByTestId("replay-impact-chip")).toBeTruthy();
    expect(screen.getByTestId("class-summary-card")).toBeTruthy();
    expect(screen.getByText(/138\/142 exact/)).toBeTruthy();

    fireEvent.click(screen.getByTestId("why-prs-differ-btn"));
    expect(screen.getByTestId("why-prs-differ-popover")).toBeTruthy();

    rerender(<ParityViews lang="en" tab="rank" defaultRealm="na" />);
    fireEvent.change(screen.getByPlaceholderText(/Ship name/), { target: { value: "Yamato" } });
    fireEvent.click(searchButton());
    await screen.findByTestId("rank-result");
    expect(screen.getByText("PR (Yuyuko)")).toBeTruthy();
  });

  it("serves fresh (<5m) cached overview & recent instantaneously with zero API calls across tab switches", async () => {
    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return ok(OVERVIEW_PAYLOAD) as any;
      if (path.startsWith("/api/v1/stats/recent")) return ok(RECENT_PAYLOAD) as any;
      throw new Error(`unexpected ${path}`);
    });

    const { rerender } = render(<ParityViews lang="en" tab="overview" defaultRealm="na" accountId="u-cache" />);
    await screen.findByTestId("overview-result");
    expect(apiMock).toHaveBeenCalledTimes(1);

    rerender(<ParityViews lang="en" tab="recent" defaultRealm="na" accountId="u-cache" />);
    await screen.findByTestId("recent-result");
    expect(apiMock).toHaveBeenCalledTimes(2);

    // Switching back to overview or recent within 5 minutes serves cached info instantaneously with 0 new requests
    rerender(<ParityViews lang="en" tab="overview" defaultRealm="na" accountId="u-cache" />);
    expect(screen.getByTestId("overview-result")).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(2);

    rerender(<ParityViews lang="en" tab="recent" defaultRealm="na" accountId="u-cache" />);
    expect(screen.getByTestId("recent-result")).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(2);
  });

  it("serves >=5m-old cached overview instantaneously and refreshes in background with refresh=true", async () => {
    const staleMs = Date.now() - VIEW_CACHE_REFRESH_MS - 5_000;
    window.localStorage.setItem(
      "wsp.viewcache.v1.u-swr.overview:en:bound",
      JSON.stringify({ data: { ...OVERVIEW_PAYLOAD, nickname: "CachedAlpha" }, fetchedAt: staleMs, savedAt: staleMs })
    );

    const pending = deferred<any>();
    apiMock.mockImplementation((_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return pending.promise;
      throw new Error(`unexpected ${path}`);
    });

    render(<ParityViews lang="en" tab="overview" defaultRealm="na" accountId="u-swr" />);
    // Cached content appears immediately while refresh runs in background
    expect(screen.getByText("CachedAlpha")).toBeTruthy();
    await waitFor(() => {
      expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/stats/overview?lang=en&refresh=true");
    });

    await act(async () => {
      pending.resolve(ok({ ...OVERVIEW_PAYLOAD, nickname: "FreshAlpha", cached_at: Math.floor(Date.now() / 1000) }));
      await pending.promise;
    });
    expect(await screen.findByText("FreshAlpha")).toBeTruthy();
  });

  it("evicts cached overview and clears display when background refresh returns 403 hidden_profile", async () => {
    const staleMs = Date.now() - VIEW_CACHE_REFRESH_MS - 5_000;
    window.localStorage.setItem(
      "wsp.viewcache.v1.u-hid.overview:en:bound",
      JSON.stringify({ data: { ...OVERVIEW_PAYLOAD, nickname: "SoonHidden" }, fetchedAt: staleMs, savedAt: staleMs })
    );

    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) {
        return { status: 403, ok: false, body: { detail: "hidden_profile" } } as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    render(<ParityViews lang="en" tab="overview" defaultRealm="na" accountId="u-hid" />);
    await waitFor(() => {
      expect(screen.queryByText("SoonHidden")).toBeNull();
    });
    expect(screen.getByText(/hidden_profile/)).toBeTruthy();
    expect(window.localStorage.getItem("wsp.viewcache.v1.u-hid.overview:en:bound")).toBeNull();
  });

  it("uses 5-minute cache for repeat Ship searches and exposes Refresh for forced live fetch", async () => {
    const SHIP_PAYLOAD = {
      realm: "na",
      account_id: 1001,
      nickname: "Cap",
      clan_tag: "SQ8",
      ship_id: 4179605456,
      ship_name: "Satsuma",
      ship_tier: 11,
      ship_type: "Battleship",
      ship_icon: "",
      cached_at: Math.floor(Date.now() / 1000),
      pvp: {
        battles: 20,
        win_rate: 60.0,
        avg_damage: 150000,
        avg_frags: 1.5,
        avg_xp: 2000,
        survival_rate: 55.0,
        kd: 3.3,
        main_accuracy: 32.0,
        pr: 1700,
        pr_int: 1700,
        pr_label: "Great",
        pr_color: "#22c55e",
        ship_norm_pr: 1700,
        impact_pr: 1700,
        impact_rating: 7.5,
        impact_rating_color: "#22c55e",
        max_damage: 250000,
        max_frags: 5,
        max_xp: 3100,
      },
      pr_provenance: {
        source: "wows_numbers",
        fetched_at: Math.floor(Date.now() / 1000),
        is_fallback: false,
        total_ships: 1,
        exact_ships: 1,
        fallback_ships: 0,
        unrated_ships: 0,
        covered_battles: 20,
        total_battles: 20,
      },
    };
    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/ship")) return ok(SHIP_PAYLOAD) as any;
      throw new Error(`unexpected ${path}`);
    });

    render(<ParityViews lang="en" tab="ship" defaultRealm="na" accountId="u-ship" />);
    fireEvent.change(screen.getByPlaceholderText(/Ship name/), { target: { value: "Satsuma" } });
    fireEvent.click(searchButton());
    await screen.findByText(/Satsuma/);
    expect(apiMock).toHaveBeenCalledTimes(1);
    expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/stats/ship?ship_query=Satsuma&lang=en");

    // Repeat Search within 5m serves cache with 0 additional API calls
    fireEvent.click(searchButton());
    expect(apiMock).toHaveBeenCalledTimes(1);

    // Explicit Refresh button forces ?refresh=true
    fireEvent.click(screen.getByRole("button", { name: /^Refresh$/ }));
    await waitFor(() => {
      expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/stats/ship?ship_query=Satsuma&lang=en&refresh=true");
    });
  });

  it("renders backend Rating v2 on overview top_ships & modes and respects impact_pr_color", async () => {
    const overviewWithV2 = {
      ...OVERVIEW_PAYLOAD,
      modes: {
        pvp_solo: {
          battles: 20,
          win_rate: 60.0,
          avg_damage: 110000,
          pr: 1700,
          pr_color: "#2b7a0b",
          ship_norm_pr: 1850,
          ship_norm_pr_color: "#00a699",
          impact_rating: 8.1,
          impact_rating_color: "#00a699",
        },
      },
      top_ships: [
        {
          ship_id: 33001,
          tier: 11,
          name: "Clausewitz",
          battles: 1,
          win_rate: 100.0,
          avg_damage: 139198,
          pr: 3170,
          pr_color: "#8b0dc5",
          impact_pr: 2317,
          impact_pr_color: "#b832e6",
          impact_rating: 8.9,
          impact_rating_color: "#b832e6",
        },
        {
          ship_id: 33002,
          tier: 10,
          name: "ClosePrShip",
          battles: 5,
          win_rate: 52.0,
          avg_damage: 80000,
          pr: 1350,
          pr_color: "#42a800",
          impact_pr: 1345,
          impact_pr_color: "#d48b00",
          impact_rating: null,
          impact_rating_color: "#64748b",
        },
      ],
    };
    apiMock.mockImplementation(async (_m, path: string) => {
      if (path.startsWith("/api/v1/stats/overview")) return ok(overviewWithV2) as any;
      throw new Error(`unexpected ${path}`);
    });

    render(<ParityViews lang="en" tab="overview" defaultRealm="na" accountId="u-v2" />);
    await screen.findByTestId("overview-result");

    // Modes card shows backend Rating v2 + Ship-Norm PR
    expect(screen.getByText("8.1")).toBeTruthy();
    expect(screen.getByText(/1850 PR/)).toBeTruthy();
    // Top ship shows backend Rating v2 (8.9, never inflated 10.0) and dual PR stack
    expect(screen.getByText("8.9")).toBeTruthy();
    expect(screen.getByText("2317")).toBeTruthy();
    expect(screen.getByText("WN 3170")).toBeTruthy();
    // When |impact_pr - pr| < 15, renders impact_pr with impact_pr_color (not classic pr_color)
    const closePrEl = screen.getByText("1345");
    expect(closePrEl.style.color).toBe("rgb(212, 139, 0)");
    // Fallback rating for impact_rating: null ignores server #64748b grey placeholder
    const fallbackBadge = screen.getByText("6.0");
    expect(fallbackBadge.style.background).not.toBe("rgb(100, 116, 139)");
  });
});
