import type { Lang, LiveMatch, RadarPlayer } from "../types";

const RANDOM = new Set(["pvp", "random", "pvp_solo", "pvp_div2", "pvp_div3"]);
const RANKED = new Set(["ranked", "rank", "rank_solo", "ranked_solo"]);

const LABELS: Record<string, { zh: string; en: string }> = {
  random: { zh: "随机战", en: "Random" },
  ranked: { zh: "排位战", en: "Ranked" },
  cooperative: { zh: "人机", en: "Co-op" },
  coop: { zh: "人机", en: "Co-op" },
  clan: { zh: "军团战", en: "Clan Battle" },
  brawl: { zh: "乱斗", en: "Brawl" },
  event: { zh: "活动", en: "Event" },
  // The game's group for Operations; the server only files it with co-op to look up statistics.
  pve: { zh: "行动", en: "Operation" },
};

const normalized = (group: string | null | undefined) => (group ?? "").trim().toLowerCase();

export const isRanked = (group: string | null | undefined): boolean => RANKED.has(normalized(group));

/** Battle type for people; the game's own name when it is a new one. */
export function modeLabel(group: string | null | undefined, lang: Lang): string {
  const key = normalized(group);
  const mode = RANKED.has(key) ? "ranked" : RANDOM.has(key) ? "random" : key;
  return LABELS[mode]?.[lang] ?? (group || "-");
}

/**
 * Lost a ranked battle but finished alone at the top of the team by base XP, which keeps the star: the rule of
 * every league in the 2026 seasons. Needs the replay, the only source of base XP.
 */
export function keptStar(match: Pick<LiveMatch, "match_group" | "outcome" | "players">, self: RadarPlayer | null | undefined): boolean {
  if (!self || !isRanked(match.match_group) || match.outcome !== "loss") return false;
  const xp = self.actual_base_xp;
  const mates = match.players.filter((p) => p.team === self.team && p !== self && !p.is_self);
  return (
    typeof xp === "number" &&
    self.post_status === "exact" &&
    mates.length > 0 &&
    mates.every((p) => p.post_status === "exact" && typeof p.actual_base_xp === "number" && p.actual_base_xp < xp)
  );
}
