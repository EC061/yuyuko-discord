import React, { useEffect } from "react";
import { LiveRadarView } from "../components/LiveRadarView";
import { MiniPanel } from "../components/MiniView";
import { liveEvents, liveView } from "../lib/liveWin";
import { isRanked } from "../lib/matchMode";
import { PlayerNotesProvider } from "../lib/playerNotes";
import { applyTheme, type ThemeId } from "../lib/themes";
import type { LiveState } from "../lib/useLiveBattle";
import type { Lang, LiveMatch, RadarPlayer, WinEstimate } from "../types";
import type { LiveBattle } from "../types/live";

const SHIPS: Array<[string, string, string]> = [
  ["AirCarrier", "白龙", "Hakuryu"], ["Battleship", "大和", "Yamato"], ["Battleship", "蒙大拿", "Montana"],
  ["Battleship", "共和国", "République"], ["Cruiser", "得梅因", "Des Moines"], ["Cruiser", "兴登堡", "Hindenburg"],
  ["Cruiser", "藏王", "Zao"], ["Cruiser", "莫斯科", "Moskva"], ["Destroyer", "岛风", "Shimakaze"],
  ["Destroyer", "基林", "Gearing"], ["Destroyer", "哈巴罗夫斯克", "Khabarovsk"], ["Submarine", "U-2501", "U-2501"],
];

const ESTIMATES: Record<string, WinEstimate | null> = {
  bad: { model_version: "we1", preliminary: false, win_probability: 0.08, room_score: -83, self_contribution: 3.5,
    damage_state: "out_of_reach", damage_target: 0.5, damage_goal: 388_000, unknown_count: 2 },
  even: { model_version: "we1", preliminary: false, win_probability: 0.52, room_score: 1, self_contribution: 1.4,
    damage_state: "stretch", damage_target: 0.75, damage_goal: 182_000, unknown_count: 0 },
  good: { model_version: "we1", preliminary: false, win_probability: 0.88, room_score: 71, self_contribution: 2.2,
    damage_state: "favoured", damage_target: null, damage_goal: null, unknown_count: 1 },
  early: { model_version: "we1", preliminary: true, win_probability: 0.37, room_score: -30, self_contribution: 4.1,
    damage_state: "unavailable", damage_target: null, damage_goal: null, unknown_count: 0 },
  none: null,
};

function player(team: "friendly" | "enemy", i: number): RadarPlayer {
  const [ship_type, zh, en] = SHIPS[i];
  const strength = team === "friendly" ? 0 : 3;
  return {
    team, relation: team === "enemy" ? 2 : i === 1 ? 0 : 1, is_self: team === "friendly" && i === 1, is_bot: false,
    is_guildmate: false, account_id: team === "friendly" ? 100 + i : 200 + i, nickname: `${team === "friendly" ? "Ally" : "Enemy"}_${i + 1}`, clan_tag: "TEST",
    ship_id: i, ship_name_zh: zh, ship_name_en: en, ship_tier: 10, ship_type, ship_icon: "", hidden_profile: false,
    last_battle_time: 0, last_battle_days: 0, account_battles: 4200 + i * 310, account_wr: 46 + strength + i * 0.6,
    account_pr: 800 + strength * 120 + i * 60, weighted_wr: 46 + strength + i * 0.6, stats_status: "ok",
    ship_battles: 40 + i, ship_wr: 48 + strength, ship_avg_damage: 52_000 + i * 4000, ship_pr: 1000 + i * 40,
    predicted_rating: 4 + strength * 0.4 + i * 0.15, predicted_tier: "average", predicted_color: "#d48b00",
    predicted_confidence: "high", predicted_breakdown: { expected_damage: 70_000 }, post_status: "pending",
    actual_battles_delta: 0, actual_damage: null, actual_frags: null, actual_xp: null, actual_spotting: null,
    actual_potential: null, actual_planes: null, actual_survived: null, actual_win: null, actual_pr: null,
    actual_rating: null, actual_tier: null, actual_color: null, rating_delta: null, performance_tag: null,
    highlight_tags: [],
  };
}

function buildMatch(estimate: WinEstimate | null): LiveMatch {
  const team = (avg: number) => ({
    total_players: 12, observed_count: 12, hidden_count: 0, avg_account_wr: avg, avg_weighted_wr: avg + 0.4,
    avg_battles: 5900, avg_predicted_rating: avg / 10, imputed_predicted_rating: avg / 10, avg_actual_rating: null,
    actual_exact_count: 0,
  });
  return {
    id: "fixture-radar", realm: "asia", map_name: "Okinawa", map_display_name: "冲绳", match_group: "pvp",
    game_logic: "Domination", started_at: 1798303947, ended_at: null, status: "live", outcome: "unknown",
    rating_model_version: "v2",
    coverage: { total_humans: 24, exact_count: 0, diluted_count: 0, hidden_count: 0, pending_count: 24,
      unresolved_count: 0, unsupported_mode: false, coverage_pct: 0 },
    summary: { friendly: team(48.2), enemy: team(52.6), rating_diff: -0.44, edge: "slight_enemy",
      briefing_zh: "我方上等马：大和。敌方上等马：蒙大拿 得梅因。", briefing_en: "Allies Strong: Yamato.", win_estimate: estimate },
    players: (["friendly", "enemy"] as const).flatMap((t) => SHIPS.map((_, i) => player(t, i))),
  };
}

const noop = () => undefined;

/**
 * Real data for screenshots: a script can set `window.__FIXTURE__` before the page loads, with a match from
 * the API and, for a battle in progress, the states the live decoder produced up to that moment.
 */
interface InjectedFixture {
  match: LiveMatch;
  states?: LiveBattle[];
}

function liveStateFrom({ match, states }: InjectedFixture, lang: Lang): LiveState | null {
  if (!states?.length) return null;
  let events: LiveState["events"] = [];
  states.slice(1).forEach((b, i) => {
    events = [...liveEvents(states[i], b, match.players, lang), ...events];
  });
  return {
    view: liveView(states[states.length - 1], match.players, lang, isRanked(match.match_group)),
    events,
    curve: states.map((b) => ({ clock: b.clock, winProbability: liveView(b, match.players, lang).winProbability })),
  };
}

/**
 * Dev-only: `?fixture=radar&room=bad|even|good|early|none&lang=en&mode=dark&theme=sakura`.
 * `&show=mini` draws the overlay instead of the radar.
 */
export const RadarFixture: React.FC = () => {
  const params = new URLSearchParams(window.location.search);
  const lang: Lang = params.get("lang") === "en" ? "en" : "zh";
  const mode = params.get("mode") === "dark" ? "dark" : "light";
  const theme = (params.get("theme") || "porcelain") as ThemeId;
  useEffect(() => {
    applyTheme({ theme, mode });
  }, [theme, mode]);
  const injected = (window as unknown as { __FIXTURE__?: InjectedFixture }).__FIXTURE__;
  const live = injected ? liveStateFrom(injected, lang) : null;
  if (params.get("show") === "mini") {
    return <MiniPanel payload={{ lang, view: live?.view ?? null, event: live?.events[0] ?? null, locked: true }} />;
  }
  return (
    <div className="h-screen flex overflow-hidden bg-[var(--bg-app)]">
      <aside className="w-48 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)]" />
      <main className="flex-1 min-w-0 h-full overflow-hidden">
        <PlayerNotesProvider>
        <LiveRadarView
          lang={lang}
          match={injected?.match ?? buildMatch(ESTIMATES[params.get("room") || "bad"] ?? null)}
          live={live}
          mini={{ open: true, locked: false, onToggle: noop, onToggleLock: noop }}
          pathStatus={{
            path: "C:/Games/World_of_Warships", valid: true, replays_dir: null, replays_enabled: true,
            detected_realm: "asia", source: "saved", error: null, missing_items: [], suggested_path: null,
            has_replays_dir: true,
          }}
          pathNotice={null} watcherActive pathBusy={false} onPickWowsFolder={noop} onSelectWowsPath={noop}
          onDismissPathNotice={noop} realm="asia" logs={[]} busy={false} onChangeRealm={noop} onRefresh={noop}
          onOpenReplay={noop}
        />
        </PlayerNotesProvider>
      </main>
    </div>
  );
};
