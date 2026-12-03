import type { RadarPlayer } from "../types";

/** Damage categories reported by the server for replay-sourced results, in display order (muted palette). */
export const DAMAGE_CATEGORIES: Array<{ id: string; zh: string; en: string; color: string }> = [
  { id: "ap", zh: "穿甲", en: "AP", color: "#5b82b8" },
  { id: "sap", zh: "半穿甲", en: "SAP", color: "#8075b5" },
  { id: "he", zh: "高爆", en: "HE", color: "#c99249" },
  { id: "secondary", zh: "副炮", en: "Secondary", color: "#9c72a8" },
  { id: "torpedo", zh: "鱼雷", en: "Torpedo", color: "#4d9ca6" },
  { id: "fire", zh: "火灾", en: "Fire", color: "#c46c60" },
  { id: "flood", zh: "进水", en: "Flood", color: "#4f74a8" },
  { id: "aircraft", zh: "飞机", en: "Aircraft", color: "#549b7d" },
  { id: "depth_charge", zh: "深弹", en: "Depth Charge", color: "#768291" },
  { id: "ram", zh: "撞击", en: "Ram", color: "#8c847c" },
  { id: "other", zh: "其他", en: "Other", color: "#98a1ad" },
];

/** Ribbons worth surfacing, in display order. */
export const RIBBON_META: Array<{ id: string; zh: string; en: string }> = [
  { id: "citadel", zh: "核心区", en: "Citadel" },
  { id: "frag", zh: "击沉", en: "Kill" },
  { id: "torpedo", zh: "鱼雷命中", en: "Torp hit" },
  { id: "burn", zh: "点燃", en: "Fire" },
  { id: "flood", zh: "进水", en: "Flood" },
  { id: "crit", zh: "致命一击", en: "Crit" },
  { id: "base_capture", zh: "占领", en: "Capture" },
  { id: "base_capture_assist", zh: "协助占领", en: "Cap assist" },
  { id: "base_defense", zh: "防御", en: "Defend" },
  { id: "detected", zh: "侦察", en: "Spotted" },
  { id: "assist", zh: "协助", en: "Assist" },
  { id: "plane", zh: "击落", en: "Plane" },
  { id: "secondary_caliber", zh: "副炮命中", en: "Secondary hit" },
  { id: "bomb", zh: "炸弹命中", en: "Bomb hit" },
  { id: "rocket", zh: "火箭弹命中", en: "Rocket hit" },
];

export function isReplaySourced(p: RadarPlayer): boolean {
  return p.post_source === "replay" && p.post_status === "exact";
}

/** 327 → "5:27"; null/undefined → "-". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) return "-";
  const s = Math.round(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Main-battery hit rate in percent (one decimal), or null with too few shots to mean anything. */
export function mainAccuracy(p: RadarPlayer, minShots = 1): number | null {
  const shots = p.actual_shots_main ?? 0;
  if (shots < minShots) return null;
  return Math.round(((p.actual_hits_main ?? 0) / shots) * 1000) / 10;
}

/** Non-zero damage categories with their share of the total, in display order. */
export function damageSegments(
  p: RadarPlayer
): Array<{ id: string; zh: string; en: string; color: string; value: number; pct: number }> {
  const b = p.actual_damage_breakdown ?? {};
  const total = Object.values(b).reduce((a, v) => a + (v > 0 ? v : 0), 0);
  if (total <= 0) return [];
  return DAMAGE_CATEGORIES.filter((c) => (b[c.id] ?? 0) > 0).map((c) => ({
    ...c,
    value: b[c.id],
    pct: (b[c.id] / total) * 100,
  }));
}

/** Surfaced ribbons with counts > 0, in display order. */
export function topRibbons(p: RadarPlayer, limit = 8): Array<{ id: string; zh: string; en: string; count: number }> {
  const r = p.actual_ribbons ?? {};
  return RIBBON_META.filter((m) => (r[m.id] ?? 0) > 0)
    .map((m) => ({ ...m, count: r[m.id] }))
    .slice(0, limit);
}
