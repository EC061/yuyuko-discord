/** Human labels & formatting for replay economics breakdown rows (silver / ship XP / free XP). */

const EXACT: Record<string, { zh: string; en: string }> = {
  FIRST_WIN: { zh: "首胜", en: "First victory" },
  CLAN_SUPPLY_BONUS: { zh: "军团奖励", en: "Clan bonus" },
  IDS_CLAN_SUPPLY_REPAIR_DISCOUNT: { zh: "军团维修折扣", en: "Clan repair discount" },
  IDS_SSE_REPAIR_DISCOUNT: { zh: "活动维修折扣", en: "Event repair discount" },
};

// Checked in order: the first matching keyword wins.
const KEYWORDS: Array<{ test: RegExp; zh: string; en: string }> = [
  { test: /PREMIUM|PREM_/, zh: "高级账号", en: "Premium" },
  { test: /CAMO|CAMOUFLAGE/, zh: "迷彩", en: "Camouflage" },
  { test: /SIGNAL|FLAG/, zh: "信号旗", en: "Signals" },
  { test: /BOOST/, zh: "加成道具", en: "Booster" },
  { test: /CLAN/, zh: "军团加成", en: "Clan bonus" },
  { test: /SSE|EVENT|CAMPAIGN/, zh: "活动加成", en: "Event bonus" },
];

/** "SOME_SOURCE_ID" → "Some source id" (also strips a leading IDS_). */
export function humanizeSourceId(id: string): string {
  const cleaned = id.replace(/^IDS_/, "").replace(/_/g, " ").trim().toLowerCase();
  if (!cleaned) return "?";
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export type SourceNames = Record<string, { en: string; zh: string }> | null | undefined;

export function earningsSourceLabel(id: string, zh: boolean, names?: SourceNames): string {
  const named = names?.[id];
  if (named) return (zh ? named.zh : named.en) || named.en || named.zh;
  if (/^ITEM:\d+$/.test(id || "")) return zh ? "加成道具" : "Bonus item";
  if ((id || "").toUpperCase() === "OTHER") return zh ? "其他加成" : "Other bonus";
  const key = (id || "").toUpperCase();
  const exact = EXACT[key];
  if (exact) return zh ? exact.zh : exact.en;
  for (const k of KEYWORDS) {
    if (k.test.test(key)) return `${zh ? k.zh : k.en} · ${humanizeSourceId(key)}`;
  }
  return humanizeSourceId(key);
}

/** 0.5 → "+50%", -0.1 → "−10%", 0.033 → "+3.3%". */
export function formatFactorPct(factor: number): string {
  const pct = Math.round(factor * 1000) / 10;
  const sign = pct > 0 ? "+" : pct < 0 ? "−" : "";
  return `${sign}${Math.abs(pct).toLocaleString()}%`;
}

/** Signed, full-digit amount: 1234 → "+1,234", -54000 → "−54,000", 0 → "0". */
export function formatSignedAmount(n: number): string {
  if (!Number.isFinite(n) || n === 0) return "0";
  return `${n > 0 ? "+" : "−"}${Math.abs(Math.round(n)).toLocaleString()}`;
}
