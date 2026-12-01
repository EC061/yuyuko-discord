import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ChevronDown, ChevronUp, Dices, Gift, RotateCcw, Sparkles } from "lucide-react";
import {
  currencyLabel,
  formatMinorCurrency,
  parseMajorToMinor,
  runSimulationLocal,
  type SimulateInput,
} from "../../lib/festive/simulatorEngine";
import { useTheme } from "../../lib/themes";
import type { CurrencyCode, Lang } from "../../types";
import type {
  BirthdayCouponMode,
  ContainerId,
  FestiveSnapshotResponse,
  PersistedFestiveState,
  PoolKey,
  SimulationResult,
} from "../../types/festive";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  onChangeCurrency: (c: CurrencyCode) => void;
  snapshot: FestiveSnapshotResponse;
  state: PersistedFestiveState;
  onUpdateState: (patch: Partial<PersistedFestiveState>) => void;
}

export const BoxSimulatorTab: React.FC<Props> = ({
  lang,
  currency,
  onChangeCurrency,
  snapshot,
  state,
  onUpdateState,
}) => {
  const zh = lang === "zh";
  const { tokens } = useTheme();
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showTestPull, setShowTestPull] = useState(false);
  const [simResult, setSimResult] = useState<SimulationResult | null>(null);
  const [simBusy, setSimBusy] = useState(false);
  const [testPullLog, setTestPullLog] = useState<Array<{ box: string; outcome: string; highlight?: boolean }>>([]);
  const [testPullSeed, setTestPullSeed] = useState(() => Date.now() & 0x7fffffff);

  const workerRef = useRef<Worker | null>(null);
  const reqSeqRef = useRef(0);

  const curCfg = snapshot.season.currencies[currency];
  const bdayMax = snapshot.season.birthday_coupon.max_bonus_doubloons;

  const effectiveOwnedIds = useMemo(() => {
    const s = new Set<number>();
    for (const pk of ["common", "uncommon", "rare"] as PoolKey[]) {
      for (const item of snapshot.santa_pool.pools[pk]) {
        if (item.owned) s.add(item.ship_id);
      }
    }
    for (const item of snapshot.santa_pool.golden_pool || []) {
      if (item.owned) s.add(item.ship_id);
    }
    for (const wid of state.whatIfOwnedIds) s.add(wid);
    return Array.from(s);
  }, [snapshot, state.whatIfOwnedIds]);

  const poolShipIds = useMemo<Record<PoolKey, number[]>>(
    () => ({
      common: snapshot.santa_pool.pools.common.map((s) => s.ship_id).sort((a, b) => a - b),
      uncommon: snapshot.santa_pool.pools.uncommon.map((s) => s.ship_id).sort((a, b) => a - b),
      rare: snapshot.santa_pool.pools.rare.map((s) => s.ship_id).sort((a, b) => a - b),
    }),
    [snapshot]
  );

  const lastPayloadRef = useRef<SimulateInput | null>(null);

  // Setup Web Worker (fallback cleanly to inline execution on error or in JSDOM/Vitest)
  useEffect(() => {
    if (typeof Worker === "undefined") return;
    try {
      const w = new Worker(new URL("../../lib/festive/simulator.worker.ts", import.meta.url), {
        type: "module",
      });
      w.onmessage = (e: MessageEvent<{ id: number; ok: boolean; result?: SimulationResult }>) => {
        if (e.data.id !== reqSeqRef.current) return;
        setSimBusy(false);
        if (e.data.ok && e.data.result) {
          setSimResult(e.data.result);
        } else if (lastPayloadRef.current) {
          setSimResult(runSimulationLocal({ ...lastPayloadRef.current, trials: 1500 }));
        }
      };
      const handleWorkerFailure = () => {
        w.terminate();
        workerRef.current = null;
        setSimBusy(false);
        if (lastPayloadRef.current) {
          setSimResult(runSimulationLocal({ ...lastPayloadRef.current, trials: 1500 }));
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

  const effectiveBoxCounts = useMemo<Record<ContainerId, number>>(
    () => ({
      santas_ultra_gift: state.paymentPath === "doubloons" ? 0 : state.boxCounts.santas_ultra_gift || 0,
      santas_mega_gift: state.boxCounts.santas_mega_gift || 0,
      santas_gift: state.boxCounts.santas_gift || 0,
    }),
    [state.paymentPath, state.boxCounts]
  );

  const totalBoxes =
    effectiveBoxCounts.santas_ultra_gift +
    effectiveBoxCounts.santas_mega_gift +
    effectiveBoxCounts.santas_gift;

  // Run 5,000-trial simulation whenever inputs change
  useEffect(() => {
    if (totalBoxes <= 0) {
      reqSeqRef.current += 1;
      lastPayloadRef.current = null;
      setSimBusy(false);
      setSimResult(null);
      return;
    }
    const payload: SimulateInput = {
      seasonId: snapshot.season.season_id,
      containers: snapshot.season.containers,
      goldenContainer: snapshot.season.nested_containers.golden_gift,
      poolShipIds,
      ownedShipIds: effectiveOwnedIds,
      wishlistShipIds: state.wishlistIds,
      boxCounts: effectiveBoxCounts,
      pityCounters: state.pityCounters,
      reinvestDoubloons: state.reinvestDoubloons,
      reinvestContainer: "santas_mega_gift",
      trials: 5000,
      seed: 20261201,
      includeCurve: true,
    };
    lastPayloadRef.current = payload;

    const reqId = ++reqSeqRef.current;
    if (workerRef.current) {
      setSimBusy(true);
      workerRef.current.postMessage({ id: reqId, payload });
    } else {
      const res = runSimulationLocal({ ...payload, trials: 1500 });
      setSimResult(res);
    }
  }, [
    snapshot,
    poolShipIds,
    effectiveOwnedIds,
    state.wishlistIds,
    effectiveBoxCounts,
    state.pityCounters,
    state.reinvestDoubloons,
    totalBoxes,
  ]);

  // Estimate total upfront cost for planned boxes (decomposing 20-pack, 5-pack, and 1-pack discounts!)
  const costEstimate = useMemo(() => {
    const overrides = state.customPricesMinor[currency] || {};
    const priceOf = (cid: ContainerId, bundleId: string): number => {
      const b = snapshot.season.containers[cid].cash_bundles.find((x) => x.id === bundleId);
      if (!b) return 0;
      return overrides[bundleId] ?? b.prices_minor[currency];
    };
    const packCash = (cid: ContainerId, n: number, p20: string, p5: string, p1: string): number => {
      const n20 = Math.floor(n / 20);
      const rem20 = n % 20;
      const c5 = priceOf(cid, p5);
      const n5 = c5 > 0 ? Math.floor(rem20 / 5) : 0;
      const n1 = c5 > 0 ? rem20 % 5 : rem20;
      return n20 * priceOf(cid, p20) + n5 * c5 + n1 * priceOf(cid, p1);
    };
    const packDubs = (n: number, d20: number, d5: number, d1: number): number => {
      const n20 = Math.floor(n / 20);
      const rem20 = n % 20;
      const n5 = Math.floor(rem20 / 5);
      const n1 = rem20 % 5;
      return n20 * d20 + n5 * d5 + n1 * d1;
    };

    const nUltra = effectiveBoxCounts.santas_ultra_gift;
    const nMega = effectiveBoxCounts.santas_mega_gift;
    const nGift = effectiveBoxCounts.santas_gift;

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

    // Real-money path
    const uCost = packCash("santas_ultra_gift", nUltra, "ultra_cash_20", "ultra_cash_5", "ultra_cash_1");
    let mCost = packCash("santas_mega_gift", nMega, "mega_cash_20", "mega_cash_5", "mega_cash_1");
    const gCost = packCash("santas_gift", nGift, "gift_cash_20", "gift_cash_5", "gift_cash_1");

    // Apply Birthday 100% Doubloon Top-Up discount on Mega boxes up to 75,000 bonus dubs (150,000 total dubs)
    if (state.birthdayMode === "doubloon_topup" && nMega > 0) {
      const dubsNeeded = packDubs(nMega, 18750, 5625, 1250);
      const coveredDubs = Math.min(dubsNeeded, bdayMax * 2);
      const basePaidDubs = Math.ceil(coveredDubs / 2);
      const refPack = curCfg.reference_doubloon_pack;
      const bdayMinor = Math.round((basePaidDubs / refPack.doubloons) * refPack.price_minor);
      const remDubs = Math.max(0, dubsNeeded - coveredDubs);
      const remMinor = Math.round((remDubs / refPack.doubloons) * refPack.price_minor);
      mCost = bdayMinor + remMinor;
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
  }, [snapshot, state, effectiveBoxCounts, currency, curCfg, bdayMax, simResult, zh]);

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
      ownedShipIds: effectiveOwnedIds,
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

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* Left Clean Crate Control Column */}
      <div className="lg:col-span-5 space-y-3">
        {/* 1. Payment Path & Currency */}
        <div className="card p-4 space-y-3 text-xs">
          <div className="flex items-center justify-between gap-2">
            <span className="font-bold">{zh ? "1. 支付路径与货币" : "1. Spend Path & Currency"}</span>
            <select
              value={currency}
              onChange={(e) => onChangeCurrency(e.target.value as CurrencyCode)}
              className="field py-1 text-xs font-semibold"
              aria-label="Currency"
            >
              {(["USD", "EUR", "CNY", "JPY"] as CurrencyCode[]).map((c) => (
                <option key={c} value={c}>
                  {currencyLabel(c)}
                </option>
              ))}
            </select>
          </div>
          <div className="segmented w-full grid grid-cols-2">
            <button
              type="button"
              onClick={() => onUpdateState({ paymentPath: "real_money" })}
              className={state.paymentPath === "real_money" ? "active" : ""}
            >
              {zh ? "💵 现金路线" : "💵 Real-Money Path"}
            </button>
            <button
              type="button"
              onClick={() => onUpdateState({ paymentPath: "doubloons" })}
              className={state.paymentPath === "doubloons" ? "active" : ""}
            >
              {zh ? "🪙 达布隆路线" : "🪙 Doubloon Path"}
            </button>
          </div>

          {state.paymentPath === "doubloons" ? (
            <div className="space-y-1.5">
              <div className="text-[11px] text-[var(--text-muted)]">
                {zh ? "已有达布隆的现金折算口径（仅用于展示折合金额）" : "Starting Doubloon Valuation (Display Only)"}
              </div>
              <div className="segmented w-full grid grid-cols-3 text-[11px]">
                {(
                  [
                    ["sunk", zh ? "沉没 ($0)" : "Sunk (0×)"],
                    ["birthday", zh ? "生日 (0.5×)" : "Birthday (0.5×)"],
                    ["standard", zh ? "原价 (1×)" : "Standard (1×)"],
                  ] as const
                ).map(([v, l]) => (
                  <button
                    key={v}
                    type="button"
                    onClick={() => onUpdateState({ startingDubValuation: v })}
                    className={state.startingDubValuation === v ? "active" : ""}
                  >
                    {l}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                {zh ? `🎂 生日 100% 返利券（上限 ${bdayMax.toLocaleString()} 达布隆）` : `🎂 Birthday 100% Cashback (Cap ${bdayMax.toLocaleString()} Dubs)`}
              </div>
              <div className="segmented w-full grid grid-cols-3 text-[11px]">
                {(
                  [
                    ["none", zh ? "不使用" : "None"],
                    ["doubloon_topup", zh ? "买达布隆" : "Dub Top-Up"],
                    ["cash_bundle", zh ? "买现金箱" : "Cash Bundle"],
                  ] as Array<[BirthdayCouponMode, string]>
                ).map(([m, lbl]) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => onUpdateState({ birthdayMode: m })}
                    className={state.birthdayMode === m ? "active" : ""}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              {state.birthdayMode === "cash_bundle" && (
                <div className="text-[11px] text-amber-500">
                  {zh
                    ? "提示：部分区服网页特惠商城不支持对圣诞礼箱直接使用生日券，请在结账页确认 SKU 资格。"
                    : "Note: Cash-bundle eligibility varies by region; confirm SKU eligibility at Web Premium Shop checkout."}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 2. Crate Counts */}
        <div className="card p-4 space-y-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-bold">{zh ? "2. 补给箱数量" : "2. Container Mix"}</span>
            {state.whatIfOwnedIds.length > 0 && (
              <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)] text-[10.5px]">
                {zh ? `含 ${state.whatIfOwnedIds.length} 艘模拟清池船` : `${state.whatIfOwnedIds.length} What-If scrubbed`}
              </span>
            )}
          </div>

          {(["santas_ultra_gift", "santas_mega_gift", "santas_gift"] as ContainerId[]).map((cid) => {
            const disabled = cid === "santas_ultra_gift" && state.paymentPath === "doubloons";
            const cfg = snapshot.season.containers[cid];
            const val = disabled ? 0 : state.boxCounts[cid] || 0;
            return (
              <div
                key={cid}
                className={`rounded-xl border border-[var(--border-color)] p-2.5 flex items-center justify-between gap-2 ${
                  disabled ? "opacity-45 bg-[var(--bg-subtle)]" : "bg-[var(--bg-card)]"
                }`}
              >
                <div className="min-w-0">
                  <div className="font-semibold truncate">{zh ? cfg.name_zh : cfg.name_en}</div>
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
                  <button type="button" disabled={disabled || val <= 0} onClick={() => bumpBox(cid, -5)} className="btn px-1.5 py-0.5 text-[11px]">
                    -5
                  </button>
                  <input
                    type="number"
                    min={0}
                    max={500}
                    disabled={disabled}
                    value={val}
                    onChange={(e) =>
                      onUpdateState({
                        boxCounts: {
                          ...state.boxCounts,
                          [cid]: Math.max(0, Math.min(500, Number.parseInt(e.target.value, 10) || 0)),
                        },
                      })
                    }
                    className="field w-14 text-center py-0.5 font-bold"
                  />
                  <button type="button" disabled={disabled} onClick={() => bumpBox(cid, 5)} className="btn px-1.5 py-0.5 text-[11px]">
                    +5
                  </button>
                  <button type="button" disabled={disabled} onClick={() => bumpBox(cid, 20)} className="btn px-1.5 py-0.5 text-[11px]">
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

        {/* 3. Collapsible Advanced: Pity & Custom Store Prices */}
        <div className="card overflow-hidden text-xs">
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="w-full px-4 py-3 flex items-center justify-between font-semibold hover:bg-[var(--bg-subtle)]"
          >
            <span>{zh ? "高级设置：当前保底进度 & 自定义箱价" : "Advanced: Pity Counters & Custom Store Prices"}</span>
            {showAdvanced ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          {showAdvanced && (
            <div className="px-4 pb-4 pt-2 border-t border-[var(--border-color)] space-y-3">
              <div className="grid grid-cols-2 gap-2">
                {(
                  [
                    ["santas_ultra_gift", zh ? "终极保底 (0–6)" : "Ultra Pity (0–6)", 6],
                    ["santas_mega_gift", zh ? "超级保底 (0–14)" : "Mega Pity (0–14)", 14],
                    ["santas_gift", zh ? "普通保底 (0–99)" : "Gift Pity (0–99)", 99],
                    ["golden_gift", zh ? "金箱保底 (0–9)" : "Golden Pity (0–9)", 9],
                  ] as const
                ).map(([k, lbl, maxV]) => (
                  <label key={k} className="space-y-1">
                    <div className="text-[11px] text-[var(--text-muted)]">{lbl}</div>
                    <input
                      type="number"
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
                      className="field w-full tnum"
                    />
                  </label>
                ))}
              </div>

              <div className="space-y-1.5 pt-2 border-t border-[var(--border-color)]">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-[11px]">
                    {zh ? `自定义 20 连现金价 (${currency})` : `Custom 20-Pack Cash Prices (${currency})`}
                  </span>
                  {state.customPricesMinor[currency] && (
                    <button
                      type="button"
                      onClick={() => {
                        const next = { ...state.customPricesMinor };
                        delete next[currency];
                        onUpdateState({ customPricesMinor: next });
                      }}
                      className="text-[10.5px] text-[var(--accent-text)] flex items-center gap-0.5"
                    >
                      <RotateCcw className="w-3 h-3" /> {zh ? "恢复默认" : "Reset"}
                    </button>
                  )}
                </div>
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
                  return (
                    <div key={bid} className="flex items-center justify-between gap-2">
                      <span className="text-[11px] text-[var(--text-secondary)]">{lbl}</span>
                      <input
                        key={`${currency}-${bid}-${curMinor}`}
                        defaultValue={displayMajor}
                        onBlur={(e) => {
                          const parsed = parseMajorToMinor(e.target.value, exp);
                          if (parsed > 0) {
                            onUpdateState({
                              customPricesMinor: {
                                ...state.customPricesMinor,
                                [currency]: {
                                  ...(state.customPricesMinor[currency] || {}),
                                  [bid]: parsed,
                                },
                              },
                            });
                          }
                        }}
                        className="field w-28 text-right tnum"
                      />
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Right Results Column */}
      <div className="lg:col-span-7 space-y-4">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="card p-3.5 space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "预计花费" : "Est. Spend"}</div>
            <div className="font-bold text-base tnum">{costEstimate.primaryText}</div>
            <div className="text-[10.5px] text-[var(--text-muted)] tnum">{costEstimate.secondaryText}</div>
          </div>
          <div className="card p-3.5 space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "出船数 (P10/P50/P90)" : "Ships (P10/P50/P90)"}</div>
            <div className="font-bold text-base tnum text-[var(--friendly)]">
              {simResult
                ? `${simResult.summary.total_ships.p10} / ${simResult.summary.total_ships.p50} / ${simResult.summary.total_ships.p90}`
                : "—"}
            </div>
            <div className="text-[10.5px] text-[var(--text-muted)] tnum">
              {simResult ? `${zh ? "均值" : "Mean"} ${simResult.summary.total_ships.mean} (${zh ? "稀有" : "Rare"} ${simResult.summary.rare_ships.mean})` : "—"}
            </div>
          </div>
          <div className="card p-3.5 space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "心愿单命中率" : "Wishlist Hit Rate"}</div>
            <div className="font-bold text-base tnum text-amber-500">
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
              {simResult ? `+${simResult.summary.doubloons.p50.toLocaleString()} ${zh ? "金" : "Dub"}` : "—"}
            </div>
            <div className="text-[10.5px] text-[var(--text-muted)] tnum">
              {simResult
                ? `${zh ? "金箱" : "Golden"} ${simResult.summary.golden_gifts.p50} · ${zh ? "煤" : "Coal"} +${simResult.summary.coal.p50.toLocaleString()}`
                : "—"}
            </div>
          </div>
        </div>

        {/* Chart */}
        <div className="card p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-bold">
              {zh ? "开箱进度曲线（出船数 P50 & 心愿单命中率 %）" : "Crate Progression Curve (Median Ships & Wishlist %)"}
            </span>
            <span className="text-[11px] text-[var(--text-muted)] tnum">
              {simBusy ? (zh ? "模拟计算中..." : "Simulating...") : simResult ? `${simResult.trials.toLocaleString()} ${zh ? "次蒙特卡洛" : "MC trials"}` : ""}
            </span>
          </div>
          {simResult?.curve && simResult.curve.length > 0 ? (
            <div className="h-[210px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={simResult.curve} margin={{ top: 8, right: 12, left: -12, bottom: 0 }}>
                  <XAxis dataKey="boxes" tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                  <YAxis tick={{ fill: tokens.chartAxis, fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{
                      background: tokens.chartTooltipBg,
                      border: "1px solid var(--border-color)",
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  />
                  <Area type="monotone" dataKey="shipsP90" name={zh ? "出船 P90" : "Ships P90"} stroke="#0d9488" fill="#0d9488" fillOpacity={0.14} isAnimationActive={false} />
                  <Area type="monotone" dataKey="shipsP50" name={zh ? "出船 P50" : "Ships P50"} stroke="#2563eb" fill="#2563eb" fillOpacity={0.22} isAnimationActive={false} />
                  {state.wishlistIds.length > 0 && (
                    <Area type="monotone" dataKey="wishlistPct" name={zh ? "心愿单命中 %" : "Wishlist %"} stroke="#d97706" fill="#d97706" fillOpacity={0.1} isAnimationActive={false} />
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

        {/* Fun Interactive Test Pull Drawer */}
        <div className="card overflow-hidden text-xs">
          <button
            type="button"
            onClick={() => setShowTestPull((v) => !v)}
            className="w-full px-4 py-3 flex items-center justify-between font-semibold hover:bg-[var(--bg-subtle)]"
          >
            <span className="flex items-center gap-1.5">
              <Dices className="w-4 h-4 text-amber-500" />
              {zh ? "手气试抽（不影响真实港口数据）" : "Interactive Test Pull Opener (Ephemeral)"}
            </span>
            {showTestPull ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          {showTestPull && (
            <div className="px-4 pb-4 pt-2 border-t border-[var(--border-color)] space-y-2.5">
              <div className="flex flex-wrap gap-2">
                <button type="button" onClick={() => handleRunTestPull("santas_mega_gift", 1)} className="btn text-xs">
                  <Gift className="w-3.5 h-3.5 inline mr-1" /> 1× Mega
                </button>
                <button type="button" onClick={() => handleRunTestPull("santas_mega_gift", 20)} className="btn text-xs">
                  20× Mega
                </button>
                <button type="button" onClick={() => handleRunTestPull("santas_ultra_gift", 5)} className="btn btn-primary text-xs">
                  <Sparkles className="w-3.5 h-3.5 inline mr-1" /> 5× Ultra
                </button>
                <button type="button" onClick={() => handleRunTestPull("santas_ultra_gift", 20)} className="btn btn-primary text-xs">
                  20× Ultra
                </button>
              </div>
              {testPullLog.length > 0 && (
                <div className="space-y-1 max-h-40 overflow-y-auto tnum">
                  {testPullLog.map((entry, idx) => (
                    <div
                      key={idx}
                      className={`rounded-lg px-2.5 py-1.5 border ${
                        entry.highlight
                          ? "border-amber-500/40 bg-amber-500/10"
                          : "border-[var(--border-color)] bg-[var(--bg-subtle)]"
                      }`}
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
  );
};
