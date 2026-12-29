import type { Lang } from "../types";

/** One ship as last reported to the game client. */
export interface LiveShip {
  name: string;
  ship_id: number;
  /** 0 = self, 1 = ally, 2 = enemy. */
  relation: number;
  alive: boolean;
  hp: number | null;
  max_hp: number | null;
  died_at: number | null;
  killed_by: string | null;
  division: number | null;
}

export interface LiveBattle {
  clock: number;
  players: LiveShip[];
  own: { dealt: number; spotted: number; potential: number };
}

export interface ShipSwing {
  name: string;
  ship: string;
  /** Percentage points of own win chance if this ship sinks now. */
  swing: number;
}

export interface LiveEvent {
  clock: number;
  kind: "sunk" | "big_hit" | "streak";
  /** Side the ship belongs to (for a streak: the side scoring it). */
  side: "friendly" | "enemy";
  ship: string;
  /** Change of own win chance in percentage points; 0 for a streak. */
  swing: number;
  /** Kills in a streak. */
  count?: number;
}

export interface DamageGoal {
  target: 0.5 | 0.75;
  state: "needed" | "out_of_reach" | "secure";
  dealt: number;
  /** Own damage to reach at least; null unless needed. */
  total: number | null;
}

export interface LiveView {
  clock: number;
  winProbability: number;
  alive: { friendly: number; enemy: number };
  /** Enemies worth the most when sunk. */
  targets: ShipSwing[];
  /** The ally whose loss would cost the most. */
  protect: ShipSwing | null;
  /** Null once the player's own ship has sunk. */
  goal: DamageGoal | null;
  /** Roster state by `shipKey`; `division` numbers the divisions of the battle from 1. */
  ships: Record<string, { alive: boolean; division: number | null }>;
}

export interface CurvePoint {
  clock: number;
  winProbability: number;
}

export interface MiniPayload {
  lang: Lang;
  /** Null between battles. */
  view: LiveView | null;
  event: LiveEvent | null;
  locked: boolean;
}
