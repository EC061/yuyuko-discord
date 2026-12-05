import React, { useMemo } from "react";
import { Check, ChevronDown, ChevronRight, Gift, Lock, Star } from "lucide-react";
import { formatTier } from "../../lib/radarMath";
import { computeGoldenGiftOutlook, goldenGiftRateByContainer } from "../../lib/festive/goldenGift";
import type { Lang } from "../../types";
import type { FestiveSnapshotResponse, SimulationResult } from "../../types/festive";

type BfShip = NonNullable<FestiveSnapshotResponse["santa_pool"]["battle_forged_ship"]>;

const GOLD = "#d4a017";

function fmt(n: number, digits = 0): string {
  return n.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

/** Probability text that never rounds a possible-but-rare event down to "0.0%". */
export function formatChance(p: number, trials: number, zh: boolean): string {
  if (p <= 0) return zh ? `0%（${fmt(trials)} 次模拟未出现）` : `0% (none in ${fmt(trials)} runs)`;
  if (p < 0.001) return "<0.1%";
  return `${(p * 100).toFixed(1)}%`;
}

/** Owned ids for the Golden Gift pool from the snapshot (real ownership only; what-if never applies here). */
export function goldenOwnedIds(snapshot: FestiveSnapshotResponse): Set<number> {
  const s = new Set<number>();
  for (const g of snapshot.santa_pool.golden_pool || []) if (g.owned) s.add(g.ship_id);
  const bf = snapshot.santa_pool.battle_forged_ship;
  if (bf?.owned) s.add(bf.ship_id);
  return s;
}

function ShipTile({
  zh,
  ship,
  owned,
  locked,
  badge,
  wish,
  onToggleWishlist,
}: {
  zh: boolean;
  ship: { ship_id: number; name_en: string; name_zh: string; tier: number; icon_small: string };
  owned: boolean;
  locked?: boolean;
  badge: React.ReactNode;
  wish: boolean;
  onToggleWishlist?: (id: number) => void;
}) {
  return (
    <div
      className={`rounded-xl border p-2.5 flex flex-col justify-between gap-1.5 ${
        owned
          ? "border-[var(--border-color)] bg-[var(--bg-subtle)] opacity-55"
          : "bg-[var(--bg-card)] hover:border-[var(--accent)]"
      }`}
      style={owned ? undefined : { borderColor: `color-mix(in srgb, ${GOLD} 45%, var(--border-color))` }}
      data-testid={`golden-ship-${ship.ship_id}`}
    >
      <div className="flex items-start justify-between gap-1">
        <span className="text-[10.5px] font-bold px-1.5 py-0.5 rounded bg-[var(--bg-subtle)] tnum">
          {ship.tier ? formatTier(ship.tier) : "—"}
        </span>
        <div className="flex items-center gap-1">
          {locked && !owned && <Lock className="w-3.5 h-3.5 text-[var(--text-muted)]" aria-label={zh ? "未解锁" : "Locked"} />}
          {!owned && onToggleWishlist && (
            <button
              type="button"
              onClick={() => onToggleWishlist(ship.ship_id)}
              title={zh ? "加入/移除心愿单" : "Pin to Wishlist"}
              className={`p-1 rounded hover:bg-[var(--bg-subtle)] ${wish ? "text-amber-500" : "text-[var(--text-muted)]"}`}
            >
              <Star className="w-3.5 h-3.5" fill={wish ? "currentColor" : "none"} />
            </button>
          )}
          {owned && <Check className="w-3.5 h-3.5 text-[var(--friendly)]" />}
        </div>
      </div>
      {ship.icon_small && (
        <img src={ship.icon_small} alt={zh ? ship.name_zh : ship.name_en} loading="lazy" className="h-9 w-full object-contain mx-auto" />
      )}
      <div className="text-center">
        <div className="text-xs font-bold truncate" title={zh ? ship.name_zh : ship.name_en}>
          {zh ? ship.name_zh : ship.name_en}
        </div>
        <div className="mt-1 flex flex-wrap justify-center gap-1 text-[10px] tnum">
          {owned ? <span className="text-[var(--text-muted)]">{zh ? "已在港" : "Owned"}</span> : badge}
        </div>
      </div>
    </div>
  );
}

function goldChip(text: string) {
  return (
    <span className="chip" style={{ color: GOLD, borderColor: `color-mix(in srgb, ${GOLD} 45%, transparent)` }}>
      {text}
    </span>
  );
}

/** 船池 tab: the Golden Gift pool, the New Jersey BF branch and the New Jersey calculator. */
export function GoldenPoolSection({
  lang,
  snapshot,
  wishlistIds,
  onToggleWishlist,
  goldenPity,
  statusFilter,
  query,
  expanded = true,
  onToggleExpand,
}: {
  lang: Lang;
  snapshot: FestiveSnapshotResponse;
  wishlistIds: ReadonlySet<number>;
  onToggleWishlist: (id: number) => void;
  goldenPity: number;
  statusFilter: "all" | "unowned" | "owned" | "wishlist";
  query: string;
  /** Controlled expanded state (defaults to true when uncontrolled). */
  expanded?: boolean;
  onToggleExpand?: () => void;
}) {
  const zh = lang === "zh";
  const golden = snapshot.season.nested_containers.golden_gift;
  const owned = useMemo(() => goldenOwnedIds(snapshot), [snapshot]);
  const outlook = useMemo(
    () =>
      computeGoldenGiftOutlook({ golden, containers: snapshot.season.containers, ownedShipIds: owned, goldenPity }),
    [golden, snapshot.season.containers, owned, goldenPity]
  );
  const rates = useMemo(() => goldenGiftRateByContainer(snapshot.season.containers), [snapshot.season.containers]);
  const pool = snapshot.santa_pool.golden_pool || [];
  const bf = snapshot.santa_pool.battle_forged_ship ?? null;

  const keep = (s: { ship_id: number; name_en: string; name_zh: string; owned: boolean }) => {
    const q = query.trim().toLowerCase();
    if (statusFilter === "unowned" && s.owned) return false;
    if (statusFilter === "owned" && !s.owned) return false;
    if (statusFilter === "wishlist" && !wishlistIds.has(s.ship_id)) return false;
    if (q && !s.name_en.toLowerCase().includes(q) && !s.name_zh.toLowerCase().includes(q)) return false;
    return true;
  };
  const standard = pool.filter((s) => s.group === "standard");
  const variants = pool.filter((s) => s.group !== "standard");
  const visibleStd = standard.filter(keep);
  const visibleVar = variants.filter(keep);
  const showBf = bf != null && keep(bf);
  const pct = (x: number) => `${(x * 100).toFixed(x < 0.01 ? 2 : 0)}%`;
  const stdLeft = outlook.standardRemaining;

  // While standard ships remain a golden variant is a 0.01% fluke; afterwards every ship hit is one.
  const variantBadge = () =>
    goldChip(stdLeft > 0 ? (zh ? "0.01% · 标准船集齐后必出" : "0.01% · certain after standard") : zh ? "每次出船必出" : "Every ship hit");

  const headerContent = (
    <>
      <div className="flex items-center gap-2">
        {onToggleExpand &&
          (expanded ? (
            <ChevronDown className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
          ) : (
            <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
          ))}
        <Gift className="w-4 h-4 shrink-0" style={{ color: GOLD }} />
        <span className="font-bold text-sm">{zh ? golden.name_zh : golden.name_en}</span>
        <span className="text-xs text-[var(--text-muted)] tnum">
          {outlook.standardTotal + outlook.goldenTotal - stdLeft - outlook.goldenRemaining} /{" "}
          {outlook.standardTotal + outlook.goldenTotal}
          {bf ? ` · ${zh ? "新泽西 BF" : "New Jersey BF"} ${bf.owned ? "✓" : "—"}` : ""}
        </span>
      </div>
      <div className="text-[11px] text-[var(--text-muted)] tnum">
        {zh
          ? `开金箱 ${pct(outlook.shipChance)} 出船 · 第 ${outlook.pityLimit} 个必出 · 平均 ${fmt(outlook.giftsPerShip, 1)} 个金箱 1 艘`
          : `${pct(outlook.shipChance)} ship per Golden Gift · guaranteed on #${outlook.pityLimit} · ~${fmt(outlook.giftsPerShip, 1)} gifts per ship`}
        {" · "}
        {zh
          ? `金箱掉率：终极 ${pct(rates.santas_ultra_gift)} / 超级 ${pct(rates.santas_mega_gift)} / 普通 ${pct(rates.santas_gift)}`
          : `Drop rate: Ultra ${pct(rates.santas_ultra_gift)} / Mega ${pct(rates.santas_mega_gift)} / Gift ${pct(rates.santas_gift)}`}
      </div>
    </>
  );

  return (
    <section className="card p-4 space-y-3" data-testid="golden-pool-section">
      {onToggleExpand ? (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={onToggleExpand}
          className="w-full text-left flex flex-wrap items-center justify-between gap-2 cursor-pointer"
        >
          {headerContent}
        </button>
      ) : (
        <div className="flex flex-wrap items-center justify-between gap-2">{headerContent}</div>
      )}

      {expanded && (
        <>
          {visibleStd.length + visibleVar.length === 0 && !showBf ? (
            <div className="text-xs text-[var(--text-muted)] py-3 text-center">
              {zh ? "当前筛选条件下无匹配战舰。" : "No ships match the current filters."}
            </div>
          ) : (
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2">
              {visibleStd.map((s) => (
                <ShipTile
                  key={s.ship_id}
                  zh={zh}
                  ship={s}
                  owned={s.owned}
                  wish={wishlistIds.has(s.ship_id)}
                  onToggleWishlist={onToggleWishlist}
                  badge={goldChip(zh ? "标准 99.99%" : "Standard 99.99%")}
                />
              ))}
              {visibleVar.map((s) => (
                <ShipTile
                  key={s.ship_id}
                  zh={zh}
                  ship={s}
                  owned={s.owned}
                  wish={wishlistIds.has(s.ship_id)}
                  onToggleWishlist={onToggleWishlist}
                  badge={variantBadge()}
                />
              ))}
              {showBf && bf && (
                <ShipTile
                  key={bf.ship_id}
                  zh={zh}
                  ship={bf as BfShip}
                  owned={bf.owned}
                  locked={!outlook.newJersey.unlocked}
                  wish={wishlistIds.has(bf.ship_id)}
                  onToggleWishlist={onToggleWishlist}
                  badge={goldChip(
                    zh
                      ? `战火锻造 ${pct(outlook.newJersey.dropChance)} · 第 ${outlook.newJersey.pityLimit} 箱必出`
                      : `Battle Forged ${pct(outlook.newJersey.dropChance)} · #${outlook.newJersey.pityLimit} guaranteed`
                  )}
                />
              )}
            </div>
          )}

          <NewJerseyCalculator zh={zh} outlook={outlook} goldenPity={goldenPity} />
        </>
      )}
    </section>
  );
}

function NewJerseyCalculator({
  zh,
  outlook,
  goldenPity,
}: {
  zh: boolean;
  outlook: ReturnType<typeof computeGoldenGiftOutlook>;
  goldenPity: number;
}) {
  const nj = outlook.newJersey;
  const shownPity = Math.max(0, Math.min(goldenPity, outlook.pityLimit - 1));
  const bfText = zh
    ? `「战火锻造补给箱」（${(nj.dropChance * 100).toFixed(0)}% 新泽西 BF，第 ${nj.pityLimit} 箱必出，平均 ${fmt(nj.bfBoxesToShip, 2)} 箱）`
    : `a Battle Forged box (${(nj.dropChance * 100).toFixed(0)}% New Jersey BF, guaranteed on #${nj.pityLimit}, ~${fmt(nj.bfBoxesToShip, 2)} boxes)`;
  const steps: string[] = [];
  if (outlook.standardRemaining > 0)
    steps.push(zh ? `先出完 ${outlook.standardRemaining} 艘标准船` : `clear ${outlook.standardRemaining} standard ship(s)`);
  if (outlook.goldenRemaining > 0)
    steps.push(zh ? `再出完 ${outlook.goldenRemaining} 艘金色涂装` : `then ${outlook.goldenRemaining} golden variant(s)`);
  const pathText = nj.unlocked
    ? zh
      ? `金箱池已集齐：每次出船都是${bfText}。`
      : `Golden pool complete: every ship hit is ${bfText}.`
    : zh
      ? `路径：${steps.join(" → ")} → 之后每次出船改为${bfText}。`
      : `Path: ${steps.join(" → ")} → every later ship hit becomes ${bfText}.`;
  return (
    <div
      className="rounded-xl border p-3 space-y-1.5 text-xs"
      style={{ borderColor: `color-mix(in srgb, ${GOLD} 40%, var(--border-color))`, background: `color-mix(in srgb, ${GOLD} 6%, transparent)` }}
      data-testid="new-jersey-calculator"
    >
      <div className="font-semibold text-[12.5px]">{zh ? "新泽西 BF 计算器" : "New Jersey BF Calculator"}</div>
      {nj.owned ? (
        <div className="text-[var(--friendly)] font-semibold">{zh ? "已拥有新泽西 BF ✓" : "New Jersey BF owned ✓"}</div>
      ) : (
        <>
          <div className="text-[var(--text-secondary)] leading-relaxed">{pathText}</div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 tnum">
            <Stat
              label={zh ? "预计还需金箱" : "Golden Gifts needed"}
              value={`≈ ${fmt(outlook.giftsToNewJersey ?? 0, 1)}`}
              sub={
                outlook.standardRemaining > 0
                  ? zh
                    ? `其中集齐标准船 ≈${fmt(outlook.giftsToClearStandard, 1)}`
                    : `≈${fmt(outlook.giftsToClearStandard, 1)} to finish standard`
                  : undefined
              }
            />
            <Stat
              label={zh ? "超级箱（至少）" : "Mega crates (min.)"}
              value={outlook.cratesToNewJersey.santas_mega_gift != null ? `≥ ${fmt(outlook.cratesToNewJersey.santas_mega_gift)}` : "—"}
            />
            <Stat
              label={zh ? "终极箱（至少）" : "Ultra crates (min.)"}
              value={outlook.cratesToNewJersey.santas_ultra_gift != null ? `≥ ${fmt(outlook.cratesToNewJersey.santas_ultra_gift)}` : "—"}
            />
            <Stat
              label={zh ? "达布隆·超级箱（至少）" : "Doubloons via Mega (min.)"}
              value={outlook.megaDubsToNewJersey != null ? `≥ ${fmt(outlook.megaDubsToNewJersey)}` : "—"}
            />
          </div>
          <div className="text-[10.5px] text-[var(--text-muted)] leading-relaxed">
            {zh
              ? `按当前金箱保底 ${shownPity}/${outlook.pityLimit - 1}、战火锻造保底 0 计算。箱数为乐观下限：圣诞箱保底出船那一开不会出金箱。达布隆为毛支出（按超级箱 20 连价，未扣除开箱返还）。`
              : `Uses Golden pity ${shownPity}/${outlook.pityLimit - 1} and Battle Forged pity 0. Crate counts are optimistic lower bounds: a Santa crate's pity-forced ship open can't roll a Golden Gift. Doubloons are gross (Mega 20-pack price, before any doubloons those crates drop back).`}
          </div>
        </>
      )}
    </div>
  );
}

function Stat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-2 space-y-0.5 min-w-0">
      <div className="text-[10.5px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[15px] font-bold truncate">{value}</div>
      {sub && (
        <div className="text-[10.5px] text-[var(--text-muted)] break-words leading-snug" title={typeof sub === "string" ? sub : undefined}>
          {sub}
        </div>
      )}
    </div>
  );
}

/** Budget plan: what this plan's crates can give from Golden Gifts (Monte Carlo over the plan's boxes). */
export function PlanGoldenOutlookCard({
  lang,
  snapshot,
  planOwnedIds,
  simResult,
  goldenPity,
}: {
  lang: Lang;
  snapshot: FestiveSnapshotResponse;
  planOwnedIds: ReadonlySet<number>;
  simResult: SimulationResult;
  goldenPity: number;
}) {
  const zh = lang === "zh";
  const golden = snapshot.season.nested_containers.golden_gift;
  const outlook = useMemo(
    () => computeGoldenGiftOutlook({ golden, containers: snapshot.season.containers, ownedShipIds: planOwnedIds, goldenPity }),
    [golden, snapshot.season.containers, planOwnedIds, goldenPity]
  );
  const s = simResult.summary;
  const gifts = s.golden_gifts;
  const bfP = s.battle_forged_ships?.mean ?? 0;
  const remaining = (snapshot.santa_pool.golden_pool || []).filter((g) => !planOwnedIds.has(g.ship_id));
  const bf = snapshot.santa_pool.battle_forged_ship;
  const njObtainable = Boolean(bf && !bf.owned && !planOwnedIds.has(bf.ship_id));
  const obtainableCount = remaining.length + (njObtainable ? 1 : 0);
  return (
    <div className="card p-4 space-y-2.5 text-xs" data-testid="plan-golden-outlook">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Gift className="w-4 h-4" style={{ color: GOLD }} />
          <span className="font-bold text-sm">{zh ? "本方案金箱可得" : "Golden Gifts From This Plan"}</span>
        </div>
        <span className="text-[11px] text-[var(--text-muted)] tnum">
          {zh ? `${fmt(simResult.trials)} 次蒙特卡洛` : `${fmt(simResult.trials)} MC runs`}
          {simResult.reinvest_doubloons && (s.reinvested_boxes?.mean ?? 0) > 0
            ? zh
              ? ` · 含 +${fmt(s.reinvested_boxes.mean, 1)} 滚存超级箱`
              : ` · incl. +${fmt(s.reinvested_boxes.mean, 1)} reinvested Mega`
            : ""}
        </span>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 tnum">
        <Stat
          label={zh ? "开出金箱" : "Golden Gifts opened"}
          value={fmt(gifts.mean, 1)}
          sub={`P10–P90 ${gifts.p10}–${gifts.p90}`}
        />
        <Stat
          label={zh ? "金箱出船（期望）" : "Golden-pool ships (exp.)"}
          value={fmt(s.golden_ships.mean, 2)}
          sub={zh ? `剩余 ${obtainableCount} 艘可出` : `${obtainableCount} still obtainable`}
        />
        <Stat
          label={zh ? "新泽西 BF 概率" : "New Jersey BF chance"}
          value={bf?.owned || planOwnedIds.has(bf?.ship_id ?? -1) ? (zh ? "已拥有" : "Owned") : formatChance(bfP, simResult.trials, zh)}
          sub={
            outlook.giftsToNewJersey != null
              ? zh
                ? `平均需 ≈${fmt(outlook.giftsToNewJersey, 0)} 个金箱`
                : `needs ≈${fmt(outlook.giftsToNewJersey, 0)} Golden Gifts on avg`
              : undefined
          }
        />
        <Stat
          label={zh ? "战火锻造箱（期望）" : "Battle Forged boxes (exp.)"}
          value={fmt(s.battle_forged_opened?.mean ?? 0, 2)}
          sub={outlook.newJersey.unlocked ? (zh ? "金箱池已集齐" : "Golden pool complete") : zh ? "需先集齐金箱池" : "after the Golden pool"}
        />
      </div>
      {obtainableCount > 0 && (
        <div className="flex flex-wrap gap-1">
          {remaining.map((g) => (
            <span key={g.ship_id} className="chip chip-neutral">
              {zh ? g.name_zh : g.name_en}
              <span className="text-[var(--text-muted)]">{g.group === "standard" ? "" : zh ? " · 金色" : " · golden"}</span>
            </span>
          ))}
          {bf && njObtainable && (
            <span className="chip chip-neutral" style={{ color: GOLD }}>
              {zh ? bf.name_zh : bf.name_en} · {zh ? "战火锻造" : "Battle Forged"}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

export interface EndResultWallet {
  /** Steel / credits the user entered; used when the planner request left them out (sent as 0). */
  steel: number;
  credits: number;
  steelInPlan: boolean;
  creditsInPlan: boolean;
}

export interface EndResultPools {
  santaOwnedBefore: number;
  santaTotal: number;
  santaScrubbed: number;
  goldenOwnedBefore: number;
  goldenTotal: number;
  bfOwnedBefore: boolean;
  hasBfShip: boolean;
}

/** Budget plan: balances and collection after executing the plan, with the crates' expected drops added. */
export function PlanEndResultCard({
  lang,
  plan,
  simResult,
  pools,
  wallet,
  reinvestDoubloons,
  onToggleReinvestDoubloons,
}: {
  lang: Lang;
  plan: any;
  /** Monte Carlo for the plan's crates; null when the plan opens no crates. */
  simResult: SimulationResult | null;
  pools: EndResultPools;
  wallet: EndResultWallet;
  reinvestDoubloons?: boolean;
  onToggleReinvestDoubloons?: (next: boolean) => void;
}) {
  const zh = lang === "zh";
  const end = plan.ledger.ending_balances;
  const s = simResult?.summary;
  const trials = simResult?.trials ?? 5000;

  // Christmas (Santa) pool completion
  const santaBase = pools.santaOwnedBefore + pools.santaScrubbed;
  const santaGain = s?.total_ships?.mean ?? 0;
  const santaEndMean = Math.min(pools.santaTotal, santaBase + santaGain);
  const santaP10 = Math.min(pools.santaTotal, santaBase + (s?.total_ships?.p10 ?? 0));
  const santaP90 = Math.min(pools.santaTotal, santaBase + (s?.total_ships?.p90 ?? 0));
  const santaClearedProb = simResult
    ? (simResult.pool_completion?.santa_cleared_prob ?? (santaEndMean >= pools.santaTotal ? 1 : 0))
    : pools.santaTotal > 0 && santaBase >= pools.santaTotal
      ? 1
      : 0;
  const santaAllClear = pools.santaTotal > 0 && santaClearedProb >= 0.999;
  const dupSantaMean = s?.duplicate_santa_ships?.mean ?? 0;

  // Golden Gift pool + New Jersey BF
  const goldenGain = s?.golden_ships?.mean ?? 0;
  const goldenEndMean = Math.min(pools.goldenTotal, pools.goldenOwnedBefore + goldenGain);
  const goldenClearedProb = simResult
    ? (simResult.pool_completion?.golden_cleared_prob ?? (goldenEndMean >= pools.goldenTotal ? 1 : 0))
    : pools.goldenTotal > 0 && pools.goldenOwnedBefore >= pools.goldenTotal
      ? 1
      : 0;
  const bfOwnedProb = simResult
    ? (simResult.pool_completion?.bf_owned_prob ?? (pools.bfOwnedBefore ? 1 : (s?.battle_forged_ships?.mean ?? 0)))
    : pools.bfOwnedBefore
      ? 1
      : 0;

  // Doubloons left (net after reinvesting dropped + leftover doubloons when enabled)
  const isReinvested = Boolean(simResult?.reinvest_doubloons);
  const initDubsUsed = simResult?.initial_doubloons ?? 0;
  const endingDubs = isReinvested
    ? (s?.doubloons?.mean ?? 0) + Math.max(0, (end.doubloons || 0) - initDubsUsed)
    : (end.doubloons || 0) + (s?.doubloons?.mean ?? 0);
  const reinvBoxes = s?.reinvested_boxes?.mean ?? 0;
  const dubsSpent = s?.doubloons_spent?.mean ?? 0;
  const dubsDropped = s?.doubloons_gross?.mean ?? s?.doubloons?.mean ?? 0;

  const gain = (k: "coal" | "steel" | "research_points" | "credits" | "premium_days") => s?.[k]?.mean ?? 0;
  const dupSteel = s?.steel_from_duplicates?.mean ?? 0;
  // When the request left a resource out it was sent as 0, so the plan's ending value is the change.
  const steelStart = wallet.steelInPlan ? (end.steel || 0) : Math.max(0, wallet.steel + (end.steel || 0));
  const creditsStart = wallet.creditsInPlan ? (end.credits || 0) : Math.max(0, wallet.credits + (end.credits || 0));

  const santaProgressBits = zh
    ? `现 ${pools.santaOwnedBefore}${pools.santaScrubbed > 0 ? ` + 直购 ${pools.santaScrubbed}` : ""} + 开箱 ${fmt(santaGain, 1)}`
    : `${pools.santaOwnedBefore} now${pools.santaScrubbed > 0 ? ` + ${pools.santaScrubbed} bought` : ""} + ${fmt(santaGain, 1)} crates`;
  const santaSub = santaAllClear
    ? dupSantaMean >= 0.05
      ? zh
        ? `100% 集齐 · ${santaProgressBits} · 溢出 ${fmt(dupSantaMean, 1)} 重复船转钢`
        : `100% cleared · ${santaProgressBits} · ${fmt(dupSantaMean, 1)} dupes → Steel`
      : zh
        ? `100% 集齐 · ${santaProgressBits}`
        : `100% cleared · ${santaProgressBits}`
    : santaClearedProb > 0
      ? zh
        ? `集齐概率 ${formatChance(santaClearedProb, trials, zh)} · ${santaProgressBits}（P10–P90 ${santaP10}–${santaP90}）`
        : `${formatChance(santaClearedProb, trials, zh)} to clear · ${santaProgressBits} (P10–P90 ${santaP10}–${santaP90})`
      : zh
        ? `还差约 ${fmt(Math.max(0, pools.santaTotal - santaEndMean), 1)} 艘 · ${santaProgressBits}（P10–P90 ${santaP10}–${santaP90}）`
        : `~${fmt(Math.max(0, pools.santaTotal - santaEndMean), 1)} short · ${santaProgressBits} (P10–P90 ${santaP10}–${santaP90})`;

  const goldenSub = (() => {
    const clearPart =
      goldenClearedProb >= 0.999
        ? zh
          ? "金箱池 100% 集齐"
          : "Golden pool cleared"
        : zh
          ? `金箱全清 ${formatChance(goldenClearedProb, trials, zh)}`
          : `Clear ${formatChance(goldenClearedProb, trials, zh)}`;
    if (!pools.hasBfShip) return clearPart;
    const bfPart = pools.bfOwnedBefore
      ? zh
        ? "新泽西 BF 已拥有 ✓"
        : "New Jersey BF owned ✓"
      : zh
        ? `新泽西 BF ${formatChance(bfOwnedProb, trials, zh)}`
        : `New Jersey BF ${formatChance(bfOwnedProb, trials, zh)}`;
    return `${clearPart} · ${bfPart}`;
  })();

  return (
    <div className="card p-4 space-y-2.5 text-xs" data-testid="plan-end-result">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <div className="font-bold text-sm">{zh ? "预期最终结果" : "Expected End Result"}</div>
          <div className="text-[11px] text-[var(--text-muted)]">
            {isReinvested && reinvBoxes > 0
              ? zh
                ? `执行全部步骤并将返还达布隆滚存买超级箱（+${fmt(reinvBoxes, 1)} 箱）后的账号状态 · 蒙特卡洛均值`
                : `Account state after all steps & reinvesting dropped Doubloons (+${fmt(reinvBoxes, 1)} Mega) · MC means`
              : zh
                ? "执行全部步骤后 · 开箱收益取蒙特卡洛均值"
                : "After every step · crate drops are Monte Carlo means"}
          </div>
        </div>
        {onToggleReinvestDoubloons && simResult !== null && (
          <label className="flex items-center gap-1.5 text-[11.5px] cursor-pointer rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] px-2.5 py-1 select-none">
            <input
              type="checkbox"
              checked={Boolean(reinvestDoubloons)}
              onChange={(e) => onToggleReinvestDoubloons(e.target.checked)}
            />
            <span>{zh ? "花光开箱达布隆滚存买超级箱" : "Reinvest dropped Doubloons into Mega"}</span>
          </label>
        )}
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 tnum">
        <Stat
          label={zh ? "圣诞船池拥有" : "Christmas (Santa) Pool"}
          value={
            <span className="inline-flex items-center gap-1.5">
              <span>{`${santaAllClear ? pools.santaTotal : fmt(santaEndMean, 1)} / ${pools.santaTotal}`}</span>
              {santaAllClear && (
                <span className="text-[10.5px] font-semibold text-[var(--friendly)]">
                  {zh ? "✓ 全清" : "✓ Cleared"}
                </span>
              )}
            </span>
          }
          sub={santaSub}
        />
        <Stat
          label={zh ? "金箱船池 & 新泽西 BF" : "Golden Pool & New Jersey BF"}
          value={`${goldenClearedProb >= 0.999 ? pools.goldenTotal : fmt(goldenEndMean, 1)} / ${pools.goldenTotal}`}
          sub={goldenSub}
        />
        <Stat
          label={zh ? "剩余达布隆" : "Doubloons left"}
          value={fmt(endingDubs)}
          sub={
            isReinvested
              ? reinvBoxes > 0
                ? zh
                  ? `滚存 +${fmt(reinvBoxes, 1)} 超级箱（花掉 ${fmt(dubsSpent)} / 掉落 ${fmt(dubsDropped)}）`
                  : `Reinvested +${fmt(reinvBoxes, 1)} Mega (−${fmt(dubsSpent)} of ${fmt(dubsDropped)} dropped)`
                : zh
                  ? `方案后 ${fmt(end.doubloons || 0)} + 开箱 ${fmt(dubsDropped)}（不足 1 超级箱）`
                  : `${fmt(end.doubloons || 0)} after plan + ${fmt(dubsDropped)} dropped (<1 Mega)`
              : zh
                ? `方案后 ${fmt(end.doubloons || 0)} + 开箱 ${fmt(s?.doubloons?.mean ?? 0)}`
                : `${fmt(end.doubloons || 0)} after plan + ${fmt(s?.doubloons?.mean ?? 0)} drops`
          }
        />
        <Stat
          label={zh ? "钢铁" : "Steel"}
          value={fmt(steelStart + gain("steel"))}
          sub={
            dupSteel > 0
              ? zh
                ? `+${fmt(gain("steel"))} 开箱（重复船补偿 +${fmt(dupSteel)}）`
                : `+${fmt(gain("steel"))} crates (+${fmt(dupSteel)} duplicate comp)`
              : zh
                ? `+${fmt(gain("steel"))} 开箱（含重复补偿）`
                : `+${fmt(gain("steel"))} from crates (incl. duplicates)`
          }
        />
        <Stat
          label={zh ? "剩余煤炭" : "Coal left"}
          value={fmt((end.coal || 0) + gain("coal"))}
          sub={zh ? `方案后 ${fmt(end.coal || 0)} + 开箱 ${fmt(gain("coal"))}` : `${fmt(end.coal || 0)} after plan + ${fmt(gain("coal"))} drops`}
        />
        <Stat
          label={zh ? "银币" : "Credits"}
          value={fmt(creditsStart + gain("credits"))}
          sub={zh ? `+${fmt(gain("credits"))} 开箱` : `+${fmt(gain("credits"))} from crates`}
        />
        <Stat label={zh ? "研究点（新增）" : "Research points (gain)"} value={`+${fmt(gain("research_points"))}`} />
        <Stat
          label={zh ? "高级账号天数（新增）" : "Premium days (gain)"}
          value={`+${fmt(gain("premium_days"))}`}
          sub={
            zh
              ? `剩余现金 ${end.cash_formatted} · 扫雪礼券余 ${fmt(end.festive_tokens || 0)}`
              : `Cash left ${end.cash_formatted} · ${fmt(end.festive_tokens || 0)} tokens left`
          }
        />
      </div>
      {!simResult && (
        <div className="text-[10.5px] text-[var(--text-muted)]">
          {zh ? "本方案不开任何补给箱，结果即为执行步骤后的余额。" : "This plan opens no crates, so these are the balances after its steps."}
        </div>
      )}
    </div>
  );
}
