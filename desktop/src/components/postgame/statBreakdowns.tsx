import React from "react";
import type { EarnedBonusItem, EarnedBreakdown, RadarPlayer } from "../../types";
import { earningsSourceLabel, formatFactorPct, formatSignedAmount, type SourceNames } from "../../lib/earningsLabels";
import { DAMAGE_CATEGORIES } from "../../lib/replayStats";
import { BreakdownTable, type BreakdownRow } from "./StatHover";

const full = (n: number) => Math.round(n).toLocaleString();

function premiumLabel(zh: boolean, premiumType: number | undefined, factor: number): string {
  const name =
    premiumType === 2 ? (zh ? "战舰世界高级账号" : "WoWS Premium") : zh ? "高级账号" : "Premium account";
  return `${name} ×${factor}`;
}

function adjustmentRow(n: number | undefined, zh: boolean): BreakdownRow[] {
  if (!n) return [];
  return [{ label: zh ? "其他调整" : "Other adjustment", value: formatSignedAmount(n), tone: n > 0 ? "pos" : "neg" }];
}

function bonusRows(items: EarnedBonusItem[], zh: boolean, names?: SourceNames): BreakdownRow[] {
  return items
    .filter((b) => b.amount !== 0)
    .map((b) => {
      const name = earningsSourceLabel(b.source, zh, names);
      // In-game names often already carry the percentage (「全局经验+2400%」): don't repeat it.
      const withPct = b.factor !== null && b.factor !== 0 && !name.includes("%") ? `${name} ${formatFactorPct(b.factor)}` : name;
      return { label: withPct,
      value: formatSignedAmount(b.amount),
      tone: b.amount > 0 ? ("pos" as const) : ("neg" as const),
      };
    });
}

export function creditsBreakdown(bd: EarnedBreakdown, zh: boolean, names?: SourceNames): React.ReactNode | null {
  const c = bd.credits;
  if (!c) return null;
  const rows: BreakdownRow[] = [{ label: zh ? "原始收益" : "Earned (raw)", value: full(c.base) }];
  if (c.penalty) rows.push({ label: zh ? "惩罚" : "Penalty", value: formatSignedAmount(-c.penalty), tone: "neg" });
  if (c.compensation)
    rows.push({ label: zh ? "补偿" : "Compensation", value: formatSignedAmount(c.compensation), tone: "pos" });
  if (c.premium_amount)
    rows.push({
      label: premiumLabel(zh, c.premium_type ?? bd.premium_type, c.premium_factor),
      value: formatSignedAmount(c.premium_amount),
      tone: "pos",
    });
  rows.push(...bonusRows(c.bonuses, zh, names));
  const costs: Array<[keyof typeof c.costs, string, string]> = [
    ["repair", "维修", "Repair"],
    ["ammo", "弹药与消耗品", "Ammo & consumables"],
    ["camo", "迷彩", "Camouflage"],
    ["signals", "信号旗", "Signals"],
    ["boosters", "加成道具", "Boosters"],
  ];
  for (const [k, z, e] of costs) {
    if (!c.costs[k]) continue;
    rows.push({ label: zh ? z : e, value: formatSignedAmount(-c.costs[k]), tone: "neg" });
    if (k === "repair") {
      for (const d of c.repair_discounts) {
        rows.push({ label: `${earningsSourceLabel(d.source, zh, names)} ${formatFactorPct(d.factor)}`, value: zh ? "已计入" : "incl.", tone: "muted", sub: true });
      }
    }
  }
  rows.push(...adjustmentRow(c.adjustment, zh));
  rows.push({ label: zh ? "净收益" : "Net", value: full(c.net), tone: "total" });
  return <BreakdownTable title={zh ? "银币明细" : "Credits breakdown"} rows={rows} />;
}

export function xpBreakdown(bd: EarnedBreakdown, zh: boolean, names?: SourceNames): React.ReactNode | null {
  const x = bd.xp;
  if (!x) return null;
  const rows: BreakdownRow[] = [{ label: zh ? "裸经验" : "Base XP", value: full(x.base) }];
  if (x.penalty) rows.push({ label: zh ? "惩罚" : "Penalty", value: formatSignedAmount(-x.penalty), tone: "neg" });
  if (x.premium_amount)
    rows.push({
      label: premiumLabel(zh, x.premium_type ?? bd.premium_type, x.premium_factor),
      value: formatSignedAmount(x.premium_amount),
      tone: "pos",
    });
  rows.push(...bonusRows(x.bonuses, zh, names));
  rows.push(...adjustmentRow(x.adjustment, zh));
  rows.push({ label: zh ? "结算经验" : "Total ship XP", value: full(x.total), tone: "total" });
  return <BreakdownTable title={zh ? "经验明细" : "Ship XP breakdown"} rows={rows} />;
}

export function freeXpBreakdown(bd: EarnedBreakdown, zh: boolean, names?: SourceNames): React.ReactNode | null {
  const f = bd.free_xp;
  if (!f) return null;
  const rows: BreakdownRow[] = [
    { label: zh ? `基础（结算前经验 ×${f.factor}）` : `Base (pre-bonus XP ×${f.factor})`, value: full(f.base) },
    ...bonusRows(f.bonuses, zh, names),
    ...adjustmentRow(f.adjustment, zh),
    { label: zh ? "全局经验" : "Free XP", value: full(f.total), tone: "total" },
  ];
  return (
    <BreakdownTable
      title={zh ? "全局经验明细" : "Free XP breakdown"}
      rows={rows}
      note={zh ? "按回放数据估算，可能与游戏内略有出入。" : "Estimated from replay data; may differ slightly from the game."}
    />
  );
}

function categoryRows(b: Record<string, number> | null | undefined, zh: boolean): BreakdownRow[] {
  const src = b ?? {};
  const total = Object.values(src).reduce((a, v) => a + (v > 0 ? v : 0), 0);
  if (total <= 0) return [];
  return DAMAGE_CATEGORIES.filter((c) => (src[c.id] ?? 0) > 0)
    .sort((a, b2) => (src[b2.id] ?? 0) - (src[a.id] ?? 0))
    .map((c) => ({
      label: (
        <span className="inline-flex items-center gap-1.5">
          <span className="w-1.5 h-1.5 rounded-full" style={{ background: c.color }} />
          {zh ? c.zh : c.en}
        </span>
      ),
      value: `${full(src[c.id])} · ${Math.round((src[c.id] / total) * 100)}%`,
    }));
}

export function damageBreakdown(p: RadarPlayer, zh: boolean): React.ReactNode | null {
  const rows = categoryRows(p.actual_damage_breakdown, zh);
  if (!rows.length) return null;
  rows.push({ label: zh ? "总伤害" : "Total damage", value: full(p.actual_damage ?? 0), tone: "total" });
  if (p.actual_spotting) rows.push({ label: zh ? "点亮伤害" : "Spotting damage", value: full(p.actual_spotting), tone: "muted" });
  if (p.actual_potential) rows.push({ label: zh ? "潜在伤害" : "Potential damage", value: full(p.actual_potential), tone: "muted" });
  return <BreakdownTable title={zh ? "伤害明细" : "Damage dealt"} rows={rows} />;
}

export function receivedBreakdown(p: RadarPlayer, zh: boolean): React.ReactNode | null {
  const rows = categoryRows(p.actual_received_damage_breakdown, zh);
  if (!rows.length) return null;
  rows.push({ label: zh ? "总承伤" : "Total taken", value: full(p.actual_damage_received ?? 0), tone: "total" });
  if (p.actual_healed_hp_min)
    rows.push({ label: zh ? "回血（至少）" : "Healed (at least)", value: formatSignedAmount(p.actual_healed_hp_min), tone: "pos" });
  if (p.actual_max_health) rows.push({ label: zh ? "满血" : "Max HP", value: full(p.actual_max_health), tone: "muted" });
  return <BreakdownTable title={zh ? "承伤明细" : "Damage taken"} rows={rows} />;
}
