import React, { useMemo, useState } from "react";
import { Check, ChevronDown, ChevronRight, Search, ShoppingCart, Star, RotateCcw } from "lucide-react";
import { computeEffectivePoolRates } from "../../lib/festive/simulatorEngine";
import { formatTier } from "../../lib/radarMath";
import type { Lang } from "../../types";
import type { ContainerId, FestiveSnapshotResponse, PoolKey, PoolShipItem } from "../../types/festive";
import { GoldenPoolSection } from "./GoldenGiftCards";

interface Props {
  lang: Lang;
  snapshot: FestiveSnapshotResponse;
  whatIfOwnedIds: number[];
  wishlistIds: number[];
  onToggleWhatIf: (shipId: number) => void;
  onToggleWishlist: (shipId: number) => void;
  onResetWhatIf: () => void;
  onClearWishlist: () => void;
  /** Planner's Golden Gift pity, for the New Jersey BF calculator. */
  goldenPity?: number;
}

const POOL_META: Array<{ key: PoolKey; titleZh: string; titleEn: string; accent: string }> = [
  { key: "rare", titleZh: "X 级与稀有战舰池", titleEn: "Tier X & Rare Pool", accent: "var(--warning)" },
  { key: "uncommon", titleZh: "VIII–IX 级战舰池", titleEn: "Tier VIII–IX Pool", accent: "var(--accent)" },
  { key: "common", titleZh: "V–VII 级战舰池", titleEn: "Tier V–VII Pool", accent: "var(--friendly)" },
];

export const SantaPoolTab: React.FC<Props> = ({
  lang,
  snapshot,
  whatIfOwnedIds,
  wishlistIds,
  onToggleWhatIf,
  onToggleWishlist,
  onResetWhatIf,
  onClearWishlist,
  goldenPity = 0,
}) => {
  const zh = lang === "zh";
  const [rateBox, setRateBox] = useState<ContainerId>("santas_ultra_gift");
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "unowned" | "owned" | "wishlist">("all");
  const [acqFilter, setAcqFilter] = useState<"all" | "coal" | "dubs" | "crate_only">("all");
  const [expandedPools, setExpandedPools] = useState<Record<PoolKey | "golden", boolean>>({
    rare: false,
    uncommon: false,
    common: false,
    golden: false,
  });

  const togglePool = (key: PoolKey | "golden") => {
    setExpandedPools((prev) => ({ ...prev, [key]: !prev[key] }));
  };
  const allExpanded =
    expandedPools.rare && expandedPools.uncommon && expandedPools.common && (acqFilter !== "all" || expandedPools.golden);
  const toggleAllPools = () => {
    const next = !allExpanded;
    setExpandedPools({ rare: next, uncommon: next, common: next, golden: next });
  };
  const hasSearchQuery = query.trim().length > 0;

  const whatIfSet = useMemo(() => new Set(whatIfOwnedIds), [whatIfOwnedIds]);
  const wishSet = useMemo(() => new Set(wishlistIds), [wishlistIds]);

  const liveCounts = useMemo(() => {
    const counts: Record<PoolKey, number> = { common: 0, uncommon: 0, rare: 0 };
    let ownedTotal = 0;
    let totalAll = 0;
    for (const pk of ["common", "uncommon", "rare"] as PoolKey[]) {
      for (const s of snapshot.santa_pool.pools[pk]) {
        totalAll += 1;
        const effOwned = s.owned || whatIfSet.has(s.ship_id);
        if (effOwned) ownedTotal += 1;
        else counts[pk] += 1;
      }
    }
    return { remaining: counts, ownedTotal, totalAll };
  }, [snapshot, whatIfSet]);

  const liveRates = useMemo(() => {
    return computeEffectivePoolRates(
      snapshot.season.containers[rateBox],
      rateBox,
      liveCounts.remaining,
      snapshot.season.rollover_rule
    );
  }, [snapshot, rateBox, liveCounts]);

  const pct = liveCounts.totalAll > 0 ? ((liveCounts.ownedTotal / liveCounts.totalAll) * 100).toFixed(2) : "0.00";

  function filterShips(list: PoolShipItem[]): PoolShipItem[] {
    const q = query.trim().toLowerCase();
    return list.filter((s) => {
      const effOwned = s.owned || whatIfSet.has(s.ship_id);
      if (statusFilter === "unowned" && effOwned) return false;
      if (statusFilter === "owned" && !effOwned) return false;
      if (statusFilter === "wishlist" && !wishSet.has(s.ship_id)) return false;
      if (acqFilter === "coal" && !s.acquisition.armory_coal) return false;
      if (acqFilter === "dubs" && !s.acquisition.armory_doubloons) return false;
      if (acqFilter === "crate_only" && !s.acquisition.crate_only) return false;
      if (q && !s.name_en.toLowerCase().includes(q) && !s.name_zh.toLowerCase().includes(q)) return false;
      return true;
    });
  }

  return (
    <div className="space-y-4">
      {/* Summary & Filters */}
      <div className="card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-1">
            <div className="text-xs font-semibold text-[var(--text-secondary)]">
              {zh ? "圣诞船池收集进度" : "Santa Pool Collection Progress"}{" "}
              <span className="tnum font-bold text-[var(--text-primary)]">
                {liveCounts.ownedTotal} / {liveCounts.totalAll} ({pct}%)
              </span>
              {whatIfOwnedIds.length > 0 && (
                <span className="ml-2 chip bg-[var(--accent-soft)] text-[var(--accent-text)]">
                  +{whatIfOwnedIds.length} {zh ? "模拟已购" : "What-If"}
                </span>
              )}
            </div>
            <div className="w-72 max-w-full h-2.5 rounded-full bg-[var(--bg-subtle)] overflow-hidden border border-[var(--border-color)]">
              <div className="h-full bg-[var(--friendly)] transition-all" style={{ width: `${pct}%` }} />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="segmented text-xs">
              {(["santas_ultra_gift", "santas_mega_gift", "santas_gift"] as ContainerId[]).map((cid) => (
                <button key={cid} type="button" onClick={() => setRateBox(cid)} className={rateBox === cid ? "active" : ""}>
                  {cid === "santas_ultra_gift"
                    ? zh
                      ? "终极 32%"
                      : "Ultra 32%"
                    : cid === "santas_mega_gift"
                      ? zh
                        ? "超级 16%"
                        : "Mega 16%"
                      : zh
                        ? "普通 2.5%"
                        : "Gift 2.5%"}
                </button>
              ))}
            </div>
            <button type="button" onClick={toggleAllPools} className="btn text-[11px] px-2.5 py-1">
              {allExpanded ? (zh ? "全部收起" : "Collapse All") : zh ? "全部展开" : "Expand All"}
            </button>
            {whatIfOwnedIds.length > 0 && (
              <button type="button" onClick={onResetWhatIf} className="btn text-[11px] px-2 py-1 flex items-center gap-1">
                <RotateCcw className="w-3 h-3" /> {zh ? "重置模拟" : "Reset What-If"}
              </button>
            )}
            {wishlistIds.length > 0 && (
              <button type="button" onClick={onClearWishlist} className="btn text-[11px] px-2 py-1">
                {zh ? `清空心愿单 (${wishlistIds.length})` : `Clear Wishlist (${wishlistIds.length})`}
              </button>
            )}
          </div>
        </div>

        {liveRates.all_pools_exhausted && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs font-semibold text-amber-500">
            {zh
              ? `🎉 圣诞船池已 100% 毕业！后续每次出船将按箱型补偿 ${liveRates.duplicate_compensation.amount} 钢铁。`
              : `🎉 100% Pool Complete! Every future ship drop converts to ${liveRates.duplicate_compensation.amount} Steel compensation.`}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="relative flex-1 min-w-[180px]">
            <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={zh ? "搜索中/英文船名..." : "Search ship name..."}
              className="field w-full pl-8"
            />
          </div>
          <div className="segmented">
            {(
              [
                ["all", zh ? "全部" : "All"],
                ["unowned", zh ? "未拥有" : "Unowned"],
                ["owned", zh ? "已拥有" : "Owned"],
                ["wishlist", zh ? "★ 心愿单" : "★ Wishlist"],
              ] as const
            ).map(([k, lbl]) => (
              <button key={k} type="button" onClick={() => setStatusFilter(k)} className={statusFilter === k ? "active" : ""}>
                {lbl}
              </button>
            ))}
          </div>
          <div className="segmented">
            {(
              [
                ["all", zh ? "全部渠道" : "Any"],
                ["coal", zh ? "煤炭" : "Coal"],
                ["dubs", zh ? "达布隆" : "Dubs"],
                ["crate_only", zh ? "仅开箱" : "Crate-Only"],
              ] as const
            ).map(([k, lbl]) => (
              <button key={k} type="button" onClick={() => setAcqFilter(k)} className={acqFilter === k ? "active" : ""}>
                {lbl}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* 3 Pool Sections (collapsed by default; click a tier header to expand its ships) */}
      {POOL_META.map(({ key, titleZh, titleEn, accent }) => {
        const allInPool = snapshot.santa_pool.pools[key];
        const visible = filterShips(allInPool);
        const rateInfo = liveRates.pools[key];
        const ownedCount = allInPool.length - rateInfo.remaining;
        const isOpen = expandedPools[key] || (hasSearchQuery && visible.length > 0);
        const isFiltered = statusFilter !== "all" || acqFilter !== "all" || hasSearchQuery;
        return (
          <section key={key} className="card p-4 space-y-3" data-testid={`santa-pool-${key}`}>
            <button
              type="button"
              aria-expanded={isOpen}
              onClick={() => togglePool(key)}
              className="w-full text-left flex flex-wrap items-center justify-between gap-2 cursor-pointer"
            >
              <div className="flex items-center gap-2">
                {isOpen ? (
                  <ChevronDown className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                ) : (
                  <ChevronRight className="w-4 h-4 text-[var(--text-muted)] shrink-0" />
                )}
                <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ background: accent }} />
                <span className="font-bold text-sm">{zh ? titleZh : titleEn}</span>
                <span className="text-xs text-[var(--text-muted)] tnum">
                  {ownedCount} / {allInPool.length} ({zh ? `剩 ${rateInfo.remaining}` : `${rateInfo.remaining} left`})
                </span>
                {isFiltered && (
                  <span className="chip bg-[var(--bg-subtle)] text-[var(--text-secondary)] border border-[var(--border-color)]">
                    {zh ? `匹配 ${visible.length}` : `${visible.length} shown`}
                  </span>
                )}
              </div>
              <div className="text-xs tnum flex items-center gap-2">
                {rateInfo.exhausted ? (
                  <span className="chip bg-[var(--friendly)]/15 text-[var(--friendly)] font-semibold">
                    {zh ? "✓ 已搬空 · 概率按比例分摊至剩余池" : "✓ Cleared · Redistributed Proportionally"}
                  </span>
                ) : (
                  <>
                    <span className="text-[var(--text-muted)]">
                      {zh ? "基础" : "Base"} {(rateInfo.base_rate * 100).toFixed(2)}% →
                    </span>
                    <span className="font-bold">{(rateInfo.effective_rate * 100).toFixed(2)}%</span>
                    {rateInfo.multiplier > 1.01 && (
                      <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)] font-bold">
                        ↑ {rateInfo.multiplier.toFixed(2)}×
                      </span>
                    )}
                    <span className="text-[11px] text-[var(--text-muted)]">
                      ({zh ? "单船" : "per ship"} {(rateInfo.per_ship_rate * 100).toFixed(3)}%)
                    </span>
                  </>
                )}
              </div>
            </button>

            {isOpen &&
              (visible.length === 0 ? (
                <div className="text-xs text-[var(--text-muted)] py-3 text-center">
                  {zh ? "当前筛选条件下无匹配战舰。" : "No ships match the current filters."}
                </div>
              ) : (
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2">
                  {visible.map((s) => {
                    const isWhatIf = !s.owned && whatIfSet.has(s.ship_id);
                    const isOwned = s.owned || isWhatIf;
                    const isWish = wishSet.has(s.ship_id);
                    return (
                      <div
                        key={s.ship_id}
                        className={`rounded-xl border p-2.5 flex flex-col justify-between gap-1.5 transition-all ${
                          isWhatIf
                            ? "border-dashed border-[var(--accent)] bg-[var(--accent-soft)]/30"
                            : isOwned
                              ? "border-[var(--border-color)] bg-[var(--bg-subtle)] opacity-55"
                              : "border-[var(--border-color)] bg-[var(--bg-card)] hover:border-[var(--accent)]"
                        }`}
                      >
                        <div className="flex items-start justify-between gap-1">
                          <span className="text-[10.5px] font-bold px-1.5 py-0.5 rounded bg-[var(--bg-subtle)] tnum">
                            {formatTier(s.tier)}
                          </span>
                          <div className="flex items-center gap-1">
                            {!s.owned && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => onToggleWishlist(s.ship_id)}
                                  title={zh ? "加入/移除心愿单" : "Pin to Wishlist"}
                                  className={`p-1 rounded hover:bg-[var(--bg-subtle)] ${
                                    isWish ? "text-amber-500" : "text-[var(--text-muted)]"
                                  }`}
                                >
                                  <Star className="w-3.5 h-3.5" fill={isWish ? "currentColor" : "none"} />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onToggleWhatIf(s.ship_id)}
                                  title={zh ? "模拟提前购买此船" : "Toggle What-If Owned"}
                                  className={`p-1 rounded hover:bg-[var(--bg-subtle)] ${
                                    isWhatIf ? "text-[var(--accent-text)]" : "text-[var(--text-muted)]"
                                  }`}
                                >
                                  <ShoppingCart className="w-3.5 h-3.5" />
                                </button>
                              </>
                            )}
                            {s.owned && <Check className="w-3.5 h-3.5 text-[var(--friendly)]" />}
                          </div>
                        </div>

                        {s.icon_small && (
                          <img
                            src={s.icon_small}
                            alt={zh ? s.name_zh : s.name_en}
                            loading="lazy"
                            className="h-9 w-full object-contain mx-auto"
                          />
                        )}

                        <div className="text-center">
                          <div className="text-xs font-bold truncate" title={zh ? s.name_zh : s.name_en}>
                            {zh ? s.name_zh : s.name_en}
                          </div>
                          <div className="mt-1 flex flex-wrap justify-center gap-1 text-[10px] tnum">
                            {isWhatIf ? (
                              <span className="chip bg-[var(--accent-soft)] text-[var(--accent-text)]">
                                {zh ? "模拟已购" : "What-If"}
                              </span>
                            ) : s.owned ? (
                              <span className="text-[var(--text-muted)]">{zh ? "已在港" : "Owned"}</span>
                            ) : s.acquisition.crate_only ? (
                              <span className="chip bg-[var(--danger)]/15 text-[var(--danger)]">
                                {zh ? "仅开箱" : "Crate-Only"}
                              </span>
                            ) : (
                              <>
                                {s.acquisition.armory_coal && (
                                  <span className="chip bg-[var(--friendly)]/15 text-[var(--friendly)]">
                                    {zh ? "煤" : "Coal"} {Math.round(s.acquisition.armory_coal / 1000)}k
                                  </span>
                                )}
                                {s.acquisition.armory_doubloons && (
                                  <span className="chip bg-amber-500/15 text-amber-500">
                                    {s.acquisition.armory_doubloons.toLocaleString()} {zh ? "金" : "Dub"}
                                  </span>
                                )}
                              </>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ))}
          </section>
        );
      })}

      {/* Golden Gift ships can't be bought with coal or doubloons: the purchase filters hide the section. */}
      {acqFilter === "all" && (
        <GoldenPoolSection
          lang={lang}
          snapshot={snapshot}
          wishlistIds={wishSet}
          onToggleWishlist={onToggleWishlist}
          goldenPity={goldenPity}
          statusFilter={statusFilter}
          query={query}
          expanded={
            expandedPools.golden ||
            (hasSearchQuery &&
              [...(snapshot.santa_pool.golden_pool || []), ...(snapshot.santa_pool.battle_forged_ship ? [snapshot.santa_pool.battle_forged_ship] : [])].some(
                (s) =>
                  s.name_en.toLowerCase().includes(query.trim().toLowerCase()) ||
                  s.name_zh.toLowerCase().includes(query.trim().toLowerCase())
              ))
          }
          onToggleExpand={() => togglePool("golden")}
        />
      )}
    </div>
  );
};
