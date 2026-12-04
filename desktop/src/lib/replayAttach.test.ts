// @vitest-environment jsdom
import { describe, expect, it, beforeEach } from "vitest";
import {
  AUTO_SCAN_REPLAY_STORAGE_KEY,
  buildReplayQuery,
  classifyServerReplayRejection,
  computeReplayUpgradeDiff,
  loadAutoScanReplayPref,
  mergeMatchPreferReplay,
  projectMatchIntoHistory,
  saveAutoScanReplayPref,
  selfRatingSummary,
} from "./replayAttach";
import type { LiveMatch, MatchSummaryItem, RadarPlayer } from "../types";

function makePlayer(overrides: Partial<RadarPlayer> = {}): RadarPlayer {
  return {
    team: "friendly",
    relation: 1,
    is_self: false,
    is_bot: false,
    is_guildmate: false,
    account_id: 1001,
    nickname: "Player1",
    clan_tag: "",
    ship_id: 100,
    ship_name_zh: "萨摩",
    ship_name_en: "Satsuma",
    ship_tier: 11,
    ship_type: "Battleship",
    ship_icon: "",
    hidden_profile: false,
    last_battle_time: 0,
    last_battle_days: 1,
    account_battles: 1000,
    account_wr: 55,
    account_pr: 1500,
    weighted_wr: 55,
    ship_battles: 50,
    ship_wr: 55,
    ship_avg_damage: 100000,
    ship_pr: 1500,
    predicted_rating: 6.0,
    predicted_tier: "good",
    predicted_color: "#22c55e",
    predicted_confidence: "high",
    predicted_breakdown: {},
    post_status: "exact",
    actual_battles_delta: 1,
    actual_damage: 92400,
    actual_frags: 1,
    actual_xp: 1800,
    actual_spotting: 53700,
    actual_potential: 794000,
    actual_planes: 0,
    actual_survived: true,
    actual_win: true,
    actual_pr: 1500,
    actual_rating: 4.9,
    actual_tier: "below",
    actual_color: "#f59e0b",
    rating_delta: -1.1,
    performance_tag: "as_expected",
    highlight_tags: [],
    ...overrides,
  };
}

function makeMatch(withReplay: boolean): LiveMatch {
  return {
    id: "m1",
    realm: "na",
    map_name: "spaces/15_NE_north",
    map_display_name: "North",
    match_group: "pvp",
    game_logic: "Domination",
    started_at: 1700000000,
    ended_at: 1700000900,
    status: "completed",
    outcome: "win",
    rating_model_version: "v2",
    coverage: {
      total_humans: 3,
      exact_count: withReplay ? 3 : 1,
      diluted_count: withReplay ? 0 : 1,
      hidden_count: withReplay ? 0 : 1,
      pending_count: 0,
      unresolved_count: 0,
      unsupported_mode: false,
      coverage_pct: withReplay ? 100 : 33.3,
      ...(withReplay ? { result_source: "replay" as const } : {}),
    },
    summary: {
      friendly: {
        total_players: 2,
        observed_count: 2,
        hidden_count: 0,
        avg_account_wr: 55,
        avg_weighted_wr: 55,
        avg_battles: 1000,
        avg_predicted_rating: 6.0,
        imputed_predicted_rating: 6.0,
        avg_actual_rating: withReplay ? 6.2 : 4.9,
        actual_exact_count: withReplay ? 2 : 1,
      },
      enemy: {
        total_players: 1,
        observed_count: 0,
        hidden_count: 1,
        avg_account_wr: 0,
        avg_weighted_wr: 0,
        avg_battles: 0,
        avg_predicted_rating: null,
        imputed_predicted_rating: null,
        avg_actual_rating: withReplay ? 5.1 : null,
        actual_exact_count: withReplay ? 1 : 0,
      },
      rating_diff: 0,
      edge: "even",
      briefing_zh: "",
      briefing_en: "",
    },
    players: [
      makePlayer({
        nickname: "Me",
        is_self: true,
        ship_id: 101,
        post_status: "exact",
        post_source: withReplay ? "replay" : "wg_api",
        earned_credits: withReplay ? 250000 : undefined,
      }),
      makePlayer({
        nickname: "DilutedMate",
        ship_id: 102,
        post_status: withReplay ? "exact" : "diluted",
        post_source: withReplay ? "replay" : "wg_api",
      }),
      makePlayer({
        team: "enemy",
        relation: 2,
        nickname: "HiddenEnemy",
        ship_id: 103,
        hidden_profile: true,
        post_status: withReplay ? "exact" : "hidden",
        post_source: withReplay ? "replay" : "wg_api",
      }),
    ],
  };
}

describe("replayAttach helpers", () => {
  beforeEach(() => {
    window.localStorage.removeItem(AUTO_SCAN_REPLAY_STORAGE_KEY);
  });

  it("defaults auto-scan preference to ON and persists toggles", () => {
    expect(loadAutoScanReplayPref()).toBe(true);
    saveAutoScanReplayPref(false);
    expect(loadAutoScanReplayPref()).toBe(false);
    saveAutoScanReplayPref(true);
    expect(loadAutoScanReplayPref()).toBe(true);
  });

  it("builds a complete ReplayMatchQuery from a LiveMatch", () => {
    const q = buildReplayQuery(makeMatch(false));
    expect(q).not.toBeNull();
    expect(q?.self_name).toBe("Me");
    expect(q?.roster).toHaveLength(3);
  });

  it("computes accurate ReplayUpgradeDiff counts across hidden and diluted players", () => {
    const before = makeMatch(false);
    const after = makeMatch(true);
    const diff = computeReplayUpgradeDiff(before, after, "auto_scan");
    expect(diff.newlyExactCount).toBe(2);
    expect(diff.unlockedHiddenCount).toBe(1);
    expect(diff.undilutedCount).toBe(1);
    expect(diff.hasSelfCredits).toBe(true);
    expect(diff.source).toBe("auto_scan");
  });

  it("prevents stale WG responses from downgrading a replay-backed match", () => {
    const replayMatch = makeMatch(true);
    const staleWgMatch = makeMatch(false);
    expect(mergeMatchPreferReplay(replayMatch, staleWgMatch)).toBe(replayMatch);
    expect(mergeMatchPreferReplay(staleWgMatch, replayMatch)).toBe(replayMatch);
  });

  it("derives the history-rail self rating only for exact/diluted players and projects it on update", () => {
    const m = makeMatch(true);
    const withSelf = (patch: Partial<RadarPlayer>): LiveMatch => ({
      ...m,
      players: m.players.map((p) => (p.is_self ? { ...p, ...patch } : p)),
    });
    expect(
      selfRatingSummary(withSelf({ post_status: "exact", actual_rating: 7.5, actual_color: "#0a0" }))
    ).toEqual({ self_actual_rating: 7.5, self_actual_color: "#0a0" });
    expect(selfRatingSummary(withSelf({ post_status: "exact", actual_rating: 0, actual_color: null })))
      .toEqual({ self_actual_rating: 0, self_actual_color: null });
    expect(selfRatingSummary(withSelf({ post_status: "unresolved", actual_rating: 7.5 }))).toEqual({
      self_actual_rating: null,
      self_actual_color: null,
    });
    expect(selfRatingSummary(withSelf({ post_status: "exact", actual_rating: null }))).toEqual({
      self_actual_rating: null,
      self_actual_color: null,
    });

    const updated = withSelf({ post_status: "exact", actual_rating: 8.25, actual_color: "#123" });
    const history: MatchSummaryItem[] = [
      {
        id: m.id,
        realm: m.realm,
        map_name: m.map_name,
        map_display_name: m.map_display_name,
        match_group: m.match_group,
        started_at: m.started_at,
        ended_at: m.ended_at,
        status: m.status,
        outcome: m.outcome,
        coverage: m.coverage,
        summary: m.summary,
        player_count: 3,
        self_actual_rating: 5,
        self_actual_color: "#000",
      },
    ];
    const projected = projectMatchIntoHistory(history, updated);
    expect(projected[0].self_actual_rating).toBe(8.25);
    expect(projected[0].self_actual_color).toBe("#123");
  });

  it("projects upgraded replay coverage into match history rail without downgrading", () => {
    const wgMatch = makeMatch(false);
    const replayMatch = makeMatch(true);
    const history: MatchSummaryItem[] = [
      {
        id: wgMatch.id,
        realm: wgMatch.realm,
        map_name: wgMatch.map_name,
        map_display_name: wgMatch.map_display_name,
        match_group: wgMatch.match_group,
        started_at: wgMatch.started_at,
        ended_at: wgMatch.ended_at,
        status: wgMatch.status,
        outcome: wgMatch.outcome,
        coverage: wgMatch.coverage,
        summary: wgMatch.summary,
        player_count: 3,
      },
    ];
    const upgraded = projectMatchIntoHistory(history, replayMatch);
    expect(upgraded[0].coverage.result_source).toBe("replay");
    expect(upgraded[0].coverage.exact_count).toBe(3);

    const afterStale = projectMatchIntoHistory(upgraded, wgMatch);
    expect(afterStale[0].coverage.result_source).toBe("replay");
  });

  it("preserves concluded local_replay_unavailable and teammate wait state across unhydrated updates and squad_shared replay", () => {
    const concluded: LiveMatch = {
      ...makeMatch(false),
      coverage: {
        ...makeMatch(false).coverage,
        local_replay_unavailable: true,
        local_replay_unavailable_reason: "replay_incomplete_no_results",
        local_replay_file_name: "early_exit.wowsreplay",
        pending_teammate_replays: ["kent5g"],
        pending_teammate_count: 2,
        teammate_wait_until: 1700002700,
      },
    };
    const unhydratedWg = makeMatch(false);
    const merged = mergeMatchPreferReplay(concluded, unhydratedWg);
    expect(merged.coverage.local_replay_unavailable).toBe(true);
    expect(merged.coverage.pending_teammate_replays).toEqual(["kent5g"]);
    expect(merged.coverage.pending_teammate_count).toBe(2);
    expect(merged.coverage.teammate_wait_until).toBe(1700002700);

    const history: MatchSummaryItem[] = [
      {
        id: concluded.id,
        realm: concluded.realm,
        map_name: concluded.map_name,
        map_display_name: concluded.map_display_name,
        match_group: concluded.match_group,
        started_at: concluded.started_at,
        ended_at: concluded.ended_at,
        status: concluded.status,
        outcome: concluded.outcome,
        coverage: concluded.coverage,
        summary: concluded.summary,
        player_count: 3,
      },
    ];
    const projectedUnhydrated = projectMatchIntoHistory(history, unhydratedWg);
    expect(projectedUnhydrated[0].coverage.local_replay_unavailable).toBe(true);
    expect(projectedUnhydrated[0].coverage.pending_teammate_count).toBe(2);

    const squadShared: LiveMatch = {
      ...makeMatch(true),
      coverage: {
        ...makeMatch(true).coverage,
        replay_source: "squad_shared",
      },
    };
    const mergedSquad = mergeMatchPreferReplay(concluded, squadShared);
    expect(mergedSquad.coverage.result_source).toBe("replay");
    expect(mergedSquad.coverage.local_replay_unavailable).toBe(true);
  });

  it("classifies server rejection statuses into actionable client verdicts", () => {
    expect(classifyServerReplayRejection(429, "replay_results_quota_exceeded").pauseAutoMs).toBeGreaterThan(0);
    expect(classifyServerReplayRejection(409, "replay_arena_conflict").code).toBe("arena_conflict");
    expect(classifyServerReplayRejection(409, "replay_match_ambiguous").code).toBe("ambiguous_candidates");
    expect(classifyServerReplayRejection(422, "replay_results_rejected:no_constants_available").retryAfterMs).toBeGreaterThan(0);
    expect(classifyServerReplayRejection(422, "replay_results_rejected:roster_mismatch").terminalForFile).toBe(true);
    expect(classifyServerReplayRejection(422, "replay_results_rejected:damage_check_failed:6/24")).toEqual({
      code: "validation_rejected",
      retryAfterMs: 30 * 60_000,
    });
    expect(classifyServerReplayRejection(422, "replay_results_rejected:invalid_number:life_time_sec")).toEqual({
      code: "validation_rejected",
      retryAfterMs: 30 * 60_000,
    });
    expect(classifyServerReplayRejection(422, "replay_results_rejected:invalid_payload")).toEqual({
      code: "corrupt_replay",
      terminalForFile: true,
    });
    expect(classifyServerReplayRejection(422, "invalid_replay_results")).toEqual({
      code: "corrupt_replay",
      terminalForFile: true,
    });
    expect(classifyServerReplayRejection(404, "Not Found").disableForSession).toBe(true);
  });
});
