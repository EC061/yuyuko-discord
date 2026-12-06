import type { RadarPlayer } from "../../types";

/**
 * Colour for a stat compared with its average, on the same scale as `prColor` (PR ≈ 1000 at average),
 * so "red → orange → amber → green → teal → purple" reads the same everywhere in the app.
 * Returns `undefined` (default text colour) when there is no usable baseline.
 */
export function statRatioColor(actual: number | null | undefined, baseline: number | null | undefined): string | undefined {
  if (actual === null || actual === undefined || !Number.isFinite(actual)) return undefined;
  if (baseline === null || baseline === undefined || !Number.isFinite(baseline) || baseline <= 0) return undefined;
  const r = actual / baseline;
  if (r >= 2.1) return "#8b0dc5";
  if (r >= 1.75) return "#b832e6";
  if (r >= 1.45) return "#00a699";
  if (r >= 1.2) return "#2b7a0b";
  if (r >= 1.0) return "#42a800";
  if (r >= 0.85) return "#d48b00";
  if (r >= 0.6) return "#ea580c";
  return "#dc2626";
}

export interface StatBaselines {
  damage: number | null;
  frags: number | null;
  spotting: number | null;
  potential: number | null;
  /**
   * Single-ship expected scoreboard Base XP for this battle's outcome (`expected_raw_xp * tf`,
   * scaled by 1.5× on a win). Strictly single-ship aggregated stats (never ship-type/class);
   * `null` when no single-ship XP baseline is available yet.
   */
  baseXp: number | null;
}

/**
 * Kills on the rating's log scale (`log1p(kills / expected) / ln 2`, 1.0 = average), so each extra kill
 * does not jump two colour bands. Zero kills returns `null`: an ordinary 0-kill game is not painted red.
 */
export function killsRatio(frags: number | null | undefined, expected: number | null): number | null {
  if (frags === null || frags === undefined || !Number.isFinite(frags) || frags <= 0 || expected === null) return null;
  return Math.log1p(frags / expected) / Math.LN2;
}

/** Tooltip like "平均 61.4k · 1.32×" / "Avg 61.4k · 1.32×". */
export function avgTooltip(avgLabel: string | null, ratio: number | null): string | undefined {
  if (avgLabel === null) return undefined;
  return ratio !== null && Number.isFinite(ratio) ? `${avgLabel} · ${ratio.toFixed(2)}×` : avgLabel;
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/**
 * Per-battle single-ship averages this player's stats are judged against, taken from the v2 rating
 * breakdown: ship expected damage / kills, utility baselines, and single-ship expected Base XP
 * (all scaled by the short-game time factor). Missing on older stored matches → `null`.
 */
export function statBaselines(p: RadarPlayer): StatBaselines {
  const bd = p.actual_breakdown ?? null;
  const tf = num(bd?.time_factor) ?? 1;
  const scaled = (v: unknown) => {
    const n = num(v);
    return n !== null && n > 0 ? n * tf : null;
  };
  const frags = num(bd?.expected_frags);
  const rawXpExpected = scaled(bd?.expected_raw_xp);
  let baseXp: number | null = null;
  if (rawXpExpected !== null) {
    let winMult = 1.0;
    if (p.actual_win === true) {
      winMult = 1.5;
    } else if (p.actual_win === null || p.actual_win === undefined) {
      const actualBase = num(p.actual_base_xp) ?? num(bd?.base_xp);
      const actualRaw = num(p.actual_raw_xp) ?? num(bd?.raw_xp);
      if (actualBase !== null && actualRaw !== null && actualRaw > 0 && actualBase / actualRaw > 1.25) {
        winMult = 1.5;
      }
    }
    baseXp = rawXpExpected * winMult;
  }
  return {
    damage: scaled(bd?.expected_damage),
    // Same floor the rating uses, so a low-kill ship class is not judged against ~0 expected kills.
    frags: frags !== null ? Math.max(0.15, frags) : null,
    spotting: scaled(bd?.expected_spotting),
    potential: scaled(bd?.expected_potential),
    baseXp,
  };
}
