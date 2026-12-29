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
import { makeMatch } from "./replayAttach.fixtures";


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
    // "No sinkings" from before the replay must not stand in the way of asking for them again...
    const attached = mergeMatchPreferReplay({ ...staleWgMatch, sinkings: null }, replayMatch);
    expect(attached.sinkings).toBeUndefined();
    // ...while known ones survive an update that does not carry them.
    const known = [{ t: 1, victim_account_id: 2, killer_account_id: null }];
    expect(mergeMatchPreferReplay({ ...replayMatch, sinkings: known }, { ...replayMatch }).sinkings).toBe(known);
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
