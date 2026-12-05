import type { CurrencyCode, Realm } from "../types";

export type PoolKey = "common" | "uncommon" | "rare";
export type ContainerId = "santas_gift" | "santas_mega_gift" | "santas_ultra_gift";
export type BirthdayCouponMode = "none" | "doubloon_topup" | "cash_bundle";
export type StartingDubValuation = "sunk" | "birthday" | "standard";
export type PlannerGoal = "max_ships" | "snipe_wishlist" | "clear_pool";
export type PaymentPath = "doubloons" | "real_money";

export interface WgAuthorizationItem {
  realm: Realm;
  account_id: number;
  nickname: string;
  origin: "prod" | "staging";
  read_only: boolean;
  status: "active" | "expiring" | "expired" | "invalid" | "revoked" | "undecryptable";
  expires_at: number;
  expires_in_days: number;
  needs_reauth: boolean;
  keep_alive: boolean;
  last_port_sync_at: number | null;
  verified_binding: boolean;
}

export interface CurrencyConfig {
  symbol: string;
  minor_unit_exponent: number;
  reference_doubloon_pack: {
    doubloons: number;
    price_minor: number;
  };
}

export interface CashBundleConfig {
  id: string;
  count: number;
  doubloon_equivalent: number;
  birthday_eligible_currencies: CurrencyCode[];
  prices_minor: Record<CurrencyCode, number>;
}

export interface DoubloonBundleConfig {
  id: string;
  count: number;
  doubloons: number;
  discount_pct: number;
}

export interface SlotOutcomeConfig {
  type: "ship_pool" | "container" | "resource" | "nested_ship_group" | "bf_ship";
  pool?: PoolKey;
  group?: string;
  container_id?: string;
  resource?: string;
  amount?: number;
  weight_bp: number;
}

export interface ContainerConfig {
  vortex_id: number;
  name_zh: string;
  name_en: string;
  guaranteed_ship_at: number;
  duplicate_compensation: { resource: string; amount: number };
  doubloon_bundles: DoubloonBundleConfig[];
  cash_bundles: CashBundleConfig[];
  slots: Array<{
    slot_index: number;
    is_primary: boolean;
    outcomes: SlotOutcomeConfig[];
  }>;
}

export interface GoldenContainerConfig {
  vortex_id: number;
  name_zh: string;
  name_en: string;
  guaranteed_ship_at: number;
  duplicate_compensation: { resource: string; amount: number };
  exhaustion_branch: {
    name_en: string;
    name_zh?: string;
    ship_name_en?: string;
    ship_id?: number;
    pity_threshold: number;
    ship_drop_bp?: number;
    compensation_steel: number;
    slots?: Array<{
      slot_index: number;
      is_primary: boolean;
      outcomes: SlotOutcomeConfig[];
    }>;
  };
  ship_groups: Record<string, { weight_bp: number; ship_ids: number[] }>;
  slots: Array<{
    slot_index: number;
    is_primary: boolean;
    outcomes: SlotOutcomeConfig[];
  }>;
}

export interface PoolShipItem {
  ship_id: number;
  pool: PoolKey;
  name_en: string;
  name_zh: string;
  tier: number;
  ship_type: string;
  nation: string;
  icon_small: string;
  icon_medium: string;
  owned: boolean;
  acquisition: {
    armory_coal: number | null;
    armory_doubloons: number | null;
    armory_steel: number | null;
    armory_free_xp: number | null;
    armory_rb: number | null;
    resource_coupon_eligible: boolean;
    doubloon_coupon_eligible: boolean;
    crate_only: boolean;
  };
}

export interface PoolRateInfo {
  remaining: number;
  base_rate: number;
  effective_rate: number;
  multiplier: number;
  per_ship_rate: number;
  exhausted: boolean;
}

export interface ContainerRatesSummary {
  container_id: ContainerId;
  rollover_rule: string;
  base_total_ship_rate: number;
  pity_threshold: number;
  mean_opens_per_ship: number;
  long_run_effective_ship_rate: number;
  all_pools_exhausted: boolean;
  duplicate_compensation: { resource: string; amount: number };
  pools: Record<PoolKey, PoolRateInfo>;
}

export interface FestiveSnapshotResponse {
  season: {
    season_id: string;
    patch: string;
    title_zh: string;
    title_en: string;
    rollover_rule: string;
    currencies: Record<CurrencyCode, CurrencyConfig>;
    birthday_coupon: {
      max_bonus_doubloons: number;
      bonus_multiplier: number;
      validity_days: number;
      doubloon_topup_enabled: boolean;
    };
    coupons: {
      resource_ship_discount_pct: number;
      doubloon_ship_discount_pct: number;
      steel_to_coal_ratio: number;
    };
    containers: Record<ContainerId, ContainerConfig>;
    nested_containers: { golden_gift: GoldenContainerConfig };
    stochastic_containers: Record<string, any>;
    tech_tree_estimates: {
      tier_credit_costs: Record<string, number>;
      rb_reset_presets: Record<string, any>;
    };
  };
  target: {
    realm: Realm;
    account_id: number;
    nickname: string;
    clan_tag: string | null;
    mode: "authorized" | "approximate";
    auth_status: string;
    stale: boolean;
    refreshing?: boolean;
    fetched_at: number;
    cache_ttl_s: number;
    hidden_profile: boolean;
    caveats: string[];
    excluded_count: number;
  };
  private_wallet: {
    gold: number;
    credits: number;
    free_xp: number;
  } | null;
  sold_tech_tree_ships: Array<{
    ship_id: number;
    name_en: string;
    name_zh: string;
    tier: number;
    ship_type: string;
    nation: string;
  }>;
  snowflakes: {
    total_port_ships: number;
    eligible_tier5_plus: number;
    per_tier: Array<{
      tier: number;
      label: string;
      count: number;
      resource: string;
      per_ship_base: number;
      subtotal_base: number;
    }>;
    resources: {
      coal: { base: number; selected_pct: number; selected_total: number; bonus_tiers: Array<{ pct: number; total: number }> };
      steel: { base: number; selected_pct: number; selected_total: number; bonus_tiers: Array<{ pct: number; total: number }> };
      research_points: { base: number; selected_pct: number; selected_total: number; bonus_tiers: Array<{ pct: number; total: number }> };
      festive_tokens: number;
    };
    fast_clear: {
      extra_clears_per_1000_bxp: number;
      clears_per_battle: number;
      estimated_battles: number;
    };
    token_redemptions: {
      max_mega: { mega_boxes: number; gift_boxes: number; expected_ships_open_pool: number };
      all_gift: { gift_boxes: number; expected_ships_open_pool: number };
      all_credits: { credits: number };
    };
  };
  santa_pool: {
    total_ships: number;
    owned_ships: number;
    remaining_ships: number;
    progress_pct: number;
    rates: Record<ContainerId, ContainerRatesSummary>;
    pools: Record<PoolKey, PoolShipItem[]>;
    golden_pool: Array<{
      ship_id: number;
      pool: "golden";
      group: string;
      name_en: string;
      name_zh: string;
      tier: number;
      ship_type: string;
      nation: string;
      icon_small: string;
      owned: boolean;
    }>;
    /** New Jersey BF: only from the Golden Gift's Battle Forged branch (older servers omit it). */
    battle_forged_ship?: {
      ship_id: number;
      name_en: string;
      name_zh: string;
      tier: number;
      ship_type: string;
      nation: string;
      icon_small: string;
      owned: boolean;
    } | null;
  };
}

export interface StatQuantiles {
  mean: number;
  p10: number;
  p50: number;
  p90: number;
}

export interface SimulationResult {
  trials: number;
  seed: number;
  season_id: string;
  box_counts: Record<ContainerId, number>;
  reinvest_doubloons: boolean;
  initial_doubloons?: number;
  summary: {
    total_ships: StatQuantiles;
    total_all_ships?: StatQuantiles;
    rare_ships: StatQuantiles;
    uncommon_ships: StatQuantiles;
    common_ships: StatQuantiles;
    golden_gifts: StatQuantiles;
    golden_ships: StatQuantiles;
    battle_forged_opened?: StatQuantiles;
    battle_forged_ships?: StatQuantiles;
    duplicate_santa_ships?: StatQuantiles;
    doubloons: StatQuantiles;
    doubloons_gross?: StatQuantiles;
    doubloons_spent?: StatQuantiles;
    coal: StatQuantiles;
    steel: StatQuantiles;
    steel_from_duplicates?: StatQuantiles;
    research_points: StatQuantiles;
    credits: StatQuantiles;
    premium_days: StatQuantiles;
    reinvested_boxes: StatQuantiles;
  };
  pool_completion?: {
    santa_cleared_prob: number;
    golden_cleared_prob: number;
    bf_owned_prob: number;
  };
  wishlist: {
    unowned_target_count: number;
    prob_at_least_one: number;
    prob_at_least_one_ci95: [number, number];
    prob_all: number;
    prob_all_ci95: [number, number];
  };
  curve?: Array<{
    boxes: number;
    shipsP10: number;
    shipsP50: number;
    shipsP90: number;
    wishlistPct: number;
    rarePct: number;
  }>;
}

export interface PersistedFestiveState {
  clanCoalPct: number;
  clanSteelPct: number;
  whatIfOwnedIds: number[];
  wishlistIds: number[];
  paymentPath: PaymentPath;
  birthdayMode: BirthdayCouponMode;
  birthdayTopupDubs: number;
  startingDubValuation: StartingDubValuation;
  goal: PlannerGoal;
  cashBudgetMajor: string;
  boxCounts: Record<ContainerId, number>;
  reinvestDoubloons: boolean;
  /** Plan mode: whether to reinvest dropped (and leftover) doubloons into Mega Gifts. Defaults to true. */
  planReinvestDoubloons?: boolean;
  pityCounters: Record<ContainerId | "golden_gift", number>;
  walletManual: {
    doubloonsOverride: number | null;
    coal: number;
    steel: number;
    creditsOverride: number | null;
    freeXpOverride: number | null;
    researchPoints: number;
    communityTokens: number;
    hasResourceCoupon25: boolean;
    hasDoubloonCoupon25: boolean;
  };
  guardrails: {
    allowSteelScrub: boolean;
    allowSteelToCoal: boolean;
    steelReserveGoal: number;
    includeTechTreeRebuy: boolean;
    includeRbReset: boolean;
    rbDoubleBonus: boolean;
    researchedUnboughtT10: number;
  };
  /** Custom store price overrides strictly isolated per currency -> bundle_id -> minor units */
  customPricesMinor: Partial<Record<CurrencyCode, Record<string, number>>>;
}

export interface PurchasePackItem {
  container_id: ContainerId;
  bundle_id?: string;
  pack_size: number;
  pack_count: number;
  boxes: number;
  cost_minor?: number;
  cost_formatted?: string;
  doubloons?: number;
}

export interface PurchaseBreakdown {
  birthday_covered: {
    used: boolean;
    mode: BirthdayCouponMode;
    cash_minor: number;
    cash_formatted: string;
    base_doubloons: number;
    bonus_doubloons: number;
    total_doubloons: number;
    hit_cap: boolean;
    packs?: PurchasePackItem[];
  };
  doubloon_crates: {
    doubloons_spent: number;
    from_birthday_doubloons: number;
    from_existing_doubloons: number;
    total_boxes: number;
    packs: PurchasePackItem[];
  };
  regular_cash_crates: {
    cash_minor: number;
    cash_formatted: string;
    total_boxes: number;
    packs: PurchasePackItem[];
  };
}

export interface RouteComparisonItem {
  route_id: string;
  label_en: string;
  label_zh: string;
  cash_minor: number;
  cash_formatted: string;
  boxes_gained: {
    santas_mega_gift: number;
    santas_ultra_gift: number;
  };
  expected_ships: number;
  expected_regular_ships?: number;
  expected_golden_ships?: number;
  expected_total_ships?: number;
  cost_per_ship_minor: number;
  cost_per_ship_formatted: string;
  birthday_cash_bundle_eligible?: boolean;
  purchase_breakdown?: PurchaseBreakdown;
}
