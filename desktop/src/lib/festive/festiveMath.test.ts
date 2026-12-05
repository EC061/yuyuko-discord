import { describe, expect, it } from "vitest";
import catalogJson from "../../../../src/wows_bot/resources/festive_catalogs/15.11.json";
import {
  Mulberry32,
  computeEffectivePoolRates,
  formatMinorCurrency,
  parseMajorToMinor,
  runSimulationLocal,
} from "./simulatorEngine";
import type { ContainerConfig, ContainerId, CurrencyConfig, GoldenContainerConfig, PoolKey } from "../../types/festive";

const CONTAINERS = catalogJson.containers as unknown as Record<ContainerId, ContainerConfig>;
const GOLDEN = catalogJson.nested_containers.golden_gift as unknown as GoldenContainerConfig;
const CURRENCIES = catalogJson.currencies as unknown as Record<"USD" | "EUR" | "CNY" | "JPY", CurrencyConfig>;
const POOL_SHIP_IDS: Record<PoolKey, number[]> = {
  common: catalogJson.santa_pools.common.map((s) => s.ship_id),
  uncommon: catalogJson.santa_pools.uncommon.map((s) => s.ship_id),
  rare: catalogJson.santa_pools.rare.map((s) => s.ship_id),
};

describe("Festive math & cross-language parity with Python engine.py", () => {
  it("matches Python Mulberry32(1337) outputs bit-for-bit", () => {
    const rng = new Mulberry32(1337);
    const seq = Array.from({ length: 5 }, () => rng.nextUint32());
    expect(seq).toEqual([792042790, 815997621, 3480950701, 2764880138, 1850162886]);
  });

  it("matches Python simulate_containers(seed=42, trials=500, 20 Ultra) bit-for-bit", () => {
    const res = runSimulationLocal({
      seasonId: "15.11",
      containers: CONTAINERS,
      goldenContainer: GOLDEN,
      poolShipIds: POOL_SHIP_IDS,
      ownedShipIds: [],
      wishlistShipIds: [],
      boxCounts: { santas_ultra_gift: 20, santas_mega_gift: 0, santas_gift: 0 },
      pityCounters: {},
      reinvestDoubloons: false,
      reinvestContainer: "santas_mega_gift",
      trials: 500,
      seed: 42,
    });
    expect(res.summary.total_ships.mean).toBe(6.744);
    expect(res.summary.total_ships.p50).toBe(7);
    expect(res.summary.golden_gifts.mean).toBe(3.718);
    expect(res.summary.golden_gifts.p50).toBe(4);
  });

  it("matches Python simulate_containers bit-for-bit with initialDoubloons, reinvestment, pool completion & duplicate steel", () => {
    const allSantaSorted = [...POOL_SHIP_IDS.common, ...POOL_SHIP_IDS.uncommon, ...POOL_SHIP_IDS.rare].sort((a, b) => a - b);
    const res = runSimulationLocal({
      seasonId: "15.11",
      containers: CONTAINERS,
      goldenContainer: GOLDEN,
      poolShipIds: POOL_SHIP_IDS,
      ownedShipIds: allSantaSorted.slice(0, 120),
      wishlistShipIds: [],
      boxCounts: { santas_ultra_gift: 0, santas_mega_gift: 120, santas_gift: 0 },
      pityCounters: {},
      reinvestDoubloons: true,
      reinvestContainer: "santas_mega_gift",
      initialDoubloons: 1100,
      trials: 300,
      seed: 77,
    });
    expect(res.initial_doubloons).toBe(1100);
    expect(res.summary.total_ships.mean).toBe(21.593);
    expect(res.summary.duplicate_santa_ships?.mean).toBe(1.433);
    expect(res.summary.steel.mean).toBe(5521.667);
    expect(res.summary.steel_from_duplicates?.mean).toBe(1791.667);
    expect(res.summary.doubloons.mean).toBe(752.083);
    expect(res.summary.doubloons_gross?.mean).toBe(16391.667);
    expect(res.summary.doubloons_spent?.mean).toBe(16739.583);
    expect(res.summary.reinvested_boxes.mean).toBe(15.243);
    expect(res.pool_completion).toEqual({ santa_cleared_prob: 0.52333, golden_cleared_prob: 0, bf_owned_prob: 0 });
  });

  it("matches Python quantile rounding & trial-budget clamping on edge cases", () => {
    const qRes = runSimulationLocal({
      seasonId: "15.11",
      containers: CONTAINERS,
      goldenContainer: GOLDEN,
      poolShipIds: POOL_SHIP_IDS,
      ownedShipIds: [],
      wishlistShipIds: [],
      boxCounts: { santas_ultra_gift: 4, santas_mega_gift: 0, santas_gift: 0 },
      pityCounters: {},
      reinvestDoubloons: false,
      reinvestContainer: "santas_mega_gift",
      trials: 102,
      seed: 171,
    });
    expect(qRes.summary.total_ships.mean).toBe(1.422);
    expect(qRes.summary.total_ships.p50).toBe(2);

    const capRes = runSimulationLocal({
      seasonId: "15.11",
      containers: CONTAINERS,
      goldenContainer: GOLDEN,
      poolShipIds: POOL_SHIP_IDS,
      ownedShipIds: [],
      wishlistShipIds: [],
      boxCounts: { santas_ultra_gift: 500, santas_mega_gift: 500, santas_gift: 500 },
      pityCounters: {},
      reinvestDoubloons: false,
      reinvestContainer: "santas_mega_gift",
      trials: 10000,
      seed: 1,
    });
    expect(capRes.trials).toBe(1000); // Clamped identically to Python (1_500_000 / 1500 = 1000)
  });

  it("computes proportional rollover accurately when Common pool is exhausted", () => {
    const rates = computeEffectivePoolRates(
      CONTAINERS.santas_ultra_gift,
      "santas_ultra_gift",
      { common: 0, uncommon: 10, rare: 10 }
    );
    expect(rates.pools.common.effective_rate).toBe(0);
    expect(rates.pools.uncommon.effective_rate).toBeCloseTo(0.24, 5);
    expect(rates.pools.rare.effective_rate).toBeCloseTo(0.08, 5);
  });

  it("handles zero-decimal JPY and two-decimal USD minor currency units cleanly", () => {
    expect(parseMajorToMinor("149.99", 2)).toBe(14999);
    expect(parseMajorToMinor("15,000", 0)).toBe(15000);
    expect(formatMinorCurrency(15000, CURRENCIES.JPY)).toBe("¥15,000");
    expect(formatMinorCurrency(14999, CURRENCIES.USD)).toBe("$149.99");
  });
});
