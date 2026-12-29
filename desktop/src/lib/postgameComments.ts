import type { Lang, RadarPlayer } from "../types";
import {
  CLOSERS,
  HIDDEN_LINES,
  OPENERS,
  PENDING_LINES,
  SHIP_LINES,
  TAG_LINES,
  type Bucket,
  type Line,
  type Outcome,
  type ShipClass,
  type TagId,
  type Tone,
} from "./commentBank";
import type { PlayerTag } from "./postgameTags";
import { formatCompactNumber, shipDisplayName } from "./radarMath";

const PROTECTED_CARRY_TAGS = new Set<TagId>([
  "mvp",
  "svp",
  "xp_ace",
  "unsung_carry",
  "scout_pro",
  "cap_king",
  "zone_warden",
  "high_value_hunter",
]);

export interface PlayerComment {
  text: string;
  tone: Tone | "neutral";
}

/** FNV-1a — stable, cheap string hash for deterministic variant picking. */
function hash(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** Lines about 12v12, random battles, divisions or "as good as ranked", which make no sense after a ranked battle. */
export const NOT_RANKED =
  /\d ?v ?\d{2}|1[12]-player|十一|十二|十三|二十四|随机战|野队|单野|车队|组队|组排|排位|eleven|twelve|thirteen|twenty-four|random|ranked|\bdiv(mates?)?\b|division/i;

function pick(lines: Line[] | undefined, seed: string, lang: Lang): string | null {
  if (!lines || lines.length === 0) return null;
  const line = lines[hash(seed) % lines.length];
  return lang === "zh" ? line.zh : line.en;
}

export function ratingBucket(rating: number): Bucket {
  if (rating >= 7.5) return "carry";
  if (rating >= 6) return "good";
  if (rating >= 4.5) return "average";
  if (rating >= 3) return "poor";
  return "bad";
}

function fill(text: string, p: RadarPlayer, lang: Lang): string {
  const bxpVal = p.actual_base_xp ?? (p.post_source === "replay" ? p.actual_xp : null) ?? 0;
  return text
    .split("{ship}")
    .join(shipDisplayName(p, lang))
    .split("{dmg}")
    .join(formatCompactNumber(p.actual_damage ?? 0))
    .split("{frags}")
    .join(String(p.actual_frags ?? 0))
    .split("{spot}")
    .join(formatCompactNumber(p.actual_spotting ?? 0))
    .split("{bxp}")
    .join(String(Math.round(Number(bxpVal) || 0)));
}

const SHIP_CLASSES = new Set<string>(["Destroyer", "Cruiser", "Battleship", "AirCarrier", "Submarine"]);

/**
 * Compose a short, playful match review from the static comment bank:
 * opener (outcome × rating bucket) → highlight tag line → ship-class line → closer.
 * Picks are seeded by match id + player so a given battle always reads the same.
 */
export function composeComment(
  p: RadarPlayer,
  tags: PlayerTag[],
  outcome: string,
  matchId: string,
  lang: Lang,
  ranked = false
): PlayerComment {
  // Random battles keep the full lists: picks go by position, so any change would reword old reviews.
  const fits = (lines: Line[] | undefined) =>
    ranked ? lines?.filter((l) => !NOT_RANKED.test(l.zh) && !NOT_RANKED.test(l.en)) : lines;
  const seed = `${matchId}:${p.nickname}`;
  const zh = lang === "zh";

  if ((p.hidden_profile && p.post_status !== "exact") || p.post_status === "hidden") {
    return { text: pick(HIDDEN_LINES, seed, lang) ?? (zh ? "战绩已隐藏，深藏功与名。" : "Profile hidden — a mystery at sea."), tone: "neutral" };
  }
  if (p.post_status !== "exact" || p.actual_rating === null) {
    return { text: pick(PENDING_LINES, seed, lang) ?? (zh ? "战后数据结算中，稍后再来看评价。" : "Results still syncing — check back soon."), tone: "neutral" };
  }

  const rating = p.actual_rating;
  const bucket = ratingBucket(rating);
  const out: Outcome = outcome === "win" || outcome === "loss" ? outcome : "other";

  const posTag = tags.find((t) => t.tone === "positive");
  const negTag = tags.find((t) => t.tone === "negative");
  // Lead with whichever side defines this game; good games still get a light jab if they earned one.
  const goodGame = bucket === "carry" || bucket === "good" || (bucket === "average" && !negTag);
  const highlight = goodGame ? (posTag ?? negTag) : (negTag ?? posTag);
  const tone: Tone = goodGame ? "positive" : "negative";

  // Ship-class line uses the *opposite* tone of the highlight when available, EXCEPT high-impact carries
  // (`rating >= 7.5` or protected carry/utility badges) never randomly flip `shipTone` to negative unless
  // the player genuinely earned a negative tag!
  const protectedHighCarry = rating >= 7.5 || tags.some((t) => PROTECTED_CARRY_TAGS.has(t.id));
  const shipTone: Tone =
    goodGame && negTag
      ? "negative"
      : !goodGame && posTag
        ? "positive"
        : protectedHighCarry
          ? "positive"
          : hash(`${seed}:mix`) % 3 === 0
            ? tone === "positive"
              ? "negative"
              : "positive"
            : tone;
  const shipClass = SHIP_CLASSES.has(p.ship_type) ? (p.ship_type as ShipClass) : null;

  const opener = pick(fits(OPENERS[out]?.[bucket]), `${seed}:o`, lang);
  const tagLine = highlight ? pick(fits(TAG_LINES[highlight.id]), `${seed}:t`, lang) : null;
  const shipLine = shipClass ? pick(fits(SHIP_LINES[shipClass]?.[shipTone]), `${seed}:s`, lang) : null;
  const closer = pick(fits(CLOSERS[tone]), `${seed}:c`, lang);
  // Keep it to ~3 sentences: with a tag line, follow up with either the class line or the closer.
  const tail = tagLine ? [hash(`${seed}:tail`) % 2 === 0 ? (shipLine ?? closer) : (closer ?? shipLine)] : [shipLine, closer];
  const parts = [opener, tagLine, ...tail].filter((s): s is string => !!s);

  const sep = zh ? "" : " ";
  return { text: fill(parts.join(sep), p, lang), tone };
}
