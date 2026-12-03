// @vitest-environment jsdom
import React from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../lib/bridge", () => ({
  apiRequest: vi.fn(),
}));

import { apiRequest } from "../../lib/bridge";
import {
  VIEW_CACHE_REFRESH_MS,
  bumpViewCacheSessionGen,
  clearAllViewCaches,
  readViewCache,
  writeViewCache,
} from "../../lib/viewCache";
import { FestiveView } from "./FestiveView";

const apiMock = vi.mocked(apiRequest);

function makeSnapshot(gold: number, fetchedAtSec: number) {
  return {
    season: {
      season_id: "15.11",
      patch: "15.11",
      title_zh: "扫雪与圣诞船池",
      title_en: "Festive Snowflakes & Santa Pool",
      rollover_rule: "proportional",
      currencies: { USD: { symbol: "$", minor_unit: 100 } },
      birthday_coupon: { enabled: false },
      coupons: {},
      containers: {
        santas_gift: { name_zh: "小箱", name_en: "Gift", price_dubs: 250, pity: 100 },
        santas_mega_gift: { name_zh: "大箱", name_en: "Mega", price_dubs: 1250, pity: 15 },
        santas_ultra_gift: { name_zh: "超大箱", name_en: "Ultra", price_dubs: 2500, pity: 7 },
      },
      nested_containers: {},
      stochastic_containers: {},
      tech_tree_estimates: {},
    },
    target: {
      realm: "na",
      account_id: 1001,
      nickname: "AuthedCap",
      clan_tag: "SQ8",
      mode: "authorized",
      auth_status: "active",
      stale: false,
      fetched_at: fetchedAtSec,
      cache_ttl_s: 300,
      hidden_profile: false,
      caveats: [],
      excluded_count: 0,
    },
    private_wallet: { gold, credits: 1000000, free_xp: 50000 },
    sold_tech_tree_ships: [],
    snowflakes: {
      total_port_ships: 100,
      eligible_tier5_plus: 80,
      per_tier: [
        { tier: 10, label: "X", count: 10, resource: "festive_tokens", per_ship_base: 1, subtotal_base: 10 },
      ],
      resources: {
        coal: { base: 10000, selected_pct: 10, selected_total: 11000, bonus_tiers: [] },
        steel: { base: 1000, selected_pct: 10, selected_total: 1100, bonus_tiers: [] },
        research_points: { base: 0, selected_pct: 0, selected_total: 0, bonus_tiers: [] },
        festive_tokens: 10,
      },
      fast_clear: {
        extra_clears_per_1000_bxp: 4,
        clears_per_battle: 5,
        estimated_battles: 16,
      },
      token_redemptions: {
        max_mega: { mega_boxes: 2, gift_boxes: 0, expected_ships_open_pool: 0.32 },
        all_gift: { gift_boxes: 10, expected_ships_open_pool: 0.25 },
        all_credits: { credits: 1000000 },
      },
    },
    santa_pool: {
      total_ships: 145,
      owned_ships: 50,
      remaining_ships: 95,
      progress_pct: 34.48,
      rates: {
        santas_gift: { total_ship_chance: 0.025, by_pool: {} },
        santas_mega_gift: { total_ship_chance: 0.16, by_pool: {} },
        santas_ultra_gift: { total_ship_chance: 0.32, by_pool: {} },
      },
      pools: { tier_5_7: [], tier_8_9: [], tier_10_rare: [] },
      golden_pool: [],
    },
  };
}

beforeEach(() => {
  apiMock.mockReset();
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
});

describe("FestiveView persistent 5-minute SWR cache", () => {
  it("renders a fresh cached authorized snapshot instantaneously with zero API calls and no unauth flash", () => {
    const nowSec = Math.floor(Date.now() / 1000);
    writeViewCache("acc-1", "festive:snapshot:default", makeSnapshot(4321, nowSec - 30), (nowSec - 30) * 1000);
    writeViewCache("acc-1", "festive:wg-auth", [{ realm: "na", account_id: 1001, nickname: "AuthedCap", status: "active" }], Date.now() - 30_000);

    render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-1"
      />
    );

    expect(screen.getByText(/AuthedCap/)).toBeTruthy();
    expect(screen.getByText(/已授权港口/)).toBeTruthy();
    expect(screen.queryByText(/正在加载港口与圣诞船池/)).toBeNull();
    expect(screen.queryByText(/未授权估算/)).toBeNull();
    expect(apiMock).not.toHaveBeenCalled();
  });

  it("serves a >=5-minute-old cached snapshot instantaneously and refreshes without consuming manual cooldown", async () => {
    const staleMs = Date.now() - VIEW_CACHE_REFRESH_MS - 10_000;
    const staleSec = Math.floor(staleMs / 1000);
    const freshSec = Math.floor(Date.now() / 1000);
    // Simulate a snapshot that was cached >5m ago (both fetchedAt and savedAt are >5m old)
    window.localStorage.setItem(
      "wsp.viewcache.v1.acc-1.festive:snapshot:default",
      JSON.stringify({ data: makeSnapshot(1111, staleSec), fetchedAt: staleMs, savedAt: staleMs })
    );
    window.localStorage.setItem(
      "wsp.viewcache.v1.acc-1.festive:wg-auth",
      JSON.stringify({ data: [], fetchedAt: staleMs, savedAt: staleMs })
    );

    let resolveSnap!: (v: any) => void;
    const snapPromise = new Promise((res) => {
      resolveSnap = res;
    });
    apiMock.mockImplementation((_m, path: string) => {
      if (path === "/api/v1/festive/snapshot") return snapPromise as any;
      if (path.startsWith("/api/v1/festive/snapshot?refresh=true")) {
        return Promise.resolve({
          status: 200,
          ok: true,
          body: {
            ...makeSnapshot(9999, freshSec),
            target: { ...makeSnapshot(9999, freshSec).target, nickname: "ManualSyncCap" },
          },
        }) as any;
      }
      if (path === "/api/v1/wg-auth/accounts") {
        return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-1"
      />
    );

    // Cached snapshot is visible IMMEDIATELY while background SWR runs WITHOUT refresh=true
    expect(screen.getByText(/AuthedCap/)).toBeTruthy();
    expect(screen.queryByText(/正在加载港口与圣诞船池/)).toBeNull();
    await waitFor(() => {
      expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/festive/snapshot");
    });
    expect(apiMock).not.toHaveBeenCalledWith("GET", "/api/v1/festive/snapshot?refresh=true");

    await act(async () => {
      resolveSnap({
        status: 200,
        ok: true,
        body: {
          ...makeSnapshot(8888, freshSec),
          target: { ...makeSnapshot(8888, freshSec).target, nickname: "UpdatedCap" },
        },
      });
      await snapPromise;
    });

    expect(await screen.findByText(/UpdatedCap/)).toBeTruthy();

    // Clicking manual Sync Port immediately after background SWR DOES send refresh=true
    fireEvent.click(screen.getByRole("button", { name: /同步港口/ }));
    await waitFor(() => {
      expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/festive/snapshot?refresh=true&realm=na&account_id=1001");
    });
    expect(await screen.findByText(/ManualSyncCap/)).toBeTruthy();
  });

  it("does not write private port data back to localStorage if logout happens while request is in flight", async () => {
    let resolveSnap!: (v: any) => void;
    const snapPromise = new Promise((res) => {
      resolveSnap = res;
    });
    apiMock.mockImplementation((_m, path: string) => {
      if (path.startsWith("/api/v1/festive/snapshot")) return snapPromise as any;
      if (path === "/api/v1/wg-auth/accounts") {
        return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-logout"
      />
    );

    await waitFor(() => {
      expect(apiMock).toHaveBeenCalledWith("GET", "/api/v1/festive/snapshot");
    });

    // Simulate logout before response lands
    bumpViewCacheSessionGen();
    clearAllViewCaches();

    await act(async () => {
      resolveSnap({
        status: 200,
        ok: true,
        body: makeSnapshot(77777, Math.floor(Date.now() / 1000)),
      });
      await snapPromise;
    });

    expect(readViewCache("acc-logout", "festive:snapshot:default")).toBeNull();
  });

  it("does not perpetually refetch on remount when server returned target.stale=true", async () => {
    const oldSec = Math.floor((Date.now() - 86_400_000) / 1000);
    const staleSnap = makeSnapshot(1234, oldSec);
    staleSnap.target.stale = true;

    apiMock.mockImplementation((_m, path: string) => {
      if (path === "/api/v1/festive/snapshot") {
        return Promise.resolve({ status: 200, ok: true, body: staleSnap }) as any;
      }
      if (path === "/api/v1/wg-auth/accounts") {
        return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    const { unmount } = render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-stale"
      />
    );
    expect(await screen.findByText(/AuthedCap/)).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(2);
    unmount();

    // Remounting immediately must serve cached stale snapshot without hammering server again
    render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-stale"
      />
    );
    expect(screen.getByText(/AuthedCap/)).toBeTruthy();
    expect(apiMock).toHaveBeenCalledTimes(2);
  });

  it("picks up refreshed snapshot via follow-up poll when server returns refreshing=true without showing false re-auth warning", async () => {
    vi.useFakeTimers();
    try {
      const oldSec = Math.floor((Date.now() - 2 * 3600_000) / 1000);
      const freshSec = Math.floor(Date.now() / 1000);
      const swrSnap: any = makeSnapshot(1234, oldSec);
      swrSnap.target.stale = false;
      swrSnap.target.refreshing = true;
      const freshSnap: any = makeSnapshot(5678, freshSec);
      freshSnap.target.nickname = "FreshPortCap";
      freshSnap.target.stale = false;
      freshSnap.target.refreshing = false;

      let snapCalls = 0;
      apiMock.mockImplementation((_m, path: string) => {
        if (path === "/api/v1/festive/snapshot") {
          snapCalls += 1;
          return Promise.resolve({
            status: 200,
            ok: true,
            body: snapCalls === 1 ? swrSnap : freshSnap,
          }) as any;
        }
        if (path === "/api/v1/wg-auth/accounts") {
          return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
        }
        throw new Error(`unexpected ${path}`);
      });

      render(
        <FestiveView
          lang="zh"
          currency="USD"
          onChangeCurrency={() => {}}
          defaultRealm="na"
          bindings={[]}
          wgAuthEventSeq={0}
          accountId="acc-swr"
        />
      );

      await act(async () => {
        await Promise.resolve();
      });

      expect(screen.getByText(/AuthedCap/)).toBeTruthy();
      expect(screen.queryByText(/需重新授权/)).toBeNull();
      expect(screen.getByText(/已授权港口/)).toBeTruthy();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2600);
      });

      expect(snapCalls).toBe(2);
      expect(screen.getByText(/FreshPortCap/)).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("distinguishes expired auth re-auth warning from active-auth transient upstream failure", async () => {
    const oldSec = Math.floor((Date.now() - 86_400_000) / 1000);
    const activeUpstreamDown = makeSnapshot(1234, oldSec);
    activeUpstreamDown.target.stale = true;
    activeUpstreamDown.target.auth_status = "active";

    apiMock.mockImplementation((_m, path: string) => {
      if (path === "/api/v1/festive/snapshot") {
        return Promise.resolve({ status: 200, ok: true, body: activeUpstreamDown }) as any;
      }
      if (path === "/api/v1/wg-auth/accounts") {
        return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    const { unmount } = render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-up-down"
      />
    );
    expect(await screen.findByText(/缓存快照 · 上游暂不可用/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "重试同步" })).toBeTruthy();
    expect(screen.queryByText(/需重新授权/)).toBeNull();
    unmount();

    const expiredSnap = makeSnapshot(1234, oldSec);
    expiredSnap.target.stale = true;
    expiredSnap.target.auth_status = "expired";
    apiMock.mockImplementation((_m, path: string) => {
      if (path === "/api/v1/festive/snapshot") {
        return Promise.resolve({ status: 200, ok: true, body: expiredSnap }) as any;
      }
      if (path === "/api/v1/wg-auth/accounts") {
        return Promise.resolve({ status: 200, ok: true, body: { enabled: true, accounts: [] } }) as any;
      }
      throw new Error(`unexpected ${path}`);
    });

    render(
      <FestiveView
        lang="zh"
        currency="USD"
        onChangeCurrency={() => {}}
        defaultRealm="na"
        bindings={[]}
        wgAuthEventSeq={0}
        accountId="acc-expired"
      />
    );
    expect(await screen.findByText(/缓存快照 · 需重新授权/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "重新授权" })).toBeTruthy();
  });
});
