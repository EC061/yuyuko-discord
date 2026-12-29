import type { Lang } from "../types";
import type { RecapLuck, RecapMode, RecapVerdict } from "../types/recap";
import { formatSigned } from "./winEstimate";

export type VerdictTone = "good" | "bad" | "neutral";

export const VERDICTS: Record<RecapVerdict, { zh: string; en: string; tone: VerdictTone; whyZh: string; whyEn: string }> = {
  miracle: { zh: "绝境翻盘", en: "Miracle", tone: "good", whyZh: "分房大劣，你打进队内前列并赢下", whyEn: "Won a clearly uphill room with a top finish" },
  comeback: { zh: "逆风翻盘", en: "Comeback", tone: "good", whyZh: "分房大劣仍然赢下", whyEn: "Won a clearly uphill room" },
  mvp: { zh: "带飞局", en: "MVP", tone: "good", whyZh: "获胜且队内第一", whyEn: "Won and finished first on the team" },
  feast: { zh: "吃肉局", en: "Feast", tone: "good", whyZh: "获胜且队内前列", whyEn: "Won with a top finish" },
  carried: { zh: "躺赢局", en: "Carried", tone: "neutral", whyZh: "获胜但队内靠后", whyEn: "Won with a low finish" },
  win: { zh: "顺利拿下", en: "Win", tone: "good", whyZh: "正常获胜", whyEn: "A regular win" },
  throw: { zh: "优势翻车", en: "Throw", tone: "bad", whyZh: "分房大优却输了", whyEn: "Lost a clearly favoured room" },
  valiant: { zh: "虽败犹荣", en: "Valiant", tone: "neutral", whyZh: "输了但队内前列", whyEn: "Lost with a top finish" },
  star_kept: { zh: "保星局", en: "Star kept", tone: "neutral", whyZh: "输了但裸经验队内第一，不掉星", whyEn: "Lost, but first on the team by base XP keeps the star" },
  doomed: { zh: "制裁局", en: "Doomed", tone: "neutral", whyZh: "分房大劣，输得不冤", whyEn: "Lost a clearly uphill room" },
  rough: { zh: "坐牢局", en: "Rough", tone: "bad", whyZh: "输了且队内靠后", whyEn: "Lost with a low finish" },
  loss: { zh: "失利", en: "Loss", tone: "neutral", whyZh: "正常落败", whyEn: "A regular loss" },
  draw: { zh: "平局", en: "Draw", tone: "neutral", whyZh: "没有分出胜负", whyEn: "No winner" },
};

/** Background strength (5..45%) of a matchmaking cell: the further from even, the stronger. */
export function roomTint(score: number): string {
  if (Math.abs(score) < 5) return "var(--bg-subtle)";
  const side = score > 0 ? "var(--friendly)" : "var(--enemy)";
  return `color-mix(in srgb, ${side} ${Math.round(5 + Math.min(100, Math.abs(score)) * 0.4)}%, var(--bg-surface))`;
}

/** One sentence: what the forecast predicted against what happened. */
export function luckSentence(luck: RecapLuck, lang: Lang, played = luck.battles): string {
  if (!luck.battles || luck.expected_wins === null) return "";
  const zh = lang === "zh";
  const parts: string[] = [];
  if (played > luck.battles) {
    parts.push(zh ? `${played} 局中 ${luck.battles} 局计入预判` : `${luck.battles} of ${played} battles compared with the forecast`);
  }
  if (luck.uphill) parts.push(zh ? `逆风 ${luck.uphill} 局赢 ${luck.uphill_wins ?? 0} 局` : `${luck.uphill} uphill, won ${luck.uphill_wins ?? 0}`);
  if (luck.favoured) {
    parts.push(zh ? `顺风 ${luck.favoured} 局输 ${luck.favoured_losses ?? 0} 局` : `${luck.favoured} favoured, lost ${luck.favoured_losses ?? 0}`);
  }
  const expected = luck.expected_wins.toFixed(1);
  parts.push(zh ? `赛前预判该赢 ${expected} 局，实际赢了 ${luck.wins} 局` : `the forecast said ${expected} wins, you got ${luck.wins}`);
  const text = parts.join(zh ? "；" : "; ");
  return zh ? `${text}。` : `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

export function sigmaText(sigma: number | null): string {
  return sigma === null ? "-" : `${formatSigned(sigma, 1)}σ`;
}

export function recapPath(days: number, mode: RecapMode, zone = Intl.DateTimeFormat().resolvedOptions().timeZone): string {
  return `/api/v1/radar/recap?days=${days}&mode=${mode}&tz=${encodeURIComponent(zone || "UTC")}`;
}
