/**
 * Types for the static post-game comment bank. Copy lives in the sibling files; `index.ts` assembles them.
 *
 * `postgameComments.ts` composes a review from: opener (outcome × bucket) → tag line → ship-class line / closer.
 * Placeholders allowed in any line: {ship} ship name, {dmg} damage ("86.2k"), {frags} kills, {spot} spotting
 * damage ("42k"), {bxp} raw Base XP ("2410"). Nothing else.
 */

export interface Line {
  zh: string;
  en: string;
}

export type Outcome = "win" | "loss" | "other";
/** carry ≥ 7.5 · good ≥ 6 · average ≥ 4.5 · poor ≥ 3 · bad < 3 (actual 0–10 rating). */
export type Bucket = "carry" | "good" | "average" | "poor" | "bad";
export type Tone = "positive" | "negative";
export type ShipClass = "Destroyer" | "Cruiser" | "Battleship" | "AirCarrier" | "Submarine";

export type TagId =
  | "mvp"
  | "svp"
  | "damage_king"
  | "scout_pro"
  | "reaper"
  | "tank"
  | "sky_shield"
  | "dark_horse"
  | "overperformer"
  | "all_rounder"
  | "survivor"
  | "upset"
  | "underperformer"
  | "passenger"
  | "sacrifice"
  | "citadel_king"
  | "arsonist"
  | "flood_lord"
  | "torpedo_ace"
  | "sharpshooter"
  | "brawler"
  | "cap_king"
  | "iron_wall"
  | "speedrun"
  | "pacifist"
  | "xp_ace"
  | "unsung_carry"
  | "zone_warden"
  | "high_value_hunter";

export const MIN_VARIANTS = 100;
