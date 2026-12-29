import type { Lang, LiveMatch, RadarPlayer } from "../types";
import type { CurvePoint, DamageGoal, LiveBattle, LiveEvent, LiveShip, LiveView, ShipSwing } from "../types/live";
import { shipDisplayName } from "./radarMath";

/*
 * Win chance during a battle, from what the game client already knows.
 *
 *   logit = STRENGTH_WEIGHT * (sum of strengths afloat, ours - theirs) + SHIP_WEIGHT * (ships afloat, ours - theirs)
 *
 * Fitted on 74 production battles with kill timelines. In cross-validation it picks the winner in 82%
 * of snapshots, against 70% for the pre-match forecast alone. STRENGTH_WEIGHT equals the pre-match slope
 * and STRENGTH_LIMIT its limit (`TEAM_SLOPE`, `MAX_LOGIT` in win_estimate.py), so a battle starts at its forecast.
 *
 * Ranked battles use the same weights: with 11 to 14 ships afloat, where a 7v7 starts, those battles give the same
 * SHIP_WEIGHT (1.0). No ranked battle has been recorded to check it on.
 */
export const STRENGTH_WEIGHT = 1.3;
export const SHIP_WEIGHT = 1.0;
const STRENGTH_LIMIT = 3;
const MAX_LOGIT = 4.5;
/** Share of a ship's worth that does not depend on its health. A judgement call: the training data has no health. */
const HEALTHLESS_SHARE = 0.6;
/** More damage than this many average enemy ships is not a goal for one player: 1% of battles reach it. */
const SOLO_LIMIT_SHIPS = 4;
/** Mean damage as a share of what the ship is expected to deal, by strength; same as in win_estimate.py. */
const USUAL_DAMAGE = { random: { average: 0.975, perStrength: 1.34 }, ranked: { average: 1.03, perStrength: 0.83 } };
const BIG_HIT_SHARE = 0.25;
const STREAK_WINDOW_SECONDS = 120;
/** Smallest swing, in percentage points, worth calling a turning point. */
const TURNING_POINT = 5;

export interface RatedShip extends LiveShip {
  strength: number;
  label: string;
}

const sigmoid = (z: number) => 1 / (1 + Math.exp(-z));
const isFriendly = (s: LiveShip) => s.relation !== 2;

/** Same player in the live stream and on the radar roster. */
export const shipKey = (name: string, shipId: number) => `${name.trim().toLowerCase()}:${shipId}`;

/** Attach pre-match strengths and display names. Unknown players count as average. */
export function rateShips(battle: LiveBattle, players: RadarPlayer[], lang: Lang): RatedShip[] {
  const known = new Map(players.map((p) => [shipKey(p.nickname, p.ship_id), p]));
  return battle.players.map((s) => {
    const p = known.get(shipKey(s.name, s.ship_id));
    const strength = typeof p?.strength === "number" && Number.isFinite(p.strength) ? p.strength : 0;
    return { ...s, strength, label: p ? shipDisplayName(p, lang) : s.name };
  });
}

/** 1 for a full-health ship, HEALTHLESS_SHARE for one about to sink, 0 when sunk. */
function worth(s: LiveShip): number {
  if (!s.alive) return 0;
  const share = s.hp !== null && s.max_hp ? Math.max(0, Math.min(1, s.hp / s.max_hp)) : 1;
  return HEALTHLESS_SHARE + (1 - HEALTHLESS_SHARE) * share;
}

/** What a ship adds to its side. */
const shipLogit = (s: RatedShip) => (s.alive ? STRENGTH_WEIGHT * s.strength + SHIP_WEIGHT * worth(s) : 0);

function battleLogit(ships: RatedShip[], sunkIndex = -1): number {
  let strength = 0;
  let afloat = 0;
  ships.forEach((s, i) => {
    if (!s.alive || i === sunkIndex) return;
    const sign = isFriendly(s) ? 1 : -1;
    strength += sign * s.strength;
    afloat += sign * worth(s);
  });
  return combine(strength, afloat);
}

/** The model itself: gaps in strength and in ships afloat to a match logit. */
function combine(strength: number, afloat: number): number {
  const skill = Math.max(-STRENGTH_LIMIT, Math.min(STRENGTH_LIMIT, STRENGTH_WEIGHT * strength));
  return Math.max(-MAX_LOGIT, Math.min(MAX_LOGIT, skill + SHIP_WEIGHT * afloat));
}

/** Win chance; certain once one side has nobody left. */
export function winChance(ships: RatedShip[], sunkIndex = -1): number {
  const afloat = (friendly: boolean) => ships.some((s, i) => s.alive && i !== sunkIndex && isFriendly(s) === friendly);
  const [ours, theirs] = [afloat(true), afloat(false)];
  if (ours !== theirs) return ours ? 1 : 0;
  return sigmoid(battleLogit(ships, sunkIndex));
}

/**
 * Damage the player usually still deals from here on: their average in this ship (same formula as the
 * pre-match goal in win_estimate.py), scaled by the share of enemy health that is left.
 */
export function usualDamageLeft(ships: RatedShip[], players: RadarPlayer[], ranked = false): number {
  const enemies = ships.filter((s) => !isFriendly(s) && s.max_hp);
  const total = enemies.reduce((sum, s) => sum + (s.max_hp ?? 0), 0);
  if (!total) return 0;
  const left = enemies.reduce((sum, s) => sum + (s.alive ? s.hp ?? s.max_hp ?? 0 : 0), 0);
  const self = ships.find((s) => s.relation === 0);
  const player = players.find((p) => self && shipKey(p.nickname, p.ship_id) === shipKey(self.name, self.ship_id));
  const expected = player?.predicted_breakdown?.expected_damage;
  // Without an expectation for the ship, one average enemy ship per battle is close to what players deal.
  const { average, perStrength } = USUAL_DAMAGE[ranked ? "ranked" : "random"];
  const usual =
    typeof expected === "number" && expected > 0
      ? expected * Math.max(0, average + perStrength * (self?.strength ?? 0))
      : total / enemies.length;
  return usual * (left / total);
}

/** Least extra damage that lifts the win chance to `target`: ships to sink, plus at most one to wound. */
function leastDamage(ships: RatedShip[], target: number): number {
  const enemies = ships.filter((s) => s.alive && !isFriendly(s) && s.max_hp);
  const others = ships.filter((s) => s.alive && !enemies.includes(s));
  const sum = (list: RatedShip[], of: (s: RatedShip) => number) =>
    list.reduce((t, s) => t + (isFriendly(s) ? 1 : -1) * of(s), 0);
  const [strength, afloat] = [sum(others, (s) => s.strength), sum(others, worth)];
  const enemyLeftOver = others.some((s) => !isFriendly(s));
  const wanted = Math.log(target / (1 - target));
  const hp = enemies.map((s) => Math.max(1, s.hp ?? s.max_hp ?? 0));
  let best = Infinity;
  // At most 12 enemies, so trying every set of ships to sink is quick and exact.
  for (let set = 0; set < 1 << enemies.length; set++) {
    let [cost, skill, ballast] = [0, strength, afloat];
    enemies.forEach((s, i) => {
      if (set & (1 << i)) cost += hp[i];
      else {
        skill -= s.strength;
        ballast -= worth(s);
      }
    });
    if (cost >= best) continue;
    if (set === (1 << enemies.length) - 1 && !enemyLeftOver) {
      best = cost; // nobody left to fight
      continue;
    }
    const missing = wanted - combine(skill, ballast);
    if (missing <= 0) {
      best = cost;
      continue;
    }
    enemies.forEach((s, i) => {
      if (set & (1 << i)) return;
      const wound = (missing / (SHIP_WEIGHT * (1 - HEALTHLESS_SHARE))) * (s.max_hp ?? 0);
      if (wound < hp[i]) best = Math.min(best, cost + wound);
    });
  }
  return best;
}

/**
 * Own damage that brings the win chance to 50%, or to 75% once ahead. The win chance already counts on the
 * player's usual damage (`usualLeft`), so the goal is that plus the least extra damage, but never more than
 * the enemy team has left: sinking everyone wins.
 */
export function damageGoal(ships: RatedShip[], dealt: number, chance: number, usualLeft = 0): DamageGoal {
  if (chance >= 0.75) return { target: 0.75, state: "secure", dealt, total: null };
  const target = chance < 0.5 ? 0.5 : 0.75;
  const enemies = ships.filter((s) => s.alive && !isFriendly(s) && s.max_hp);
  const left = enemies.reduce((t, s) => t + (s.hp ?? s.max_hp ?? 0), 0);
  const limit = (SOLO_LIMIT_SHIPS * enemies.reduce((t, s) => t + (s.max_hp ?? 0), 0)) / Math.max(1, enemies.length);
  const more = leastDamage(ships, target);
  if (more > limit) return { target, state: "out_of_reach", dealt, total: null };
  // Round first, so that the goal stays possible.
  const total = Math.min(dealt + left, Math.ceil((dealt + usualLeft + more) / 1000) * 1000);
  return { target, state: "needed", dealt, total };
}

export function liveView(battle: LiveBattle, players: RadarPlayer[], lang: Lang, ranked = false): LiveView {
  const ships = rateShips(battle, players, lang);
  const chance = winChance(ships);
  const swings = ships
    .map((s, i) => ({ s, swing: (winChance(ships, i) - chance) * 100 }))
    .filter(({ s }) => s.alive);
  const toSwing = ({ s, swing }: { s: RatedShip; swing: number }): ShipSwing => ({ name: s.name, ship: s.label, swing });
  // Rank by worth, not by the shown swing: close to 0% or 100% every swing looks the same.
  const byWorth = (a: { s: RatedShip }, b: { s: RatedShip }) => shipLogit(b.s) - shipLogit(a.s);
  const enemies = swings.filter(({ s }) => !isFriendly(s)).sort(byWorth);
  const allies = swings.filter(({ s }) => s.relation === 1).sort(byWorth);
  const self = ships.find((s) => s.relation === 0);
  const divisions = [...new Set(ships.map((s) => s.division).filter((d) => d !== null))];
  return {
    clock: battle.clock,
    winProbability: chance,
    alive: {
      friendly: ships.filter((s) => s.alive && isFriendly(s)).length,
      enemy: ships.filter((s) => s.alive && !isFriendly(s)).length,
    },
    targets: enemies.slice(0, 2).map(toSwing),
    protect: allies.length ? toSwing(allies[0]) : null,
    goal: self?.alive === false ? null : damageGoal(ships, battle.own.dealt, chance, usualDamageLeft(ships, players, ranked)),
    ships: Object.fromEntries(
      ships.map((s) => [
        shipKey(s.name, s.ship_id),
        { alive: s.alive, division: s.division === null ? null : divisions.indexOf(s.division) + 1 },
      ])
    ),
  };
}

/** What changed between two states of the same battle, most important first. */
export function liveEvents(before: LiveBattle, after: LiveBattle, players: RadarPlayer[], lang: Lang): LiveEvent[] {
  const old = rateShips(before, players, lang);
  const now = rateShips(after, players, lang);
  const byName = new Map(old.map((s, i) => [s.name, i]));
  const chance = winChance(old);
  const events: LiveEvent[] = [];
  for (const s of now) {
    const i = byName.get(s.name);
    if (i === undefined || !old[i].alive) continue;
    const side = isFriendly(s) ? "friendly" : "enemy";
    const only = old.map((o, k) => (k === i ? { ...o, hp: s.hp, alive: s.alive } : o));
    const swing = (winChance(only) - chance) * 100;
    if (!s.alive) {
      events.push({ clock: s.died_at ?? after.clock, kind: "sunk", side, ship: s.label, swing });
    } else if (s.max_hp && old[i].hp !== null && s.hp !== null && old[i].hp - s.hp >= BIG_HIT_SHARE * s.max_hp) {
      events.push({ clock: after.clock, kind: "big_hit", side, ship: s.label, swing });
    }
  }
  const newKillers = new Set(
    now.filter((s) => !s.alive && s.killed_by && old[byName.get(s.name) ?? -1]?.alive).map((s) => s.killed_by as string)
  );
  for (const name of newKillers) {
    const killer = now.find((s) => s.name === name);
    const count = now.filter(
      (s) => s.killed_by === name && s.died_at !== null && after.clock - s.died_at <= STREAK_WINDOW_SECONDS
    ).length;
    if (killer && count >= 2) {
      events.push({
        clock: after.clock, kind: "streak", side: isFriendly(killer) ? "friendly" : "enemy", ship: killer.label, swing: 0, count,
      });
    }
  }
  const rank = (e: LiveEvent) => (e.kind === "streak" ? 1000 : Math.abs(e.swing));
  return events.sort((a, b) => rank(b) - rank(a));
}

/** Win chance over a finished battle from its sinkings, and the ones that moved it most. */
export function battleCurve(match: LiveMatch, lang: Lang): { points: CurvePoint[]; turningPoints: LiveEvent[] } | null {
  const sinkings = match.sinkings;
  if (!match.summary.win_estimate || !sinkings?.length) return null;
  const byAccount = new Map(match.players.filter((p) => p.account_id).map((p) => [p.account_id, p]));
  const state: LiveBattle = {
    clock: 0,
    own: { dealt: 0, spotted: 0, potential: 0 },
    players: match.players.map((p) => ({
      name: p.nickname, ship_id: p.ship_id, relation: p.team === "enemy" ? 2 : p.is_self ? 0 : 1, alive: true,
      hp: null, max_hp: null, died_at: null, killed_by: null, division: null,
    })),
  };
  const chance = (b: LiveBattle) => winChance(rateShips(b, match.players, lang));
  const points: CurvePoint[] = [{ clock: 0, winProbability: chance(state) }];
  const events: LiveEvent[] = [];
  let before = state;
  // Ships that sink in the same second go together, or an even trade would look like two swings.
  for (const t of [...new Set(sinkings.map((k) => k.t))]) {
    const killers = new Map(
      sinkings
        .filter((k) => k.t === t && byAccount.has(k.victim_account_id))
        .map((k) => [byAccount.get(k.victim_account_id), byAccount.get(k.killer_account_id)?.nickname ?? null])
    );
    if (!killers.size) continue;
    const after: LiveBattle = {
      ...before,
      clock: t,
      players: before.players.map((s, i) => {
        const player = match.players[i];
        return s.alive && killers.has(player) ? { ...s, alive: false, died_at: t, killed_by: killers.get(player) ?? null } : s;
      }),
    };
    const net = (chance(after) - chance(before)) * 100;
    points.push({ clock: t, winProbability: chance(before) }, { clock: t, winProbability: chance(after) });
    // Turning points explain the net change: only the losses that point the same way.
    events.push(
      ...liveEvents(before, after, match.players, lang).filter(
        (e) => e.kind === "sunk" && Math.abs(net) >= TURNING_POINT && Math.sign(e.swing) === Math.sign(net)
      )
    );
    before = after;
  }
  const end = Math.max(match.coverage.battle_duration_sec ?? 0, before.clock);
  points.push({ clock: end, winProbability: chance(before) });
  const turningPoints = events
    .filter((e) => Math.abs(e.swing) >= TURNING_POINT)
    .sort((a, b) => Math.abs(b.swing) - Math.abs(a.swing))
    .slice(0, 5)
    .sort((a, b) => a.clock - b.clock);
  return { points, turningPoints };
}

export function eventText(e: LiveEvent, lang: Lang): string {
  const zh = lang === "zh";
  const side = e.side === "friendly" ? (zh ? "我方" : "Ally") : zh ? "敌方" : "Enemy";
  if (e.kind === "sunk") return zh ? `${side} ${e.ship} 沉没` : `${side} ${e.ship} sunk`;
  if (e.kind === "big_hit") return zh ? `${side} ${e.ship} 大掉血` : `${side} ${e.ship} took a big hit`;
  return zh ? `${side} ${e.ship} 连续击沉 ${e.count} 艘` : `${side} ${e.ship} sank ${e.count} ships`;
}

export const clockText = (seconds: number) =>
  `${Math.floor(Math.max(0, seconds) / 60)}:${String(Math.floor(Math.max(0, seconds) % 60)).padStart(2, "0")}`;
