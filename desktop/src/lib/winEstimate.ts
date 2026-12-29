import type { Lang, WinEstimate } from "../types";

export type EstimateSide = "friendly" | "enemy" | "even";

interface Band {
  /** Exclusive upper bound of the win chance, in percent. */
  below: number;
  side: EstimateSide;
  room: { zh: string; en: string };
  outlook: { zh: string; en: string };
}

const BANDS: readonly Band[] = [
  { below: 15, side: "enemy", room: { zh: "天崩", en: "Dire" }, outlook: { zh: "大势已去", en: "Long shot" } },
  { below: 30, side: "enemy", room: { zh: "劣势", en: "Poor" }, outlook: { zh: "凶多吉少", en: "Uphill" } },
  { below: 45, side: "enemy", room: { zh: "小劣", en: "Shaky" }, outlook: { zh: "尚可一战", en: "Winnable" } },
  { below: 55, side: "even", room: { zh: "均势", en: "Even" }, outlook: { zh: "五五开", en: "Coin flip" } },
  { below: 70, side: "friendly", room: { zh: "小优", en: "Good" }, outlook: { zh: "略占上风", en: "Slight edge" } },
  { below: 85, side: "friendly", room: { zh: "优势", en: "Strong" }, outlook: { zh: "胜算较大", en: "Favoured" } },
  { below: Infinity, side: "friendly", room: { zh: "天胡", en: "Stacked" }, outlook: { zh: "稳了", en: "Should win" } },
];

function bandFor(percent: number): Band {
  return BANDS.find((b) => percent < b.below) ?? BANDS[BANDS.length - 1];
}

/** Matchmaking verdict for a room score of -100..100 (0 is an even room). */
export function roomBand(score: number, lang: Lang): { side: EstimateSide; label: string } {
  const band = bandFor((score + 100) / 2);
  return { side: band.side, label: band.room[lang] };
}

/** Outlook phrase for a win chance of 0..1. */
export function outlookBand(probability: number, lang: Lang): { side: EstimateSide; label: string } {
  const band = bandFor(probability * 100);
  return { side: band.side, label: band.outlook[lang] };
}

/** "+3.5", "−83", "0": always signed, with a true minus and never a negative zero. */
export function formatSigned(value: number, digits = 0): string {
  const rounded = Number(value.toFixed(digits));
  if (rounded === 0) return (0).toFixed(digits);
  return `${rounded > 0 ? "+" : "−"}${Math.abs(rounded).toFixed(digits)}`;
}

/** Change of a win chance in percentage points: "+3.5%" in Chinese, "+3.5 pp" in English. */
export const formatSwing = (value: number, lang: Lang): string => `${formatSigned(value, 1)}${lang === "zh" ? "%" : " pp"}`;

/** Damage goal: "38.8万" in Chinese, "388k" in English. */
export function formatDamageGoal(value: number, lang: Lang): string {
  if (lang === "zh") {
    return value >= 10_000 ? `${Number((value / 10_000).toFixed(1))}万` : String(Math.round(value));
  }
  return value >= 1000 ? `${Math.round(value / 1000)}k` : String(Math.round(value));
}

/** The estimate if the server sent a usable one, else null (older server, other mode, thin roster). */
export function usableEstimate(estimate: WinEstimate | null | undefined): WinEstimate | null {
  if (!estimate || !Number.isFinite(estimate.win_probability) || !Number.isFinite(estimate.room_score)) return null;
  return estimate;
}

/** `note` says when the goal is above what strong players average, or above nearly every battle played. */
export function damageGoalText(estimate: WinEstimate, lang: Lang): { label: string; value: string; note?: string } {
  const zh = lang === "zh";
  const label =
    estimate.damage_target === 0.75
      ? zh ? "75% 胜率至少打" : "Damage for 75%"
      : estimate.damage_target === 0.5
        ? zh ? "五五开至少打" : "Damage for 50/50"
        : zh ? "伤害目标" : "Damage goal";
  if (estimate.damage_state === "favoured") return { label, value: zh ? "已占优" : "Already ahead" };
  if (estimate.damage_state === "unavailable" || typeof estimate.damage_goal !== "number") return { label, value: "-" };
  const value = formatDamageGoal(estimate.damage_goal, lang);
  if (estimate.damage_state === "stretch") return { label, value, note: zh ? "需超常发挥" : "Needs a standout game" };
  if (estimate.damage_state === "out_of_reach") return { label, value, note: zh ? "单人难救" : "Beyond solo carry" };
  return { label, value };
}
