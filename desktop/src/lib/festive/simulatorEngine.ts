/**
 * Pure TypeScript festive math & Monte Carlo simulator mirrored with Python `services/festive/engine.py`.
 * Uses identical Mulberry32 PRNG, Slot-1 mutual exclusion, proportional rollover, and integer minor units.
 */

import type { CurrencyCode } from "../../types";
import type {
  ContainerConfig,
  ContainerId,
  ContainerRatesSummary,
  CurrencyConfig,
  GoldenContainerConfig,
  PoolKey,
  PoolRateInfo,
  SimulationResult,
  SlotOutcomeConfig,
  StatQuantiles,
} from "../../types/festive";

const POOL_KEYS: PoolKey[] = ["common", "uncommon", "rare"];

export class Mulberry32 {
  private state: number;

  constructor(seed: number) {
    this.state = seed >>> 0;
  }

  nextUint32(): number {
    this.state = (this.state + 0x6d2b79f5) >>> 0;
    let t = this.state;
    t = Math.imul(t ^ (t >>> 15), t | 1) >>> 0;
    t = (t ^ ((t + (Math.imul(t ^ (t >>> 7), t | 61) >>> 0)) >>> 0)) >>> 0;
    return (t ^ (t >>> 14)) >>> 0;
  }

  randInt(upperExclusive: number): number {
    if (upperExclusive <= 1) return 0;
    const u = BigInt(this.nextUint32());
    return Number((u * BigInt(upperExclusive)) >> 32n);
  }
}

export function formatMinorCurrency(minorAmount: number, cfg: CurrencyConfig): string {
  const exp = cfg.minor_unit_exponent ?? 2;
  if (exp === 0) {
    return `${cfg.symbol}${Math.round(minorAmount).toLocaleString()}`;
  }
  const major = minorAmount / 10 ** exp;
  return `${cfg.symbol}${major.toLocaleString(undefined, {
    minimumFractionDigits: exp,
    maximumFractionDigits: exp,
  })}`;
}

export function parseMajorToMinor(raw: string | number, minorUnitExponent: number): number {
  const cleaned = String(raw ?? "")
    .trim()
    .replace(/,/g, "");
  if (!cleaned) return 0;
  const neg = cleaned.startsWith("-");
  const body = neg ? cleaned.slice(1) : cleaned;
  const [wholeS, fracS = ""] = body.split(".");
  const whole = wholeS ? Number.parseInt(wholeS, 10) || 0 : 0;
  let val = 0;
  if (minorUnitExponent === 0) {
    val = whole + (fracS.length > 0 && fracS[0] >= "5" ? 1 : 0);
  } else {
    const padded = (fracS + "0".repeat(minorUnitExponent + 1)).slice(0, minorUnitExponent + 1);
    let frac = Number.parseInt(padded.slice(0, -1), 10) || 0;
    if (padded[padded.length - 1] >= "5") frac += 1;
    val = whole * 10 ** minorUnitExponent + frac;
  }
  return neg ? -val : val;
}

export function expectedOpensPerShip(baseProb: number, pity: number, currentPity = 0): number {
  if (baseProb <= 0) return Math.max(1, pity - currentPity);
  const m = Math.max(1, pity - Math.max(0, Math.min(pity - 1, currentPity)));
  const q = 1 - baseProb;
  return (1 - q ** m) / baseProb;
}

function extractShipWeightsBp(cfg: ContainerConfig): Record<PoolKey, number> {
  const w: Record<PoolKey, number> = { common: 0, uncommon: 0, rare: 0 };
  for (const out of cfg.slots[0].outcomes) {
    if (out.type === "ship_pool" && out.pool) {
      w[out.pool] += out.weight_bp;
    }
  }
  return w;
}

export function computeEffectivePoolRates(
  cfg: ContainerConfig,
  containerId: ContainerId,
  remainingCounts: Record<PoolKey, number>,
  rolloverRule = "proportional"
): ContainerRatesSummary {
  const baseBp = extractShipWeightsBp(cfg);
  const totalBp = baseBp.common + baseBp.uncommon + baseBp.rare;
  const pBase = totalBp / 10000;
  const pity = cfg.guaranteed_ship_at;
  const meanOpens = expectedOpensPerShip(pBase, pity, 0);
  const effTotal = meanOpens > 0 ? 1 / meanOpens : 0;

  let activeBp = 0;
  for (const k of POOL_KEYS) {
    if ((remainingCounts[k] || 0) > 0) activeBp += baseBp[k];
  }
  const allExhausted = activeBp === 0;

  const pools = {} as Record<PoolKey, PoolRateInfo>;
  for (const k of POOL_KEYS) {
    const rem = Math.max(0, remainingCounts[k] || 0);
    const bRate = baseBp[k] / 10000;
    const effRate = rem > 0 && activeBp > 0 ? (baseBp[k] / activeBp) * pBase : 0;
    const mult = bRate > 0 ? effRate / bRate : 0;
    pools[k] = {
      remaining: rem,
      base_rate: Number(bRate.toFixed(6)),
      effective_rate: Number(effRate.toFixed(6)),
      multiplier: Number(mult.toFixed(4)),
      per_ship_rate: rem > 0 ? Number((effRate / rem).toFixed(6)) : 0,
      exhausted: rem === 0,
    };
  }

  return {
    container_id: containerId,
    rollover_rule: rolloverRule,
    base_total_ship_rate: Number(pBase.toFixed(6)),
    pity_threshold: pity,
    mean_opens_per_ship: Number(meanOpens.toFixed(4)),
    long_run_effective_ship_rate: Number(effTotal.toFixed(6)),
    all_pools_exhausted: allExhausted,
    duplicate_compensation: cfg.duplicate_compensation,
    pools,
  };
}

function wilson95Ci(hits: number, trials: number): [number, number] {
  if (trials <= 0) return [0, 0];
  const z = 1.959963984540054;
  const p = hits / trials;
  const denom = 1 + (z * z) / trials;
  const center = (p + (z * z) / (2 * trials)) / denom;
  const margin = (z * Math.sqrt((p * (1 - p) + (z * z) / (4 * trials)) / trials)) / denom;
  return [
    Math.max(0, Number((center - margin).toFixed(5))),
    Math.min(1, Number((center + margin).toFixed(5))),
  ];
}

function quantileSorted(arr: Int32Array, q: number): number {
  if (arr.length === 0) return 0;
  // Standard half-up rounding matching Python int(math.floor((n - 1) * q + 0.5))
  const idx = Math.max(0, Math.min(arr.length - 1, Math.floor((arr.length - 1) * q + 0.5)));
  return arr[idx];
}

function summarizeArray(arr: Int32Array): StatQuantiles {
  const copy = Int32Array.from(arr);
  copy.sort();
  let sum = 0;
  for (let i = 0; i < copy.length; i++) sum += copy[i];
  return {
    mean: copy.length > 0 ? Number((sum / copy.length).toFixed(3)) : 0,
    p10: quantileSorted(copy, 0.1),
    p50: quantileSorted(copy, 0.5),
    p90: quantileSorted(copy, 0.9),
  };
}

function sampleOutcome(outcomes: SlotOutcomeConfig[], rng: Mulberry32): SlotOutcomeConfig {
  const r = rng.randInt(10000);
  let acc = 0;
  for (let i = 0; i < outcomes.length; i++) {
    acc += outcomes[i].weight_bp;
    if (r < acc) return outcomes[i];
  }
  return outcomes[outcomes.length - 1];
}

function pickPoolProportional(
  baseBp: Record<PoolKey, number>,
  rem: Record<PoolKey, number[]>,
  rng: Mulberry32
): PoolKey | null {
  let active = 0;
  if (rem.common.length > 0) active += baseBp.common;
  if (rem.uncommon.length > 0) active += baseBp.uncommon;
  if (rem.rare.length > 0) active += baseBp.rare;
  if (active <= 0) return null;

  const r = rng.randInt(active);
  let acc = 0;
  for (const k of POOL_KEYS) {
    if (rem[k].length === 0) continue;
    acc += baseBp[k];
    if (r < acc) return k;
  }
  for (const k of POOL_KEYS) {
    if (rem[k].length > 0) return k;
  }
  return null;
}

export interface SimulateInput {
  seasonId: string;
  containers: Record<ContainerId, ContainerConfig>;
  goldenContainer: GoldenContainerConfig;
  poolShipIds: Record<PoolKey, number[]>;
  ownedShipIds: number[];
  wishlistShipIds: number[];
  boxCounts: Record<ContainerId, number>;
  pityCounters: Partial<Record<ContainerId | "golden_gift", number>>;
  reinvestDoubloons: boolean;
  reinvestContainer?: "santas_mega_gift" | "santas_gift";
  /** Leftover doubloons available before opening crates; combined with dropped doubloons when reinvestDoubloons is true. */
  initialDoubloons?: number;
  trials: number;
  seed: number;
  includeCurve?: boolean;
}

const MAX_SIM_TOTAL_OPENS = 1_500_000;
/** Per-container box cap applied to every simulation input. */
export const MAX_SIM_BOXES_PER_CONTAINER = 500;

export function runSimulationLocal(input: SimulateInput): SimulationResult {
  let nTrials = Math.max(100, Math.min(10000, Math.floor(input.trials || 5000)));
  const counts: Record<ContainerId, number> = {
    santas_ultra_gift: Math.max(0, Math.min(MAX_SIM_BOXES_PER_CONTAINER, Math.floor(input.boxCounts.santas_ultra_gift || 0))),
    santas_mega_gift: Math.max(0, Math.min(MAX_SIM_BOXES_PER_CONTAINER, Math.floor(input.boxCounts.santas_mega_gift || 0))),
    santas_gift: Math.max(0, Math.min(MAX_SIM_BOXES_PER_CONTAINER, Math.floor(input.boxCounts.santas_gift || 0))),
  };
  const baseTotalBoxes = counts.santas_ultra_gift + counts.santas_mega_gift + counts.santas_gift;
  if (baseTotalBoxes > 0 && baseTotalBoxes * nTrials > MAX_SIM_TOTAL_OPENS) {
    nTrials = Math.max(200, Math.floor(MAX_SIM_TOTAL_OPENS / baseTotalBoxes));
  }
  const ownedSet = new Set(input.ownedShipIds);
  const unownedWishlist = new Set(input.wishlistShipIds.filter((id) => !ownedSet.has(id)));

  // Canonical ascending sort guarantees bit-for-bit Python <-> TS parity regardless of UI sort
  const baseUnowned: Record<PoolKey, number[]> = {
    common: input.poolShipIds.common.filter((id) => !ownedSet.has(id)).sort((a, b) => a - b),
    uncommon: input.poolShipIds.uncommon.filter((id) => !ownedSet.has(id)).sort((a, b) => a - b),
    rare: input.poolShipIds.rare.filter((id) => !ownedSet.has(id)).sort((a, b) => a - b),
  };

  const gCfg = input.goldenContainer;
  const gStdBase = (gCfg.ship_groups.standard?.ship_ids || []).filter((id) => !ownedSet.has(id)).sort((a, b) => a - b);
  const gGoldBase = (gCfg.ship_groups.golden?.ship_ids || []).filter((id) => !ownedSet.has(id)).sort((a, b) => a - b);
  const gPityLimit = gCfg.guaranteed_ship_at;
  const bfBranch = gCfg.exhaustion_branch;
  const bfPityLimit = bfBranch?.pity_threshold || 3;
  const bfCompSteel = bfBranch?.compensation_steel || 2500;
  const bfShipId = bfBranch?.ship_id || 3539941073;
  const bfBaseOwned = ownedSet.has(bfShipId);
  const bfOutcomes: SlotOutcomeConfig[] = bfBranch?.slots?.[0]?.outcomes || [
    { type: "bf_ship", weight_bp: 5000 },
    { type: "resource", resource: "research_points", amount: 10000, weight_bp: 2500 },
    { type: "resource", resource: "steel", amount: 5000, weight_bp: 2500 },
  ];

  const weightsByBox: Record<ContainerId, Record<PoolKey, number>> = {
    santas_ultra_gift: extractShipWeightsBp(input.containers.santas_ultra_gift),
    santas_mega_gift: extractShipWeightsBp(input.containers.santas_mega_gift),
    santas_gift: extractShipWeightsBp(input.containers.santas_gift),
  };

  const reinvestContainer = input.reinvestContainer || "santas_mega_gift";
  const reinvestUnitCost = reinvestContainer === "santas_mega_gift" ? 1250 : 250;
  const reinvest5Cost = reinvestContainer === "santas_mega_gift" ? 5625 : 1125;
  const reinvest20Cost = reinvestContainer === "santas_mega_gift" ? 18750 : 4500;
  const initDubs = input.reinvestDoubloons ? Math.max(0, Math.floor(input.initialDoubloons || 0)) : 0;

  const totalShipsArr = new Int32Array(nTrials);
  const totalAllShipsArr = new Int32Array(nTrials);
  const rareShipsArr = new Int32Array(nTrials);
  const uncommonShipsArr = new Int32Array(nTrials);
  const commonShipsArr = new Int32Array(nTrials);
  const goldenBoxesArr = new Int32Array(nTrials);
  const goldenShipsArr = new Int32Array(nTrials);
  const bfBoxesArr = new Int32Array(nTrials);
  const bfShipsArr = new Int32Array(nTrials);
  const dupSantaShipsArr = new Int32Array(nTrials);
  const dubsArr = new Int32Array(nTrials);
  const dubsGrossArr = new Int32Array(nTrials);
  const dubsSpentArr = new Int32Array(nTrials);
  const coalArr = new Int32Array(nTrials);
  const steelArr = new Int32Array(nTrials);
  const dupSteelArr = new Int32Array(nTrials);
  const rpArr = new Int32Array(nTrials);
  const creditsArr = new Int32Array(nTrials);
  const premArr = new Int32Array(nTrials);
  const reinvArr = new Int32Array(nTrials);

  let santaClearedHits = 0;
  let goldenClearedHits = 0;
  let bfOwnedHits = 0;
  let wishlistAnyHits = 0;
  let wishlistAllHits = 0;
  const rng = new Mulberry32(input.seed);
  const openOrder: ContainerId[] = ["santas_ultra_gift", "santas_mega_gift", "santas_gift"];

  for (let t = 0; t < nTrials; t++) {
    const rem: Record<PoolKey, number[]> = {
      common: baseUnowned.common.slice(),
      uncommon: baseUnowned.uncommon.slice(),
      rare: baseUnowned.rare.slice(),
    };
    const gStd = gStdBase.slice();
    const gGold = gGoldBase.slice();

    const pity: Record<ContainerId, number> = {
      santas_ultra_gift: Math.max(0, Math.min(input.containers.santas_ultra_gift.guaranteed_ship_at - 1, input.pityCounters.santas_ultra_gift || 0)),
      santas_mega_gift: Math.max(0, Math.min(input.containers.santas_mega_gift.guaranteed_ship_at - 1, input.pityCounters.santas_mega_gift || 0)),
      santas_gift: Math.max(0, Math.min(input.containers.santas_gift.guaranteed_ship_at - 1, input.pityCounters.santas_gift || 0)),
    };
    let gPity = Math.max(0, Math.min(gPityLimit - 1, input.pityCounters.golden_gift || 0));
    let bfPity = 0;

    let gotShips = 0;
    let gotRare = 0;
    let gotUncommon = 0;
    let gotCommon = 0;
    let gotGBoxes = 0;
    let gotGShips = 0;
    let gotDubs = 0;
    let spendableDubs = initDubs;
    let dubsReinvestSpent = 0;
    let gotBfBoxes = 0;
    let gotBfShips = 0;
    let gotDupSantaShips = 0;
    let bfOwned = bfBaseOwned;
    let gotCoal = 0;
    let gotSteel = 0;
    let gotDupSteel = 0;
    let gotRp = 0;
    let gotCredits = 0;
    let gotPrem = 0;
    let reinvested = 0;
    const acquired = new Set<number>();

    const queue: Record<ContainerId, number> = { ...counts };
    const maxExtra = 500;

    const openBattleForged = () => {
      gotBfBoxes += 1;
      let hitBf = false;
      if (bfPity >= bfPityLimit - 1) {
        hitBf = true;
      } else {
        const bo = sampleOutcome(bfOutcomes, rng);
        if (bo.type === "bf_ship") {
          hitBf = true;
        } else {
          bfPity += 1;
          if (bo.type === "resource") {
            if (bo.resource === "steel") gotSteel += bo.amount || 0;
            else if (bo.resource === "research_points") gotRp += bo.amount || 0;
          }
        }
      }
      if (hitBf) {
        bfPity = 0;
        if (!bfOwned) {
          bfOwned = true;
          acquired.add(bfShipId);
          gotBfShips += 1;
        } else {
          gotSteel += bfCompSteel;
          gotDupSteel += bfCompSteel;
        }
      }
    };

    const openGolden = () => {
      let hitShip = false;
      if (gPity >= gPityLimit - 1) {
        hitShip = true;
      } else {
        const o = sampleOutcome(gCfg.slots[0].outcomes, rng);
        if (o.type === "nested_ship_group") {
          hitShip = true;
        } else {
          gPity += 1;
          if (o.type === "resource") {
            if (o.resource === "steel") gotSteel += o.amount || 0;
            else if (o.resource === "research_points") gotRp += o.amount || 0;
          }
        }
      }

      if (hitShip) {
        gPity = 0;
        if (gStd.length === 0 && gGold.length === 0) {
          openBattleForged();
          return;
        }
        let arr: number[];
        if (gStd.length > 0 && gGold.length > 0) {
          arr = rng.randInt(10000) < 1 ? gGold : gStd;
        } else if (gStd.length > 0) {
          arr = gStd;
        } else {
          arr = gGold;
        }
        const idx = rng.randInt(arr.length);
        const sid = arr.splice(idx, 1)[0];
        acquired.add(sid);
        gotGShips += 1;
      }
    };

    while (true) {
      let openedAny = false;
      for (const cid of openOrder) {
        const nOpen = queue[cid];
        if (nOpen <= 0) continue;
        queue[cid] = 0;
        openedAny = true;
        const cfg = input.containers[cid];
        const slot0 = cfg.slots[0].outcomes;
        const sideSlots = cfg.slots.slice(1);
        const cWeights = weightsByBox[cid];
        const cPityLimit = cfg.guaranteed_ship_at;
        const cComp = cfg.duplicate_compensation.amount;

        for (let b = 0; b < nOpen; b++) {
          const forced = pity[cid] >= cPityLimit - 1;
          if (forced) {
            pity[cid] = 0;
            const pk = pickPoolProportional(cWeights, rem, rng);
            if (pk === null) {
              gotSteel += cComp;
              gotDupSteel += cComp;
              gotDupSantaShips += 1;
            } else {
              const sid = rem[pk].splice(rng.randInt(rem[pk].length), 1)[0];
              acquired.add(sid);
              gotShips += 1;
              if (pk === "rare") gotRare += 1;
              else if (pk === "uncommon") gotUncommon += 1;
              else gotCommon += 1;
            }
          } else {
            const out0 = sampleOutcome(slot0, rng);
            if (out0.type === "ship_pool") {
              pity[cid] = 0;
              const pk = pickPoolProportional(cWeights, rem, rng);
              if (pk === null) {
                gotSteel += cComp;
                gotDupSteel += cComp;
                gotDupSantaShips += 1;
              } else {
                const sid = rem[pk].splice(rng.randInt(rem[pk].length), 1)[0];
                acquired.add(sid);
                gotShips += 1;
                if (pk === "rare") gotRare += 1;
                else if (pk === "uncommon") gotUncommon += 1;
                else gotCommon += 1;
              }
            } else {
              pity[cid] += 1;
              if (out0.type === "container" && out0.container_id === "golden_gift") {
                gotGBoxes += 1;
                openGolden();
              } else if (out0.type === "resource") {
                const amt = out0.amount || 0;
                if (out0.resource === "doubloons") {
                  gotDubs += amt;
                  spendableDubs += amt;
                } else if (out0.resource === "coal") gotCoal += amt;
                else if (out0.resource === "steel") gotSteel += amt;
                else if (out0.resource === "credits") gotCredits += amt;
                else if (out0.resource === "premium_days") gotPrem += amt;
              }
            }
          }

          for (const side of sideSlots) {
            const sout = sampleOutcome(side.outcomes, rng);
            if (sout.type === "resource") {
              const amt = sout.amount || 0;
              if (sout.resource === "doubloons") {
                gotDubs += amt;
                spendableDubs += amt;
              } else if (sout.resource === "coal") gotCoal += amt;
              else if (sout.resource === "steel") gotSteel += amt;
              else if (sout.resource === "credits") gotCredits += amt;
              else if (sout.resource === "premium_days") gotPrem += amt;
            }
          }
        }
      }

      if (input.reinvestDoubloons && reinvested < maxExtra) {
        if (spendableDubs >= reinvest20Cost && reinvested + 20 <= maxExtra) {
          spendableDubs -= reinvest20Cost;
          dubsReinvestSpent += reinvest20Cost;
          queue[reinvestContainer] += 20;
          reinvested += 20;
          continue;
        }
        if (spendableDubs >= reinvest5Cost && reinvested + 5 <= maxExtra) {
          spendableDubs -= reinvest5Cost;
          dubsReinvestSpent += reinvest5Cost;
          queue[reinvestContainer] += 5;
          reinvested += 5;
          continue;
        }
        if (spendableDubs >= reinvestUnitCost) {
          const buyN = Math.min(Math.floor(spendableDubs / reinvestUnitCost), maxExtra - reinvested);
          if (buyN > 0) {
            const costU = buyN * reinvestUnitCost;
            spendableDubs -= costU;
            dubsReinvestSpent += costU;
            queue[reinvestContainer] += buyN;
            reinvested += buyN;
            continue;
          }
        }
      }
      if (!openedAny) break;
    }

    totalShipsArr[t] = gotShips;
    totalAllShipsArr[t] = gotShips + gotGShips + gotBfShips;
    rareShipsArr[t] = gotRare;
    uncommonShipsArr[t] = gotUncommon;
    commonShipsArr[t] = gotCommon;
    goldenBoxesArr[t] = gotGBoxes;
    goldenShipsArr[t] = gotGShips;
    bfBoxesArr[t] = gotBfBoxes;
    bfShipsArr[t] = gotBfShips;
    dupSantaShipsArr[t] = gotDupSantaShips;
    dubsArr[t] = input.reinvestDoubloons ? spendableDubs : gotDubs;
    dubsGrossArr[t] = gotDubs;
    dubsSpentArr[t] = dubsReinvestSpent;
    coalArr[t] = gotCoal;
    steelArr[t] = gotSteel;
    dupSteelArr[t] = gotDupSteel;
    rpArr[t] = gotRp;
    creditsArr[t] = gotCredits;
    premArr[t] = gotPrem;
    reinvArr[t] = reinvested;

    if (rem.common.length === 0 && rem.uncommon.length === 0 && rem.rare.length === 0) santaClearedHits += 1;
    if (gStd.length === 0 && gGold.length === 0) goldenClearedHits += 1;
    if (bfOwned) bfOwnedHits += 1;

    if (unownedWishlist.size > 0) {
      let wHits = 0;
      for (const wid of unownedWishlist) {
        if (acquired.has(wid)) wHits += 1;
      }
      if (wHits >= 1) wishlistAnyHits += 1;
      if (wHits === unownedWishlist.size) wishlistAllHits += 1;
    }
  }

  // Optional 8-point progression curve scaling the user's actual crate mix (never phantom boxes when 0!)
  let curve: SimulationResult["curve"] = undefined;
  if (input.includeCurve && baseTotalBoxes > 0) {
    const steps = Math.min(8, Math.max(2, Math.ceil(baseTotalBoxes / 5)));
    curve = [];
    for (let i = 1; i <= steps; i++) {
      const frac = i / steps;
      const scUltra = Math.round(counts.santas_ultra_gift * frac);
      const scMega = Math.round(counts.santas_mega_gift * frac);
      const scGift = Math.round(counts.santas_gift * frac);
      const scTotal = scUltra + scMega + scGift;
      if (scTotal <= 0) continue;
      const pt = runSimulationLocal({
        ...input,
        boxCounts: {
          santas_ultra_gift: scUltra,
          santas_mega_gift: scMega,
          santas_gift: scGift,
        },
        trials: 1200,
        includeCurve: false,
      });
      curve.push({
        boxes: scTotal,
        shipsP10: pt.summary.total_ships.p10,
        shipsP50: pt.summary.total_ships.p50,
        shipsP90: pt.summary.total_ships.p90,
        wishlistPct: Number((pt.wishlist.prob_at_least_one * 100).toFixed(1)),
        rarePct: Number(((pt.summary.rare_ships.mean > 0 ? Math.min(1, pt.summary.rare_ships.mean) : 0) * 100).toFixed(1)),
      });
    }
  }

  return {
    trials: nTrials,
    seed: input.seed,
    season_id: input.seasonId,
    box_counts: counts,
    reinvest_doubloons: input.reinvestDoubloons,
    initial_doubloons: initDubs,
    summary: {
      total_ships: summarizeArray(totalShipsArr),
      total_all_ships: summarizeArray(totalAllShipsArr),
      rare_ships: summarizeArray(rareShipsArr),
      uncommon_ships: summarizeArray(uncommonShipsArr),
      common_ships: summarizeArray(commonShipsArr),
      golden_gifts: summarizeArray(goldenBoxesArr),
      golden_ships: summarizeArray(goldenShipsArr),
      battle_forged_opened: summarizeArray(bfBoxesArr),
      battle_forged_ships: summarizeArray(bfShipsArr),
      duplicate_santa_ships: summarizeArray(dupSantaShipsArr),
      doubloons: summarizeArray(dubsArr),
      doubloons_gross: summarizeArray(dubsGrossArr),
      doubloons_spent: summarizeArray(dubsSpentArr),
      coal: summarizeArray(coalArr),
      steel: summarizeArray(steelArr),
      steel_from_duplicates: summarizeArray(dupSteelArr),
      research_points: summarizeArray(rpArr),
      credits: summarizeArray(creditsArr),
      premium_days: summarizeArray(premArr),
      reinvested_boxes: summarizeArray(reinvArr),
    },
    pool_completion: {
      santa_cleared_prob: Number((santaClearedHits / nTrials).toFixed(5)),
      golden_cleared_prob: Number((goldenClearedHits / nTrials).toFixed(5)),
      bf_owned_prob: Number((bfOwnedHits / nTrials).toFixed(5)),
    },
    wishlist: {
      unowned_target_count: unownedWishlist.size,
      prob_at_least_one: unownedWishlist.size > 0 ? Number((wishlistAnyHits / nTrials).toFixed(5)) : 0,
      prob_at_least_one_ci95: unownedWishlist.size > 0 ? wilson95Ci(wishlistAnyHits, nTrials) : [0, 0],
      prob_all: unownedWishlist.size > 0 ? Number((wishlistAllHits / nTrials).toFixed(5)) : 0,
      prob_all_ci95: unownedWishlist.size > 0 ? wilson95Ci(wishlistAllHits, nTrials) : [0, 0],
    },
    curve,
  };
}

export function currencyLabel(code: CurrencyCode): string {
  switch (code) {
    case "USD":
      return "USD ($)";
    case "EUR":
      return "EUR (€)";
    case "CNY":
      return "CNY (¥)";
    case "JPY":
      return "JPY (¥)";
  }
}
