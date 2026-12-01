import React, { useEffect, useMemo, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronUp, Compass, Loader2, ShieldAlert, Sparkles } from "lucide-react";
import { apiRequest } from "../../lib/bridge";
import { currencyLabel, parseMajorToMinor } from "../../lib/festive/simulatorEngine";
import type { CurrencyCode, Lang } from "../../types";
import type {
  BirthdayCouponMode,
  FestiveSnapshotResponse,
  PersistedFestiveState,
  PlannerGoal,
  PoolKey,
} from "../../types/festive";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  onChangeCurrency: (c: CurrencyCode) => void;
  snapshot: FestiveSnapshotResponse;
  state: PersistedFestiveState;
  onUpdateState: (patch: Partial<PersistedFestiveState>) => void;
  onApplyScrubbedToWhatIf: (shipIds: number[]) => void;
}

export const SmartPlannerTab: React.FC<Props> = ({
  lang,
  currency,
  onChangeCurrency,
  snapshot,
  state,
  onUpdateState,
  onApplyScrubbedToWhatIf,
}) => {
  const zh = lang === "zh";
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<any | null>(null);

  const targetKey = `${snapshot.target.realm}:${snapshot.target.account_id}:${snapshot.season.season_id}`;
  useEffect(() => {
    setPlan(null);
    setError(null);
  }, [targetKey]);

  const curCfg = snapshot.season.currencies[currency];
  const bdayMax = snapshot.season.birthday_coupon.max_bonus_doubloons;

  const autoGold = snapshot.private_wallet?.gold ?? 0;
  const autoCredits = snapshot.private_wallet?.credits ?? 0;
  const autoFreeXp = snapshot.private_wallet?.free_xp ?? 0;

  const effectiveGold = state.walletManual.doubloonsOverride ?? autoGold;
  const effectiveCredits = state.walletManual.creditsOverride ?? autoCredits;
  const effectiveFreeXp = state.walletManual.freeXpOverride ?? autoFreeXp;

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
    return out;
  }, [snapshot]);

  const activeAdvancedCount =
    (state.guardrails.allowSteelToCoal ? 1 : 0) +
    (state.guardrails.allowSteelScrub ? 1 : 0) +
    (state.guardrails.includeRbReset ? 1 : 0) +
    (state.guardrails.researchedUnboughtT10 > 0 ? 1 : 0);

  async function handleComputePlan() {
    setLoading(true);
    setError(null);
    try {
      const cashMinor =
        state.paymentPath === "doubloons"
          ? 0
          : parseMajorToMinor(state.cashBudgetMajor || "0", curCfg.minor_unit_exponent);
      const res = await apiRequest<any>("POST", "/api/v1/festive/optimize", {
        season_id: snapshot.season.season_id,
        owned_ship_ids: baseOwnedIds,
        wishlist_ship_ids: state.wishlistIds,
        sold_tech_tree_ships: snapshot.sold_tech_tree_ships,
        wallet: {
          cash_budget_minor: cashMinor,
          doubloons: effectiveGold,
          coal: state.walletManual.coal,
          steel: state.walletManual.steel,
          credits: effectiveCredits,
          free_xp: effectiveFreeXp,
          research_points: state.walletManual.researchPoints,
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
        allow_steel_scrub: state.guardrails.allowSteelScrub,
        allow_steel_to_coal: state.guardrails.allowSteelToCoal,
        steel_reserve_goal: state.guardrails.steelReserveGoal,
        include_rb_reset_advice: state.guardrails.includeRbReset,
        rb_has_double_bonus: state.guardrails.rbDoubleBonus,
        researched_unbought_t10_count: state.guardrails.researchedUnboughtT10,
      });
      if (!res.ok) {
        setError((res.body as any)?.detail || `Error ${res.status}`);
      } else {
        setPlan(res.body);
      }
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Inputs Panel */}
      <div className="card p-4 space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="font-bold flex items-center gap-1.5">
            <Compass className="w-4 h-4 text-[var(--accent-text)]" />
            {zh ? "目标与资源配置" : "Goal & Resource Inputs"}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={currency}
              onChange={(e) => onChangeCurrency(e.target.value as CurrencyCode)}
              className="field py-1 font-semibold"
            >
              {(["USD", "EUR", "CNY", "JPY"] as CurrencyCode[]).map((c) => (
                <option key={c} value={c}>
                  {currencyLabel(c)}
                </option>
              ))}
            </select>
            <div className="segmented">
              {(
                [
                  ["max_ships", zh ? "最大船数" : "Max Ships"],
                  ["snipe_wishlist", zh ? "狙击心愿单" : "Snipe Wishlist"],
                  ["clear_pool", zh ? "搬空全池" : "Clear 100%"],
                ] as Array<[PlannerGoal, string]>
              ).map(([g, l]) => (
                <button key={g} type="button" onClick={() => onUpdateState({ goal: g })} className={state.goal === g ? "active" : ""}>
                  {l}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Row 2: Payment Path + Cash Budget + Birthday Coupon */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "支付路线" : "Spend Path"}</div>
            <div className="segmented w-full grid grid-cols-2">
              <button
                type="button"
                onClick={() => onUpdateState({ paymentPath: "real_money" })}
                className={state.paymentPath === "real_money" ? "active" : ""}
              >
                {zh ? "现金路线" : "Real Money"}
              </button>
              <button
                type="button"
                onClick={() => onUpdateState({ paymentPath: "doubloons" })}
                className={state.paymentPath === "doubloons" ? "active" : ""}
              >
                {zh ? "达布隆路线" : "Doubloons"}
              </button>
            </div>
          </div>

          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? `现金预算上限 (${curCfg.symbol} ${currency})` : `Cash Budget (${curCfg.symbol} ${currency})`}
            </div>
            <input
              type="text"
              disabled={state.paymentPath === "doubloons"}
              value={state.paymentPath === "doubloons" ? "0" : state.cashBudgetMajor}
              onChange={(e) => onUpdateState({ cashBudgetMajor: e.target.value })}
              className="field w-full tnum"
            />
          </label>

          <div className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? `🎂 生日券 (上限 ${bdayMax.toLocaleString()} 金)` : `🎂 Birthday Coupon (${bdayMax.toLocaleString()} cap)`}
            </div>
            <select
              disabled={state.paymentPath === "doubloons"}
              value={state.paymentPath === "doubloons" ? "none" : state.birthdayMode}
              onChange={(e) => onUpdateState({ birthdayMode: e.target.value as BirthdayCouponMode })}
              className="field w-full"
            >
              <option value="none">{zh ? "不使用生日券" : "No Birthday Coupon"}</option>
              <option value="doubloon_topup">{zh ? "100% 返利买达布隆 (推荐)" : "100% Cashback Doubloon Top-Up"}</option>
              <option value="cash_bundle">{zh ? "100% 返利买现金箱 (需核对资格)" : "Cash Bundle (Region-Gated)"}</option>
            </select>
          </div>
        </div>

        {/* Row 3: Primary Resource Inputs */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? "达布隆" : "Doubloons"}{" "}
              {snapshot.private_wallet && <span className="text-[var(--friendly)]">WG</span>}
            </div>
            <input
              type="number"
              min={0}
              value={effectiveGold}
              onChange={(e) =>
                onUpdateState({
                  walletManual: { ...state.walletManual, doubloonsOverride: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                })
              }
              className="field w-full tnum"
            />
          </label>
          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "煤炭 Coal" : "Coal"}</div>
            <input
              type="number"
              min={0}
              value={state.walletManual.coal}
              onChange={(e) =>
                onUpdateState({
                  walletManual: { ...state.walletManual, coal: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                })
              }
              className="field w-full tnum"
            />
          </label>
          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "钢铁 Steel" : "Steel"}</div>
            <input
              type="number"
              min={0}
              value={state.walletManual.steel}
              onChange={(e) =>
                onUpdateState({
                  walletManual: { ...state.walletManual, steel: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                })
              }
              className="field w-full tnum"
            />
          </label>
          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? "全局 FXP" : "Free XP"}{" "}
              {snapshot.private_wallet && <span className="text-[var(--friendly)]">WG</span>}
            </div>
            <input
              type="number"
              min={0}
              value={effectiveFreeXp}
              onChange={(e) =>
                onUpdateState({
                  walletManual: { ...state.walletManual, freeXpOverride: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                })
              }
              className="field w-full tnum"
            />
          </label>
          <label className="space-y-1">
            <div className="text-[11px] text-[var(--text-muted)]">
              {zh ? "银币 Credits" : "Credits"}{" "}
              {snapshot.private_wallet && <span className="text-[var(--friendly)]">WG</span>}
            </div>
            <input
              type="number"
              min={0}
              value={effectiveCredits}
              onChange={(e) =>
                onUpdateState({
                  walletManual: { ...state.walletManual, creditsOverride: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                })
              }
              className="field w-full tnum"
            />
          </label>
          <div className="space-y-1.5 pt-1">
            <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
              <input
                type="checkbox"
                checked={state.walletManual.hasResourceCoupon25}
                onChange={(e) =>
                  onUpdateState({ walletManual: { ...state.walletManual, hasResourceCoupon25: e.target.checked } })
                }
              />
              <span>{zh ? "25% 煤/钢券" : "25% Coal/Steel"}</span>
            </label>
            <label className="flex items-center gap-1.5 cursor-pointer text-[11px]">
              <input
                type="checkbox"
                checked={state.walletManual.hasDoubloonCoupon25}
                onChange={(e) =>
                  onUpdateState({ walletManual: { ...state.walletManual, hasDoubloonCoupon25: e.target.checked } })
                }
              />
              <span>{zh ? "25% 达布隆船券" : "25% Dub Ship"}</span>
            </label>
          </div>
        </div>

        {/* Collapsible Advanced Strategy & Guardrails */}
        <div className="rounded-xl border border-[var(--border-color)] overflow-hidden">
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="w-full px-3 py-2 flex items-center justify-between font-semibold bg-[var(--bg-subtle)]"
          >
            <span>
              {zh ? "高级策略与护栏（钢铁转换 / 研发局重置 / 银币线 / 社区代币）" : "Advanced Strategy & Guardrails (Steel, RB Reset, Tech-Tree, Community Tokens)"}
              {activeAdvancedCount > 0 && (
                <span className="ml-2 chip bg-[var(--accent-soft)] text-[var(--accent-text)]">{activeAdvancedCount}</span>
              )}
            </span>
            {showAdvanced ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          {showAdvanced && (
            <div className="p-3 grid grid-cols-1 md:grid-cols-2 gap-3 bg-[var(--bg-card)]">
              <div className="space-y-2">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={state.guardrails.allowSteelToCoal}
                    onChange={(e) =>
                      onUpdateState({ guardrails: { ...state.guardrails, allowSteelToCoal: e.target.checked } })
                    }
                  />
                  <span>{zh ? "允许 1 钢铁 → 10 煤炭补足清池（默认关闭）" : "Allow 1 Steel → 10 Coal substitution (opt-in)"}</span>
                </label>
                <label className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-[var(--text-muted)]">{zh ? "钢铁保留目标" : "Steel Reserve Goal"}</span>
                  <input
                    type="number"
                    min={0}
                    value={state.guardrails.steelReserveGoal}
                    onChange={(e) =>
                      onUpdateState({
                        guardrails: { ...state.guardrails, steelReserveGoal: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                      })
                    }
                    className="field w-28 tnum"
                  />
                </label>
                <label className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-[var(--text-muted)]">{zh ? "社区代币 Community Tokens" : "Community Tokens"}</span>
                  <input
                    type="number"
                    min={0}
                    value={state.walletManual.communityTokens}
                    onChange={(e) =>
                      onUpdateState({
                        walletManual: { ...state.walletManual, communityTokens: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                      })
                    }
                    className="field w-28 tnum"
                  />
                </label>
              </div>
              <div className="space-y-2">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={state.guardrails.includeRbReset}
                    onChange={(e) =>
                      onUpdateState({ guardrails: { ...state.guardrails, includeRbReset: e.target.checked } })
                    }
                  />
                  <span>{zh ? "评估全局重置春云线换研发点（先扫雪再重置）" : "Evaluate Harugumo FXP → RB Reset (Claim Snowflakes First!)"}</span>
                </label>
                <label className="flex items-center justify-between gap-2">
                  <span className="text-[11px] text-[var(--text-muted)]">{zh ? "已研发未买 X 级银币船数" : "Researched Unbought T10s"}</span>
                  <input
                    type="number"
                    min={0}
                    max={50}
                    value={state.guardrails.researchedUnboughtT10}
                    onChange={(e) =>
                      onUpdateState({
                        guardrails: { ...state.guardrails, researchedUnboughtT10: Math.max(0, Number.parseInt(e.target.value, 10) || 0) },
                      })
                    }
                    className="field w-24 tnum"
                  />
                </label>
                {snapshot.sold_tech_tree_ships.length > 0 && (
                  <div className="text-[11px] text-[var(--friendly)]">
                    {zh
                      ? `已自动检测到 ${snapshot.sold_tech_tree_ships.length} 艘曾出战但已出售的 V–X 银币船可银币买回扫雪。`
                      : `Auto-detected ${snapshot.sold_tech_tree_ships.length} previously played & sold T5–T10 tech-tree ships for Credit re-buy.`}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-2">
          <div className="text-[11px] text-[var(--text-muted)]">
            {zh
              ? "服务端将结合当前船池比例滚存与边际达布隆回本线，生成五步最优路线。"
              : "Computes exact marginal Doubloon break-even & pool-compression value server-side."}
          </div>
          <button
            type="button"
            disabled={loading}
            onClick={() => void handleComputePlan()}
            className="btn btn-primary flex items-center gap-1.5"
          >
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Sparkles className="w-4 h-4" />}
            {zh ? "生成最优买船方案" : "Generate Optimal Plan"}
          </button>
        </div>

        {error && (
          <div className="rounded-lg border border-[var(--danger)]/40 bg-[var(--danger)]/10 px-3 py-2 text-xs text-[var(--danger)]">
            {error}
          </div>
        )}
      </div>

      {/* Results */}
      {plan && (
        <div className="space-y-4">
          {plan.currency && plan.currency !== currency && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-xs text-amber-600 dark:text-amber-400">
              {zh
                ? `当前方案基于 ${plan.currency} 计算，已切换为 ${currency} — 请重新点击「生成最优方案」刷新金额。`
                : `Plan was generated in ${plan.currency}; currency is now ${currency}. Click Generate Optimal Plan to refresh.`}
            </div>
          )}
          {/* Hero Savings & Ledger */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="card p-4 space-y-1">
              <div className="text-[11px] text-[var(--text-muted)]">{zh ? "预计清池节省" : "Est. Scrubbing Savings"}</div>
              <div className="text-xl font-bold tnum text-[var(--friendly)]">
                {plan.savings.doubloons_saved.toLocaleString()} {zh ? "达布隆" : "Dubs"}
              </div>
              <div className="text-[11px] text-[var(--text-muted)] tnum">
                ≈ {plan.savings.fiat_saved_formatted} · {plan.scrubbed_ship_ids.length} {zh ? "艘建议先直购" : "ships scrubbed"}
              </div>
            </div>
            <div className="card p-4 space-y-1">
              <div className="text-[11px] text-[var(--text-muted)]">{zh ? "现金实付与资源消耗" : "Upfront Cash & Resources"}</div>
              <div className="text-xl font-bold tnum">{plan.ledger.upfront_cash_formatted}</div>
              <div className="text-[11px] text-[var(--text-muted)] tnum">
                {zh ? "达布隆" : "Dubs"} -{plan.ledger.consumed.doubloons.toLocaleString()} · {zh ? "煤" : "Coal"} -{plan.ledger.consumed.coal.toLocaleString()}
              </div>
            </div>
            <div className="card p-4 space-y-1">
              <div className="text-[11px] text-[var(--text-muted)]">{zh ? "方案执行后余额" : "Ending Balances"}</div>
              <div className="text-sm font-bold tnum">
                {plan.ledger.ending_balances.cash_formatted} · {plan.ledger.ending_balances.doubloons.toLocaleString()} {zh ? "金" : "Dub"}
              </div>
              <div className="text-[11px] text-[var(--text-muted)] tnum">
                {zh ? "煤" : "Coal"} {plan.ledger.ending_balances.coal.toLocaleString()} · {zh ? "钢" : "Steel"} {plan.ledger.ending_balances.steel.toLocaleString()}
              </div>
            </div>
          </div>

          {plan.scrubbed_ship_ids.length > 0 && (
            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => onApplyScrubbedToWhatIf(plan.scrubbed_ship_ids)}
                className="btn btn-primary text-xs flex items-center gap-1.5"
              >
                <CheckCircle2 className="w-3.5 h-3.5" />
                {zh
                  ? `一键将这 ${plan.scrubbed_ship_ids.length} 艘清池船同步到船池 & 模拟器`
                  : `Apply ${plan.scrubbed_ship_ids.length} Scrubbed Ships to Pool & Simulator`}
              </button>
            </div>
          )}

          {/* 5-Step Action Cards */}
          <div className="space-y-3">
            {(plan.steps || []).map((st: any) => (
              <div key={st.step} className="card p-4 space-y-2.5 text-xs">
                <div className="font-bold text-sm flex items-center justify-between gap-2">
                  <span>{zh ? st.title_zh : st.title_en}</span>
                  <span className="text-[11px] text-[var(--text-muted)] tnum">Step {st.step}</span>
                </div>

                {st.rb_reset_guidance && (
                  <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-2.5 text-[11.5px] flex items-start gap-2">
                    <ShieldAlert className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" />
                    <div>
                      <div className="font-semibold">{zh ? st.rb_reset_guidance.warning_zh : st.rb_reset_guidance.warning_en}</div>
                      <div className="text-[var(--text-muted)] tnum mt-0.5">
                        FXP {st.rb_reset_guidance.fxp_cost.toLocaleString()} → +{st.rb_reset_guidance.rp_gain.toLocaleString()} RP
                      </div>
                    </div>
                  </div>
                )}

                {st.actions && st.actions.length > 0 && (
                  <div className="space-y-1.5">
                    {st.actions.map((a: any, idx: number) => (
                      <div key={idx} className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2 flex flex-wrap items-center justify-between gap-2 tnum">
                        <span className="font-semibold">
                          {a.kind === "researched_t10_buy"
                            ? zh
                              ? `购入 ${a.count} 艘已研发 X 级银币船`
                              : `Buy ${a.count} Researched T10 Tech-Tree Ship(s)`
                            : `${zh ? a.name_zh : a.name_en} (T${a.tier})`}
                        </span>
                        <span className="text-[11px] text-[var(--text-secondary)]">
                          {a.kind === "buy_coal_ship" &&
                            `${a.coal_cost_final.toLocaleString()} ${zh ? "煤" : "Coal"}${a.used_resource_coupon_25 ? " (25%券)" : ""} · ${a.dubs_per_1k_coal} Dub/1k`}
                          {a.kind === "buy_doubloon_ship" &&
                            `${a.dubs_cost_final.toLocaleString()} ${zh ? "金" : "Dub"}${a.used_doubloon_coupon_25 ? " (25%券)" : ""} < EV ${a.marginal_crate_ev_dubs}`}
                          {(a.kind === "tech_tree_rebuy" || a.kind === "researched_t10_buy") &&
                            `${(a.credit_cost / 1_000_000).toFixed(1)}M ${zh ? "银币" : "Credits"} → +${a.reward_amount} ${
                              a.reward_resource === "festive_tokens"
                                ? zh
                                  ? "圣诞礼券"
                                  : "Festive Tokens"
                                : a.reward_resource === "coal"
                                  ? zh
                                    ? "煤炭"
                                    : "Coal"
                                  : a.reward_resource === "steel"
                                    ? zh
                                      ? "钢铁"
                                      : "Steel"
                                    : a.reward_resource
                            }`}
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {(st.byproduct_tradeoff_zh || st.byproduct_tradeoff_en) && (
                  <div className="rounded-lg border border-blue-500/30 bg-blue-500/5 px-3 py-2 text-[11px] text-[var(--text-secondary)]">
                    {zh ? st.byproduct_tradeoff_zh : st.byproduct_tradeoff_en}
                  </div>
                )}

                {st.roll_instead_examples && st.roll_instead_examples.length > 0 && (
                  <div className="text-[11px] text-[var(--text-muted)]">
                    {zh ? "不建议直购（留在箱内抽更划算）：" : "Better to roll in crates (do NOT buy direct): "}
                    {st.roll_instead_examples
                      .map((ex: any) => `${zh ? ex.name_zh : ex.name_en} (${ex.dubs_cost_final.toLocaleString()} Dub)`)
                      .join(" · ")}
                  </div>
                )}

                {st.allocation && (
                  <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-3 py-2 tnum">
                    {zh
                      ? `礼券兑换：${st.allocation.mega_boxes} 超级礼物 + ${st.allocation.gift_boxes} 普通礼物（期望 ${st.allocation.expected_ships} 船）`
                      : `Redeem: ${st.allocation.mega_boxes} Mega + ${st.allocation.gift_boxes} Gift (${st.allocation.expected_ships} expected ships)`}
                    {st.allocation.open_gift_first > 0 && (
                      <span className="ml-2 chip bg-amber-500/20 text-amber-500 font-bold">
                        {zh ? `先开 ${st.allocation.open_gift_first} 个普通箱吃保底！` : `Open ${st.allocation.open_gift_first} Gift first for pity!`}
                      </span>
                    )}
                  </div>
                )}

                {st.route_comparisons && st.route_comparisons.length > 0 && (
                  <div className="space-y-1.5">
                    {(st.birthday_cash_bundle_warning_zh || st.birthday_cash_bundle_warning) && (
                      <div className="text-[11px] text-amber-500">
                        {zh ? st.birthday_cash_bundle_warning_zh || st.birthday_cash_bundle_warning : st.birthday_cash_bundle_warning_en || st.birthday_cash_bundle_warning}
                      </div>
                    )}
                    {st.route_comparisons.map((rc: any) => (
                      <div
                        key={rc.route_id}
                        className={`rounded-lg border px-3 py-2 flex items-center justify-between gap-2 tnum ${
                          rc.route_id === st.recommended_route
                            ? "border-[var(--accent)] bg-[var(--accent-soft)]/40"
                            : "border-[var(--border-color)] bg-[var(--bg-subtle)]"
                        }`}
                      >
                        <span className="font-semibold">{zh ? rc.label_zh : rc.label_en}</span>
                        <span>
                          {rc.cash_formatted} → {rc.expected_ships} {zh ? "船" : "ships"} ({rc.cost_per_ship_formatted}/{zh ? "船" : "ship"})
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
