import type { Lang, RadarPlayer } from "../types";

export const SHIP_CLASS_ORDER: Record<string, number> = {
  AirCarrier: 0,
  Battleship: 1,
  Cruiser: 2,
  Destroyer: 3,
  Submarine: 4,
};

const ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "★"];

export function formatTier(tier: number): string {
  if (tier >= 1 && tier <= 11) return ROMAN[tier];
  return "??";
}

export function shipDisplayName(p: RadarPlayer, lang: Lang): string {
  if (p.ship_tier === 0) return lang === "zh" ? "未知舰艇" : "Unknown Ship";
  return lang === "zh" ? p.ship_name_zh || p.ship_name_en : p.ship_name_en || p.ship_name_zh;
}

export function winRateColor(wr: number | null): string {
  if (wr === null) return "#64748b";
  if (wr >= 65) return "#8b0dc5";
  if (wr >= 60) return "#b832e6";
  if (wr >= 56) return "#00a699";
  if (wr >= 54) return "#2b7a0b";
  if (wr >= 52) return "#42a800";
  if (wr >= 49) return "#d48b00";
  if (wr >= 47) return "#ea580c";
  return "#dc2626";
}

export type RadarSortMode = "class_tier_wr" | "class_tier_rating" | "rating_desc" | "wr_desc";

export function sortTeamPlayers(players: RadarPlayer[], mode: RadarSortMode): RadarPlayer[] {
  return [...players].sort((a, b) => {
    if (mode === "rating_desc") {
      return (b.predicted_rating ?? -1) - (a.predicted_rating ?? -1);
    }
    if (mode === "wr_desc") {
      return (b.weighted_wr ?? -1) - (a.weighted_wr ?? -1);
    }
    const ca = SHIP_CLASS_ORDER[a.ship_type] ?? 9;
    const cb = SHIP_CLASS_ORDER[b.ship_type] ?? 9;
    if (ca !== cb) return ca - cb;
    if (a.ship_tier !== b.ship_tier) return b.ship_tier - a.ship_tier;
    if (mode === "class_tier_rating") {
      return (b.predicted_rating ?? -1) - (a.predicted_rating ?? -1);
    }
    return (b.weighted_wr ?? -1) - (a.weighted_wr ?? -1);
  });
}

/** Build overlaid sorted line chart data (observed players only; hidden profiles excluded). */
export function buildSortedComparisonSeries(
  players: RadarPlayer[],
  metric: "wr" | "rating"
): Array<{ index: number; friendly: number | null; enemy: number | null }> {
  const extract = (team: "friendly" | "enemy") =>
    players
      .filter((p) => p.team === team && !p.hidden_profile)
      .map((p) => (metric === "wr" ? p.weighted_wr : p.predicted_rating))
      .filter((v): v is number => v !== null && Number.isFinite(v))
      .sort((a, b) => a - b);

  const f = extract("friendly");
  const e = extract("enemy");
  const n = Math.max(f.length, e.length);
  const out: Array<{ index: number; friendly: number | null; enemy: number | null }> = [];
  for (let i = 0; i < n; i++) {
    out.push({
      index: i + 1,
      friendly: i < f.length ? Number(f[i].toFixed(2)) : null,
      enemy: i < e.length ? Number(e[i].toFixed(2)) : null,
    });
  }
  return out;
}

/** Smooth Gaussian KDE curve over observed player values (excludes hidden profiles). */
export function buildKdeSeries(
  players: RadarPlayer[],
  metric: "wr" | "rating"
): Array<{ x: number; friendly: number; enemy: number }> {
  const extract = (team: "friendly" | "enemy") =>
    players
      .filter((p) => p.team === team && !p.hidden_profile)
      .map((p) => (metric === "wr" ? p.weighted_wr : p.predicted_rating))
      .filter((v): v is number => v !== null && Number.isFinite(v));

  const fVals = extract("friendly");
  const eVals = extract("enemy");
  const minX = metric === "wr" ? 38 : 1;
  const maxX = metric === "wr" ? 64 : 10;
  const bw = metric === "wr" ? 3.2 : 1.05;
  const steps = 28;

  const density = (xs: number[], x: number) => {
    if (xs.length === 0) return 0;
    let s = 0;
    for (const v of xs) {
      const z = (x - v) / bw;
      s += Math.exp(-0.5 * z * z);
    }
    return Number((s / (xs.length * bw * Math.sqrt(2 * Math.PI))).toFixed(4));
  };

  const pts: Array<{ x: number; friendly: number; enemy: number }> = [];
  for (let i = 0; i <= steps; i++) {
    const x = Number((minX + ((maxX - minX) * i) / steps).toFixed(1));
    pts.push({
      x,
      friendly: density(fVals, x),
      enemy: density(eVals, x),
    });
  }
  return pts;
}
