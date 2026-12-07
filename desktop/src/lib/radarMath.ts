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

export function formatCompactBattles(battles: number | null): string {
  if (battles === null || !Number.isFinite(battles)) return "-";
  if (battles >= 10000) return `${(battles / 1000).toFixed(1)}k`;
  return String(Math.round(battles));
}

/**
 * Auto-scaling compact number for damage-like values: 950 → "950", 45_492 → "45.5k", 190_054 → "190k",
 * 1_408_000 → "1.41M", 12_300_000 → "12.3M".
 */
export function formatCompactNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "-";
  const sign = value < 0 ? "-" : "";
  const n = Math.abs(value);
  const fmt = (v: number, unit: string) => {
    const digits = v >= 100 ? 0 : v >= 10 ? 1 : 2;
    return `${sign}${Number(v.toFixed(digits))}${unit}`;
  };
  if (n >= 999_500) return fmt(n / 1_000_000, "M");
  if (n >= 1000) {
    const k = n / 1000;
    return k >= 99.95 ? `${sign}${Math.round(k)}k` : `${sign}${Number(k.toFixed(1))}k`;
  }
  return `${sign}${Math.round(n)}`;
}

export interface RosterMetrics {
  rowHeight: number;
  scale: number;
  nameFs: number;
  clanFs: number;
  shipFs: number;
  statFs: number;
  subStatFs: number;
  chipFs: number;
  chipH: number;
  headerFs: number;
  badgeW: number;
  badgeH: number;
  badgeScoreFs: number;
  badgeSubFs: number;
  acctW: number;
  dmgW: number;
  shipW: number;
  gapPx: number;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function round1(v: number): number {
  return Math.round(v * 10) / 10;
}

/**
 * Compute dynamic typography, badge, and column widths for the Live Radar team
 * roster cards so all `rowCount` players always fit in `containerHeight` with
 * zero vertical or horizontal scrolling at any window size.
 */
export function computeRosterMetrics(
  cardWidth: number,
  containerHeight: number,
  rowCount: number
): RosterMetrics {
  const safeRows = Math.max(1, rowCount);
  const safeW = cardWidth > 0 ? cardWidth : 420;
  const safeH = containerHeight > 0 ? containerHeight : 600;
  const rowHeight = safeH / safeRows;

  const vScale = clamp(rowHeight / 48, 0.58, 1.32);
  const hScale = clamp(safeW / 430, 0.72, 1.32);
  const scale = Math.min(vScale, hScale);

  const nameFs = round1(clamp(12.5 * scale, 9.5, 15.5));
  const clanFs = round1(clamp(11 * scale, 8.5, 13.5));
  const shipFs = round1(clamp(11 * scale, 8.5, 13.5));
  const statFs = round1(clamp(11.5 * scale, 9, 14));
  const subStatFs = round1(clamp(9.8 * scale, 8, 12));
  const chipFs = round1(clamp(9.5 * scale, 7.5, 11.5));
  const chipH = Math.round(clamp(15.5 * scale, 12, 19));
  const headerFs = round1(clamp(10.5 * hScale, 9.5, 12.5));

  const maxBadgeH = Math.max(20, Math.floor(rowHeight - 5));
  const badgeH = Math.round(clamp(Math.min(maxBadgeH, 40 * scale), 20, 48));
  const badgeW = Math.round(clamp(badgeH * 1.2, 32, 58));
  const badgeScoreFs = round1(clamp(badgeH * 0.39, 10.5, 18));
  const badgeSubFs = round1(clamp(badgeH * 0.22, 7, 10.5));

  const acctW = Math.round(Math.max(subStatFs * 7.0, statFs * 5.0));
  const shipW = Math.round(Math.max(subStatFs * 7.6, statFs * 5.0));
  const dmgW = Math.round(statFs * 4.2);
  const gapPx = Math.round(clamp(6 * hScale, 4, 8));

  return {
    rowHeight,
    scale,
    nameFs,
    clanFs,
    shipFs,
    statFs,
    subStatFs,
    chipFs,
    chipH,
    headerFs,
    badgeW,
    badgeH,
    badgeScoreFs,
    badgeSubFs,
    acctW,
    dmgW,
    shipW,
    gapPx,
  };
}

export function shipDisplayName(p: RadarPlayer, lang: Lang): string {
  if (p.ship_tier === 0) return lang === "zh" ? "未知舰艇" : "Unknown Ship";
  return lang === "zh" ? p.ship_name_zh || p.ship_name_en : p.ship_name_en || p.ship_name_zh;
}

/** Shared 8-tier WoWS visual palette (super_unicum -> bad), aligned with server `RATING_TIERS`/`PR_THRESHOLDS`. */
export const TIER_PALETTE: readonly string[] = [
  "#8b0dc5",
  "#b832e6",
  "#00a699",
  "#2b7a0b",
  "#42a800",
  "#d48b00",
  "#ea580c",
  "#dc2626",
];

/** Map a numeric value through descending cutoffs (length 7) onto `TIER_PALETTE`. */
export function tierColorForValue(value: number, cutoffs: readonly [number, number, number, number, number, number, number]): string {
  for (let i = 0; i < cutoffs.length; i++) {
    if (value >= cutoffs[i]) return TIER_PALETTE[i];
  }
  return TIER_PALETTE[7];
}

export function winRateColor(wr: number | null): string {
  if (wr === null || !Number.isFinite(wr)) return "#64748b";
  return tierColorForValue(wr, [65, 60, 56, 54, 52, 49, 47]);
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

/** Hidden / unresolvable players never show a pre-match prediction (it'd be a guess with nothing to compare). */
export function showsPrediction(p: Pick<RadarPlayer, "hidden_profile" | "post_status" | "predicted_rating">): boolean {
  if (p.hidden_profile) return false;
  if (p.post_status === "hidden" || p.post_status === "unresolved") return false;
  return p.predicted_rating !== null && p.predicted_rating !== undefined;
}

export type ShipStatState =
  | "hidden"
  | "bot"
  | "retrying"
  | "unavailable"
  | "loading"
  | "first_battle"
  | "ready";

/**
 * Classify how a player's Stage-2 ship/PR stats should render in Live Radar.
 *
 * Ensures "first_battle" ("首次 / New") is ONLY shown when `ship_battles === 0`
 * and stats actually loaded (`stats_status === "ok"` or absent from older servers),
 * never when Stage-2 is still loading or failed with a WG API 504.
 */
export function shipStatState(
  p: Pick<RadarPlayer, "hidden_profile" | "is_bot" | "ship_battles" | "stats_status">
): ShipStatState {
  if (p.hidden_profile) return "hidden";
  if (p.is_bot) return "bot";
  if (p.stats_status === "retrying") return "retrying";
  if (p.stats_status === "unavailable") return "unavailable";
  if (p.ship_battles === null || p.ship_battles === undefined) return "loading";
  if (p.ship_battles === 0 && (p.stats_status === "ok" || p.stats_status == null)) {
    return "first_battle";
  }
  return "ready";
}

/**
 * Average-damage colour: the player's average damage on a ship relative to that ship's expected
 * average damage (same baseline as PR), on the same red→purple scale as PR and win rate.
 * Returns null when the expected value is unknown (render uncoloured).
 */
export function damageRatioColor(avgDamage: number | null | undefined, expectedDamage: unknown): string | null {
  const exp = typeof expectedDamage === "number" && Number.isFinite(expectedDamage) && expectedDamage > 0 ? expectedDamage : null;
  if (exp === null || avgDamage === null || avgDamage === undefined || !Number.isFinite(avgDamage) || avgDamage <= 0) {
    return null;
  }
  const r = avgDamage / exp;
  return tierColorForValue(r, [2.0, 1.6, 1.35, 1.2, 1.08, 0.95, 0.8]);
}

/** WoWS Numbers PR colour scale (mirrors the server's `PR_THRESHOLDS`). */
export function prColor(pr: number | null | undefined): string {
  if (pr === null || pr === undefined || !Number.isFinite(pr) || pr <= 0) return "#64748b";
  return tierColorForValue(pr, [2450, 2100, 1750, 1550, 1350, 1100, 750]);
}

/** Calibrated PR -> 0-10 anchors mirroring the server's `rating.py:_PR_ANCHORS`. */
export const PR_ANCHORS: ReadonlyArray<readonly [number, number]> = [
  [0, 0.5],
  [400, 1.5],
  [750, 3.0],
  [1100, 5.0],
  [1350, 6.0],
  [1550, 7.0],
  [1750, 8.0],
  [2100, 9.0],
  [2450, 9.6],
  [3000, 10.0],
];

function interpAnchors(x: number, anchors: ReadonlyArray<readonly [number, number]>): number {
  if (x <= anchors[0][0]) return anchors[0][1];
  if (x >= anchors[anchors.length - 1][0]) return anchors[anchors.length - 1][1];
  for (let i = 0; i < anchors.length - 1; i++) {
    const [x0, y0] = anchors[i];
    const [x1, y1] = anchors[i + 1];
    if (x >= x0 && x <= x1) {
      return y0 + ((x - x0) / Math.max(1e-9, x1 - x0)) * (y1 - y0);
    }
  }
  return anchors[anchors.length - 1][1];
}

/** Normalize an untyped PR field: positive finite numbers rounded to int, else `null`. */
export function positivePrOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) && v > 0 ? Math.round(v) : null;
}

/** Normalize an untyped Impact PR field: non-negative finite numbers (including `0`) rounded to int, else `null`. */
export function nonNegativePrOrNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 ? Math.round(v) : null;
}

/**
 * Resolve 0-10 Impact Rating from explicit backend field or PR-only fallback (`PR_ANCHORS`,
 * matching server `pr_to_rating` for positive PR; returns `null` when PR <= 0 or missing).
 */
export function resolveImpactRating(explicitRating: unknown, primaryPr: unknown): number | null {
  if (typeof explicitRating === "number" && Number.isFinite(explicitRating)) {
    return Math.max(0, Math.min(10, explicitRating));
  }
  if (typeof primaryPr === "number" && Number.isFinite(primaryPr) && primaryPr > 0) {
    return Math.round(interpAnchors(primaryPr, PR_ANCHORS) * 100) / 100;
  }
  return null;
}

/**
 * 0-10 Rating tier colour (mirrors server `RATING_TIERS`).
 * Only honors `explicitColor` when `explicitIsAuthoritative` is true (i.e. backend provided a finite rating),
 * so a server `#64748b` placeholder for a missing rating never paints a fallback rating grey.
 */
export function ratingTierColor(
  score: number | null | undefined,
  explicitColor?: string | null,
  explicitIsAuthoritative = false
): string {
  if (explicitIsAuthoritative && explicitColor) return explicitColor;
  if (score === null || score === undefined || !Number.isFinite(score)) return "#64748b";
  return tierColorForValue(score, [9.5, 8.5, 7.5, 6.5, 5.5, 4.5, 3.0]);
}
