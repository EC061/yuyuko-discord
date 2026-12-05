// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FestiveSnapshotResponse, SimulationResult } from "../../types/festive";
import { GoldenPoolSection, PlanEndResultCard, PlanGoldenOutlookCard, formatChance } from "./GoldenGiftCards";
import { SantaPoolTab } from "./SantaPoolTab";

afterEach(() => cleanup());

const slot = (bp: number) => [{ slot_index: 0, is_primary: true, outcomes: [
  { type: "container", container_id: "golden_gift", amount: 1, weight_bp: bp },
] }];
const ship = (ship_id: number, name: string, group: string, owned = false) => ({
  ship_id, pool: "golden" as const, group, name_en: name, name_zh: name, tier: 10, ship_type: "Battleship",
  nation: "usa", icon_small: "", owned,
});

function snapshot(opts: { stdOwned?: boolean; variantsOwned?: boolean; bfOwned?: boolean } = {}) {
  return {
    season: {
      containers: {
        santas_gift: { slots: slot(100), doubloon_bundles: [{ count: 1, doubloons: 250 }] },
        santas_mega_gift: { slots: slot(1000), doubloon_bundles: [{ count: 20, doubloons: 18750 }] },
        santas_ultra_gift: { slots: slot(2000) },
      },
      nested_containers: {
        golden_gift: {
          vortex_id: 1, name_zh: "金色礼物补给箱", name_en: "Golden Gift", guaranteed_ship_at: 10,
          duplicate_compensation: { resource: "steel", amount: 1250 },
          exhaustion_branch: { name_en: "Battle Forged", ship_name_en: "New Jersey BF", ship_id: 99, pity_threshold: 3, ship_drop_bp: 5000, compensation_steel: 2500 },
          ship_groups: { standard: { weight_bp: 9999, ship_ids: [1, 2] }, golden: { weight_bp: 1, ship_ids: [11] } },
          slots: [{ slot_index: 0, is_primary: true, outcomes: [
            { type: "nested_ship_group", group: "standard", weight_bp: 1000 },
            { type: "resource", resource: "steel", amount: 3000, weight_bp: 9000 },
          ] }],
        },
      },
    },
    santa_pool: {
      pools: { common: [], uncommon: [], rare: [] },
      golden_pool: [
        ship(1, "Iowa Gold-Std", "standard", !!opts.stdOwned),
        ship(2, "Montana Std", "standard", !!opts.stdOwned),
        ship(11, "Golden Iwami", "golden", !!opts.variantsOwned),
      ],
      battle_forged_ship: { ship_id: 99, name_en: "New Jersey BF", name_zh: "新泽西 BF", tier: 10, ship_type: "Battleship", nation: "usa", icon_small: "", owned: !!opts.bfOwned },
    },
  } as unknown as FestiveSnapshotResponse;
}

const q = (mean: number, p10 = mean, p50 = mean, p90 = mean) => ({ mean, p10, p50, p90 });
function sim(over: Partial<SimulationResult["summary"]> = {}): SimulationResult {
  return {
    trials: 5000, seed: 1, season_id: "x", box_counts: {} as never, reinvest_doubloons: false,
    summary: {
      total_ships: q(10), total_all_ships: q(11, 8, 11, 14), rare_ships: q(1), uncommon_ships: q(3), common_ships: q(6),
      golden_gifts: q(4.2, 1, 4, 8), golden_ships: q(0.6), battle_forged_opened: q(0), battle_forged_ships: q(0),
      doubloons: q(5000), doubloons_gross: q(5000), coal: q(20000), steel: q(3000), research_points: q(800),
      credits: q(1_000_000), premium_days: q(30), reinvested_boxes: q(0), ...over,
    },
    wishlist: { unowned_target_count: 0, prob_at_least_one: 0, prob_at_least_one_ci95: [0, 0], prob_all: 0, prob_all_ci95: [0, 0] },
  } as SimulationResult;
}

describe("GoldenPoolSection", () => {
  const base = { lang: "zh" as const, wishlistIds: new Set<number>(), onToggleWishlist: vi.fn(), goldenPity: 0, query: "" };

  it("lists the pool with odds, locks New Jersey BF until the pool is complete, and filters", () => {
    const { rerender } = render(<GoldenPoolSection {...base} snapshot={snapshot()} statusFilter="all" />);
    const sec = screen.getByTestId("golden-pool-section");
    expect(sec.textContent).toContain("金色礼物补给箱");
    expect(within(screen.getByTestId("golden-ship-1")).getByText("标准 99.99%")).toBeTruthy();
    expect(screen.getByTestId("golden-ship-11").textContent).toContain("0.01%");
    expect(within(screen.getByTestId("golden-ship-99")).getByLabelText("未解锁")).toBeTruthy();
    expect(screen.getByTestId("new-jersey-calculator").textContent).toContain("预计还需金箱");

    // Standard owned: golden variants become certain; whole pool owned unlocks New Jersey BF.
    rerender(<GoldenPoolSection {...base} snapshot={snapshot({ stdOwned: true })} statusFilter="all" />);
    expect(screen.getByTestId("golden-ship-11").textContent).toContain("每次出船必出");
    rerender(<GoldenPoolSection {...base} snapshot={snapshot({ stdOwned: true, variantsOwned: true })} statusFilter="unowned" />);
    expect(screen.queryByTestId("golden-ship-1")).toBeNull();
    expect(within(screen.getByTestId("golden-ship-99")).queryByLabelText("未解锁")).toBeNull();

    rerender(<GoldenPoolSection {...base} snapshot={snapshot({ bfOwned: true })} statusFilter="all" />);
    expect(screen.getByTestId("new-jersey-calculator").textContent).toContain("已拥有新泽西 BF");
  });

  it("supports the wishlist star", () => {
    const onToggleWishlist = vi.fn();
    render(<GoldenPoolSection {...base} onToggleWishlist={onToggleWishlist} snapshot={snapshot()} statusFilter="all" />);
    fireEvent.click(within(screen.getByTestId("golden-ship-99")).getByTitle("加入/移除心愿单"));
    expect(onToggleWishlist).toHaveBeenCalledWith(99);
  });
});

describe("plan cards", () => {
  it("formats rare chances without rounding to zero", () => {
    expect(formatChance(0.0004, 5000, false)).toBe("<0.1%");
    expect(formatChance(0, 5000, false)).toBe("0% (none in 5,000 runs)");
    expect(formatChance(0.1234, 5000, true)).toBe("12.3%");
  });

  it("shows Golden Gift drops, golden ships and the New Jersey BF chance", () => {
    render(
      <PlanGoldenOutlookCard lang="en" snapshot={snapshot()} planOwnedIds={new Set()} simResult={sim({ battle_forged_ships: q(0.0004) })} goldenPity={0} />
    );
    const card = screen.getByTestId("plan-golden-outlook");
    expect(card.textContent).toContain("4.2");
    expect(card.textContent).toContain("P10–P90 1–8");
    expect(card.textContent).toContain("<0.1%");
    expect(card.textContent).toContain("4 still obtainable"); // 3 Golden-pool ships + New Jersey BF
  });

  it("keeps New Jersey BF obtainable once the Golden pool is complete", () => {
    render(
      <PlanGoldenOutlookCard lang="en" snapshot={snapshot({ stdOwned: true, variantsOwned: true })}
        planOwnedIds={new Set([1, 2, 11])} simResult={sim({ battle_forged_ships: q(0.31) })} goldenPity={0} />
    );
    const card = screen.getByTestId("plan-golden-outlook");
    expect(card.textContent).toContain("1 still obtainable");
    expect(card.textContent).toContain("New Jersey BF · Battle Forged");
    expect(card.textContent).toContain("31.0%");
  });

  it("adds crate drops to the plan's balances and uses wallet steel/credits when the plan left them out", () => {
    const plan = {
      scrubbed_ship_ids: [5, 6],
      ledger: {
        consumed: { doubloons: 0, coal: 0, steel: 0, credits: 0 },
        ending_balances: { cash_formatted: "$12.00", doubloons: 1000, coal: 500, steel: 0, credits: 0, festive_tokens: 2 },
      },
    };
    render(
      <PlanEndResultCard
        lang="en"
        plan={plan}
        simResult={sim({ golden_ships: q(0.6) })}
        pools={{ santaOwnedBefore: 20, santaTotal: 75, santaScrubbed: 2, goldenOwnedBefore: 0, goldenTotal: 4, bfOwnedBefore: false, hasBfShip: true }}
        wallet={{ steel: 40_000, credits: 9_000_000, steelInPlan: false, creditsInPlan: false }}
      />
    );
    const card = screen.getByTestId("plan-end-result");
    expect(card.textContent).toContain("32 / 75"); // 20 + 2 bought + 10 Santa crate ships
    expect(card.textContent).toContain("0.6 / 4"); // Golden pool shown separately
    expect(card.textContent).toContain("6,000"); // 1,000 doubloons + 5,000 drops (reinvest off)
    expect(card.textContent).toContain("20,500"); // coal
    expect(card.textContent).toContain("43,000"); // wallet steel 40,000 + 3,000
    expect(card.textContent).toContain("10,000,000"); // wallet credits + 1,000,000
    expect(card.textContent).toContain("+800");
    expect(card.textContent).toContain("$12.00");
  });

  it("shows net leftover doubloons, Christmas pool cleared status, and duplicate steel when reinvesting doubloons", () => {
    const plan = {
      scrubbed_ship_ids: [],
      ledger: {
        consumed: { doubloons: 165_000, coal: 0, steel: 0, credits: 0 },
        ending_balances: { cash_formatted: "$2.53", doubloons: 204, coal: 0, steel: 0, credits: 0, festive_tokens: 0 },
      },
    };
    const onToggle = vi.fn();
    const reinvSim: SimulationResult = {
      ...sim({
        total_ships: q(36),
        golden_ships: q(5.7),
        battle_forged_ships: q(0.109),
        duplicate_santa_ships: q(36.1),
        doubloons: q(442),
        doubloons_gross: q(51_010),
        doubloons_spent: q(50_773),
        steel: q(57_256),
        steel_from_duplicates: q(45_181),
        reinvested_boxes: q(51.9),
      }),
      reinvest_doubloons: true,
      initial_doubloons: 204,
      pool_completion: { santa_cleared_prob: 1, golden_cleared_prob: 0.332, bf_owned_prob: 0.109 },
    };
    render(
      <PlanEndResultCard
        lang="en"
        plan={plan}
        simResult={reinvSim}
        pools={{ santaOwnedBefore: 107, santaTotal: 143, santaScrubbed: 0, goldenOwnedBefore: 0, goldenTotal: 7, bfOwnedBefore: false, hasBfShip: true }}
        wallet={{ steel: 30_000, credits: 37_000_000, steelInPlan: false, creditsInPlan: false }}
        reinvestDoubloons={true}
        onToggleReinvestDoubloons={onToggle}
      />
    );
    const card = screen.getByTestId("plan-end-result");
    expect(card.textContent).toContain("143 / 143");
    expect(card.textContent).toContain("✓ Cleared");
    expect(card.textContent).toContain("36.1 dupes → Steel");
    expect(card.textContent).toContain("5.7 / 7");
    expect(card.textContent).toContain("442"); // net doubloons left, not 51,010 gross
    expect(card.textContent).toContain("Reinvested +51.9 Mega");
    expect(card.textContent).toContain("87,256"); // 30,000 + 57,256
    expect(card.textContent).toContain("+45,181 duplicate comp");

    fireEvent.click(within(card).getByRole("checkbox"));
    expect(onToggle).toHaveBeenCalledWith(false);
  });

  it("keeps tech-tree steel when steel was left out of the plan request", () => {
    const plan = {
      scrubbed_ship_ids: [],
      ledger: { ending_balances: { cash_formatted: "$0.00", doubloons: 0, coal: 0, steel: 1_500, credits: -2_000_000, festive_tokens: 0 } },
    };
    render(
      <PlanEndResultCard
        lang="en"
        plan={plan}
        simResult={null}
        pools={{ santaOwnedBefore: 1, santaTotal: 2, santaScrubbed: 0, goldenOwnedBefore: 0, goldenTotal: 0, bfOwnedBefore: false, hasBfShip: false }}
        wallet={{ steel: 10_000, credits: 5_000_000, steelInPlan: false, creditsInPlan: false }}
      />
    );
    const card = screen.getByTestId("plan-end-result");
    expect(card.textContent).toContain("11,500"); // 10,000 + 1,500 from the tech-tree step
    expect(card.textContent).toContain("3,000,000"); // 5,000,000 − 2,000,000 rebuy
    expect(card.textContent).toContain("opens no crates");
  });
});

describe("SantaPoolTab collapsible tiers & Golden section", () => {
  function makeTabSnapshot() {
    const snap = snapshot();
    (snap.season as any).rollover_rule = "proportional";
    for (const c of Object.values(snap.season.containers) as any[]) {
      c.guaranteed_ship_at = 15;
      c.duplicate_compensation = { resource: "steel", amount: 1250 };
    }
    snap.santa_pool.pools.rare = [
      {
        ship_id: 501,
        pool: "rare",
        name_en: "Puerto Rico",
        name_zh: "波多黎各",
        tier: 10,
        ship_type: "Cruiser",
        nation: "usa",
        icon_small: "",
        icon_medium: "",
        owned: false,
        acquisition: {
          armory_coal: null,
          armory_doubloons: null,
          armory_steel: null,
          armory_free_xp: null,
          armory_rb: null,
          crate_only: true,
          resource_coupon_eligible: false,
          doubloon_coupon_eligible: false,
        },
      },
    ];
    snap.santa_pool.pools.common = [
      {
        ship_id: 502,
        pool: "common",
        name_en: "Atlanta",
        name_zh: "亚特兰大",
        tier: 7,
        ship_type: "Cruiser",
        nation: "usa",
        icon_small: "",
        icon_medium: "",
        owned: true,
        acquisition: {
          armory_coal: null,
          armory_doubloons: 9300,
          armory_steel: null,
          armory_free_xp: null,
          armory_rb: null,
          crate_only: false,
          resource_coupon_eligible: false,
          doubloon_coupon_eligible: true,
        },
      },
    ];
    return snap;
  }

  it("starts all tiers collapsed and reveals each tier's ships only on click", () => {
    render(
      <SantaPoolTab lang="en" snapshot={makeTabSnapshot()} whatIfOwnedIds={[]} wishlistIds={[]} onToggleWhatIf={vi.fn()}
        onToggleWishlist={vi.fn()} onResetWhatIf={vi.fn()} onClearWishlist={vi.fn()} goldenPity={0} />
    );

    // Every tier (Rare, Uncommon, Common, Golden) starts collapsed.
    expect(screen.queryByText("Puerto Rico")).toBeNull();
    expect(screen.queryByText("Atlanta")).toBeNull();
    expect(screen.queryByTestId("golden-ship-1")).toBeNull();

    // Clicking a Santa tier header expands only that tier.
    const rareHeader = within(screen.getByTestId("santa-pool-rare")).getByRole("button");
    expect(rareHeader.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(rareHeader);
    expect(rareHeader.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Puerto Rico")).toBeTruthy();
    expect(screen.queryByText("Atlanta")).toBeNull();
    expect(screen.queryByTestId("golden-ship-1")).toBeNull();

    // Clicking the Golden Gift header expands the Golden pool + calculator.
    const goldenHeader = within(screen.getByTestId("golden-pool-section")).getByRole("button");
    fireEvent.click(goldenHeader);
    expect(screen.getByTestId("golden-ship-1")).toBeTruthy();
    expect(screen.getByTestId("new-jersey-calculator")).toBeTruthy();

    // Expand All / Collapse All works across all tiers.
    fireEvent.click(screen.getByRole("button", { name: "Expand All" }));
    expect(screen.getByText("Atlanta")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Collapse All" }));
    expect(screen.queryByText("Puerto Rico")).toBeNull();
    expect(screen.queryByText("Atlanta")).toBeNull();
    expect(screen.queryByTestId("golden-ship-1")).toBeNull();
  });

  it("is hidden by the coal / doubloons / crate-only purchase filters", () => {
    render(
      <SantaPoolTab lang="en" snapshot={makeTabSnapshot()} whatIfOwnedIds={[]} wishlistIds={[]} onToggleWhatIf={vi.fn()}
        onToggleWishlist={vi.fn()} onResetWhatIf={vi.fn()} onClearWishlist={vi.fn()} goldenPity={0} />
    );
    expect(screen.getByTestId("golden-pool-section")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Coal" }));
    expect(screen.queryByTestId("golden-pool-section")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Any" }));
    expect(screen.getByTestId("golden-pool-section")).toBeTruthy();
  });
});
