export type RecapVerdict =
  | "miracle" | "comeback" | "mvp" | "feast" | "carried" | "win"
  | "throw" | "valiant" | "star_kept" | "doomed" | "rough" | "loss" | "draw";

export interface RecapTotals {
  battles: number;
  wins: number;
  win_rate: number | null;
  avg_damage: number | null;
  avg_frags: number | null;
  avg_base_xp: number | null;
  avg_pr: number | null;
  avg_rating: number | null;
  survival_rate: number | null;
}

export interface RecapLuck {
  /** Decided battles with a matchmaking score; the other fields only cover these. */
  battles: number;
  expected_wins: number | null;
  wins: number;
  sigma: number | null;
  net_room: number | null;
  spread: number | null;
  uphill?: number;
  uphill_wins?: number;
  favoured?: number;
  favoured_losses?: number;
}

export interface RecapMatch {
  id: string;
  started_at: number;
  outcome: "win" | "loss" | "draw";
  ship_id: number;
  ship_tier: number;
  ship_name_zh: string;
  ship_name_en: string;
  room_score: number | null;
  win_probability: number | null;
  damage: number | null;
  frags: number | null;
  base_xp: number | null;
  pr: number | null;
  rating: number | null;
  survived: boolean | null;
  team_rank: number | null;
  division_size: number | null;
  verdict: RecapVerdict;
}

export interface RecapDay {
  date: string;
  totals: RecapTotals;
  luck: RecapLuck;
  divisions: Array<RecapTotals & { size: number }>;
  ships: Array<RecapTotals & Pick<RecapMatch, "ship_id" | "ship_tier" | "ship_name_zh" | "ship_name_en">>;
  matches: RecapMatch[];
}

export type RecapMode = "random" | "ranked";

export interface BattleRecap {
  /** Absent on servers that only know random battles. */
  mode?: RecapMode;
  totals: RecapTotals;
  luck: RecapLuck;
  days: RecapDay[];
}
