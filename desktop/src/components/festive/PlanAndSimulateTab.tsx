import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Compass,
  Dices,
  Gift,
  Info,
  Loader2,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { apiRequest } from "../../lib/bridge";
import {
  currencyLabel,
  formatMinorCurrency,
  parseMajorToMinor,
  runSimulationLocal,
  MAX_SIM_BOXES_PER_CONTAINER,
  type SimulateInput,
} from "../../lib/festive/simulatorEngine";
import { useTheme } from "../../lib/themes";
import { PlanEndResultCard, PlanGoldenOutlookCard } from "./GoldenGiftCards";
import type { CurrencyCode, Lang } from "../../types";
import type {
  BirthdayCouponMode,
  ContainerId,
  FestiveSnapshotResponse,
  PersistedFestiveState,
  PlannerGoal,
  PoolKey,
  PurchaseBreakdown,
  PurchasePackItem,
  RouteComparisonItem,
  SimulationResult,
} from "../../types/festive";

export type PlanSimMode = "plan" | "sim";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  onChangeCurrency: (c: CurrencyCode) => void;
  snapshot: FestiveSnapshotResponse;
  state: PersistedFestiveState;
  onUpdateState: (patch: Partial<PersistedFestiveState>) => void;
  onApplyScrubbedToWhatIf: (shipIds: number[]) => void;
  mode: PlanSimMode;
  onChangeMode: (m: PlanSimMode) => void;
}

const WARNING_CHIP_STYLE: React.CSSProperties = {
  color: "var(--warning)",
  background: "color-mix(in srgb, var(--warning) 14%, transparent)",
  borderColor: "color-mix(in srgb, var(--warning) 30%, transparent)",
};

const WARNING_BOX_STYLE: React.CSSProperties = {
  borderColor: "color-mix(in srgb, var(--warning) 42%, transparent)",
  background: "color-mix(in srgb, var(--warning) 9%, transparent)",
};

function containerShortName(cid: ContainerId, zh: boolean): string {
  if (cid === "santas_ultra_gift") return zh ? "终极礼物" : "Ultra";
  if (cid === "santas_mega_gift") return zh ? "超级礼物" : "Mega";
  return zh ? "普通礼物" : "Gift";
}

function formatPackLabel(pack: PurchasePackItem, zh: boolean): string {
  const name = containerShortName(pack.container_id, zh);
  const sizeLabel =
    pack.pack_size === 1
      ? zh
        ? "单箱"
        : "1×"
      : zh
        ? `${pack.pack_size}连`
        : `${pack.pack_size}-pack`;
  const costPart = pack.cost_formatted
    ? pack.cost_formatted
    : pack.doubloons
      ? `${pack.doubloons.toLocaleString()} ${zh ? "金" : "Dub"}`
      : "";
  return zh
    ? `${pack.pack_count} × ${sizeLabel}${name}（${pack.boxes}箱${costPart ? ` · ${costPart}` : ""}）`
    : `${pack.pack_count} × ${sizeLabel} ${name} (${pack.boxes} boxes${costPart ? ` · ${costPart}` : ""})`;
}

function formatBoxSummary(
  boxes: { santas_ultra_gift?: number; santas_mega_gift?: number; santas_gift?: number },
  zh: boolean
): string {
  const parts: string[] = [];
  const u = boxes.santas_ultra_gift || 0;
  const m = boxes.santas_mega_gift || 0;
  const g = boxes.santas_gift || 0;
  if (u > 0) parts.push(zh ? `${u} 终极礼物` : `${u} Ultra`);
  if (m > 0) parts.push(zh ? `${m} 超级礼物` : `${m} Mega`);
  if (g > 0) parts.push(zh ? `${g} 普通礼物` : `${g} Gift`);
  return parts.length > 0 ? parts.join(" + ") : zh ? "0 箱" : "0 crates";
}

/** Format ship counts consistently so small values (<1) keep 2 decimals and parts never look broken. */
function formatShipParts(regular: number, golden: number): { reg: string; gold: string; total: string } {
  const rawTotal = regular + golden;
  const decimals = rawTotal > 0 && rawTotal < 1 ? 2 : 1;
  const scale = 10 ** decimals;
  const totalRounded = Math.round(rawTotal * scale) / scale;
  const regRounded = Math.round(regular * scale) / scale;
  const goldRounded = Math.max(0, Math.round((totalRounded - regRounded) * scale) / scale);
  return {
    reg: regRounded.toFixed(decimals),
    gold: goldRounded.toFixed(decimals),
    total: totalRounded.toFixed(decimals),
  };
}

function birthdayHintText(mode: BirthdayCouponMode, bdayMax: number, zh: boolean): string {
  if (mode === "none") {
    return zh
      ? "按商店原价计算，不使用生日返利券。"
      : "Standard store pricing with no Birthday Coupon applied.";
  }
  if (mode === "doubloon_topup") {
    return zh
      ? `特惠商城买达布隆（上限买 ${bdayMax.toLocaleString()} 送 ${bdayMax.toLocaleString()} = ${(bdayMax * 2).toLocaleString()} 金，约半价），再用达布隆买箱；超出上限的预算自动用常规现金买最优箱。`
      : `Buy Doubloons in Web Shop (up to ${bdayMax.toLocaleString()} + 100% bonus = ${(bdayMax * 2).toLocaleString()} Dubs, ~50% off), then buy Mega crates; any cash above the cap buys optimal cash bundles.`;
  }
  return zh
    ? "对圣诞现金礼包直接使用 100% 达布隆返利；部分区服网页商城不支持圣诞箱用券，结账前请核对 SKU 资格。"
    : "Applies 100% Doubloon cashback directly on Santa cash bundles; regional Web Shop eligibility varies, so verify at checkout.";
}

export const PlanAndSimulateTab: React.FC<Props> = ({
  lang,
  currency,
  onChangeCurrency,
  snapshot,
  state,
  onUpdateState,
  onApplyScrubbedToWhatIf,
  mode,
  onChangeMode,
}) => {
  const zh = lang === "zh";
  const { tokens } = useTheme();

  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showTestPull, setShowTestPull] = useState(false);
  const [loadingPlan, setLoadingPlan] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [plan, setPlan] = useState<any | null>(null);
  const [planFingerprint, setPlanFingerprint] = useState<string | null>(null);
  const [sfCoalAddedAmount, setSfCoalAddedAmount] = useState<number>(0);
  const [customPriceDrafts, setCustomPriceDrafts] = useState<Record<string, string>>({});

  // Key simulation results by mode so switching tabs never mixes Plan and Custom results
  const [simState, setSimState] = useState<{ mode: PlanSimMode; result: SimulationResult } | null>(null);
  const [simBusy, setSimBusy] = useState(false);
  const [testPullLog, setTestPullLog] = useState<Array<{ box: string; outcome: string; highlight?: boolean }>>([]);
  const [testPullSeed, setTestPullSeed] = useState(() => Date.now() & 0x7fffffff);

  const workerRef = useRef<Worker | null>(null);
  const reqSeqRef = useRef(0);
  const planReqSeqRef = useRef(0);
  const lastPayloadRef = useRef<{ mode: PlanSimMode; payload: SimulateInput } | null>(null);

  const targetKey = `${snapshot.target.realm}:${snapshot.target.account_id}:${snapshot.season.season_id}`;
  useEffect(() => {
    planReqSeqRef.current += 1;
    setPlan(null);
    setPlanFingerprint(null);
    setPlanError(null);
    setSfCoalAddedAmount(0);
  }, [targetKey]);

  useEffect(() => {
    setCustomPriceDrafts({});
  }, [currency, targetKey]);

  const curCfg = snapshot.season.currencies[currency];
  const bdayMax = snapshot.season.birthday_coupon.max_bonus_doubloons;

  const autoGold = snapshot.private_wallet?.gold ?? 0;
  const autoCredits = snapshot.private_wallet?.credits ?? 0;
  const isGoldOverridden = snapshot.private_wallet !== null && state.walletManual.doubloonsOverride !== null;
  const isCreditsOverridden = snapshot.private_wallet !== null && state.walletManual.creditsOverride !== null;
  const effectiveGold = state.walletManual.doubloonsOverride ?? autoGold;
  const effectiveCredits = state.walletManual.creditsOverride ?? autoCredits;

  const snowflakeCoalTotal = useMemo(
    () => Math.round((snapshot.snowflakes.resources.coal.base * (100 + state.clanCoalPct)) / 100),
    [snapshot.snowflakes.resources.coal.base, state.clanCoalPct]
  );

  const baseOwnedIds = useMemo(() => {
    const out: number[] = [];
    for (const pk of ["common", "uncommon", "rare"] as PoolKey[]) {
      for (const s of snapshot.santa_pool.pools[pk]) {
        if (s.owned) out.push(s.ship_id);
      }
    }
    for (const s of snapshot.santa_pool.golden_pool || []) {
      if (s.owned) out.push(s.ship_id);
    }
    // New Jersey BF (Battle Forged branch): owned means duplicate steel, not a new ship.
    const bf = snapshot.santa_pool.battle_forged_ship;
    if (bf?.owned) out.push(bf.ship_id);
    return out;
  }, [snapshot]);

  const poolBreakdown = useMemo(() => {
    const santaIds = new Set<number>();
    let santaOwnedBefore = 0;
    for (const pk of ["common", "uncommon", "rare"] as PoolKey[]) {
      for (const s of snapshot.santa_pool.pools[pk]) {
        santaIds.add(s.ship_id);
        if (s.owned) santaOwnedBefore += 1;
      }
    }
    const goldenPool = snapshot.santa_pool.golden_pool || [];
    const goldenOwnedBefore = goldenPool.filter((s) => s.owned).length;
    const bf = snapshot.santa_pool.battle_forged_ship ?? null;
    const scrubbedIds: number[] = (plan?.scrubbed_ship_ids as number[] | undefined) || [];
    const santaScrubbed = scrubbedIds.filter((id) => santaIds.has(id)).length;
    return {
      santaOwnedBefore,
      santaTotal: santaIds.size,
      santaScrubbed,
      goldenOwnedBefore,
      goldenTotal: goldenPool.length,
      bfOwnedBefore: Boolean(bf?.owned),
      hasBfShip: Boolean(bf),
    };
  }, [snapshot, plan]);

  const customSimOwnedIds = useMemo(() => {
    const s = new Set<number>(baseOwnedIds);
    for (const wid of state.whatIfOwnedIds) s.add(wid);
    return Array.from(s);
  }, [baseOwnedIds, state.whatIfOwnedIds]);

  const planOwnedIds = useMemo(() => {
    const s = new Set<number>(baseOwnedIds);
    for (const sid of (plan?.scrubbed_ship_ids as number[] | undefined) || []) {
      s.add(sid);
    }
    return Array.from(s);
  }, [baseOwnedIds, plan]);
  const planOwnedSet = useMemo(() => new Set<number>(planOwnedIds), [planOwnedIds]);

  const poolShipIds = useMemo<Record<PoolKey, number[]>>(
    () => ({
      common: snapshot.santa_pool.pools.common.map((s) => s.ship_id).sort((a, b) => a - b),
      uncommon: snapshot.santa_pool.pools.uncommon.map((s) => s.ship_id).sort((a, b) => a - b),
      rare: snapshot.santa_pool.pools.rare.map((s) => s.ship_id).sort((a, b) => a - b),
    }),
    [snapshot]
  );

  // Build exact optimize payload & deterministic fingerprint so ANY input change flags a stale plan
  const optimizeRequestBody = useMemo(() => {
    const cashMinor =
      state.paymentPath === "doubloons"
        ? 0
        : parseMajorToMinor(state.cashBudgetMajor || "0", curCfg.minor_unit_exponent);
    return {
      season_id: snapshot.season.season_id,
      owned_ship_ids: baseOwnedIds,
      wishlist_ship_ids: state.wishlistIds,
      sold_tech_tree_ships: state.guardrails.includeTechTreeRebuy ? snapshot.sold_tech_tree_ships : [],
      wallet: {
        cash_budget_minor: cashMinor,
        doubloons: effectiveGold,
        coal: state.walletManual.coal,
        steel: state.guardrails.allowSteelToCoal ? state.walletManual.steel : 0,
        credits: state.guardrails.includeTechTreeRebuy ? effectiveCredits : 0,
        free_xp: 0,
        research_points: 0,
        community_tokens: state.walletManual.communityTokens,
        festive_tokens: snapshot.snowflakes.resources.festive_tokens,
        has_resource_coupon_25: state.walletManual.hasResourceCoupon25,
        has_doubloon_coupon_25: state.walletManual.hasDoubloonCoupon25,
      },
      currency,
      custom_prices_minor: state.customPricesMinor[currency] || {},
      pity_counters: state.pityCounters,
      goal: state.goal,
      payment_path: state.paymentPath,
      birthday_coupon_mode: state.paymentPath === "real_money" ? state.birthdayMode : "none",
      birthday_topup_dubs: Math.min(bdayMax, state.birthdayTopupDubs || bdayMax),
      starting_dub_valuation: state.startingDubValuation,
      allow_steel_scrub: false,
      allow_steel_to_coal: state.guardrails.allowSteelToCoal,
      steel_reserve_goal: state.guardrails.steelReserveGoal,
      include_rb_reset_advice: false,
      rb_has_double_bonus: false,
      researched_unbought_t10_count: state.guardrails.includeTechTreeRebuy ? state.guardrails.researchedUnboughtT10 : 0,
    };
  }, [
    snapshot,
    baseOwnedIds,
    state,
    currency,
    curCfg.minor_unit_exponent,
    bdayMax,
    effectiveGold,
    effectiveCredits,
  ]);

  const currentInputFingerprint = useMemo(
    () => JSON.stringify({ targetKey, body: optimizeRequestBody }),
    [targetKey, optimizeRequestBody]
  );
  const isPlanStale = Boolean(plan && planFingerprint && planFingerprint !== currentInputFingerprint);

  // Setup Web Worker (fallback cleanly to inline execution in JSDOM/Vitest)
  useEffect(() => {
    if (typeof Worker === "undefined") return;
    try {
      const w = new Worker(new URL("../../lib/festive/simulator.worker.ts", import.meta.url), {
        type: "module",
      });
      w.onmessage = (e: MessageEvent<{ id: number; ok: boolean; result?: SimulationResult }>) => {
        if (e.data.id !== reqSeqRef.current) return;
        setSimBusy(false);
        const curMeta = lastPayloadRef.current;
        if (!curMeta) return;
        if (e.data.ok && e.data.result) {
          setSimState({ mode: curMeta.mode, result: e.data.result });
        } else {
          setSimState({
            mode: curMeta.mode,
            result: runSimulationLocal({ ...curMeta.payload, trials: 1500 }),
          });
        }
      };
      const handleWorkerFailure = () => {
        w.terminate();
        workerRef.current = null;
        setSimBusy(false);
        const curMeta = lastPayloadRef.current;
        if (curMeta) {
          setSimState({
            mode: curMeta.mode,
            result: runSimulationLocal({ ...curMeta.payload, trials: 1500 }),
          });
        }
      };
      w.onerror = handleWorkerFailure;
      w.onmessageerror = handleWorkerFailure;
      workerRef.current = w;
      return () => {
        w.terminate();
        workerRef.current = null;
      };
    } catch {
      workerRef.current = null;
    }
  }, []);

  const planStep5 = plan?.steps?.[4] ?? null;
  const planBoxes = useMemo<Record<ContainerId, number>>(
    () => ({
      santas_ultra_gift: Number(planStep5?.recommended_boxes?.santas_ultra_gift || 0),
      santas_mega_gift: Number(planStep5?.recommended_boxes?.santas_mega_gift || 0),
      santas_gift: Number(planStep5?.recommended_boxes?.santas_gift || 0),
    }),
    [planStep5]
  );

  const effectiveCustomBoxes = useMemo<Record<ContainerId, number>>(
    () => ({
      santas_ultra_gift: state.paymentPath === "doubloons" ? 0 : state.boxCounts.santas_ultra_gift || 0,
      santas_mega_gift: state.boxCounts.santas_mega_gift || 0,
      santas_gift: state.boxCounts.santas_gift || 0,
    }),
    [state.paymentPath, state.boxCounts]
  );

  const planReinvest = state.planReinvestDoubloons ?? true;
  const activeSimBoxes = mode === "plan" ? planBoxes : effectiveCustomBoxes;
  const activeSimOwned = mode === "plan" ? planOwnedIds : customSimOwnedIds;
  const activeSimReinvest = mode === "plan" ? planReinvest : state.reinvestDoubloons;
  const activeSimInitialDubs =
    mode === "plan" && planReinvest
      ? Math.max(0, Math.floor(Number(plan?.ledger?.ending_balances?.doubloons || 0)))
      : 0;
  const activeTotalBoxes =
    activeSimBoxes.santas_ultra_gift + activeSimBoxes.santas_mega_gift + activeSimBoxes.santas_gift;

  // Only expose simResult matching the active mode so Plan/Sim never cross-contaminate
  const simResult = simState && simState.mode === mode ? simState.result : null;
  // The plan cards must never pair a new plan's ledger with the previous plan's Monte Carlo.
  const simMatchesPlan = Boolean(
    simResult &&
      simResult.reinvest_doubloons === planReinvest &&
      (simResult.initial_doubloons ?? 0) === activeSimInitialDubs &&
      (["santas_ultra_gift", "santas_mega_gift", "santas_gift"] as ContainerId[]).every(
        (cid) => Number(simResult.box_counts?.[cid] ?? 0) === Math.min(MAX_SIM_BOXES_PER_CONTAINER, planBoxes[cid])
      )
  );

  useEffect(() => {
    if (activeTotalBoxes <= 0 || (mode === "plan" && !plan)) {
      reqSeqRef.current += 1;
      lastPayloadRef.current = null;
      setSimBusy(false);
      setSimState(null);
      return;
    }
    const payload: SimulateInput = {
      seasonId: snapshot.season.season_id,
      containers: snapshot.season.containers,
      goldenContainer: snapshot.season.nested_containers.golden_gift,
      poolShipIds,
      ownedShipIds: activeSimOwned,
      wishlistShipIds: state.wishlistIds,
      boxCounts: activeSimBoxes,
      pityCounters: state.pityCounters,
      reinvestDoubloons: activeSimReinvest,
      reinvestContainer: "santas_mega_gift",
      initialDoubloons: activeSimInitialDubs,
      trials: 5000,
      seed: 20261201,
      includeCurve: true,
    };
    lastPayloadRef.current = { mode, payload };

    const reqId = ++reqSeqRef.current;
    if (workerRef.current) {
      setSimBusy(true);
      setSimState((prev) => (prev && prev.mode === mode ? prev : null));
      workerRef.current.postMessage({ id: reqId, payload });
    } else {
      const res = runSimulationLocal({ ...payload, trials: 1500 });
      setSimState({ mode, result: res });
    }
  }, [
    mode,
    plan,
    snapshot,
    poolShipIds,
    activeSimOwned,
    state.wishlistIds,
    activeSimBoxes,
    state.pityCounters,
    activeSimReinvest,
    activeSimInitialDubs,
    activeTotalBoxes,
  ]);

  // Custom Box Simulator upfront spend estimate (uses optimal per-box bundle sorting matching engine.py)
  const customCostEstimate = useMemo(() => {
    const overrides = state.customPricesMinor[currency] || {};
    const packCashOptimal = (cid: ContainerId, n: number): number => {
      if (n <= 0) return 0;
      const bundles = snapshot.season.containers[cid].cash_bundles
        .map((b) => ({
          count: b.count,
          price: Math.max(1, overrides[b.id] ?? b.prices_minor[currency]),
        }))
        .sort((a, b) => a.price / Math.max(1, a.count) - b.price / Math.max(1, b.count) || b.count - a.count);
      let rem = n;
      let total = 0;
      for (const b of bundles) {
        if (rem >= b.count && b.count > 0) {
          const k = Math.floor(rem / b.count);
          total += k * b.price;
          rem -= k * b.count;
        }
      }
      if (rem > 0 && bundles.length > 0) {
        const smallest = bundles[bundles.length - 1];
        total += Math.ceil(rem / Math.max(1, smallest.count)) * smallest.price;
      }
      return total;
    };
    const packDubs = (n: number, d20: number, d5: number, d1: number): number => {
      const n20 = Math.floor(n / 20);
      const rem20 = n % 20;
      const n5 = Math.floor(rem20 / 5);
      const n1 = rem20 % 5;
      return n20 * d20 + n5 * d5 + n1 * d1;
    };

    const nUltra = effectiveCustomBoxes.santas_ultra_gift;
    const nMega = effectiveCustomBoxes.santas_mega_gift;
    const nGift = effectiveCustomBoxes.santas_gift;

    if (state.paymentPath === "doubloons") {
      const dubsMega = packDubs(nMega, 18750, 5625, 1250);
      const dubsGift = packDubs(nGift, 4500, 1125, 250);
      const totalDubs = dubsMega + dubsGift;
      const refPack = curCfg.reference_doubloon_pack;
      const mult = state.startingDubValuation === "sunk" ? 0 : state.startingDubValuation === "birthday" ? 0.5 : 1.0;
      const eqMinor = Math.round((totalDubs / refPack.doubloons) * refPack.price_minor * mult);
      return {
        primaryText: `${totalDubs.toLocaleString()} ${zh ? "达布隆" : "Doubloons"}`,
        secondaryText:
          state.startingDubValuation === "sunk"
            ? zh
              ? "按已存沉没成本计 $0 现金"
              : "Sunk valuation (0 new cash)"
            : `${zh ? "折合" : "≈"} ${formatMinorCurrency(eqMinor, curCfg)}`,
      };
    }

    const uCost = packCashOptimal("santas_ultra_gift", nUltra);
    let mCost = packCashOptimal("santas_mega_gift", nMega);
    const gCost = packCashOptimal("santas_gift", nGift);

    if (state.birthdayMode === "doubloon_topup" && nMega > 0) {
      const dubsNeeded = packDubs(nMega, 18750, 5625, 1250);
      const coveredDubs = Math.min(dubsNeeded, bdayMax * 2);
      const basePaidDubs = Math.ceil(coveredDubs / 2);
      const refPack = curCfg.reference_doubloon_pack;
      const bdayMinor = Math.round((basePaidDubs / refPack.doubloons) * refPack.price_minor);
      const remDubs = Math.max(0, dubsNeeded - coveredDubs);
      const remMinor = Math.round((remDubs / refPack.doubloons) * refPack.price_minor);
      mCost = Math.min(mCost, bdayMinor + remMinor);
    }

    const totalMinor = uCost + mCost + gCost;
    const meanShips = simResult?.summary.total_all_ships?.mean ?? simResult?.summary.total_ships.mean ?? 0;
    const perShipMinor = meanShips > 0 ? Math.round(totalMinor / meanShips) : 0;
    return {
      primaryText: formatMinorCurrency(totalMinor, curCfg),
      secondaryText:
        meanShips > 0
          ? `${formatMinorCurrency(perShipMinor, curCfg)} / ${zh ? "船" : "ship"}`
          : zh
            ? "选择箱子数量以计算单船成本"
            : "Add crates to compute cost/ship",
    };
  }, [snapshot, state, effectiveCustomBoxes, currency, curCfg, bdayMax, simResult, zh]);

  const activeAdvancedCount =
    (Object.values(state.pityCounters).some((v) => v > 0) ? 1 : 0) +
    (state.customPricesMinor[currency] && Object.keys(state.customPricesMinor[currency] || {}).length > 0 ? 1 : 0) +
    (state.guardrails.allowSteelToCoal ? 1 : 0) +
    (state.guardrails.includeTechTreeRebuy ? 1 : 0) +
    (state.walletManual.communityTokens > 0 ? 1 : 0);

  async function handleComputePlan() {
    const reqId = ++planReqSeqRef.current;
    const reqFingerprint = currentInputFingerprint;
    setLoadingPlan(true);
    setPlanError(null);
    onChangeMode("plan");
    try {
      const res = await apiRequest<any>("POST", "/api/v1/festive/optimize", optimizeRequestBody);
      if (reqId !== planReqSeqRef.current) return;
      if (!res.ok) {
        setPlanError((res.body as any)?.detail || `Error ${res.status}`);
      } else {
        setPlan(res.body);
        setPlanFingerprint(reqFingerprint);
      }
    } catch (e: any) {
      if (reqId !== planReqSeqRef.current) return;
      setPlanError(e?.message || String(e));
    } finally {
      if (reqId === planReqSeqRef.current) setLoadingPlan(false);
    }
  }

  function handleSendPlanToSimulator() {
    if (!planStep5) return;
    const patch: Partial<PersistedFestiveState> = {
      boxCounts: {
        santas_ultra_gift: planBoxes.santas_ultra_gift,
        santas_mega_gift: planBoxes.santas_mega_gift,
        santas_gift: planBoxes.santas_gift,
      },
      reinvestDoubloons: planReinvest,
    };
    // Ensure Ultra crates from a cash plan aren't silently zeroed if user switched to Doubloons Only
    if (planBoxes.santas_ultra_gift > 0 && state.paymentPath === "doubloons") {
      patch.paymentPath = "real_money";
    }
    onUpdateState(patch);
    onChangeMode("sim");
  }

  function handleToggleSnowflakeCoal() {
    if (sfCoalAddedAmount > 0) {
      onUpdateState({
        walletManual: {
          ...state.walletManual,
          coal: Math.max(0, state.walletManual.coal - sfCoalAddedAmount),
        },
      });
      setSfCoalAddedAmount(0);
    } else if (snowflakeCoalTotal > 0) {
      onUpdateState({
        walletManual: {
          ...state.walletManual,
          coal: state.walletManual.coal + snowflakeCoalTotal,
        },
      });
      setSfCoalAddedAmount(snowflakeCoalTotal);
    }
  }

  function handleCustomPriceChange(bid: string, defMinor: number, raw: string) {
    setCustomPriceDrafts((prev) => ({ ...prev, [bid]: raw }));
    const parsed = parseMajorToMinor(raw, curCfg.minor_unit_exponent);
    if (parsed <= 0) return;
    const curMap = { ...(state.customPricesMinor[currency] || {}) };
    if (parsed === defMinor) {
      delete curMap[bid];
    } else {
      curMap[bid] = parsed;
    }
    const nextAll = { ...state.customPricesMinor };
    if (Object.keys(curMap).length === 0) {
      delete nextAll[currency];
    } else {
      nextAll[currency] = curMap;
    }
    onUpdateState({ customPricesMinor: nextAll });
  }

  function bumpBox(cid: ContainerId, delta: number) {
    const cur = state.boxCounts[cid] || 0;
    const next = Math.max(0, Math.min(500, cur + delta));
    onUpdateState({ boxCounts: { ...state.boxCounts, [cid]: next } });
  }

  function handleRunTestPull(cid: ContainerId, n: number) {
    const nextSeed = (testPullSeed + 7919) & 0x7fffffff;
    setTestPullSeed(nextSeed);
    const res = runSimulationLocal({
      seasonId: snapshot.season.season_id,
      containers: snapshot.season.containers,
      goldenContainer: snapshot.season.nested_containers.golden_gift,
      poolShipIds,
      ownedShipIds: customSimOwnedIds,
      wishlistShipIds: state.wishlistIds,
      boxCounts: {
        santas_ultra_gift: cid === "santas_ultra_gift" ? n : 0,
        santas_mega_gift: cid === "santas_mega_gift" ? n : 0,
        santas_gift: cid === "santas_gift" ? n : 0,
      },
      pityCounters: state.pityCounters,
      reinvestDoubloons: false,
      trials: 1,
      seed: nextSeed,
    });
    const label = zh ? snapshot.season.containers[cid].name_zh : snapshot.season.containers[cid].name_en;
    const ships = res.summary.total_ships.p50;
    const rare = res.summary.rare_ships.p50;
    const goldB = res.summary.golden_gifts.p50;
    const dubs = res.summary.doubloons.p50;
    const coal = res.summary.coal.p50;
    const line = zh
      ? `抽出 ${ships} 艘船（稀有 ${rare}）· 金箱 ${goldB} · 达布隆 +${dubs.toLocaleString()} · 煤炭 +${coal.toLocaleString()}`
      : `${ships} ships (${rare} rare) · ${goldB} Golden · +${dubs.toLocaleString()} Dubs · +${coal.toLocaleString()} Coal`;
    setTestPullLog((prev) => [{ box: `${n}× ${label}`, outcome: line, highlight: ships > 0 }, ...prev].slice(0, 12));
  }

  // Build ONLY actionable, non-empty steps with sequential numbering (1, 2, 3...)
  const planView = useMemo(() => {
    if (!plan || !Array.isArray(plan.steps) || plan.steps.length < 5) return null;
    const [st1, st2, st3, st4, st5] = plan.steps;
    const pb: PurchaseBreakdown | undefined = st5.purchase_breakdown;
    const freeMega = Number(st4.allocation?.mega_boxes || 0);
    const freeGift = Number(st4.allocation?.gift_boxes || 0);
    const freeTotal = freeMega + freeGift;
    const recUltra = Number(st5.recommended_boxes?.santas_ultra_gift || 0);
    const recMega = Number(st5.recommended_boxes?.santas_mega_gift || 0);
    const recGift = Number(st5.recommended_boxes?.santas_gift || 0);
    const totalBoxes = recUltra + recMega + recGift;
    const purchasedBoxes = Math.max(0, totalBoxes - freeTotal);

    const directScrubbedCount = (plan.scrubbed_ship_ids || []).length;
    const expRegular = Number(st5.expected_regular_ships ?? st5.expected_ships ?? 0);
    const expGolden = Number(st5.expected_golden_ships ?? 0);
    const expCrateTotal = Number(st5.expected_total_ships ?? expRegular + expGolden);
    const totalExpectedShips = directScrubbedCount + expCrateTotal;
    const crateShipDisplay = formatShipParts(expRegular, expGolden);
    const totalShipDisplay =
      totalExpectedShips > 0 && totalExpectedShips < 1
        ? totalExpectedShips.toFixed(2)
        : totalExpectedShips.toFixed(1);

    const routes: RouteComparisonItem[] = Array.isArray(st5.route_comparisons) ? st5.route_comparisons : [];
    const winnerRoute = routes.find((r) => r.route_id === st5.recommended_route) || null;
    const winnerShips = Number(winnerRoute?.expected_total_ships ?? winnerRoute?.expected_ships ?? expCrateTotal);
    const alternativeRoutes = routes.filter((r) => r.route_id !== st5.recommended_route);

    const activeSteps: Array<{ key: string; render: (num: number) => React.ReactNode }> = [];

    // Optional Step: Tech-tree credit rebuy (only when user opted in AND actions exist)
    const st1Actions = Array.isArray(st1?.actions) ? st1.actions : [];
    if (st1Actions.length > 0) {
      activeSteps.push({
        key: "tech_tree",
        render: (num) => (
          <div key="tech_tree" className="space-y-2">
            <div className="flex items-start gap-2.5">
              <span className="w-5 h-5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5 tnum">
                {num}
              </span>
              <div className="min-w-0">
                <div className="font-bold text-xs">
                  {zh
                    ? `买回 ${st1Actions.length} 艘已售银币船再扫雪`
                    : `Re-buy ${st1Actions.length} Sold Tech-Tree Ship(s) for Extra Snowflakes`}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                  {zh
                    ? "原因：您已勾选银币船扫雪扩展；用银币买回曾出战但已出售的银币船可领取一次性圣诞煤炭或礼券。"
                    : "Why: You opted into Credit re-buys; repurchasing previously played & sold tech-tree ships grants one-time Snowflake Coal or Tokens."}
                </div>
              </div>
            </div>
            <div className="pl-7 space-y-1.5">
              {st1Actions.map((a: any, idx: number) => (
                <div
                  key={idx}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs tnum"
                >
                  <span className="font-semibold">
                    {a.kind === "researched_t10_buy"
                      ? zh
                        ? `购入 ${a.count} 艘已研发 X 级银币船`
                        : `Buy ${a.count} Researched T10 Ship(s)`
                      : `${zh ? a.name_zh : a.name_en} (T${a.tier})`}
                  </span>
                  <span className="text-[11px] text-[var(--text-secondary)]">
                    {(a.credit_cost / 1_000_000).toFixed(1)}M {zh ? "银币" : "Credits"} → +{a.reward_amount}{" "}
                    {a.reward_resource === "festive_tokens"
                      ? zh
                        ? "圣诞礼券"
                        : "Festive Tokens"
                      : a.reward_resource === "coal"
                        ? zh
                          ? "煤炭"
                          : "Coal"
                        : zh
                          ? "钢铁"
                          : "Steel"}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ),
      });
    }

    // Coal Scrubbing / Veteran Container Step
    const coalActions = Array.isArray(st2?.actions) ? st2.actions : [];
    if (coalActions.length > 0 || st2?.veteran_container_option) {
      const coalSavedDubs = coalActions.reduce(
        (acc: number, a: any) => acc + Number(a.marginal_dub_value || 0),
        0
      );
      activeSteps.push({
        key: "coal_scrub",
        render: (num) => (
          <div key="coal_scrub" className="space-y-2">
            <div className="flex items-start gap-2.5">
              <span className="w-5 h-5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5 tnum">
                {num}
              </span>
              <div className="min-w-0">
                <div className="font-bold text-xs">
                  {coalActions.length > 0
                    ? zh
                      ? `先用煤炭买掉圣诞池里的 ${coalActions.length} 艘直购船（免费清池）`
                      : `Buy ${coalActions.length} Coal Ship(s) from the Santa Pool First (Free Scrubbing)`
                    : zh
                      ? "先用社区代币兑换老兵招募箱（可选免费清池）"
                      : "Redeem Veteran Recruiting Containers with Community Tokens (Optional Scrub)"}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                  {coalActions.length > 0
                    ? zh
                      ? `原因：开箱前先用免费煤炭把这些船移出船池，避免宝贵的现金箱抽到原本能用煤炭免费换的船（约省下 ${Math.round(coalSavedDubs).toLocaleString()} 达布隆）。`
                      : `Why: Buying these ships with free Coal before opening crates removes them from the drop pool so paid crates won't waste a drop on them (~${Math.round(coalSavedDubs).toLocaleString()} Dubs saved).`
                    : zh
                      ? "原因：老兵招募箱与圣诞船池存在重叠，开圣诞箱前先开启有机会免费清池。"
                      : "Why: Veteran Recruiting containers overlap with unowned Santa-pool ships; open them before Santa crates."}
                </div>
              </div>
            </div>
            <div className="pl-7 space-y-1.5">
              {coalActions.map((a: any, idx: number) => (
                <div
                  key={idx}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs tnum"
                >
                  <span className="flex items-center gap-1.5 flex-wrap">
                    <span className="font-semibold">
                      {zh ? a.name_zh : a.name_en} (T{a.tier})
                    </span>
                    {a.used_resource_coupon_25 && (
                      <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">
                        {zh ? "使用 25% 煤炭券" : "Use 25% Coal Coupon"}
                      </span>
                    )}
                  </span>
                  <span>
                    <strong>
                      {Number(a.coal_cost_final).toLocaleString()} {zh ? "煤炭" : "Coal"}
                    </strong>
                    {a.used_resource_coupon_25 && a.coal_base && (
                      <span className="text-[11px] text-[var(--text-muted)] ml-1.5">
                        ({zh ? "原价" : "base"} {Number(a.coal_base).toLocaleString()})
                      </span>
                    )}
                  </span>
                </div>
              ))}
              {st2.veteran_container_option && (
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-card)] px-3 py-1.5 text-[11px] text-[var(--text-secondary)]">
                  {zh ? st2.veteran_container_option.note_zh : st2.veteran_container_option.note_en}
                </div>
              )}
            </div>
          </div>
        ),
      });
    }

    // Direct Doubloon Scrubbing Step (only if ships recommended)
    const dubActions = Array.isArray(st3?.actions) ? st3.actions : [];
    if (dubActions.length > 0) {
      activeSteps.push({
        key: "dub_scrub",
        render: (num) => (
          <div key="dub_scrub" className="space-y-2">
            <div className="flex items-start gap-2.5">
              <span className="w-5 h-5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5 tnum">
                {num}
              </span>
              <div className="min-w-0">
                <div className="font-bold text-xs">
                  {zh
                    ? `用达布隆直购 ${dubActions.length} 艘低于开箱均价的低级船`
                    : `Buy ${dubActions.length} Low-Cost Ship(s) Directly with Doubloons`}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                  {zh
                    ? `原因：这些船直购价比超级箱平均出船成本（~${Math.round(st3.benchmark_crate_dubs_per_ship || 5431).toLocaleString()} 金/船）更便宜；若更看重开箱附带的黄金箱与加成卡，也可跳过此步。`
                    : `Why: Direct cost is lower than the Mega crate average (~${Math.round(st3.benchmark_crate_dubs_per_ship || 5431).toLocaleString()} Dubs/ship). Skip if you prefer Golden Gift & booster byproducts from rolling.`}
                </div>
              </div>
            </div>
            <div className="pl-7 space-y-1.5">
              {dubActions.map((a: any, idx: number) => (
                <div
                  key={idx}
                  className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs tnum"
                >
                  <span className="flex items-center gap-1.5 flex-wrap">
                    <span className="font-semibold">
                      {zh ? a.name_zh : a.name_en} (T{a.tier})
                    </span>
                    {a.used_doubloon_coupon_25 && (
                      <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">
                        {zh ? "使用 25% 达布隆券" : "Use 25% Dub Coupon"}
                      </span>
                    )}
                  </span>
                  <span>
                    <strong>
                      {Number(a.dubs_cost_final).toLocaleString()} {zh ? "达布隆" : "Dubs"}
                    </strong>
                    {a.net_dubs_saved > 0 && (
                      <span className="text-[11px] text-[var(--friendly)] ml-1.5">
                        ({zh ? "省" : "save"} ~{Math.round(a.net_dubs_saved).toLocaleString()})
                      </span>
                    )}
                  </span>
                </div>
              ))}
            </div>
          </div>
        ),
      });
    }

    // Free Festive Token Redemption Step (only if tokens yield >= 1 box)
    if (freeTotal > 0) {
      activeSteps.push({
        key: "tokens",
        render: (num) => (
          <div key="tokens" className="space-y-2">
            <div className="flex items-start gap-2.5">
              <span className="w-5 h-5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5 tnum">
                {num}
              </span>
              <div className="min-w-0">
                <div className="font-bold text-xs">
                  {zh
                    ? `用 ${st4.tokens_available} 张圣诞扫雪礼券兑换免费补给箱并开启`
                    : `Redeem ${st4.tokens_available} Festive Token(s) for Free Crates`}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                  {zh
                    ? "原因：在清池后再开启免费箱，可提高抽到稀有/高级船的概率；常规情况下 5 张换 1 超级箱收益高于 5 个普通箱。"
                    : "Why: Open free crates after scrubbing for better pool odds; 1 Mega (5 tokens) normally outperforms 5 Gifts unless Gift pity is imminent."}
                </div>
              </div>
            </div>
            <div className="pl-7">
              <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs tnum">
                <span>🎟️ {zh ? `${st4.tokens_available} 张圣诞礼券兑换` : `${st4.tokens_available} Festive Tokens`}</span>
                <span className="flex items-center gap-2 flex-wrap">
                  <strong>{formatBoxSummary({ santas_mega_gift: freeMega, santas_gift: freeGift }, zh)}</strong>
                  <span className="text-[11px] text-[var(--text-muted)]">
                    ({zh ? `免费 · 期望约 ${st4.allocation.expected_ships} 船` : `Free · ~${st4.allocation.expected_ships} ships`})
                  </span>
                  {st4.allocation.open_gift_first > 0 && (
                    <span className="chip" style={WARNING_CHIP_STYLE}>
                      {zh
                        ? `先开 ${st4.allocation.open_gift_first} 个普通箱触发保底！`
                        : `Open ${st4.allocation.open_gift_first} Gift first for pity!`}
                    </span>
                  )}
                </span>
              </div>
            </div>
          </div>
        ),
      });
    }

    // Main Crate Purchase Step (with explicit Birthday vs Doubloon vs Regular Cash split!)
    if (st5.recommended_route === "no_purchase_needed") {
      activeSteps.push({
        key: "done",
        render: (num) => (
          <div key="done" className="flex items-start gap-2.5">
            <span className="w-5 h-5 rounded-full bg-[var(--bg-subtle)] border border-[var(--border-color)] text-[var(--friendly)] text-[11px] font-semibold flex items-center justify-center shrink-0 mt-0.5 num">
              {num}
            </span>
            <div>
              <div className="font-bold text-xs text-[var(--friendly)]">
                {zh ? "船池已全齐，无需再购买补给箱" : "Pool Complete — No Crate Purchases Needed"}
              </div>
              <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                {zh
                  ? "所有常规圣诞船与黄金箱船均已拥有（或已在前序步骤清池），本方案现金支出 $0。"
                  : "All regular Santa and Golden Gift ships are owned (or scrubbed above). Total crate spend: $0."}
              </div>
            </div>
          </div>
        ),
      });
    } else if (purchasedBoxes > 0 && pb) {
      const bestAlt = alternativeRoutes[0] || null;
      const bestAltShips = Number(bestAlt?.expected_total_ships ?? bestAlt?.expected_ships ?? 0);
      const shipLead = Math.max(0, winnerShips - bestAltShips);

      let routeWhyZh = "按当前预算自动选择单船成本最低的组合包。";
      let routeWhyEn = "Selects the lowest cost-per-ship bundle combination within your budget.";
      if (st5.recommended_route === "birthday_topup_mega") {
        const capTailZh =
          pb.regular_cash_crates.total_boxes > 0
            ? pb.birthday_covered.hit_cap
              ? `；超出生日券 ${bdayMax.toLocaleString()} 返利上限的剩余预算自动改买最优常规现金箱。`
              : "；剩余零头现金自动改买最优常规现金箱。"
            : "。";
        const capTailEn =
          pb.regular_cash_crates.total_boxes > 0
            ? pb.birthday_covered.hit_cap
              ? `; remaining budget above the ${bdayMax.toLocaleString()} cap buys optimal regular cash packs.`
              : "; remaining cash buys optimal regular cash packs."
            : ".";
        routeWhyZh = `生日券 100% 返利买达布隆等价于半价购箱（单船成本仅 ${winnerRoute?.cost_per_ship_formatted || ""}）${
          shipLead >= 0.5 ? `，比直接买现金箱多拿约 ${shipLead.toFixed(1)} 艘船` : ""
        }${capTailZh}`;
        routeWhyEn = `Birthday 100% Doubloon Top-Up effectively halves Mega crate cost (${winnerRoute?.cost_per_ship_formatted || ""}/ship)${
          shipLead >= 0.5 ? `, yielding ~${shipLead.toFixed(1)} more ships than direct cash bundles` : ""
        }${capTailEn}`;
      } else if (st5.recommended_route === "cash_ultra_20") {
        routeWhyZh = "当前预算下现金直购终极礼物单船性价比最高，且附带双倍黄金箱掉率。";
        routeWhyEn = "Direct cash Ultra bundles give the best expected ships per dollar here with 2× Golden Gift rate.";
      } else if (st5.recommended_route === "cash_mega_20") {
        routeWhyZh = "当前预算下现金直购超级礼物组合包单船成本最低。";
        routeWhyEn = "Direct cash Mega bundles achieve the lowest cost per ship within your budget.";
      } else if (st5.recommended_route === "doubloon_mega_20") {
        routeWhyZh = "仅使用现有达布隆按 20 连 / 5 连 / 单箱最优阶梯购入超级礼物。";
        routeWhyEn = "Uses existing Doubloons only, packing optimal 20 / 5 / 1 Mega bundles.";
      }

      const purchasedSummary = formatBoxSummary(
        {
          santas_ultra_gift: recUltra,
          santas_mega_gift: Math.max(0, recMega - freeMega),
        },
        zh
      );

      let subIdx = 0;
      const nextSubLabel = () => String.fromCharCode(97 + subIdx++);

      activeSteps.push({
        key: "crates",
        render: (num) => {
          subIdx = 0;
          return (
            <div key="crates" className="space-y-2.5">
              <div className="flex items-start gap-2.5">
                <span className="w-5 h-5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] text-[11px] font-bold flex items-center justify-center shrink-0 mt-0.5 tnum">
                  {num}
                </span>
                <div className="min-w-0">
                  <div className="font-bold text-xs">
                    {zh
                      ? `购买并开启 ${purchasedSummary}（花费与生日券拆分明细）`
                      : `Purchase & Open ${purchasedSummary} (Exact Spend & Birthday Split)`}
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] mt-0.5">
                    {zh ? `原因：${routeWhyZh}` : `Why: ${routeWhyEn}`}
                  </div>
                </div>
              </div>

              <div className="pl-7 space-y-2">
                {(st5.birthday_cash_bundle_warning_zh || st5.birthday_cash_bundle_warning) && (
                  <div className="alert alert-warning text-[11px]">
                    {zh
                      ? st5.birthday_cash_bundle_warning_zh || st5.birthday_cash_bundle_warning
                      : st5.birthday_cash_bundle_warning_en || st5.birthday_cash_bundle_warning}
                  </div>
                )}

                {/* Part A: Birthday Coupon Covered */}
                {pb.birthday_covered.used && (
                  <div className="rounded-xl border p-3 space-y-1.5 text-xs tnum" style={WARNING_BOX_STYLE}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-bold">
                        🎂 {num}
                        {nextSubLabel()}.{" "}
                        {pb.birthday_covered.mode === "doubloon_topup"
                          ? zh
                            ? "生日券覆盖部分（特惠商城买达布隆）"
                            : "Covered by Birthday Coupon (Web Shop Doubloons)"
                          : zh
                            ? "生日券覆盖部分（合资格现金礼包 100% 返利）"
                            : "Covered by Birthday Coupon (Eligible Cash Bundle)"}
                      </span>
                      <span className="flex items-center gap-1.5">
                        {pb.birthday_covered.hit_cap && (
                          <span className="chip" style={WARNING_CHIP_STYLE}>
                            {zh ? `已用满 ${bdayMax.toLocaleString()} 返利上限` : `Hit ${bdayMax.toLocaleString()} Cap`}
                          </span>
                        )}
                        <strong className="text-sm">{pb.birthday_covered.cash_formatted}</strong>
                      </span>
                    </div>
                    {pb.birthday_covered.mode === "doubloon_topup" ? (
                      <div className="text-[11.5px] text-[var(--text-secondary)]">
                        {zh
                          ? `购买 ${pb.birthday_covered.base_doubloons.toLocaleString()} 基础达布隆 + 生日券 100% 返利赠送 ${pb.birthday_covered.bonus_doubloons.toLocaleString()} 达布隆 = 到账 ${pb.birthday_covered.total_doubloons.toLocaleString()} 达布隆`
                          : `Buy ${pb.birthday_covered.base_doubloons.toLocaleString()} base Doubloons + ${pb.birthday_covered.bonus_doubloons.toLocaleString()} bonus (100%) = ${pb.birthday_covered.total_doubloons.toLocaleString()} total Doubloons`}
                      </div>
                    ) : (
                      <>
                        <div className="text-[11.5px] text-[var(--text-secondary)]">
                          {zh
                            ? `使用生日券购买下方礼包，获得 100% 返利 +${pb.birthday_covered.bonus_doubloons.toLocaleString()} 达布隆`
                            : `Apply Birthday Coupon to the bundle below for +${pb.birthday_covered.bonus_doubloons.toLocaleString()} bonus Doubloons`}
                        </div>
                        {pb.birthday_covered.packs && pb.birthday_covered.packs.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {pb.birthday_covered.packs.map((p, i) => (
                              <span key={i} className="chip" style={WARNING_CHIP_STYLE}>
                                {formatPackLabel(p, zh)}
                              </span>
                            ))}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )}

                {/* Part B: Doubloon Crates */}
                {pb.doubloon_crates.total_boxes > 0 && (
                  <div className="rounded-xl border border-[var(--accent)]/35 bg-[var(--accent-soft)]/35 p-3 space-y-1.5 text-xs tnum">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-bold">
                        🪙 {num}
                        {nextSubLabel()}.{" "}
                        {zh ? "用达布隆在兵工厂购买超级礼物" : "Buy Mega Crates in Armory with Doubloons"}
                      </span>
                      <strong className="text-sm">
                        {zh ? `共 ${pb.doubloon_crates.total_boxes} 箱` : `${pb.doubloon_crates.total_boxes} crates`}
                      </strong>
                    </div>
                    <div className="text-[11.5px] text-[var(--text-secondary)]">
                      {pb.doubloon_crates.from_birthday_doubloons > 0 && pb.doubloon_crates.from_existing_doubloons > 0
                        ? zh
                          ? `资金来源：${pb.doubloon_crates.from_birthday_doubloons.toLocaleString()}（生日券）+ ${pb.doubloon_crates.from_existing_doubloons.toLocaleString()}（账号原有）= 消耗 ${pb.doubloon_crates.doubloons_spent.toLocaleString()} 达布隆`
                          : `Funding: ${pb.doubloon_crates.from_birthday_doubloons.toLocaleString()} (Birthday) + ${pb.doubloon_crates.from_existing_doubloons.toLocaleString()} (existing) = ${pb.doubloon_crates.doubloons_spent.toLocaleString()} Dubs`
                        : pb.doubloon_crates.from_birthday_doubloons > 0
                          ? zh
                            ? `全部来自生日券达布隆，消耗 ${pb.doubloon_crates.doubloons_spent.toLocaleString()} 达布隆`
                            : `Funded by Birthday Doubloons (${pb.doubloon_crates.doubloons_spent.toLocaleString()} Dubs)`
                          : zh
                            ? `使用账号原有达布隆，消耗 ${pb.doubloon_crates.doubloons_spent.toLocaleString()} 达布隆`
                            : `Funded by existing Doubloons (${pb.doubloon_crates.doubloons_spent.toLocaleString()} Dubs)`}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {pb.doubloon_crates.packs.map((p, i) => (
                        <span key={i} className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">
                          {formatPackLabel(p, zh)}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Part C: Regular Cash Crates (NOT covered by Birthday Coupon) */}
                {pb.regular_cash_crates.total_boxes > 0 && (
                  <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1.5 text-[12px] num">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-bold">
                        💵 {num}
                        {nextSubLabel()}.{" "}
                        {pb.birthday_covered.used
                          ? zh
                            ? "常规现金部分（不使用生日券）"
                            : "Regular Cash Portion (Outside Birthday Coupon)"
                          : zh
                            ? "现金直购补给箱组合包"
                            : "Direct Cash Crate Bundles"}
                      </span>
                      <span className="flex items-center gap-1.5">
                        {pb.birthday_covered.used && (
                          <span className="chip bg-[var(--bg-subtle)] text-[var(--text-muted)] border border-[var(--border-color)]">
                            {pb.birthday_covered.hit_cap
                              ? zh
                                ? `超出 ${bdayMax.toLocaleString()} 上限后的剩余预算`
                                : `Remaining budget beyond ${bdayMax.toLocaleString()} cap`
                              : zh
                                ? "剩余现金预算"
                                : "Remaining cash budget"}
                          </span>
                        )}
                        <strong className="text-sm">
                          {pb.regular_cash_crates.cash_formatted} →{" "}
                          {zh ? `${pb.regular_cash_crates.total_boxes} 箱` : `${pb.regular_cash_crates.total_boxes} crates`}
                        </strong>
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {pb.regular_cash_crates.packs.map((p, i) => (
                        <span key={i} className="chip chip-neutral text-[var(--friendly)]">
                          {formatPackLabel(p, zh)}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          );
        },
      });
    }

    return {
      st5,
      pb,
      freeMega,
      freeGift,
      freeTotal,
      recUltra,
      recMega,
      recGift,
      totalBoxes,
      purchasedBoxes,
      directScrubbedCount,
      expRegular,
      expGolden,
      expCrateTotal,
      totalExpectedShips,
      crateShipDisplay,
      totalShipDisplay,
      winnerRoute,
      winnerShips,
      alternativeRoutes,
      activeSteps,
    };
  }, [plan, zh, bdayMax]);

  const showWishlistArea = Boolean(simResult && simResult.wishlist.unowned_target_count > 0);

  return (
    <div className="space-y-4">
      {/* 1. Unified Setup Card (Shared by Optimal Plan & Custom Box Simulator) */}
      <div className="card p-4 space-y-3.5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="font-bold text-sm flex items-center gap-1.5">
              <Compass className="w-4 h-4 text-[var(--accent-text)]" />
              {zh ? "预算与资源配置" : "Budget & Resources"}
            </span>
            <select
              value={currency}
              onChange={(e) => onChangeCurrency(e.target.value as CurrencyCode)}
              className="field py-1 text-xs font-semibold"
              aria-label={zh ? "货币" : "Currency"}
            >
              {(["USD", "EUR", "CNY", "JPY"] as CurrencyCode[]).map((c) => (
                <option key={c} value={c}>
                  {currencyLabel(c)}
                </option>
              ))}
            </select>
          </div>

          <div className="segmented" role="group" aria-label={zh ? "规划目标" : "Planner Goal"}>
            {(
              [
                ["max_ships", zh ? "最大船数" : "Max Ships"],
                ["snipe_wishlist", zh ? "狙击心愿单" : "Snipe Wishlist"],
                ["clear_pool", zh ? "搬空全池" : "Clear 100%"],
              ] as Array<[PlannerGoal, string]>
            ).map(([g, l]) => (
              <button
                key={g}
                type="button"
                aria-pressed={state.goal === g}
                onClick={() => onUpdateState({ goal: g })}
                className={state.goal === g ? "active" : ""}
              >
                {l}
              </button>
            ))}
          </div>
        </div>

        {/* Row 1: Payment Path + Budget + Birthday Coupon */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-1.5">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? "支付方式与预算上限" : "Spend Path & Cash Limit"}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <div className="segmented shrink-0" role="group" aria-label={zh ? "支付方式" : "Spend Path"}>
                <button
                  type="button"
                  aria-pressed={state.paymentPath === "real_money"}
                  onClick={() => onUpdateState({ paymentPath: "real_money" })}
                  className={state.paymentPath === "real_money" ? "active" : ""}
                >
                  {zh ? "现金预算" : "Cash Budget"}
                </button>
                <button
                  type="button"
                  aria-pressed={state.paymentPath === "doubloons"}
                  onClick={() => onUpdateState({ paymentPath: "doubloons" })}
                  className={state.paymentPath === "doubloons" ? "active" : ""}
                >
                  {zh ? "仅用达布隆" : "Doubloons Only"}
                </button>
              </div>

              {state.paymentPath === "real_money" ? (
                <div className="relative flex-1 min-w-[110px]">
                  <span className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-muted)] font-bold pointer-events-none">
                    {curCfg.symbol}
                  </span>
                  <input
                    type="text"
                    inputMode="decimal"
                    aria-label={zh ? "现金预算上限" : "Cash Budget"}
                    value={state.cashBudgetMajor}
                    onChange={(e) => onUpdateState({ cashBudgetMajor: e.target.value })}
                    className="field w-full pl-7 font-bold tnum"
                    placeholder="400"
                  />
                </div>
              ) : (
                <div
                  className="segmented flex-1 min-w-[190px] grid grid-cols-3 text-[11px]"
                  role="group"
                  aria-label={zh ? "达布隆折算口径" : "Doubloon Valuation"}
                >
                  {(
                    [
                      ["sunk", zh ? "沉没 ($0)" : "Sunk"],
                      ["birthday", zh ? "生日 (0.5×)" : "Bday 0.5×"],
                      ["standard", zh ? "原价 (1×)" : "Std 1×"],
                    ] as const
                  ).map(([v, l]) => (
                    <button
                      key={v}
                      type="button"
                      aria-pressed={state.startingDubValuation === v}
                      onClick={() => onUpdateState({ startingDubValuation: v })}
                      className={state.startingDubValuation === v ? "active" : ""}
                    >
                      {l}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh
                ? `🎂 生日券（上限 ${bdayMax.toLocaleString()} 返利金）`
                : `🎂 Birthday Coupon (${bdayMax.toLocaleString()} Dubs cap)`}
            </div>
            <select
              disabled={state.paymentPath === "doubloons"}
              value={state.paymentPath === "doubloons" ? "none" : state.birthdayMode}
              onChange={(e) => onUpdateState({ birthdayMode: e.target.value as BirthdayCouponMode })}
              className="field w-full font-semibold disabled:opacity-50"
              aria-label={zh ? "生日券选项" : "Birthday Coupon Mode"}
            >
              <option value="none">{zh ? "不使用生日券" : "No Birthday Coupon"}</option>
              <option value="doubloon_topup">
                {zh ? "买达布隆 100% 返利（推荐）" : "100% Cashback Doubloon Top-Up (Recommended)"}
              </option>
              <option value="cash_bundle">
                {zh ? "买现金箱 100% 返利（需确认商城资格）" : "100% Cashback Cash Bundles (Verify Eligibility)"}
              </option>
            </select>
            <div className="text-[11px] text-[var(--text-muted)] leading-snug">
              {state.paymentPath === "doubloons"
                ? zh
                  ? "仅用已有达布隆时不涉及现金生日券。"
                  : "Birthday coupon applies to cash purchases only."
                : birthdayHintText(state.birthdayMode, bdayMax, zh)}
            </div>
          </div>
        </div>

        {/* Row 2: Only Core Resources (Doubloons + Coal + 25% Coupons) */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-start">
          <div className="space-y-1">
            <div className="min-h-[20px] flex items-center justify-between gap-1 text-[11px] text-[var(--text-muted)]">
              <span className="flex items-center gap-1.5">
                <span>{zh ? "达布隆" : "Doubloons"}</span>
                {snapshot.private_wallet && !isGoldOverridden ? (
                  <span className="chip chip-neutral text-[var(--friendly)]">
                    {zh ? "WG 已同步" : "WG Synced"}
                  </span>
                ) : isGoldOverridden ? (
                  <span className="chip" style={WARNING_CHIP_STYLE}>
                    {zh ? "已手动覆盖" : "Manual Override"}
                  </span>
                ) : (
                  <span className="chip" style={WARNING_CHIP_STYLE}>
                    {zh ? "需手动" : "Manual"}
                  </span>
                )}
              </span>
              {isGoldOverridden && (
                <button
                  type="button"
                  onClick={() =>
                    onUpdateState({ walletManual: { ...state.walletManual, doubloonsOverride: null } })
                  }
                  className="text-[10.5px] text-[var(--accent-text)] hover:underline flex items-center gap-0.5 cursor-pointer"
                >
                  <RotateCcw className="w-2.5 h-2.5" />
                  {zh ? "恢复同步" : "Reset"}
                </button>
              )}
            </div>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              aria-label={zh ? "达布隆" : "Doubloons"}
              value={effectiveGold}
              onChange={(e) => {
                const parsed = Math.max(0, Number.parseInt(e.target.value, 10) || 0);
                onUpdateState({
                  walletManual: {
                    ...state.walletManual,
                    doubloonsOverride: snapshot.private_wallet && parsed === autoGold ? null : parsed,
                  },
                });
              }}
              className="field field-no-spin w-full font-semibold tnum"
            />
          </div>

          <div className="space-y-1">
            <div className="min-h-[20px] flex items-center justify-between gap-1 text-[11px] text-[var(--text-muted)]">
              <span className="flex items-center gap-1.5">
                <span>{zh ? "煤炭" : "Coal"}</span>
                <span className="chip" style={WARNING_CHIP_STYLE}>
                  {zh ? "需手动" : "Manual"}
                </span>
              </span>
              {snowflakeCoalTotal > 0 && (
                <button
                  type="button"
                  aria-pressed={sfCoalAddedAmount > 0}
                  onClick={handleToggleSnowflakeCoal}
                  className={`btn px-1.5 py-0 text-[10.5px] h-5 ${
                    sfCoalAddedAmount > 0 ? "border-[var(--friendly)] text-[var(--friendly)]" : ""
                  }`}
                  title={
                    sfCoalAddedAmount > 0
                      ? zh
                        ? "已加上预计扫雪煤炭，再次点击撤销"
                        : "Projected Snowflake Coal added; click again to remove"
                      : zh
                        ? "将预计扫雪获得的煤炭加到当前余额"
                        : "Add projected Snowflake Coal to current balance"
                  }
                >
                  {sfCoalAddedAmount > 0
                    ? zh
                      ? `✓ 已含扫雪 ${(sfCoalAddedAmount / 1000).toFixed(1)}k`
                      : `✓ +Snowflakes ${(sfCoalAddedAmount / 1000).toFixed(1)}k`
                    : zh
                      ? `+扫雪 ${(snowflakeCoalTotal / 1000).toFixed(1)}k`
                      : `+Snowflakes ${(snowflakeCoalTotal / 1000).toFixed(1)}k`}
                </button>
              )}
            </div>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              aria-label={zh ? "煤炭" : "Coal"}
              value={state.walletManual.coal}
              onChange={(e) => {
                setSfCoalAddedAmount(0);
                onUpdateState({
                  walletManual: {
                    ...state.walletManual,
                    coal: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                  },
                });
              }}
              className="field field-no-spin w-full font-semibold tnum"
            />
          </div>

          <div className="space-y-1">
            <div className="min-h-[20px] flex items-center text-[11px] text-[var(--text-muted)]">
              {zh ? "可用兵工厂船券" : "Armory 25% Coupons"}
            </div>
            <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-1.5 flex flex-wrap gap-x-4 gap-y-1">
              <label className="flex items-center gap-1.5 cursor-pointer text-[11.5px]">
                <input
                  type="checkbox"
                  checked={state.walletManual.hasResourceCoupon25}
                  onChange={(e) =>
                    onUpdateState({
                      walletManual: { ...state.walletManual, hasResourceCoupon25: e.target.checked },
                    })
                  }
                />
                <span>{zh ? "25% 煤炭/钢铁船券" : "25% Coal/Steel"}</span>
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer text-[11.5px]">
                <input
                  type="checkbox"
                  checked={state.walletManual.hasDoubloonCoupon25}
                  onChange={(e) =>
                    onUpdateState({
                      walletManual: { ...state.walletManual, hasDoubloonCoupon25: e.target.checked },
                    })
                  }
                />
                <span>{zh ? "25% 达布隆船券" : "25% Dub Ship"}</span>
              </label>
            </div>
          </div>
        </div>

        <div className="flex items-start gap-1.5 text-[11px] text-[var(--text-muted)]">
          <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" />
          <span>
            {zh
              ? "WG 官方接口仅同步达布隆（及银币/全局），不开放煤炭与钢铁余额——煤炭请按游戏兵工厂手动填写。保底进度、自定义箱价、钢铁换煤与银币船扫雪已收纳至下方高级选项。"
              : "Wargaming's API only syncs Doubloons (and Credits/FXP) and never exposes Coal or Steel — enter your Armory Coal manually. Pity counters, custom store prices, Steel→Coal, and tech-tree re-buys live in Advanced below."}
          </span>
        </div>

        {/* Collapsible Advanced Options */}
        <div className="rounded-xl border border-[var(--border-color)] overflow-hidden">
          <button
            type="button"
            aria-expanded={showAdvanced}
            onClick={() => setShowAdvanced((v) => !v)}
            className="w-full px-3 py-2 flex items-center justify-between font-semibold bg-[var(--bg-subtle)] hover:bg-[var(--bg-card)]"
          >
            <span className="flex items-center gap-1.5">
              <SlidersHorizontal className="w-3.5 h-3.5 text-[var(--text-muted)]" />
              {zh
                ? "高级选项（当前保底进度 / 自定义箱价 / 钢铁换煤 / 银币船扫雪）"
                : "Advanced Options (Pity Counters / Custom Prices / Steel→Coal / Tech-Tree Re-buys)"}
              {activeAdvancedCount > 0 && (
                <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">{activeAdvancedCount}</span>
              )}
            </span>
            {showAdvanced ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>

          {showAdvanced && (
            <div className="p-3 border-t border-[var(--border-color)] bg-[var(--bg-card)] space-y-3.5">
              {/* Pity Counters */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                  {zh ? "当前保底进度（影响出船概率与礼券最优分配）" : "Current Pity Counters"}
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {(
                    [
                      ["santas_ultra_gift", zh ? "终极保底 (0–6)" : "Ultra Pity (0–6)", 6],
                      ["santas_mega_gift", zh ? "超级保底 (0–14)" : "Mega Pity (0–14)", 14],
                      ["santas_gift", zh ? "普通保底 (0–99)" : "Gift Pity (0–99)", 99],
                      ["golden_gift", zh ? "金箱保底 (0–9)" : "Golden Pity (0–9)", 9],
                    ] as const
                  ).map(([k, lbl, maxV]) => (
                    <label key={k} className="space-y-1">
                      <div className="text-[10.5px] text-[var(--text-muted)]">{lbl}</div>
                      <input
                        type="number"
                        inputMode="numeric"
                        min={0}
                        max={maxV}
                        value={state.pityCounters[k] || 0}
                        onChange={(e) =>
                          onUpdateState({
                            pityCounters: {
                              ...state.pityCounters,
                              [k]: Math.max(0, Math.min(maxV, Number.parseInt(e.target.value, 10) || 0)),
                            },
                          })
                        }
                        className="field field-no-spin w-full tnum"
                      />
                    </label>
                  ))}
                </div>
              </div>

              {/* Custom Store Prices */}
              <div className="space-y-1.5 pt-2 border-t border-[var(--border-color)]">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold text-[var(--text-secondary)]">
                    {zh ? `自定义 20 连现金价 (${currency})` : `Custom 20-Pack Cash Prices (${currency})`}
                  </span>
                  {state.customPricesMinor[currency] && (
                    <button
                      type="button"
                      onClick={() => {
                        setCustomPriceDrafts({});
                        const next = { ...state.customPricesMinor };
                        delete next[currency];
                        onUpdateState({ customPricesMinor: next });
                      }}
                      className="text-[10.5px] text-[var(--accent-text)] flex items-center gap-0.5 cursor-pointer"
                    >
                      <RotateCcw className="w-3 h-3" /> {zh ? "恢复默认" : "Reset"}
                    </button>
                  )}
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {(
                    [
                      ["santas_ultra_gift", "ultra_cash_20", zh ? "终极 20 连" : "Ultra 20×"],
                      ["santas_mega_gift", "mega_cash_20", zh ? "超级 20 连" : "Mega 20×"],
                    ] as const
                  ).map(([cid, bid, lbl]) => {
                    const defMinor =
                      snapshot.season.containers[cid].cash_bundles.find((b) => b.id === bid)?.prices_minor[currency] || 0;
                    const curMinor = state.customPricesMinor[currency]?.[bid] ?? defMinor;
                    const exp = curCfg.minor_unit_exponent;
                    const displayMajor = exp === 0 ? String(curMinor) : (curMinor / 10 ** exp).toFixed(exp);
                    const draftVal = customPriceDrafts[bid] ?? displayMajor;
                    return (
                      <label
                        key={bid}
                        className="flex items-center justify-between gap-2 rounded-lg border border-[var(--border-color)] px-2.5 py-1.5 bg-[var(--bg-subtle)]"
                      >
                        <span className="text-[11px] text-[var(--text-secondary)]">{lbl}</span>
                        <input
                          type="text"
                          inputMode="decimal"
                          value={draftVal}
                          onChange={(e) => handleCustomPriceChange(bid, defMinor, e.target.value)}
                          onBlur={() => {
                            setCustomPriceDrafts((prev) => {
                              const copy = { ...prev };
                              delete copy[bid];
                              return copy;
                            });
                          }}
                          className="field w-28 text-right py-0.5 tnum"
                        />
                      </label>
                    );
                  })}
                </div>
              </div>

              {/* Opt-in Extra Strategies */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-2 border-t border-[var(--border-color)]">
                {/* Opt-in Steel -> Coal */}
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2.5 space-y-2">
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={state.guardrails.allowSteelToCoal}
                      onChange={(e) =>
                        onUpdateState({
                          guardrails: { ...state.guardrails, allowSteelToCoal: e.target.checked },
                        })
                      }
                    />
                    <div>
                      <div className="font-semibold">
                        {zh ? "允许 1:10 钢铁换煤炭补足清池（默认关闭）" : "Allow 1:10 Steel → Coal Substitution (Opt-in)"}
                      </div>
                      <div className="text-[10.5px] text-[var(--text-muted)]">
                        {zh
                          ? "15.11 常规圣诞池无钢铁直购船；仅在勾选时动用钢铁补差价。"
                          : "15.11 regular Santa pool has 0 Steel ships; Steel is untouched unless enabled."}
                      </div>
                    </div>
                  </label>
                  {state.guardrails.allowSteelToCoal && (
                    <div className="grid grid-cols-2 gap-2 pl-5">
                      <label className="space-y-0.5">
                        <div className="text-[10.5px] text-[var(--text-muted)] flex items-center gap-1">
                          <span>{zh ? "钢铁余额" : "Steel"}</span>
                          <span className="chip" style={WARNING_CHIP_STYLE}>
                            {zh ? "手动" : "Manual"}
                          </span>
                        </div>
                        <input
                          type="number"
                          inputMode="numeric"
                          min={0}
                          value={state.walletManual.steel}
                          onChange={(e) =>
                            onUpdateState({
                              walletManual: {
                                ...state.walletManual,
                                steel: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                              },
                            })
                          }
                          className="field field-no-spin w-full py-0.5 tnum"
                        />
                      </label>
                      <label className="space-y-0.5">
                        <div className="text-[10.5px] text-[var(--text-muted)]">{zh ? "钢铁保留底线" : "Steel Reserve"}</div>
                        <input
                          type="number"
                          inputMode="numeric"
                          min={0}
                          value={state.guardrails.steelReserveGoal}
                          onChange={(e) =>
                            onUpdateState({
                              guardrails: {
                                ...state.guardrails,
                                steelReserveGoal: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                              },
                            })
                          }
                          className="field field-no-spin w-full py-0.5 tnum"
                        />
                      </label>
                    </div>
                  )}
                </div>

                {/* Opt-in Sold Tech-Tree Re-buy + Community Tokens */}
                <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2.5 space-y-2">
                  <label className="flex items-start gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={state.guardrails.includeTechTreeRebuy}
                      onChange={(e) =>
                        onUpdateState({
                          guardrails: { ...state.guardrails, includeTechTreeRebuy: e.target.checked },
                        })
                      }
                    />
                    <div>
                      <div className="font-semibold">
                        {zh ? "包含「银币买回已售银币船再扫雪」（默认关闭）" : "Include Sold Tech-Tree Credit Re-buys (Opt-in)"}
                      </div>
                      <div className="text-[10.5px] text-[var(--text-muted)]">
                        {zh
                          ? `可选微操：用银币买回曾出战已卖的 V–X 银币船（当前检测到 ${snapshot.sold_tech_tree_ships.length} 艘）领一次性雪花煤炭/礼券。`
                          : `Optional: re-buy sold T5–T10 tech-tree ships (${snapshot.sold_tech_tree_ships.length} detected) with Credits for extra Snowflake Coal/Tokens.`}
                      </div>
                    </div>
                  </label>
                  {state.guardrails.includeTechTreeRebuy && (
                    <div className="grid grid-cols-2 gap-2 pl-5">
                      <div className="space-y-0.5">
                        <div className="text-[10.5px] text-[var(--text-muted)] flex items-center justify-between gap-1">
                          <span>
                            {zh ? "银币" : "Credits"}{" "}
                            {snapshot.private_wallet && !isCreditsOverridden && (
                              <span className="text-[var(--friendly)]">WG</span>
                            )}
                          </span>
                          {isCreditsOverridden && (
                            <button
                              type="button"
                              onClick={() =>
                                onUpdateState({ walletManual: { ...state.walletManual, creditsOverride: null } })
                              }
                              className="text-[10px] text-[var(--accent-text)] hover:underline cursor-pointer"
                            >
                              {zh ? "恢复" : "Reset"}
                            </button>
                          )}
                        </div>
                        <input
                          type="number"
                          inputMode="numeric"
                          min={0}
                          aria-label={zh ? "银币" : "Credits"}
                          value={effectiveCredits}
                          onChange={(e) => {
                            const parsed = Math.max(0, Number.parseInt(e.target.value, 10) || 0);
                            onUpdateState({
                              walletManual: {
                                ...state.walletManual,
                                creditsOverride: snapshot.private_wallet && parsed === autoCredits ? null : parsed,
                              },
                            });
                          }}
                          className="field field-no-spin w-full py-0.5 tnum"
                        />
                      </div>
                      <label className="space-y-0.5">
                        <div className="text-[10.5px] text-[var(--text-muted)]">{zh ? "已研发未买 T10 数" : "Unbought T10s"}</div>
                        <input
                          type="number"
                          inputMode="numeric"
                          min={0}
                          max={50}
                          value={state.guardrails.researchedUnboughtT10}
                          onChange={(e) =>
                            onUpdateState({
                              guardrails: {
                                ...state.guardrails,
                                researchedUnboughtT10: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                              },
                            })
                          }
                          className="field field-no-spin w-full py-0.5 tnum"
                        />
                      </label>
                    </div>
                  )}
                  <label className="flex items-center justify-between gap-2 pt-1 border-t border-[var(--border-color)]/60">
                    <span className="text-[11px] text-[var(--text-muted)]">{zh ? "社区代币（可选老兵箱）" : "Community Tokens (Optional)"}</span>
                    <input
                      type="number"
                      inputMode="numeric"
                      min={0}
                      value={state.walletManual.communityTokens}
                      onChange={(e) =>
                        onUpdateState({
                          walletManual: {
                            ...state.walletManual,
                            communityTokens: Math.max(0, Number.parseInt(e.target.value, 10) || 0),
                          },
                        })
                      }
                      className="field field-no-spin w-24 py-0.5 tnum"
                    />
                  </label>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Mode Switcher & Generate CTA */}
        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
          <div className="segmented" role="group" aria-label={zh ? "工作模式" : "Mode"}>
            <button
              type="button"
              aria-pressed={mode === "plan"}
              onClick={() => onChangeMode("plan")}
              className={mode === "plan" ? "active" : ""}
            >
              <Compass className="w-3.5 h-3.5 inline mr-1" />
              {zh ? "智能最优方案" : "Optimal Plan"}
            </button>
            <button
              type="button"
              aria-pressed={mode === "sim"}
              onClick={() => onChangeMode("sim")}
              className={mode === "sim" ? "active" : ""}
            >
              <Gift className="w-3.5 h-3.5 inline mr-1" />
              {zh ? "自由配箱模拟" : "Custom Box Simulator"}
            </button>
          </div>

          <button
            type="button"
            disabled={loadingPlan}
            onClick={() => void handleComputePlan()}
            className="btn btn-primary flex items-center gap-1.5"
          >
            {loadingPlan ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
            {plan ? (zh ? "重新生成最优方案" : "Recompute Optimal Plan") : zh ? "生成最优买船方案" : "Generate Optimal Plan"}
          </button>
        </div>

        {planError && (
          <div className="alert alert-danger text-xs">
            {planError}
          </div>
        )}
      </div>

      {/* ================= MODE A: OPTIMAL PLAN ================= */}
      {mode === "plan" && (
        <>
          {!planView ? (
            <div className="card p-8 text-center space-y-3 text-xs">
              <Sparkles className="w-7 h-7 mx-auto text-[var(--accent-text)] opacity-80" />
              <div className="font-bold text-sm">
                {zh ? "一键生成清晰可执行的买船方案" : "Generate a Clear Step-by-Step Acquisition Plan"}
              </div>
              <p className="text-[var(--text-muted)] max-w-md mx-auto">
                {zh
                  ? "填写上方现金预算（或切到仅用达布隆）、生日券与煤炭余额，点击「生成最优买船方案」，即可查看明确的执行步骤、生日券/常规现金拆分、购买箱数、蒙特卡洛概率与备选路线对比。"
                  : "Set your budget, Birthday Coupon, and Coal above, then click Generate Optimal Plan to see clear action steps, exact Birthday vs. regular cash crate splits, Monte Carlo odds, and alternative routes."}
              </p>
              <button
                type="button"
                disabled={loadingPlan}
                onClick={() => void handleComputePlan()}
                className="btn btn-primary inline-flex items-center gap-1.5"
              >
                {loadingPlan ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
                {zh ? "生成最优买船方案" : "Generate Optimal Plan"}
              </button>
            </div>
          ) : (
            <div className="space-y-4">
              {isPlanStale && (
                <div className="alert alert-warning text-xs flex flex-wrap items-center justify-between gap-2">
                  <span>
                    {zh
                      ? "上方预算或资源配置已变更，下方方案基于旧配置生成，请点击右侧刷新。"
                      : "Inputs above changed since this plan was generated — recompute to update numbers."}
                  </span>
                  <button
                    type="button"
                    disabled={loadingPlan}
                    onClick={() => void handleComputePlan()}
                    className="btn btn-primary py-1 px-2.5 text-[11px]"
                  >
                    {zh ? "立即刷新方案" : "Recompute Now"}
                  </button>
                </div>
              )}

              {/* 1. End Result Summary */}
              <div className="card p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-bold text-sm">{zh ? "最终结果总览" : "End Result Summary"}</div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {planView.activeSteps.length > 0
                        ? zh
                          ? `按下方 ${planView.activeSteps.length} 个步骤依次执行后的预计总投入与总产出`
                          : `Total spend and expected yield across the ${planView.activeSteps.length} step(s) below`
                        : zh
                          ? "当前预算与资源暂不足以执行购买或清池"
                          : "Current budget and resources cannot fund a crate or ship purchase yet"}
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {planView.directScrubbedCount > 0 && (
                      <button
                        type="button"
                        onClick={() => onApplyScrubbedToWhatIf(plan.scrubbed_ship_ids)}
                        className="btn text-[11px] py-1 px-2.5 flex items-center gap-1"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5 text-[var(--friendly)]" />
                        {zh
                          ? `将 ${planView.directScrubbedCount} 艘清池船同步到船池`
                          : `Apply ${planView.directScrubbedCount} Scrubbed Ship(s) to Pool`}
                      </button>
                    )}
                    {planView.totalBoxes > 0 && (
                      <button
                        type="button"
                        onClick={handleSendPlanToSimulator}
                        className="btn btn-primary text-[11px] py-1 px-2.5 flex items-center gap-1"
                      >
                        <Gift className="w-3.5 h-3.5" />
                        {zh
                          ? `用这 ${planView.totalBoxes} 箱进入自由模拟`
                          : `Customize These ${planView.totalBoxes} Crates`}
                      </button>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 tnum">
                  {/* Cash Spend vs Limit */}
                  <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1">
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {zh ? "现金实付 / 预算上限" : "Cash Spend / Limit"}
                    </div>
                    <div className="text-[18px] font-bold">{plan.ledger.upfront_cash_formatted}</div>
                    <div className="text-[10.5px] text-[var(--text-muted)]">
                      {plan.payment_path === "doubloons"
                        ? zh
                          ? `达布隆路线 · 耗 ${plan.ledger.consumed.doubloons.toLocaleString()} 金`
                          : `Doubloons only · -${plan.ledger.consumed.doubloons.toLocaleString()} Dub`
                        : zh
                          ? `上限 ${planView.st5.budget_formatted || curCfg.symbol + "0"} · 剩 ${plan.ledger.ending_balances.cash_formatted}`
                          : `Limit ${planView.st5.budget_formatted || curCfg.symbol + "0"} · ${plan.ledger.ending_balances.cash_formatted} left`}
                    </div>
                    {planView.pb?.birthday_covered.used && (
                      <div className="flex flex-wrap gap-1 pt-0.5">
                        <span className="chip" style={WARNING_CHIP_STYLE}>
                          🎂 {zh ? "生日券" : "Bday"} {planView.pb.birthday_covered.cash_formatted}
                        </span>
                        {planView.pb.regular_cash_crates.cash_minor > 0 && (
                          <span className="chip chip-neutral text-[var(--friendly)]">
                            💵 {zh ? "常规" : "Cash"} {planView.pb.regular_cash_crates.cash_formatted}
                          </span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Total Crates */}
                  {(() => {
                    const livePlanSim =
                      !isPlanStale && !simBusy && planView.totalBoxes > 0 && simResult && simMatchesPlan
                        ? simResult
                        : null;
                    const reinvMean =
                      livePlanSim && livePlanSim.reinvest_doubloons
                        ? livePlanSim.summary.reinvested_boxes.mean
                        : 0;
                    const liveReg = livePlanSim ? livePlanSim.summary.total_ships.mean : planView.expRegular;
                    const liveGold = livePlanSim
                      ? livePlanSim.summary.golden_ships.mean + (livePlanSim.summary.battle_forged_ships?.mean ?? 0)
                      : planView.expGolden;
                    const liveCrateTotal = liveReg + liveGold;
                    const liveTotalShips = planView.directScrubbedCount + liveCrateTotal;
                    const liveShipParts = formatShipParts(liveReg, liveGold);
                    const liveTotalDisplay =
                      liveTotalShips > 0 && liveTotalShips < 1
                        ? liveTotalShips.toFixed(2)
                        : liveTotalShips.toFixed(1);
                    const santaClearedProb = livePlanSim?.pool_completion?.santa_cleared_prob ?? null;
                    const endDubsDisplay =
                      livePlanSim && livePlanSim.reinvest_doubloons
                        ? Math.round(
                            livePlanSim.summary.doubloons.mean +
                              Math.max(
                                0,
                                (plan.ledger.ending_balances.doubloons || 0) -
                                  (livePlanSim.initial_doubloons ?? 0)
                              )
                          )
                        : null;
                    return (
                      <>
                        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1">
                          <div className="text-[11px] text-[var(--text-muted)]">
                            {zh ? "总计开启补给箱" : "Total Crates Opened"}
                          </div>
                          <div className="text-[18px] font-bold">
                            {reinvMean > 0
                              ? `${planView.totalBoxes} + ~${Math.round(reinvMean)} ${zh ? "箱" : "crates"}`
                              : `${planView.totalBoxes} ${zh ? "箱" : "crates"}`}
                          </div>
                          <div className="text-[10.5px] text-[var(--text-secondary)]">
                            {formatBoxSummary(
                              {
                                santas_ultra_gift: planView.recUltra,
                                santas_mega_gift: planView.recMega,
                                santas_gift: planView.recGift,
                              },
                              zh
                            )}
                            {reinvMean > 0
                              ? zh
                                ? ` + ~${Math.round(reinvMean)} 滚存超级`
                                : ` + ~${Math.round(reinvMean)} reinvested Mega`
                              : ""}
                          </div>
                          {planView.freeTotal > 0 && (
                            <div className="text-[10.5px] text-[var(--text-muted)]">
                              {zh
                                ? `含 ${planView.purchasedBoxes} 购入 + ${planView.freeTotal} 扫雪免费`
                                : `${planView.purchasedBoxes} bought + ${planView.freeTotal} free tokens`}
                            </div>
                          )}
                        </div>

                        {/* Expected Ships */}
                        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1">
                          <div className="text-[11px] text-[var(--text-muted)]">
                            {zh ? "预计总计获得战舰" : "Expected Total Ships"}
                          </div>
                          <div className="text-[18px] font-bold text-[var(--friendly)]">
                            ~{liveTotalDisplay} {zh ? "艘" : "ships"}
                          </div>
                          <div className="text-[10.5px] text-[var(--text-secondary)]">
                            {planView.directScrubbedCount > 0
                              ? zh
                                ? `直购 ${planView.directScrubbedCount} 艘 + 开箱 ${liveShipParts.total} 艘`
                                : `${planView.directScrubbedCount} direct + ${liveShipParts.total} crates`
                              : zh
                                ? `常规 ${liveShipParts.reg} + 金箱 ${liveShipParts.gold}`
                                : `${liveShipParts.reg} reg + ${liveShipParts.gold} golden`}
                          </div>
                          {planView.directScrubbedCount > 0 && liveCrateTotal > 0 && (
                            <div className="text-[10.5px] text-[var(--text-muted)]">
                              {zh
                                ? `含常规 ${liveShipParts.reg} + 金箱 ${liveShipParts.gold}`
                                : `${liveShipParts.reg} reg + ${liveShipParts.gold} golden`}
                            </div>
                          )}
                          {santaClearedProb != null && santaClearedProb >= 0.999 && (
                            <div className="text-[10.5px] font-semibold text-[var(--friendly)]">
                              {zh ? "✓ 圣诞船池 100% 集齐" : "✓ Christmas pool cleared"}
                            </div>
                          )}
                        </div>

                        {/* Savings & Ending Balances */}
                        <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1">
                          <div className="text-[11px] text-[var(--text-muted)]">
                            {zh ? "清池节省 & 方案余量" : "Savings & Remaining"}
                          </div>
                          <div className="text-[18px] font-bold text-[var(--accent-text)]">
                            {plan.savings.doubloons_saved > 0
                              ? `${zh ? "省" : "Save"} ${Math.round(plan.savings.doubloons_saved).toLocaleString()} ${zh ? "金" : "Dub"}`
                              : zh
                                ? "无需清池"
                                : "No Scrub"}
                          </div>
                          {plan.savings.doubloons_saved > 0 && (
                            <div className="text-[10.5px] text-[var(--text-muted)]">
                              ≈ {plan.savings.fiat_saved_formatted}
                            </div>
                          )}
                          <div className="text-[10.5px] text-[var(--text-muted)]">
                            {endDubsDisplay != null
                              ? zh
                                ? `滚存后余 ~${endDubsDisplay.toLocaleString()} 金`
                                : `~${endDubsDisplay.toLocaleString()} Dub left after reinvest`
                              : `${zh ? "余" : "Left"} ${plan.ledger.ending_balances.doubloons.toLocaleString()} ${zh ? "金" : "Dub"}`}
                            {plan.ledger.ending_balances.coal > 0
                              ? ` · ${plan.ledger.ending_balances.coal.toLocaleString()} ${zh ? "煤" : "Coal"}`
                              : ""}
                          </div>
                        </div>
                      </>
                    );
                  })()}
                </div>
              </div>

              {/* 2. Actionable Steps with Reasoning (Only non-empty steps!) */}
              <div className="card p-4 space-y-4">
                <div
                  className="font-semibold text-[14px]"
                  title={
                    zh
                      ? "已自动隐藏无操作步骤，仅保留需要执行的动作与每步原因"
                      : "Only steps with concrete actions are shown, each with its reasoning"
                  }
                >
                  {zh ? "执行步骤（按先后顺序操作）" : "Action Plan (Execute in Order)"}
                </div>

                {planView.activeSteps.length === 0 ? (
                  <div className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] p-4 text-xs text-[var(--text-secondary)]">
                    {zh
                      ? "当前可用现金预算、达布隆、煤炭和扫雪礼券暂不足以购买任何补给箱或清池战舰。请在上方提高预算或填写现有资源余额后再重新生成。"
                      : "Your current cash budget, Doubloons, Coal, and Festive Tokens aren't enough to purchase a crate or scrub a ship. Increase your budget or enter existing balances above and recompute."}
                  </div>
                ) : (
                  <div className="space-y-4 divide-y divide-[var(--border-color)]">
                    {planView.activeSteps.map((stepObj, idx) => (
                      <div key={stepObj.key} className={idx > 0 ? "pt-4" : ""}>
                        {stepObj.render(idx + 1)}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {planStep5?.bf_only_remaining && (
                <div className="card p-3 text-xs text-[var(--text-secondary)]" data-testid="plan-bf-only-note">
                  {zh
                    ? "圣诞船池与金箱池均已集齐，只剩新泽西 BF（战火锻造补给箱）。方案不会为它自动购买补给箱，请到「船池」查看新泽西 BF 计算器估算所需金箱。"
                    : "Santa and Golden pools are complete; only New Jersey BF (Battle Forged) is left. The plan doesn't buy crates for it alone. See the New Jersey BF calculator in the Ship Pool tab."}
                </div>
              )}

              {/* Golden Gift outlook + expected end result (hidden while the plan is stale or re-simulating) */}
              {!isPlanStale && !simBusy && planView.totalBoxes > 0 && simResult && simMatchesPlan && (
                <PlanGoldenOutlookCard
                  lang={lang}
                  snapshot={snapshot}
                  planOwnedIds={planOwnedSet}
                  simResult={simResult}
                  goldenPity={state.pityCounters.golden_gift ?? 0}
                />
              )}
              {!isPlanStale && !simBusy && (planView.totalBoxes === 0 || (simResult && simMatchesPlan)) && (
                <PlanEndResultCard
                  lang={lang}
                  plan={plan}
                  simResult={planView.totalBoxes > 0 ? simResult : null}
                  pools={poolBreakdown}
                  wallet={{
                    steel: state.walletManual.steel,
                    credits: effectiveCredits,
                    steelInPlan: state.guardrails.allowSteelToCoal,
                    creditsInPlan: state.guardrails.includeTechTreeRebuy,
                  }}
                  reinvestDoubloons={planReinvest}
                  onToggleReinvestDoubloons={(next) => onUpdateState({ planReinvestDoubloons: next })}
                />
              )}

              {/* 3. Integrated Live Monte Carlo Preview for the Recommended Plan */}
              {planView.totalBoxes > 0 && (
                <div className="card p-4 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="font-bold text-sm">
                        {zh ? "本方案蒙特卡洛开箱概率预览" : "Live Monte Carlo Odds for This Plan"}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {zh
                          ? `基于上述 ${formatBoxSummary({ santas_ultra_gift: planView.recUltra, santas_mega_gift: planView.recMega, santas_gift: planView.recGift }, true)}（含清池后的船池）自动实时模拟`
                          : `Auto-simulated for ${formatBoxSummary({ santas_ultra_gift: planView.recUltra, santas_mega_gift: planView.recMega, santas_gift: planView.recGift }, false)} against the scrubbed pool`}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 tnum">
                      {simResult && (
                        <>
                          <span className="chip chip-neutral text-[var(--friendly)]">
                            {zh ? "出船（含金箱）P10/P50/P90:" : "Ships incl. Golden P10/50/90:"}{" "}
                            {(simResult.summary.total_all_ships ?? simResult.summary.total_ships).p10} /{" "}
                            {(simResult.summary.total_all_ships ?? simResult.summary.total_ships).p50} /{" "}
                            {(simResult.summary.total_all_ships ?? simResult.summary.total_ships).p90}
                          </span>
                          {simResult.wishlist.unowned_target_count > 0 && (
                            <span className="chip" style={WARNING_CHIP_STYLE}>
                              {zh ? "心愿单命中" : "Wishlist"} {(simResult.wishlist.prob_at_least_one * 100).toFixed(1)}%
                            </span>
                          )}
                          <span className="chip bg-[var(--bg-subtle)] text-[var(--text-secondary)] border border-[var(--border-color)]">
                            {simResult.reinvest_doubloons ? (
                              <>
                                {zh ? "滚存 P50:" : "Reinv P50:"} +{simResult.summary.reinvested_boxes.p50}{" "}
                                {zh ? "箱" : "Mega"} · {zh ? "余" : "Left"}{" "}
                                {simResult.summary.doubloons.p50.toLocaleString()} {zh ? "金" : "Dub"} ·{" "}
                                {zh ? "金箱" : "Gold"} {simResult.summary.golden_gifts.p50}
                              </>
                            ) : (
                              <>
                                {zh ? "附赠 P50:" : "Bonus P50:"} +{simResult.summary.doubloons.p50.toLocaleString()}{" "}
                                {zh ? "金" : "Dub"} · {zh ? "金箱" : "Gold"} {simResult.summary.golden_gifts.p50}
                              </>
                            )}
                          </span>
                        </>
                      )}
                      <span className="text-[11px] text-[var(--text-muted)]">
                        {simBusy ? (zh ? "模拟中..." : "Simulating...") : simResult ? `${simResult.trials.toLocaleString()} MC` : ""}
                      </span>
                    </div>
                  </div>

                  {simResult?.curve && simResult.curve.length > 0 && (
                    <div className="h-[180px] w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart data={simResult.curve} margin={{ top: 8, right: showWishlistArea ? 8 : 12, left: -12, bottom: 0 }}>
                          <XAxis dataKey="boxes" tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                          <YAxis yAxisId="ships" tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                          {showWishlistArea && (
                            <YAxis
                              yAxisId="pct"
                              orientation="right"
                              domain={[0, 100]}
                              tickFormatter={(v) => `${v}%`}
                              tick={{ fill: tokens.warning, fontSize: 10 }}
                              width={34}
                            />
                          )}
                          <Tooltip
                            contentStyle={{
                              background: tokens.chartTooltipBg,
                              border: "1px solid var(--border-color)",
                              borderRadius: 8,
                              fontSize: 12,
                            }}
                          />
                          <Area
                            yAxisId="ships"
                            type="monotone"
                            dataKey="shipsP90"
                            name={zh ? "出船 P90" : "Ships P90"}
                            stroke={tokens.friendly}
                            fill={tokens.friendly}
                            fillOpacity={0.14}
                            isAnimationActive={false}
                          />
                          <Area
                            yAxisId="ships"
                            type="monotone"
                            dataKey="shipsP50"
                            name={zh ? "出船 P50" : "Ships P50"}
                            stroke={tokens.accent}
                            fill={tokens.accent}
                            fillOpacity={0.22}
                            isAnimationActive={false}
                          />
                          {showWishlistArea && (
                            <Area
                              yAxisId="pct"
                              type="monotone"
                              dataKey="wishlistPct"
                              name={zh ? "心愿单命中 %" : "Wishlist %"}
                              stroke={tokens.warning}
                              fill={tokens.warning}
                              fillOpacity={0.1}
                              isAnimationActive={false}
                            />
                          )}
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </div>
              )}

              {/* 4. Alternative Routes Comparison (Explicitly separated & labeled!) */}
              {planView.alternativeRoutes.length > 0 && planView.winnerRoute && (
                <div className="card p-4 space-y-2.5 text-xs">
                  <div>
                    <div className="font-bold text-sm">
                      {zh
                        ? "备选路线对比（仅供参考，请勿与主方案叠加购买）"
                        : "Alternative Routes (Comparison Only — Do Not Combine)"}
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {zh
                        ? "展示同预算下的其他购买方式，方便验证上方主方案为何更划算"
                        : "Other ways to spend the same budget so you can verify why the recommended route wins"}
                    </div>
                  </div>

                  {/* Winner row for baseline */}
                  {(() => {
                    const wParts = formatShipParts(
                      planView.winnerRoute.expected_regular_ships ?? planView.winnerRoute.expected_ships,
                      planView.winnerRoute.expected_golden_ships ?? 0
                    );
                    return (
                      <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 num">
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="chip chip-neutral text-[var(--friendly)]">
                              {zh ? "✓ 已选主方案" : "✓ Recommended"}
                            </span>
                            <span className="font-bold">
                              {zh ? planView.winnerRoute.label_zh : planView.winnerRoute.label_en}
                            </span>
                          </div>
                          <div className="text-[11px] text-[var(--text-secondary)]">
                            {zh ? "购入 " : "Buys "}
                            <strong>{formatBoxSummary(planView.winnerRoute.boxes_gained, zh)}</strong>
                          </div>
                        </div>
                        <div className="text-right">
                          <div className="font-bold">
                            {planView.winnerRoute.cash_formatted} → {wParts.total} {zh ? "船" : "ships"}{" "}
                            <span className="text-[var(--text-muted)] font-normal">
                              ({planView.winnerRoute.cost_per_ship_formatted}/{zh ? "船" : "ship"})
                            </span>
                          </div>
                          <div className="text-[10.5px] text-[var(--text-muted)]">
                            {zh ? `常规 ${wParts.reg} + 金箱 ${wParts.gold}` : `${wParts.reg} reg + ${wParts.gold} golden`}
                          </div>
                        </div>
                      </div>
                    );
                  })()}

                  {/* Alternative rows */}
                  {planView.alternativeRoutes.map((alt, idx) => {
                    const altTotal = Number(alt.expected_total_ships ?? alt.expected_ships ?? 0);
                    const altParts = formatShipParts(
                      alt.expected_regular_ships ?? alt.expected_ships,
                      alt.expected_golden_ships ?? 0
                    );
                    const delta = Math.max(0, planView.winnerShips - altTotal);
                    const altCode = String.fromCharCode(65 + idx);
                    return (
                      <div
                        key={alt.route_id}
                        className="rounded-xl border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 tnum"
                      >
                        <div className="space-y-0.5">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="chip bg-[var(--bg-card)] text-[var(--text-muted)] border border-[var(--border-color)]">
                              {zh ? `备选路线 ${altCode}` : `Alternative ${altCode}`}
                            </span>
                            <span className="font-semibold">{zh ? alt.label_zh : alt.label_en}</span>
                          </div>
                          <div className="text-[11px] text-[var(--text-muted)]">
                            {zh ? "购入 " : "Buys "}
                            <strong className="text-[var(--text-secondary)]">
                              {formatBoxSummary(alt.boxes_gained, zh)}
                            </strong>
                          </div>
                        </div>
                        <div className="text-right">
                          <div className="font-semibold">
                            {alt.cash_formatted} → {altParts.total} {zh ? "船" : "ships"}{" "}
                            <span className="text-[var(--text-muted)] font-normal">
                              ({alt.cost_per_ship_formatted}/{zh ? "船" : "ship"})
                            </span>
                          </div>
                          {delta >= 0.05 && (
                            <div className="text-[10.5px] text-[var(--warning)]">
                              {zh
                                ? `比推荐方案少约 ${delta.toFixed(1)} 艘`
                                : `~${delta.toFixed(1)} fewer ships than recommended`}
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* ================= MODE B: CUSTOM BOX SIMULATOR ================= */}
      {mode === "sim" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          {/* Left: Crate Mix Controls */}
          <div className="lg:col-span-5 space-y-3">
            <div className="card p-4 space-y-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold">{zh ? "自定义补给箱数量" : "Custom Container Mix"}</span>
                <div className="flex items-center gap-1.5">
                  {planView && planView.totalBoxes > 0 && (
                    <button
                      type="button"
                      onClick={handleSendPlanToSimulator}
                      className="btn py-0.5 px-2 text-[10.5px]"
                    >
                      {zh ? `载入方案 (${planView.totalBoxes}箱)` : `Load Plan (${planView.totalBoxes})`}
                    </button>
                  )}
                  {state.whatIfOwnedIds.length > 0 && (
                    <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)] text-[10.5px]">
                      {zh ? `含 ${state.whatIfOwnedIds.length} 艘清池船` : `${state.whatIfOwnedIds.length} scrubbed`}
                    </span>
                  )}
                </div>
              </div>

              {(["santas_ultra_gift", "santas_mega_gift", "santas_gift"] as ContainerId[]).map((cid) => {
                const disabled = cid === "santas_ultra_gift" && state.paymentPath === "doubloons";
                const cfg = snapshot.season.containers[cid];
                const cname = zh ? cfg.name_zh : cfg.name_en;
                const val = disabled ? 0 : state.boxCounts[cid] || 0;
                return (
                  <div
                    key={cid}
                    className={`rounded-xl border border-[var(--border-color)] p-2.5 flex items-center justify-between gap-2 ${
                      disabled ? "opacity-45 bg-[var(--bg-subtle)]" : "bg-[var(--bg-card)]"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="font-semibold truncate">{cname}</div>
                      <div className="text-[10.5px] text-[var(--text-muted)]">
                        {disabled
                          ? zh
                            ? "仅限现金购买（达布隆路线不可选）"
                            : "Real-money only"
                          : zh
                            ? `保底 ${cfg.guaranteed_ship_at} 箱`
                            : `Pity ${cfg.guaranteed_ship_at}`}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0 tnum">
                      <button
                        type="button"
                        disabled={disabled || val <= 0}
                        aria-label={zh ? `${cname} 减少 5` : `Decrease ${cname} by 5`}
                        onClick={() => bumpBox(cid, -5)}
                        className="btn px-1.5 py-0.5 text-[11px]"
                      >
                        -5
                      </button>
                      <input
                        type="number"
                        inputMode="numeric"
                        min={0}
                        max={500}
                        disabled={disabled}
                        aria-label={zh ? `${cname} 数量` : `${cname} count`}
                        value={val}
                        onChange={(e) =>
                          onUpdateState({
                            boxCounts: {
                              ...state.boxCounts,
                              [cid]: Math.max(0, Math.min(500, Number.parseInt(e.target.value, 10) || 0)),
                            },
                          })
                        }
                        className="field field-no-spin w-16 px-2 py-0.5 text-center font-bold"
                      />
                      <button
                        type="button"
                        disabled={disabled}
                        aria-label={zh ? `${cname} 增加 5` : `Increase ${cname} by 5`}
                        onClick={() => bumpBox(cid, 5)}
                        className="btn px-1.5 py-0.5 text-[11px]"
                      >
                        +5
                      </button>
                      <button
                        type="button"
                        disabled={disabled}
                        aria-label={zh ? `${cname} 增加 20` : `Increase ${cname} by 20`}
                        onClick={() => bumpBox(cid, 20)}
                        className="btn px-1.5 py-0.5 text-[11px]"
                      >
                        +20
                      </button>
                    </div>
                  </div>
                );
              })}

              <label className="flex items-center gap-2 text-xs cursor-pointer pt-1">
                <input
                  type="checkbox"
                  checked={state.reinvestDoubloons}
                  onChange={(e) => onUpdateState({ reinvestDoubloons: e.target.checked })}
                />
                <span>{zh ? "自动将箱内开出的达布隆滚存买超级礼物" : "Reinvest dropped Doubloons into Mega Gifts"}</span>
              </label>
            </div>
          </div>

          {/* Right: Results, Chart & Test Pull */}
          <div className="lg:col-span-7 space-y-4">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="card p-3.5 space-y-1">
                <div className="text-[11px] text-[var(--text-muted)]">{zh ? "预计花费" : "Est. Spend"}</div>
                <div className="font-bold text-base tnum">{customCostEstimate.primaryText}</div>
                <div className="text-[10.5px] text-[var(--text-muted)] tnum">{customCostEstimate.secondaryText}</div>
              </div>
              <div className="card p-3.5 space-y-1">
                <div className="text-[11px] text-[var(--text-muted)]">{zh ? "出船数 (P10/P50/P90)" : "Ships (P10/P50/P90)"}</div>
                <div className="font-bold text-base tnum text-[var(--friendly)]">
                  {simResult
                    ? `${simResult.summary.total_ships.p10} / ${simResult.summary.total_ships.p50} / ${simResult.summary.total_ships.p90}`
                    : "—"}
                </div>
                <div className="text-[10.5px] text-[var(--text-muted)] tnum">
                  {simResult
                    ? `${zh ? "均值" : "Mean"} ${simResult.summary.total_ships.mean} (${zh ? "稀有" : "Rare"} ${simResult.summary.rare_ships.mean})${
                        simResult.pool_completion && simResult.pool_completion.santa_cleared_prob > 0
                          ? ` · ${zh ? "全清" : "Clear"} ${(simResult.pool_completion.santa_cleared_prob * 100).toFixed(0)}%`
                          : ""
                      }`
                    : "—"}
                </div>
              </div>
              <div className="card p-3.5 space-y-1">
                <div className="text-[11px] text-[var(--text-muted)]">{zh ? "心愿单命中率" : "Wishlist Hit Rate"}</div>
                <div className="font-bold text-base tnum text-[var(--warning)]">
                  {simResult && simResult.wishlist.unowned_target_count > 0
                    ? `${(simResult.wishlist.prob_at_least_one * 100).toFixed(1)}%`
                    : "—"}
                </div>
                <div className="text-[10.5px] text-[var(--text-muted)]">
                  {simResult && simResult.wishlist.unowned_target_count > 0
                    ? zh
                      ? `全中 ${(simResult.wishlist.prob_all * 100).toFixed(1)}% (${simResult.wishlist.unowned_target_count} 艘)`
                      : `All: ${(simResult.wishlist.prob_all * 100).toFixed(1)}% (${simResult.wishlist.unowned_target_count})`
                    : zh
                      ? "可在船池页点 ★ 标记"
                      : "Pin ★ ships in Pool"}
                </div>
              </div>
              <div className="card p-3.5 space-y-1">
                <div className="text-[11px] text-[var(--text-muted)]">{zh ? "附赠中位数 (P50)" : "Bonus Yields (P50)"}</div>
                <div className="font-bold text-sm tnum">
                  {simResult
                    ? simResult.reinvest_doubloons
                      ? `${simResult.summary.doubloons.p50.toLocaleString()} ${zh ? "金余" : "Dub left"}`
                      : `+${simResult.summary.doubloons.p50.toLocaleString()} ${zh ? "金" : "Dub"}`
                    : "—"}
                </div>
                <div className="text-[10.5px] text-[var(--text-muted)] tnum">
                  {simResult
                    ? `${
                        simResult.reinvest_doubloons && simResult.summary.reinvested_boxes.p50 > 0
                          ? `${zh ? "滚存" : "Reinv"} +${simResult.summary.reinvested_boxes.p50} · `
                          : ""
                      }${zh ? "金箱" : "Golden"} ${simResult.summary.golden_gifts.p50} · ${zh ? "煤" : "Coal"} +${simResult.summary.coal.p50.toLocaleString()}`
                    : "—"}
                </div>
              </div>
            </div>

            <div className="card p-4 space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-bold">
                  {zh ? "开箱进度曲线（出船数 P50 & 心愿单命中率 %）" : "Crate Progression Curve (Median Ships & Wishlist %)"}
                </span>
                <span className="text-[11px] text-[var(--text-muted)] tnum">
                  {simBusy
                    ? zh
                      ? "模拟计算中..."
                      : "Simulating..."
                    : simResult
                      ? `${simResult.trials.toLocaleString()} ${zh ? "次蒙特卡洛" : "MC trials"}`
                      : ""}
                </span>
              </div>
              {simResult?.curve && simResult.curve.length > 0 ? (
                <div className="h-[200px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={simResult.curve} margin={{ top: 8, right: showWishlistArea ? 8 : 12, left: -12, bottom: 0 }}>
                      <XAxis dataKey="boxes" tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                      <YAxis yAxisId="ships" tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                      {showWishlistArea && (
                        <YAxis
                          yAxisId="pct"
                          orientation="right"
                          domain={[0, 100]}
                          tickFormatter={(v) => `${v}%`}
                          tick={{ fill: tokens.warning, fontSize: 10 }}
                          width={34}
                        />
                      )}
                      <Tooltip
                        contentStyle={{
                          background: tokens.chartTooltipBg,
                          border: "1px solid var(--border-color)",
                          borderRadius: 8,
                          fontSize: 12,
                        }}
                      />
                      <Area
                        yAxisId="ships"
                        type="monotone"
                        dataKey="shipsP90"
                        name={zh ? "出船 P90" : "Ships P90"}
                        stroke={tokens.friendly}
                        fill={tokens.friendly}
                        fillOpacity={0.14}
                        isAnimationActive={false}
                      />
                      <Area
                        yAxisId="ships"
                        type="monotone"
                        dataKey="shipsP50"
                        name={zh ? "出船 P50" : "Ships P50"}
                        stroke={tokens.accent}
                        fill={tokens.accent}
                        fillOpacity={0.22}
                        isAnimationActive={false}
                      />
                      {showWishlistArea && (
                        <Area
                          yAxisId="pct"
                          type="monotone"
                          dataKey="wishlistPct"
                          name={zh ? "心愿单命中 %" : "Wishlist %"}
                          stroke={tokens.warning}
                          fill={tokens.warning}
                          fillOpacity={0.1}
                          isAnimationActive={false}
                        />
                      )}
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <div className="h-[140px] flex items-center justify-center text-xs text-[var(--text-muted)]">
                  {zh ? "请在左侧增加至少 1 个礼箱开始模拟。" : "Add at least 1 container on the left to simulate."}
                </div>
              )}
            </div>

            <div className="card overflow-hidden text-xs">
              <button
                type="button"
                aria-expanded={showTestPull}
                onClick={() => setShowTestPull((v) => !v)}
                className="w-full px-4 py-3 flex items-center justify-between font-semibold hover:bg-[var(--bg-subtle)]"
              >
                <span className="flex items-center gap-1.5">
                  <Dices className="w-4 h-4 text-[var(--warning)]" />
                  {zh ? "手气试抽（不影响真实港口数据）" : "Interactive Test Pull Opener (Ephemeral)"}
                </span>
                {showTestPull ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
              </button>
              {showTestPull && (
                <div className="px-4 pb-4 pt-2 border-t border-[var(--border-color)] space-y-2.5">
                  <div className="flex flex-wrap gap-2">
                    <button type="button" onClick={() => handleRunTestPull("santas_mega_gift", 1)} className="btn text-xs">
                      <Gift className="w-3.5 h-3.5 inline mr-1" /> {zh ? "1× 超级" : "1× Mega"}
                    </button>
                    <button type="button" onClick={() => handleRunTestPull("santas_mega_gift", 20)} className="btn text-xs">
                      {zh ? "20× 超级" : "20× Mega"}
                    </button>
                    <button type="button" onClick={() => handleRunTestPull("santas_ultra_gift", 5)} className="btn btn-primary text-xs">
                      <Sparkles className="w-3.5 h-3.5 inline mr-1" /> {zh ? "5× 终极" : "5× Ultra"}
                    </button>
                    <button type="button" onClick={() => handleRunTestPull("santas_ultra_gift", 20)} className="btn btn-primary text-xs">
                      {zh ? "20× 终极" : "20× Ultra"}
                    </button>
                  </div>
                  {testPullLog.length > 0 && (
                    <div className="space-y-1 max-h-40 overflow-y-auto tnum">
                      {testPullLog.map((entry, idx) => (
                        <div
                          key={idx}
                          className="rounded-lg px-2.5 py-1.5 border"
                          style={
                            entry.highlight
                              ? WARNING_BOX_STYLE
                              : { borderColor: "var(--border-color)", background: "var(--bg-subtle)" }
                          }
                        >
                          <span className="font-bold mr-2">{entry.box}:</span>
                          <span>{entry.outcome}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
