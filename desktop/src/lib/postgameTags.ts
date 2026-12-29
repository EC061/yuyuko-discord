import type { RadarPlayer } from "../types";
import type { TagId } from "./commentBank";

export type { TagId };

export interface PlayerTag {
  id: TagId;
  tone: "positive" | "negative";
  /** Higher = more notable; used for ordering and to pick the comment's highlight clause. */
  weight: number;
}

export interface TagMeta {
  zh: string;
  en: string;
  /** Short explanation for the tooltip. */
  descZh: string;
  descEn: string;
  /** CSS colour (theme var or hex) for the pill. */
  color: string;
  emoji: string;
}

export const TAG_META: Record<TagId, TagMeta> = {
  mvp: { zh: "MVP", en: "MVP", descZh: "胜方全场评分最高", descEn: "Top rating on the winning side", color: "#f59e0b", emoji: "👑" },
  svp: { zh: "SVP", en: "SVP", descZh: "败方全场评分最高，虽败犹荣", descEn: "Top rating on the losing side", color: "#a855f7", emoji: "🥈" },
  damage_king: { zh: "输出王", en: "DMG King", descZh: "全场伤害最高", descEn: "Most damage in the match", color: "#ef4444", emoji: "💥" },
  scout_pro: { zh: "侦察大师", en: "Scout Pro", descZh: "全场点亮伤害最高", descEn: "Most spotting damage in the match", color: "#06b6d4", emoji: "🔭" },
  reaper: { zh: "收割者", en: "Reaper", descZh: "全场击杀最多", descEn: "Most kills in the match", color: "#dc2626", emoji: "💀" },
  tank: { zh: "抗压王", en: "Tank", descZh: "全场潜在伤害（吸收火力）最高", descEn: "Absorbed the most potential damage", color: "#64748b", emoji: "🛡️" },
  sky_shield: { zh: "防空大师", en: "Sky Shield", descZh: "击落大量飞机", descEn: "Shot down a lot of planes", color: "#0ea5e9", emoji: "✈️" },
  dark_horse: { zh: "黑马", en: "Dark Horse", descZh: "赛前不被看好，实际表现出色", descEn: "Low prediction, great result", color: "#10b981", emoji: "🐎" },
  overperformer: { zh: "超常发挥", en: "Clutch", descZh: "实际评分大幅高于预测", descEn: "Well above prediction", color: "#22c55e", emoji: "📈" },
  all_rounder: { zh: "六边形", en: "All-Rounder", descZh: "伤害、点亮、击杀都在队内前列", descEn: "Top damage, spotting and kills on the team", color: "#8b5cf6", emoji: "⬡" },
  survivor: { zh: "不沉之舰", en: "Survivor", descZh: "存活到最后且表现不俗", descEn: "Survived with a solid game", color: "#14b8a6", emoji: "⚓" },
  upset: { zh: "翻车", en: "Upset", descZh: "赛前被看好，实际表现很差", descEn: "High prediction, poor result", color: "#f97316", emoji: "🚑" },
  underperformer: { zh: "失常", en: "Off Day", descZh: "实际评分大幅低于预测", descEn: "Well below prediction", color: "#f43f5e", emoji: "📉" },
  passenger: { zh: "打酱油", en: "Passenger", descZh: "伤害极低且无击杀", descEn: "Very low damage and no kills", color: "#a16207", emoji: "🧂" },
  sacrifice: { zh: "白给", en: "Donated", descZh: "阵亡且几乎没有产出", descEn: "Sunk with little impact", color: "#78716c", emoji: "🎁" },
  citadel_king: { zh: "一发入魂", en: "Citadel King", descZh: "全场击穿核心区最多", descEn: "Most citadel hits in the match", color: "#b91c1c", emoji: "🎯" },
  arsonist: { zh: "火神", en: "Arsonist", descZh: "全场点燃次数最多", descEn: "Set the most fires in the match", color: "#ea580c", emoji: "🔥" },
  flood_lord: { zh: "水漫金山", en: "Flood Lord", descZh: "全场造成进水最多", descEn: "Caused the most floods in the match", color: "#2563eb", emoji: "🌊" },
  torpedo_ace: { zh: "雷神", en: "Torpedo Ace", descZh: "全场鱼雷伤害最高", descEn: "Most torpedo damage in the match", color: "#0891b2", emoji: "🐟" },
  sharpshooter: { zh: "神枪手", en: "Sharpshooter", descZh: "主炮命中率全场最高", descEn: "Best main-battery accuracy in the match", color: "#0d9488", emoji: "🎳" },
  brawler: { zh: "副炮狂魔", en: "Brawler", descZh: "全场副炮伤害最高", descEn: "Most secondary damage in the match", color: "#9333ea", emoji: "🔫" },
  cap_king: { zh: "占点王", en: "Cap King", descZh: "全场占点 / 协助占点最多", descEn: "Most captures and capture assists", color: "#16a34a", emoji: "🏁" },
  iron_wall: { zh: "铁壁", en: "Iron Wall", descZh: "全场承受伤害最多且存活", descEn: "Took the most damage and survived", color: "#475569", emoji: "🧱" },
  speedrun: { zh: "秒沉", en: "Speedrun", descZh: "开局 3 分钟内被击沉", descEn: "Sunk within the first 3 minutes", color: "#be123c", emoji: "🧨" },
  pacifist: { zh: "零输出", en: "Pacifist", descZh: "整局没有造成任何伤害", descEn: "Dealt no damage all battle", color: "#57534e", emoji: "🕊️" },
  xp_ace: { zh: "经验榜首", en: "XP Ace", descZh: "全场裸经验排名第一", descEn: "Highest raw Base XP in the match", color: "#d97706", emoji: "🏅" },
  unsung_carry: { zh: "隐形大腿", en: "Unsung Carry", descZh: "纸面总伤不高，但靠视野、占防或关键裸经验Carry全队", descEn: "Modest raw damage, massive team impact via XP, spotting or caps", color: "#0d9488", emoji: "🥷" },
  zone_warden: { zh: "控场核心", en: "Zone Warden", descZh: "占点推进与基地防御综合贡献领跑全场", descEn: "Dominated capture zones and base defense", color: "#059669", emoji: "🧭" },
  high_value_hunter: { zh: "猎杀精锐", en: "VIP Hunter", descZh: "专啃高价值关键目标，单局裸经验与贡献PR大幅高于纸面总伤", descEn: "High-value target elimination driving elite Base XP & Impact PR", color: "#e11d48", emoji: "🦅" },
};

const PLANE_THRESHOLD = 12;
const MIN_ACCURACY_SHOTS = 40;
const SPEEDRUN_SECONDS = 180;

const ribbon = (p: RadarPlayer, ...names: string[]) =>
  names.reduce((sum, n) => sum + (p.actual_ribbons?.[n] ?? 0), 0);
const dmgOf = (p: RadarPlayer, cat: string) => p.actual_damage_breakdown?.[cat] ?? 0;

function playerBaseXp(p: RadarPlayer): number | null {
  if (typeof p.actual_base_xp === "number" && Number.isFinite(p.actual_base_xp) && p.actual_base_xp > 0) {
    return p.actual_base_xp;
  }
  const bdBxp = p.actual_breakdown?.base_xp;
  if (typeof bdBxp === "number" && Number.isFinite(bdBxp) && bdBxp > 0) {
    return bdBxp;
  }
  if (p.post_source === "replay" && typeof p.actual_xp === "number" && Number.isFinite(p.actual_xp) && p.actual_xp > 0) {
    return p.actual_xp;
  }
  return null;
}

function objectiveScore(p: RadarPlayer): number {
  const capPts = p.actual_capture_points ?? 0;
  const defPts = p.actual_dropped_capture_points ?? 0;
  if (capPts > 0 || defPts > 0) {
    return capPts / 60 + defPts / 40;
  }
  const capRibs = ribbon(p, "base_capture") + ribbon(p, "base_capture_assist") * 0.6;
  const defRibs = ribbon(p, "base_defense") * 0.35;
  return capRibs + defRibs;
}

function isExact(p: RadarPlayer): boolean {
  return p.post_status === "exact" && p.actual_rating !== null && !p.is_bot;
}

function median(values: number[]): number {
  if (values.length === 0) return 0;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

const keyOf = (p: RadarPlayer) => `${p.team}:${p.nickname}`;

/** Leader of `rows` by `metric` (ties broken by rating). Returns null if no positive value. */
function leader(rows: RadarPlayer[], metric: (p: RadarPlayer) => number | null, min = 1): RadarPlayer | null {
  let best: RadarPlayer | null = null;
  let bestV = -Infinity;
  for (const p of rows) {
    const v = metric(p);
    if (v === null || v < min) continue;
    if (v > bestV || (v === bestV && (p.actual_rating ?? 0) > (best?.actual_rating ?? 0))) {
      best = p;
      bestV = v;
    }
  }
  return best;
}

/**
 * Derive fun, community-style badges for every player in a match, using only exact (single-battle)
 * post-game data. Diluted/hidden/pending players get no performance badges.
 */
export function computeMatchTags(players: RadarPlayer[], outcome: string): Map<string, PlayerTag[]> {
  const out = new Map<string, PlayerTag[]>();
  const add = (p: RadarPlayer | null, id: TagId, weight: number) => {
    if (!p) return;
    const list = out.get(keyOf(p)) ?? [];
    if (!list.some((t) => t.id === id)) {
      list.push({ id, weight, tone: NEGATIVE.has(id) ? "negative" : "positive" });
      out.set(keyOf(p), list);
    }
  };

  const exact = players.filter(isExact);
  if (exact.length === 0) return out;

  // MVP / SVP
  const friendlyRows = exact.filter((p) => p.team === "friendly");
  const enemyRows = exact.filter((p) => p.team === "enemy");
  const bestOf = (rows: RadarPlayer[]) => leader(rows, (p) => p.actual_rating, -Infinity);
  if (outcome === "win" || outcome === "loss") {
    const winners = outcome === "win" ? friendlyRows : enemyRows;
    const losers = outcome === "win" ? enemyRows : friendlyRows;
    add(bestOf(winners), "mvp", 100);
    add(bestOf(losers), "svp", 90);
  } else {
    add(bestOf(friendlyRows), "mvp", 100);
  }

  // Match-wide leaders
  add(leader(exact, (p) => p.actual_damage), "damage_king", 80);
  add(leader(exact, (p) => p.actual_spotting, 5000), "scout_pro", 75);
  add(leader(exact, (p) => p.actual_frags, 2), "reaper", 78);
  add(leader(exact, (p) => p.actual_potential, 100000), "tank", 60);
  for (const p of exact) {
    if ((p.actual_planes ?? 0) >= PLANE_THRESHOLD) add(p, "sky_shield", 55 + Math.min(10, (p.actual_planes ?? 0) - PLANE_THRESHOLD));
  }

  // Replay-only badges (need ribbons / damage split / time alive).
  const replay = exact.filter((p) => p.post_source === "replay");
  if (replay.length > 0) {
    add(leader(replay, (p) => ribbon(p, "citadel"), 2), "citadel_king", 74);
    add(leader(replay, (p) => ribbon(p, "burn"), 3), "arsonist", 64);
    add(leader(replay, (p) => ribbon(p, "flood"), 2), "flood_lord", 64);
    add(leader(replay, (p) => dmgOf(p, "torpedo"), 15000), "torpedo_ace", 66);
    add(leader(replay, (p) => dmgOf(p, "secondary"), 10000), "brawler", 62);
    add(
      leader(
        replay.filter((p) => (p.actual_shots_main ?? 0) >= MIN_ACCURACY_SHOTS),
        (p) => Math.round(((p.actual_hits_main ?? 0) / (p.actual_shots_main || 1)) * 1000),
        1
      ),
      "sharpshooter",
      61
    );
    add(leader(replay, (p) => ribbon(p, "base_capture", "base_capture_assist"), 2), "cap_king", 63);
    add(leader(replay, (p) => objectiveScore(p), 1.35), "zone_warden", 71);
    add(leader(replay.filter((p) => p.actual_survived), (p) => p.actual_damage_received ?? 0, 30000), "iron_wall", 57);
    const duration = Math.max(...replay.map((p) => p.actual_life_time_sec ?? 0));
    for (const p of replay) {
      const alive = p.actual_life_time_sec ?? 0;
      if (p.actual_survived === false && alive > 0 && alive < SPEEDRUN_SECONDS && duration > SPEEDRUN_SECONDS * 2) {
        add(p, "speedrun", 66);
      }
      if ((p.actual_damage ?? 0) === 0) add(p, "pacifist", 62);
    }
  }

  // XP Ace across players with verified win-normalized raw XP (fallback Base XP on legacy replays)
  const rawOrBxp = (p: RadarPlayer): number | null => {
    if (typeof p.actual_raw_xp === "number" && p.actual_raw_xp > 0) return p.actual_raw_xp;
    return playerBaseXp(p);
  };
  const bxpRows = exact.filter((p) => rawOrBxp(p) !== null);
  if (bxpRows.length > 0) {
    add(leader(bxpRows, rawOrBxp, 400), "xp_ace", 84);
  }
  // Also allow Zone Warden if non-replay v2 rows carry explicit capture/defense points
  if (replay.length === 0) {
    add(leader(exact, (p) => objectiveScore(p), 1.35), "zone_warden", 71);
  }

  for (const team of [friendlyRows, enemyRows]) {
    if (team.length === 0) continue;
    // Ranked teams have 5 to 7 players: third place there is only average, and there is less to spot.
    const rosterSize = players.filter((p) => p.team === team[0].team).length;
    const smallTeam = rosterSize >= 5 && rosterSize <= 7;
    const topPlaces = smallTeam ? 2 : 3;
    const dmgMedian = median(team.map((p) => p.actual_damage ?? 0));
    const teamBxpValues = team.map(playerBaseXp).filter((v): v is number => v !== null);
    const teamBxpMedian = teamBxpValues.length > 0 ? median(teamBxpValues) : 0;

    const topOf = (metric: (p: RadarPlayer) => number) =>
      new Set([...team].sort((a, b) => metric(b) - metric(a)).slice(0, topPlaces).map(keyOf));
    const topDmg = topOf((p) => p.actual_damage ?? 0);
    const topSpot = topOf((p) => p.actual_spotting ?? 0);
    const topBxp =
      teamBxpValues.length >= 3
        ? new Set(
            [...team]
              .filter((p) => playerBaseXp(p) !== null)
              .sort((a, b) => (playerBaseXp(b) ?? 0) - (playerBaseXp(a) ?? 0))
              .slice(0, topPlaces)
              .map(keyOf)
          )
        : new Set<string>();

    for (const p of team) {
      const rating = p.actual_rating;
      const ratingVal = rating ?? 0;
      const pred = p.predicted_rating;
      const dmg = p.actual_damage ?? 0;
      const frags = p.actual_frags ?? 0;
      const spot = p.actual_spotting ?? 0;
      const bxp = playerBaseXp(p);
      const explicitTeamRank = p.actual_breakdown?.base_xp_team_rank;
      const isTopTeamBxp =
        (typeof explicitTeamRank === "number" && explicitTeamRank >= 1 && explicitTeamRank <= topPlaces) ||
        topBxp.has(keyOf(p));
      const isTopHalfTeamBxp =
        (typeof explicitTeamRank === "number" && explicitTeamRank >= 1 && explicitTeamRank <= Math.ceil(team.length / 2)) ||
        (bxp !== null && teamBxpMedian > 0 && bxp >= teamBxpMedian);
      const hasCapOrDef =
        ribbon(p, "base_capture", "base_capture_assist", "base_defense") > 0 ||
        (p.actual_capture_points ?? 0) > 0 ||
        (p.actual_dropped_capture_points ?? 0) > 0;
      const lowUtility = spot < (smallTeam ? 17000 : 25000) && !hasCapOrDef && !isTopHalfTeamBxp;

      if (topDmg.has(keyOf(p)) && topSpot.has(keyOf(p)) && frags >= 1 && spot > 0) add(p, "all_rounder", 70);
      if (pred !== null && pred <= 4.5 && ratingVal >= 7) add(p, "dark_horse", 72);
      else if (p.performance_tag === "overperformer") add(p, "overperformer", 50 + Math.min(20, (p.rating_delta ?? 0) * 4));
      if (p.actual_survived && ratingVal >= 5.5) add(p, "survivor", 35);

      // Unsung Carry: high impact rating (>= 7.2) or a top team Base XP despite modest raw damage (< 75% team median)
      if ((ratingVal >= 7.2 || isTopTeamBxp) && dmgMedian > 0 && dmg < dmgMedian * 0.75) {
        add(p, "unsung_carry", 76);
      }

      // VIP Hunter (`high_value_hunter`): replay-verified Base XP / Impact PR efficiency on priority targets
      const isReplayVerified = p.post_source === "replay" || p.signal_tier === "replay_verified";
      const impactPr = p.actual_impact_pr ?? p.actual_breakdown?.impact_pr ?? null;
      const classicPr = p.actual_classic_pr ?? p.actual_breakdown?.classic_pr ?? p.actual_pr ?? null;
      const prJump =
        typeof impactPr === "number" && typeof classicPr === "number" && classicPr >= 0 ? impactPr - classicPr : 0;
      if (
        isReplayVerified &&
        ((prJump >= 300 && (frags >= 1 || isTopTeamBxp)) ||
          (isTopTeamBxp && frags >= 2 && dmgMedian > 0 && dmg <= dmgMedian * 1.05 && ratingVal >= 6.8))
      ) {
        add(p, "high_value_hunter", 73);
      }

      if (pred !== null && pred >= 6.5 && ratingVal <= 3.5) add(p, "upset", 68);
      else if (p.performance_tag === "underperformer") add(p, "underperformer", 45 + Math.min(20, Math.abs(p.rating_delta ?? 0) * 4));

      // Strictly gate `passenger` and `sacrifice` on low rating (< 4.5) AND low utility so scouting/capping DDs are never penalized
      const eligibleNegativeImpact = (rating === null || rating < 4.5) && lowUtility;
      if (eligibleNegativeImpact && frags === 0 && dmg > 0 && dmgMedian > 0 && dmg < dmgMedian * 0.35) {
        add(p, "passenger", 58);
      } else if (
        eligibleNegativeImpact &&
        p.actual_survived === false &&
        frags === 0 &&
        dmgMedian > 0 &&
        dmg < dmgMedian * 0.6 &&
        ratingVal < 4
      ) {
        add(p, "sacrifice", 52);
      }
    }
  }

  for (const list of out.values()) list.sort((a, b) => b.weight - a.weight);
  return out;
}

const NEGATIVE = new Set<TagId>(["upset", "underperformer", "passenger", "sacrifice", "speedrun", "pacifist"]);

export function tagsFor(map: Map<string, PlayerTag[]>, p: RadarPlayer): PlayerTag[] {
  return map.get(keyOf(p)) ?? [];
}
