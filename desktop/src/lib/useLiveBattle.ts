import { useEffect, useRef, useState } from "react";
import type { Lang, LiveMatch } from "../types";
import type { CurvePoint, LiveBattle, LiveEvent, LiveView } from "../types/live";
import { readLiveBattle } from "./bridge";
import { liveEvents, liveView, shipKey } from "./liveWin";
import { isRanked } from "./matchMode";

export const LIVE_PREF_KEY = "wows_live_battle";
const POLL_MS = 1000;
const CURVE_STEP_SECONDS = 10;
const MAX_EVENTS = 30;

export function loadLivePref(): boolean {
  try {
    return window.localStorage.getItem(LIVE_PREF_KEY) === "true";
  } catch {
    return false;
  }
}

export function saveLivePref(enabled: boolean): void {
  try {
    window.localStorage.setItem(LIVE_PREF_KEY, enabled ? "true" : "false");
  } catch {
    // Not saved: the switch still works until the app closes.
  }
}

export interface LiveState {
  view: LiveView;
  /** Newest first. */
  events: LiveEvent[];
  curve: CurvePoint[];
}

/**
 * The battle on disk must be the match on the radar, not the one before it, and complete: the model counts
 * ships, so a single missing player would shift the win chance by about 20 points.
 */
export function sameBattle(battle: LiveBattle, match: LiveMatch): boolean {
  const roster = new Set(match.players.map((p) => shipKey(p.nickname, p.ship_id)));
  const shared = battle.players.filter((p) => roster.has(shipKey(p.name, p.ship_id))).length;
  return battle.players.length === match.players.length && shared >= battle.players.length * 0.75;
}

/** Follow the battle in progress once a second. Null while there is nothing trustworthy to show. */
export function useLiveBattle(enabled: boolean, gameDir: string | null, match: LiveMatch | null, lang: Lang): LiveState | null {
  const [state, setState] = useState<LiveState | null>(null);
  const matchRef = useRef(match);
  matchRef.current = match;
  const matchId = match?.id ?? null;
  // The forecast decides which battles have a model behind them (random and ranked battles with a usable roster).
  const active = enabled && !!gameDir && !!match?.summary.win_estimate;

  useEffect(() => {
    setState(null);
    if (!active || !gameDir) return;
    let stopped = false;
    let timer = 0;
    let last: LiveBattle | null = null;
    let events: LiveEvent[] = [];
    let curve: CurvePoint[] = [];

    const tick = async () => {
      try {
        const battle = await readLiveBattle(gameDir);
        const current = matchRef.current;
        if (stopped) return;
        // A missing file means the battle is over: keep the last state until the match itself changes.
        if (battle && current && sameBattle(battle, current)) {
          if (last && battle.clock < last.clock) {
            last = null;
            events = [];
            curve = [];
          }
          const view = liveView(battle, current.players, lang, isRanked(current.match_group));
          if (last) events = [...liveEvents(last, battle, current.players, lang), ...events].slice(0, MAX_EVENTS);
          if (!curve.length || battle.clock - curve[curve.length - 1].clock >= CURVE_STEP_SECONDS) {
            curve = [...curve, { clock: battle.clock, winProbability: view.winProbability }];
          }
          last = battle;
          setState({ view, events, curve });
        }
      } catch (e) {
        console.warn("Failed to read the live battle", e);
      }
      if (!stopped) timer = window.setTimeout(() => void tick(), POLL_MS);
    };
    void tick();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [active, gameDir, matchId, lang]);

  return active ? state : null;
}
