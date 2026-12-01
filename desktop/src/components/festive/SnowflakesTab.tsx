import React from "react";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ArrowRight, Gift, Snowflake } from "lucide-react";
import { useTheme } from "../../lib/themes";
import type { Lang } from "../../types";
import type { FestiveSnapshotResponse } from "../../types/festive";

interface Props {
  lang: Lang;
  snapshot: FestiveSnapshotResponse;
  clanCoalPct: number;
  clanSteelPct: number;
  onChangeClanCoal: (pct: number) => void;
  onChangeClanSteel: (pct: number) => void;
  onSendTokensToSimulator: (megaCount: number, giftCount: number) => void;
}

export const SnowflakesTab: React.FC<Props> = ({
  lang,
  snapshot,
  clanCoalPct,
  clanSteelPct,
  onChangeClanCoal,
  onChangeClanSteel,
  onSendTokensToSimulator,
}) => {
  const zh = lang === "zh";
  const { tokens } = useTheme();
  const sf = snapshot.snowflakes;

  const coalBase = sf.resources.coal.base;
  const steelBase = sf.resources.steel.base;
  const coalTotal = Math.round((coalBase * (100 + clanCoalPct)) / 100);
  const steelTotal = Math.round((steelBase * (100 + clanSteelPct)) / 100);
  const festiveTokens = sf.resources.festive_tokens;
  const megaFromTokens = Math.floor(festiveTokens / 5);
  const giftFromTokens = festiveTokens % 5;

  const chartData = sf.per_tier.map((row) => ({
    label: row.label,
    count: row.count,
    resource: row.resource,
    subtotal: row.subtotal_base,
    color:
      row.resource === "coal"
        ? "var(--friendly)"
        : row.resource === "festive_tokens"
          ? "#d97706"
          : "var(--accent)",
  }));

  if (sf.eligible_tier5_plus === 0) {
    return (
      <div className="card p-8 text-center space-y-2">
        <Snowflake className="w-8 h-8 mx-auto text-[var(--text-muted)]" />
        <div className="font-semibold text-sm">
          {zh ? "暂无 V 级以上可扫雪战舰" : "No Tier V+ Eligible Ships Found"}
        </div>
        <p className="text-xs text-[var(--text-muted)]">
          {zh
            ? "您仍可在「圣诞船池」「开箱模拟」「最优买船方案」中模拟全船池开箱与买船规划。"
            : "You can still use the Ship Pool, Box Simulator, and Smart Planner tabs with full catalog modeling."}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Clan Bonus + Fast-Clear Strip */}
      <div className="card p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex flex-wrap items-center gap-4">
          <div className="flex items-center gap-2">
            <span className="font-semibold text-[var(--text-secondary)]">{zh ? "军团煤炭港" : "Clan Coal"}</span>
            <div className="segmented">
              {[0, 5, 7, 10].map((p) => (
                <button key={p} type="button" onClick={() => onChangeClanCoal(p)} className={clanCoalPct === p ? "active" : ""}>
                  +{p}%
                </button>
              ))}
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="font-semibold text-[var(--text-secondary)]">{zh ? "军团钢铁港" : "Clan Steel"}</span>
            <div className="segmented">
              {[0, 5, 7, 10].map((p) => (
                <button key={p} type="button" onClick={() => onChangeClanSteel(p)} className={clanSteelPct === p ? "active" : ""}>
                  +{p}%
                </button>
              ))}
            </div>
          </div>
        </div>
        <div className="text-[var(--text-muted)] tnum">
          {zh
            ? `港口总船 ${sf.total_port_ships} 艘 · 每 1000 裸经验额外扫 ${sf.fast_clear.extra_clears_per_1000_bxp} 艘 · 预计 ~${sf.fast_clear.estimated_battles} 场扫完`
            : `${sf.total_port_ships} total ships · +${sf.fast_clear.extra_clears_per_1000_bxp} extra clears / 1k BXP · ~${sf.fast_clear.estimated_battles} battles`}
        </div>
      </div>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="card p-4 space-y-1">
          <div className="text-[11px] font-semibold text-[var(--text-muted)]">{zh ? "可扫雪战舰 (V–★)" : "Eligible Ships (V–★)"}</div>
          <div className="kpi-value tnum text-2xl font-bold">{sf.eligible_tier5_plus}</div>
          <div className="text-[11px] text-[var(--text-muted)] tnum">
            {zh ? `全港共 ${sf.total_port_ships} 艘` : `${sf.total_port_ships} total in port`}
          </div>
        </div>
        <div className="card p-4 space-y-1">
          <div className="text-[11px] font-semibold text-[var(--text-muted)]">{zh ? "预计总煤炭" : "Total Coal"}</div>
          <div className="kpi-value tnum text-2xl font-bold text-[var(--friendly)]">{coalTotal.toLocaleString()}</div>
          <div className="text-[11px] text-[var(--text-muted)] tnum">
            {zh ? `基础 ${coalBase.toLocaleString()} (+${clanCoalPct}%)` : `Base ${coalBase.toLocaleString()} (+${clanCoalPct}%)`}
          </div>
        </div>
        <div className="card p-4 space-y-1">
          <div className="text-[11px] font-semibold text-[var(--text-muted)]">{zh ? "预计总钢铁" : "Total Steel"}</div>
          <div className="kpi-value tnum text-2xl font-bold text-[var(--accent-text)]">{steelTotal.toLocaleString()}</div>
          <div className="text-[11px] text-[var(--text-muted)] tnum">
            {zh ? `基础 ${steelBase.toLocaleString()} (+${clanSteelPct}%)` : `Base ${steelBase.toLocaleString()} (+${clanSteelPct}%)`}
          </div>
        </div>
        <div className="card p-4 space-y-1">
          <div className="text-[11px] font-semibold text-[var(--text-muted)]">{zh ? "圣诞礼券 (X 级)" : "Festive Tokens (T10)"}</div>
          <div className="kpi-value tnum text-2xl font-bold text-amber-500">{festiveTokens}</div>
          <div className="text-[11px] text-[var(--text-muted)] tnum">
            {zh ? `可换 ${megaFromTokens} 超大 + ${giftFromTokens} 小号` : `${megaFromTokens} Mega + ${giftFromTokens} Gift`}
          </div>
        </div>
      </div>

      {/* Main 2-Column Body */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="card p-4 lg:col-span-7 space-y-3">
          <div className="text-xs font-bold">{zh ? "各等级战舰分布与扫雪产出" : "Tier V–★ Distribution & Yield"}</div>
          <div className="h-[190px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={chartData} margin={{ top: 8, right: 8, left: -16, bottom: 0 }}>
                <XAxis dataKey="label" tick={{ fill: tokens.chartAxis, fontSize: 11 }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fill: tokens.chartAxis, fontSize: 11 }} axisLine={false} tickLine={false} />
                <Tooltip
                  contentStyle={{
                    background: tokens.chartTooltipBg,
                    border: "1px solid var(--border-color)",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="count" radius={[6, 6, 0, 0]} isAnimationActive={false}>
                  {chartData.map((entry, idx) => (
                    <Cell key={idx} fill={entry.color} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div className="grid grid-cols-7 gap-1.5 text-center text-[11px] tnum">
            {sf.per_tier.map((r) => (
              <div key={r.tier} className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-2">
                <div className="font-bold">{r.label}</div>
                <div className="text-sm font-bold">{r.count}</div>
                <div className="text-[10px] text-[var(--text-muted)]">
                  {r.subtotal_base.toLocaleString()}{" "}
                  {r.resource === "coal" ? (zh ? "煤" : "Coal") : r.resource === "steel" ? (zh ? "钢" : "Steel") : zh ? "券" : "Tok"}
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="card p-4 lg:col-span-5 flex flex-col justify-between gap-3">
          <div className="space-y-3">
            <div className="text-xs font-bold flex items-center gap-1.5">
              <Gift className="w-4 h-4 text-amber-500" />
              {zh ? `${snapshot.season.patch} 圣诞礼券兑换方案` : `${snapshot.season.patch} Festive Token Redemption`}
            </div>
            <div className="rounded-xl border border-[var(--accent)] bg-[var(--accent-soft)]/40 p-3 space-y-1 text-xs">
              <div className="flex items-center justify-between font-bold">
                <span>{zh ? "推荐：最大数量超级礼物箱" : "Recommended: Max Mega Gifts"}</span>
                <span className="chip bg-[var(--accent)] text-[var(--accent-fg)]">{zh ? "最优期望" : "Best EV"}</span>
              </div>
              <div className="tnum text-[var(--text-secondary)]">
                {zh
                  ? `${megaFromTokens} 个超级礼物 (5券/个) + ${giftFromTokens} 个普通礼物 (1券/个) · 基础期望 ~${sf.token_redemptions.max_mega.expected_ships_open_pool} 艘船`
                  : `${megaFromTokens} Mega (5 tok) + ${giftFromTokens} Gift (1 tok) · ~${sf.token_redemptions.max_mega.expected_ships_open_pool} expected ships`}
              </div>
              <p className="text-[11px] text-[var(--text-muted)]">
                {zh
                  ? "超级礼物每券船率 3.2%（普通仅 2.5%）且保底仅 15 箱。请先用煤炭/低价达布隆清完垫底船再开！"
                  : "Mega yields 3.2%/token vs 2.5%/token on Gift (15 vs 100 pity). Scrub cheap Coal/Dub ships first!"}
              </p>
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-xl border border-[var(--border-color)] p-2.5 bg-[var(--bg-subtle)]">
                <div className="font-semibold">{zh ? "全部换小号礼物" : "All Basic Gifts"}</div>
                <div className="text-[11px] text-[var(--text-muted)] tnum">
                  {festiveTokens} × 1 · ~{sf.token_redemptions.all_gift.expected_ships_open_pool} {zh ? "船" : "ships"}
                </div>
              </div>
              <div className="rounded-xl border border-[var(--border-color)] p-2.5 bg-[var(--bg-subtle)]">
                <div className="font-semibold">{zh ? "全部换银币" : "All Credits"}</div>
                <div className="text-[11px] text-[var(--text-muted)] tnum">
                  {(sf.token_redemptions.all_credits.credits / 1_000_000).toFixed(2)}M
                </div>
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={() => onSendTokensToSimulator(megaFromTokens, giftFromTokens)}
            className="btn btn-primary w-full text-xs flex items-center justify-center gap-1.5"
          >
            {zh ? "将免费礼券箱带入开箱模拟器" : "Send Free Token Boxes to Simulator"}
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>
    </div>
  );
};
