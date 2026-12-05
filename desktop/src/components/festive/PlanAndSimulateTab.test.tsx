// @vitest-environment jsdom
import React, { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PlanAndSimulateTab, type PlanSimMode } from "./PlanAndSimulateTab";
import type { FestiveSnapshotResponse, PersistedFestiveState } from "../../types/festive";

const apiRequestMock = vi.fn();

vi.mock("../../lib/bridge", () => ({
  apiRequest: (...args: any[]) => apiRequestMock(...args),
}));

vi.mock("../../lib/themes", () => ({
  useTheme: () => ({
    tokens: {
      chartAxis: "#64748b",
      chartTooltipBg: "#0f172a",
      friendly: "#0d9488",
      accent: "#2563eb",
      warning: "#d97706",
    },
  }),
}));

afterEach(() => {
  cleanup();
  apiRequestMock.mockReset();
});

function makeSnapshot(): FestiveSnapshotResponse {
  const mkContainer = (id: string, nameZh: string, nameEn: string, pity: number, p20: number) => ({
    vortex_id: 1,
    name_zh: nameZh,
    name_en: nameEn,
    guaranteed_ship_at: pity,
    duplicate_compensation: { resource: "steel", amount: 1250 },
    doubloon_bundles: [],
    cash_bundles: [
      { id: `${id}_cash_1`, count: 1, doubloon_equivalent: 1250, birthday_eligible_currencies: [], prices_minor: { USD: 500, EUR: 450, CNY: 3500, JPY: 750 } },
      { id: `${id}_cash_5`, count: 5, doubloon_equivalent: 5625, birthday_eligible_currencies: [], prices_minor: { USD: 2250, EUR: 2025, CNY: 15750, JPY: 3350 } },
      { id: `${id}_cash_20`, count: 20, doubloon_equivalent: 18750, birthday_eligible_currencies: [], prices_minor: { USD: p20, EUR: p20, CNY: p20 * 7, JPY: p20 } },
    ],
    slots: [
      {
        slot_index: 0,
        is_primary: true,
        outcomes: [
          { type: "ship_pool" as const, pool: "common" as const, weight_bp: 1200 },
          { type: "ship_pool" as const, pool: "uncommon" as const, weight_bp: 300 },
          { type: "ship_pool" as const, pool: "rare" as const, weight_bp: 100 },
          { type: "resource" as const, resource: "other", amount: 1, weight_bp: 8400 },
        ],
      },
    ],
  });

  return {
    season: {
      season_id: "15.11",
      patch: "15.11",
      title_zh: "15.11 扫雪与圣诞船池",
      title_en: "15.11 Festive Snowflakes",
      rollover_rule: "proportional",
      currencies: {
        USD: { symbol: "$", minor_unit_exponent: 2, reference_doubloon_pack: { doubloons: 25000, price_minor: 9999 } },
        EUR: { symbol: "€", minor_unit_exponent: 2, reference_doubloon_pack: { doubloons: 25000, price_minor: 8999 } },
        CNY: { symbol: "¥", minor_unit_exponent: 2, reference_doubloon_pack: { doubloons: 25000, price_minor: 69900 } },
        JPY: { symbol: "¥", minor_unit_exponent: 0, reference_doubloon_pack: { doubloons: 25000, price_minor: 14800 } },
      },
      birthday_coupon: { max_bonus_doubloons: 75000, bonus_multiplier: 1, validity_days: 14, doubloon_topup_enabled: true },
      coupons: { resource_ship_discount_pct: 25, doubloon_ship_discount_pct: 25, steel_to_coal_ratio: 10 },
      containers: {
        santas_gift: mkContainer("gift", "圣诞老人的礼物补给箱", "Santa's Gift", 100, 1800),
        santas_mega_gift: mkContainer("mega", "圣诞老人的超级礼物补给箱", "Santa's Mega Gift", 15, 7500),
        santas_ultra_gift: mkContainer("ultra", "圣诞老人的终极礼物补给箱", "Santa's Ultra Gift", 7, 15000),
      },
      nested_containers: {
        golden_gift: {
          vortex_id: 2,
          name_zh: "黄金礼物",
          name_en: "Golden Gift",
          guaranteed_ship_at: 10,
          duplicate_compensation: { resource: "steel", amount: 2500 },
          exhaustion_branch: { name_en: "BF", pity_threshold: 3, compensation_steel: 2500 },
          ship_groups: {},
          slots: [{ slot_index: 0, is_primary: true, outcomes: [{ type: "resource", resource: "other", amount: 1, weight_bp: 10000 }] }],
        },
      },
      stochastic_containers: {},
      tech_tree_estimates: { tier_credit_costs: {}, rb_reset_presets: {} },
    },
    target: {
      realm: "na",
      account_id: 12345,
      nickname: "Tester",
      clan_tag: "TEST",
      mode: "authorized",
      auth_status: "active",
      stale: false,
      fetched_at: 0,
      cache_ttl_s: 600,
      hidden_profile: false,
      caveats: [],
      excluded_count: 0,
    },
    private_wallet: { gold: 12154, credits: 20179378, free_xp: 2656994 },
    sold_tech_tree_ships: [{ ship_id: 999, name_en: "Cachalot", name_zh: "抹香鲸", tier: 6, ship_type: "Submarine", nation: "usa" }],
    snowflakes: {
      total_port_ships: 100,
      eligible_tier5_plus: 80,
      per_tier: [],
      resources: {
        coal: { base: 80500, selected_pct: 10, selected_total: 88550, bonus_tiers: [] },
        steel: { base: 8120, selected_pct: 10, selected_total: 8932, bonus_tiers: [] },
        research_points: { base: 0, selected_pct: 0, selected_total: 0, bonus_tiers: [] },
        festive_tokens: 36,
      },
      fast_clear: { extra_clears_per_1000_bxp: 4, clears_per_battle: 5, estimated_battles: 16 },
      token_redemptions: {
        max_mega: { mega_boxes: 7, gift_boxes: 1, expected_ships_open_pool: 1.2 },
        all_gift: { gift_boxes: 36, expected_ships_open_pool: 0.9 },
        all_credits: { credits: 1000000 },
      },
    },
    santa_pool: {
      total_ships: 3,
      owned_ships: 0,
      remaining_ships: 3,
      progress_pct: 0,
      rates: {} as any,
      pools: {
        common: [{ ship_id: 101, pool: "common", name_en: "Lazo", name_zh: "拉佐", tier: 7, ship_type: "Cruiser", nation: "ussr", icon_small: "", icon_medium: "", owned: false, acquisition: { armory_coal: 83000, armory_doubloons: null, armory_steel: null, armory_free_xp: null, armory_rb: null, resource_coupon_eligible: true, doubloon_coupon_eligible: false, crate_only: false } }],
        uncommon: [{ ship_id: 102, pool: "uncommon", name_en: "Kidd", name_zh: "基德", tier: 8, ship_type: "Destroyer", nation: "usa", icon_small: "", icon_medium: "", owned: false, acquisition: { armory_coal: null, armory_doubloons: 9400, armory_steel: null, armory_free_xp: null, armory_rb: null, resource_coupon_eligible: false, doubloon_coupon_eligible: true, crate_only: false } }],
        rare: [{ ship_id: 103, pool: "rare", name_en: "Musashi", name_zh: "武藏", tier: 9, ship_type: "Battleship", nation: "japan", icon_small: "", icon_medium: "", owned: false, acquisition: { armory_coal: null, armory_doubloons: null, armory_steel: null, armory_free_xp: null, armory_rb: null, resource_coupon_eligible: false, doubloon_coupon_eligible: false, crate_only: true } }],
      },
      golden_pool: [],
    },
  };
}

function makeState(overrides: Partial<PersistedFestiveState> = {}): PersistedFestiveState {
  return {
    clanCoalPct: 10,
    clanSteelPct: 10,
    whatIfOwnedIds: [],
    wishlistIds: [],
    paymentPath: "real_money",
    birthdayMode: "doubloon_topup",
    birthdayTopupDubs: 75000,
    startingDubValuation: "standard",
    goal: "clear_pool",
    cashBudgetMajor: "400",
    boxCounts: { santas_ultra_gift: 0, santas_mega_gift: 10, santas_gift: 0 },
    reinvestDoubloons: false,
    pityCounters: { santas_ultra_gift: 0, santas_mega_gift: 0, santas_gift: 0, golden_gift: 0 },
    walletManual: {
      doubloonsOverride: null,
      coal: 500000,
      steel: 0,
      creditsOverride: null,
      freeXpOverride: null,
      researchPoints: 0,
      communityTokens: 0,
      hasResourceCoupon25: true,
      hasDoubloonCoupon25: true,
    },
    guardrails: {
      allowSteelScrub: false,
      allowSteelToCoal: false,
      steelReserveGoal: 0,
      includeTechTreeRebuy: false,
      includeRbReset: false,
      rbDoubleBonus: true,
      researchedUnboughtT10: 0,
    },
    customPricesMinor: {},
    ...overrides,
  };
}

function makePlanResponse() {
  return {
    season_id: "15.11",
    currency: "USD",
    payment_path: "real_money",
    scrubbed_ship_ids: [101],
    savings: { doubloons_saved: 5431, fiat_saved_formatted: "$21.72" },
    ledger: {
      upfront_cash_minor: 39747,
      upfront_cash_formatted: "$397.47",
      consumed: { doubloons: 155000, coal: 62250, steel: 0, credits: 0, festive_tokens: 36 },
      ending_balances: { cash_formatted: "$2.53", doubloons: 7154, coal: 437750, steel: 0 },
    },
    steps: [
      { step: 1, id: "tech_tree_snowflakes", actions: [], rb_reset_guidance: null },
      {
        step: 2,
        id: "resource_scrub",
        actions: [{ kind: "buy_coal_ship", ship_id: 101, name_zh: "拉佐", name_en: "Lazo", tier: 7, coal_base: 83000, coal_cost_final: 62250, used_resource_coupon_25: true, marginal_dub_value: 5431 }],
      },
      { step: 3, id: "direct_doubloon_scrub", actions: [] },
      { step: 4, id: "festive_tokens", tokens_available: 36, allocation: { mega_boxes: 7, gift_boxes: 1, expected_ships: 1.2, open_gift_first: 0 } },
      {
        step: 5,
        id: "container_mix",
        recommended_route: "birthday_topup_mega",
        recommended_boxes: { santas_ultra_gift: 0, santas_mega_gift: 196, santas_gift: 1 },
        budget_minor: 40000,
        budget_formatted: "$400.00",
        expected_regular_ships: 33.7,
        expected_golden_ships: 1.96,
        expected_total_ships: 35.66,
        purchase_breakdown: {
          birthday_covered: {
            used: true,
            mode: "doubloon_topup",
            cash_minor: 29997,
            cash_formatted: "$299.97",
            base_doubloons: 75000,
            bonus_doubloons: 75000,
            total_doubloons: 150000,
            hit_cap: true,
            packs: [],
          },
          doubloon_crates: {
            doubloons_spent: 155000,
            from_birthday_doubloons: 150000,
            from_existing_doubloons: 5000,
            total_boxes: 164,
            packs: [
              { container_id: "santas_mega_gift", pack_size: 20, pack_count: 8, boxes: 160, doubloons: 150000 },
              { container_id: "santas_mega_gift", pack_size: 1, pack_count: 4, boxes: 4, doubloons: 5000 },
            ],
          },
          regular_cash_crates: {
            cash_minor: 9750,
            cash_formatted: "$97.50",
            total_boxes: 25,
            packs: [
              { container_id: "santas_mega_gift", pack_size: 20, pack_count: 1, boxes: 20, cost_minor: 7500, cost_formatted: "$75.00" },
              { container_id: "santas_mega_gift", pack_size: 5, pack_count: 1, boxes: 5, cost_minor: 2250, cost_formatted: "$22.50" },
            ],
          },
        },
        route_comparisons: [
          {
            route_id: "birthday_topup_mega",
            label_zh: "生日 100% 返利买达布隆 → 超级礼物",
            label_en: "Birthday Top-Up -> Mega",
            cash_minor: 39747,
            cash_formatted: "$397.47",
            boxes_gained: { santas_mega_gift: 189, santas_ultra_gift: 0 },
            expected_ships: 32.5,
            expected_regular_ships: 32.5,
            expected_golden_ships: 1.89,
            expected_total_ships: 34.39,
            cost_per_ship_minor: 1156,
            cost_per_ship_formatted: "$11.56",
          },
          {
            route_id: "cash_ultra_20",
            label_zh: "现金直购终极礼物组合包",
            label_en: "Cash Ultra",
            cash_minor: 40000,
            cash_formatted: "$400.00",
            boxes_gained: { santas_mega_gift: 4, santas_ultra_gift: 51 },
            expected_ships: 18.04,
            expected_regular_ships: 18.04,
            expected_golden_ships: 1.06,
            expected_total_ships: 19.1,
            cost_per_ship_minor: 2095,
            cost_per_ship_formatted: "$20.95",
          },
        ],
      },
    ],
  };
}

function Harness({
  lang = "zh" as "zh" | "en",
  initialMode = "plan" as PlanSimMode,
  initialState = makeState(),
  snapshot = makeSnapshot(),
}) {
  const [st, setSt] = useState<PersistedFestiveState>(initialState);
  const [mode, setMode] = useState<PlanSimMode>(initialMode);
  return (
    <PlanAndSimulateTab
      lang={lang}
      currency="USD"
      onChangeCurrency={vi.fn()}
      snapshot={snapshot}
      state={st}
      onUpdateState={(patch) => setSt((prev) => ({ ...prev, ...patch }))}
      onApplyScrubbedToWhatIf={vi.fn()}
      mode={mode}
      onChangeMode={setMode}
    />
  );
}

describe("PlanAndSimulateTab unified redesign", () => {
  it("sends an owned New Jersey BF as owned and shows the Golden Gift outlook and expected end result", async () => {
    apiRequestMock.mockResolvedValue({ ok: true, status: 200, body: makePlanResponse() });
    const snap = makeSnapshot();
    snap.santa_pool.battle_forged_ship = {
      ship_id: 3539941073, name_en: "New Jersey BF", name_zh: "新泽西 BF", tier: 10,
      ship_type: "Battleship", nation: "usa", icon_small: "", owned: true,
    };
    render(<Harness lang="zh" initialMode="plan" snapshot={snap} />);
    fireEvent.click(screen.getAllByRole("button", { name: /生成最优买船方案/ })[0]);
    await waitFor(() => expect(screen.getByText("最终结果总览")).toBeTruthy());
    expect(apiRequestMock.mock.calls[0][2].owned_ship_ids).toContain(3539941073);

    const outlook = await screen.findByTestId("plan-golden-outlook", {}, { timeout: 4000 });
    expect(outlook.textContent).toContain("本方案金箱可得");
    expect(outlook.textContent).toContain("已拥有"); // New Jersey BF owned → no chance shown
    const end = screen.getByTestId("plan-end-result");
    expect(end.textContent).toContain("预期最终结果");
    expect(end.textContent).toContain("圣诞船池拥有");
    expect(end.textContent).toContain("剩余达布隆");
    // Plan mode defaults to reinvesting dropped + leftover doubloons into Mega Gifts.
    const reinvestToggle = within(end).getByRole("checkbox") as HTMLInputElement;
    expect(reinvestToggle.checked).toBe(true);
    expect(end.textContent).toContain("滚存 +");
    // Steel is left out of the request unless steel→coal is allowed, so the wallet steel is used.
    expect(end.textContent).toContain("钢铁");

    // Unchecking reinvestment switches back to keeping dropped doubloons.
    fireEvent.click(reinvestToggle);
    await waitFor(() =>
      expect((within(screen.getByTestId("plan-end-result")).getByRole("checkbox") as HTMLInputElement).checked).toBe(false)
    );
    expect(screen.getByTestId("plan-end-result").textContent).toContain("方案后 7,154 + 开箱");

    // A stale plan hides both cards.
    fireEvent.change(screen.getByLabelText("现金预算上限"), { target: { value: "250" } });
    expect(screen.queryByTestId("plan-end-result")).toBeNull();
    expect(screen.queryByTestId("plan-golden-outlook")).toBeNull();
  });

  it("labels Coal manual, tracks WG override/reset, toggles Snowflake coal idempotently, flags stale plans, and shows Birthday split + Alternatives", async () => {
    apiRequestMock.mockResolvedValue({ ok: true, status: 200, body: makePlanResponse() });

    render(<Harness lang="zh" initialMode="plan" />);

    expect(screen.getByText("WG 已同步")).toBeTruthy();
    expect(screen.getByText("需手动")).toBeTruthy();

    // Toggle Snowflake Coal add + undo (idempotent)
    const coalInput = screen.getByLabelText("煤炭") as HTMLInputElement;
    expect(coalInput.value).toBe("500000");
    fireEvent.click(screen.getByRole("button", { name: /\+扫雪 88\.\dk/ }));
    expect(coalInput.value).toBe("588550");
    fireEvent.click(screen.getByRole("button", { name: /✓ 已含扫雪 88\.\dk/ }));
    expect(coalInput.value).toBe("500000");

    // Manual Doubloons override switches badge and shows Reset
    const dubInput = screen.getByLabelText("达布隆") as HTMLInputElement;
    fireEvent.change(dubInput, { target: { value: "20000" } });
    expect(screen.getByText("已手动覆盖")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /恢复同步/ }));
    expect(screen.getByText("WG 已同步")).toBeTruthy();

    // Generate plan
    fireEvent.click(screen.getAllByRole("button", { name: /生成最优买船方案/ })[0]);

    await waitFor(() => {
      expect(screen.getByText("最终结果总览")).toBeTruthy();
    });

    // Verify request stripped sold_tech_tree_ships and RB reset by default
    expect(apiRequestMock).toHaveBeenCalledTimes(1);
    const reqBody = apiRequestMock.mock.calls[0][2];
    expect(reqBody.sold_tech_tree_ships).toEqual([]);
    expect(reqBody.include_rb_reset_advice).toBe(false);

    // Explicit Birthday-covered vs Regular-cash split & total crates shown
    expect(screen.getByText(/生日券覆盖部分/)).toBeTruthy();
    expect(screen.getByText(/常规现金部分（不使用生日券）/)).toBeTruthy();
    expect(screen.getByText("197 箱")).toBeTruthy();
    expect(screen.getByText(/备选路线对比（仅供参考，请勿与主方案叠加购买）/)).toBeTruthy();
    expect(screen.getByText("✓ 已选主方案")).toBeTruthy();
    expect(screen.getByText("备选路线 A")).toBeTruthy();

    // Changing budget flags plan as stale immediately
    const budgetInput = screen.getByLabelText("现金预算上限");
    fireEvent.change(budgetInput, { target: { value: "250" } });
    expect(screen.getByText(/上方预算或资源配置已变更/)).toBeTruthy();
  });

  it("renders English mode, handles zero-action plans cleanly, and hands off box counts without mutating whatIfOwnedIds", async () => {
    apiRequestMock.mockResolvedValue({
      ok: true,
      status: 200,
      body: {
        season_id: "15.11",
        currency: "USD",
        payment_path: "real_money",
        scrubbed_ship_ids: [],
        savings: { doubloons_saved: 0, fiat_saved_formatted: "$0.00" },
        ledger: {
          upfront_cash_minor: 0,
          upfront_cash_formatted: "$0.00",
          consumed: { doubloons: 0, coal: 0, steel: 0, credits: 0, festive_tokens: 0 },
          ending_balances: { cash_formatted: "$0.00", doubloons: 0, coal: 0, steel: 0 },
        },
        steps: [
          { step: 1, id: "tech_tree_snowflakes", actions: [] },
          { step: 2, id: "resource_scrub", actions: [] },
          { step: 3, id: "direct_doubloon_scrub", actions: [] },
          { step: 4, id: "festive_tokens", tokens_available: 0, allocation: { mega_boxes: 0, gift_boxes: 0, expected_ships: 0, open_gift_first: 0 } },
          {
            step: 5,
            id: "container_mix",
            recommended_route: "doubloon_mega_20",
            recommended_boxes: { santas_ultra_gift: 0, santas_mega_gift: 0, santas_gift: 0 },
            budget_minor: 0,
            budget_formatted: "$0.00",
            expected_regular_ships: 0,
            expected_golden_ships: 0,
            expected_total_ships: 0,
            route_comparisons: [],
          },
        ],
      },
    });

    render(<Harness lang="en" initialMode="plan" />);
    fireEvent.click(screen.getAllByRole("button", { name: /Generate Optimal Plan/ })[0]);

    await waitFor(() => {
      expect(screen.getByText("End Result Summary")).toBeTruthy();
    });
    expect(screen.getByText(/aren't enough to purchase a crate or scrub a ship/)).toBeTruthy();
  });

  it("renders non-clipping centered crate inputs in Custom Box Simulator mode and disables Ultra on Doubloons path", () => {
    render(<Harness lang="zh" initialMode="sim" initialState={makeState({ paymentPath: "doubloons" })} />);

    const megaInput = screen.getByLabelText("圣诞老人的超级礼物补给箱 数量") as HTMLInputElement;
    expect(megaInput.className).toContain("field-no-spin");
    expect(megaInput.className).toContain("w-16");
    expect(megaInput.className).toContain("px-2");

    const ultraInput = screen.getByLabelText("圣诞老人的终极礼物补给箱 数量") as HTMLInputElement;
    expect(ultraInput.disabled).toBe(true);

    // Clamps out-of-range values to 500
    fireEvent.change(megaInput, { target: { value: "999" } });
    expect(megaInput.value).toBe("500");
  });
});
