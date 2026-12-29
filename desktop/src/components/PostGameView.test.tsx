// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LiveMatch, MatchSummaryItem, RadarPlayer } from "../types";
import { PostGameView } from "./PostGameView";
import { lobbyHadNoObjectives, normalizeBreakdownFactors } from "./PlayerBreakdownDrawer";
import { computeHistoryBounds } from "../lib/historyGroups";
import type { HistoryArchive } from "../lib/useHistoryArchive";

afterEach(() => {
  cleanup();
});

function makePlayer(overrides: Partial<RadarPlayer> = {}): RadarPlayer {
  return {
    team: "friendly",
    relation: 1,
    is_self: false,
    is_bot: false,
    is_guildmate: false,
    account_id: 1001,
    nickname: "Alpha",
    clan_tag: "CLAN",
    ship_id: 1,
    ship_name_zh: "萨摩",
    ship_name_en: "Satsuma",
    ship_tier: 11,
    ship_type: "Battleship",
    ship_icon: "",
    hidden_profile: false,
    last_battle_time: 0,
    last_battle_days: 1,
    account_battles: 2500,
    account_wr: 56,
    account_pr: 1700,
    weighted_wr: 55.5,
    ship_battles: 60,
    ship_wr: 58,
    ship_avg_damage: 135000,
    ship_pr: 1750,
    predicted_rating: 4.1,
    predicted_tier: "average",
    predicted_color: "#f59e0b",
    predicted_confidence: "high",
    predicted_breakdown: {},
    post_status: "exact",
    actual_battles_delta: 1,
    actual_damage: 195400,
    actual_frags: 4,
    actual_xp: 2800,
    actual_spotting: 52300,
    actual_potential: 1_850_000,
    actual_planes: 16,
    actual_survived: true,
    actual_win: true,
    actual_pr: 2250,
    actual_rating: 8.9,
    actual_tier: "unicum",
    actual_color: "#7c3aed",
    rating_delta: 4.8,
    performance_tag: "overperformer",
    highlight_tags: [],
    post_source: "replay",
    actual_damage_received: 64200,
    actual_life_time_sec: 920,
    actual_max_health: 120000,
    actual_damage_breakdown: { ap: 145000, fire: 50400 },
    actual_shots_main: 90,
    actual_hits_main: 38,
    actual_ribbons: { citadel: 5, burn: 4 },
    ...overrides,
  };
}

function makeMatch(withReplay = true): LiveMatch {
  const self = makePlayer({
    nickname: "CaptainCarry",
    is_self: true,
    post_source: withReplay ? "replay" : "wg_api",
  });
  const diluted = makePlayer({
    nickname: "DilutedAlly",
    is_guildmate: true,
    post_status: "diluted",
    actual_battles_delta: 3,
    actual_rating: 6.1,
    rating_delta: null,
    performance_tag: null,
    actual_damage: 88200,
    actual_frags: 1,
    post_source: withReplay ? "replay" : "wg_api",
  });
  const enemy = makePlayer({
    team: "enemy",
    nickname: "EnemyAce",
    highlight_tags: ["clanmate"],
    actual_damage: 112000,
    actual_frags: 2,
    actual_rating: 7.2,
    actual_survived: false,
    actual_life_time_sec: 545,
    actual_planes: 0,
    actual_ribbons: {},
    post_source: withReplay ? "replay" : "wg_api",
  });

  return {
    id: "match-1",
    realm: "na",
    map_name: "Sea of Fortune",
    map_display_name: "幸运之海",
    match_group: "pvp",
    game_logic: "Domination",
    started_at: 1700000000,
    ended_at: 1700000900,
    status: "completed",
    outcome: "win",
    rating_model_version: "v2",
    coverage: {
      total_humans: 3,
      exact_count: 2,
      diluted_count: 1,
      hidden_count: 0,
      pending_count: 0,
      unresolved_count: 0,
      unsupported_mode: false,
      coverage_pct: 67,
      ...(withReplay ? { result_source: "replay" as const } : {}),
    },
    summary: {
      friendly: {
        total_players: 2,
        observed_count: 2,
        hidden_count: 0,
        avg_account_wr: 55,
        avg_weighted_wr: 55,
        avg_battles: 2000,
        avg_predicted_rating: 5.5,
        imputed_predicted_rating: 5.5,
        avg_actual_rating: 7.5,
        actual_exact_count: 1,
      },
      enemy: {
        total_players: 1,
        observed_count: 1,
        hidden_count: 0,
        avg_account_wr: 52,
        avg_weighted_wr: 52,
        avg_battles: 1500,
        avg_predicted_rating: 5.1,
        imputed_predicted_rating: 5.1,
        avg_actual_rating: 7.2,
        actual_exact_count: 1,
      },
      rating_diff: 0.4,
      edge: "slight_friendly",
      briefing_zh: "",
      briefing_en: "",
    },
    players: [self, diluted, enemy],
  };
}

function makeHistory(match: LiveMatch): MatchSummaryItem[] {
  return [
    {
      id: match.id,
      realm: match.realm,
      map_name: match.map_name,
      map_display_name: match.map_display_name,
      match_group: match.match_group,
      // History rows default to "today" so they sit in the always-open group.
      started_at: Math.floor(Date.now() / 1000) - 60,
      ended_at: match.ended_at,
      status: match.status,
      outcome: match.outcome,
      coverage: match.coverage,
      summary: match.summary,
      player_count: match.players.length,
      self_ship_tier: 11,
      self_ship_name_zh: "萨摩",
      self_ship_name_en: "Satsuma",
    },
  ];
}

describe("PostGameView responsive boards", () => {
  it("never uses overflow-x-auto and renders container-queried wide/medium/narrow densities", () => {
    const match = makeMatch(true);
    const { container } = render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    expect(container.querySelector(".overflow-x-auto")).toBeNull();
    const friendlyBoard = screen.getByTestId("team-board-friendly");
    expect(friendlyBoard.className).toContain("@container");
    expect(friendlyBoard.querySelector('[data-density="wide"]')).not.toBeNull();
    expect(friendlyBoard.querySelector('[data-density="medium"]')).not.toBeNull();
    expect(friendlyBoard.querySelector('[data-density="narrow"]')).not.toBeNull();
  });

  it("toggles per-row details and board-level expand-all in narrow mode", () => {
    const match = makeMatch(true);
    render(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const friendlyBoard = screen.getByTestId("team-board-friendly");
    const narrow = within(friendlyBoard.querySelector('[data-density="narrow"]') as HTMLElement);
    const rowButtons = narrow.getAllByRole("button");
    expect(rowButtons).toHaveLength(2);
    expect(rowButtons[0].getAttribute("aria-expanded")).toBe("false");
    expect(narrow.queryByText("Spotting")).toBeNull();

    // Expand first row
    fireEvent.click(rowButtons[0]);
    expect(rowButtons[0].getAttribute("aria-expanded")).toBe("true");
    expect(narrow.getByText("Spotting")).toBeTruthy();
    expect(narrow.getByText("Damage Taken")).toBeTruthy();
    expect(narrow.getByText("✓ Survived")).toBeTruthy();

    // Expand all via board header toggle
    const expandAllBtn = screen.getByTestId("expand-all-friendly");
    expect(expandAllBtn.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(expandAllBtn);
    expect(expandAllBtn.getAttribute("aria-pressed")).toBe("true");
    expect(expandAllBtn.textContent).toContain("Collapse all");

    // Both rows are now expanded
    const expandedRowButtons = narrow.getAllByRole("button", { expanded: true });
    expect(expandedRowButtons.length).toBeGreaterThanOrEqual(2);

    // Collapse all
    fireEvent.click(expandAllBtn);
    expect(expandAllBtn.getAttribute("aria-pressed")).toBe("false");
    expect(narrow.queryByText("Spotting")).toBeNull();
  });

  it("caps medium and narrow TagPills at 2 with a +N toggle to reveal all tags", () => {
    const match = makeMatch(true);
    render(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const friendlyBoard = screen.getByTestId("team-board-friendly");
    const medium = within(friendlyBoard.querySelector('[data-density="medium"]') as HTMLElement);

    // CaptainCarry earns > 2 tags (mvp, damage_king, reaper, scout_pro, tank, dark_horse, citadel_king, etc.)
    const plusBtn = medium.getByRole("button", { name: /^\+\d+$/ });
    expect(plusBtn.getAttribute("aria-expanded")).toBe("false");

    fireEvent.click(plusBtn);
    expect(medium.queryByRole("button", { name: /^\+\d+$/ })).toBeNull();
    const lessBtn = medium.getByRole("button", { name: "Less" });
    expect(lessBtn.getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(lessBtn);
    expect(medium.getByRole("button", { name: /^\+\d+$/ })).toBeTruthy();
  });

  it("preserves diluted chip, damage breakdown tooltip, and omits replay columns when hasReplay is false", () => {
    const replayMatch = makeMatch(true);
    const { rerender } = render(
      <PostGameView
        lang="zh"
        match={replayMatch}
        history={makeHistory(replayMatch)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const friendlyBoard = screen.getByTestId("team-board-friendly");
    const wide = within(friendlyBoard.querySelector('[data-density="wide"]') as HTMLElement);
    expect(wide.getByText("承伤")).toBeTruthy();
    expect(wide.getByText("存活")).toBeTruthy();
    expect(wide.getByText("3局均值")).toBeTruthy();
    const dmgCell = wide.getByText("195,400");
    expect(dmgCell.getAttribute("title")).toContain("穿甲 145,000");

    // Non-replay match omits replay-only columns
    const standardMatch = makeMatch(false);
    rerender(
      <PostGameView
        lang="zh"
        match={standardMatch}
        history={makeHistory(standardMatch)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const wideAfter = within(screen.getByTestId("team-board-friendly").querySelector('[data-density="wide"]') as HTMLElement);
    expect(wideAfter.queryByText("承伤")).toBeNull();
    expect(wideAfter.queryByText("存活")).toBeNull();
  });

  it("toggles the narrow history drawer and selects a match", () => {
    const match = makeMatch(true);
    const onSelectMatch = vi.fn();
    render(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={onSelectMatch}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const toggle = screen.getByTestId("history-drawer-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");

    const drawer = document.getElementById("postgame-history-drawer") as HTMLElement;
    expect(drawer).not.toBeNull();
    const rows = within(drawer)
      .getAllByRole("button")
      .filter((b) => !b.hasAttribute("aria-expanded"));
    expect(rows).toHaveLength(1);
    fireEvent.click(rows[0]);
    expect(onSelectMatch).toHaveBeenCalledWith("match-1");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("displays both Rating (0-10) and dual PR simultaneously and opens PlayerBreakdownDrawer with divergence banner", () => {
    const match = makeMatch(true);
    match.players[0] = makePlayer({
      nickname: "CaptainCarry",
      is_self: true,
      post_source: "replay",
      actual_base_xp: 2640,
      actual_classic_pr: 1180,
      actual_impact_pr: 2040,
      signal_tier: "replay_verified",
      actual_breakdown: {
        model_version: "v2",
        signal_tier: "replay_verified",
        expected_source: "wows_numbers_exact",
        classic_pr: 1180,
        impact_pr: 2040,
        base_xp_team_rank: 1,
        factors: [
          { key: "base_xp", weight: 0.4, ratio: 1.95, score_contribution: 0.78, raw: { base_xp: 2640, team_rank: 1 } },
          { key: "objectives", weight: 0.12, ratio: 1.8, score_contribution: 0.22 },
        ],
      },
    });

    render(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    // Score cells show PR micro-lines alongside 0-10 ratings
    expect(screen.getAllByTestId("row-pr-micro").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/2,040/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/1,180/).length).toBeGreaterThan(0);

    // Spotlight "Why?" button opens the shared PlayerBreakdownDrawer
    fireEvent.click(screen.getByTestId("spotlight-why-CaptainCarry"));
    const drawer = screen.getByTestId("player-breakdown-drawer");
    expect(drawer).toBeTruthy();
    expect(within(drawer).getByTestId("pr-divergence-banner")).toBeTruthy();
    expect(within(drawer).getByTestId("factor-bars")).toBeTruthy();
  });
});


describe("PostGameView replay action bar, single source header, and history indicators", () => {
  it("renders a single source token and zero-free header for a 24/24 replay match", () => {
    const match = makeMatch(true);
    match.coverage = {
      ...match.coverage,
      total_humans: 24,
      exact_count: 24,
      diluted_count: 0,
      hidden_count: 0,
      pending_count: 0,
      unresolved_count: 0,
      coverage_pct: 100,
    };
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const header = screen.getByTestId("postgame-match-header");
    const text = header.textContent ?? "";
    expect((text.match(/录像/g) || []).length).toBe(1);
    expect(text).not.toContain("隐藏 0");
    expect(text).not.toContain("等待 0");
    expect(text).not.toContain("多局稀释");
    expect(text).not.toContain("点击任意行");
    expect(text).not.toContain("已补全回放数据");
    expect(screen.queryByTestId("replay-enrichment-bar")).toBeNull();
  });

  it("shows only non-zero coverage exceptions on API matches", () => {
    const match = makeMatch(false);
    match.coverage = {
      ...match.coverage,
      total_humans: 24,
      exact_count: 22,
      diluted_count: 0,
      hidden_count: 2,
      pending_count: 0,
      unresolved_count: 0,
      coverage_pct: 92,
    };
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );

    const header = screen.getByTestId("postgame-match-header");
    const text = header.textContent ?? "";
    expect(text).toContain("2 隐藏");
    expect(text).not.toContain("等待 0");
    expect(text).not.toContain("多局稀释 0");
  });

  it("shows missing-replay action bar and manual scan / pick buttons when replay data is absent", () => {
    const match = makeMatch(false);
    const onScan = vi.fn();
    const onPick = vi.fn();
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{}}
        onScanReplay={onScan}
        onPickReplayFile={onPick}
      />
    );

    const bar = screen.getByTestId("replay-enrichment-bar");
    expect(bar.textContent).toContain("无本局回放");
    fireEvent.click(within(bar).getByText("扫描回放"));
    expect(onScan).toHaveBeenCalledWith(match);
    fireEvent.click(within(bar).getByText("选择文件…"));
    expect(onPick).toHaveBeenCalledWith(match);
  });

  it("renders no duplicate upgraded banner once replay data is attached", () => {
    const match = makeMatch(true);
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{
          [match.id]: {
            phase: "upgraded",
            dismissed: false,
            diff: {
              newlyExactCount: 5,
              unlockedHiddenCount: 2,
              undilutedCount: 3,
              resolvedPendingCount: 0,
              unlockedUnsupportedMode: false,
              hasSelfCredits: true,
              source: "auto_scan",
              upgradedAt: Date.now(),
            },
          },
        }}
      />
    );

    expect(screen.queryByTestId("replay-enrichment-bar")).toBeNull();
    expect(screen.queryByText(/已补全回放数据/)).toBeNull();
  });

  it("shows sanitized validation code for validation_rejected and hides raw detail for corrupt_replay", () => {
    const match = makeMatch(false);
    const { rerender } = render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{
          [match.id]: {
            phase: "error",
            code: "validation_rejected",
            detail: "replay_results_rejected:damage_check_failed:6/24",
          },
        }}
        onScanReplay={vi.fn()}
        onPickReplayFile={vi.fn()}
      />
    );

    const bar = screen.getByTestId("replay-enrichment-bar");
    expect(bar.textContent).toContain("服务端回放字段校验未通过");
    expect(bar.textContent).toContain("(damage_check_failed:6/24)");
    expect(bar.textContent).not.toContain("replay_results_rejected:");

    rerender(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{
          [match.id]: {
            phase: "error",
            code: "corrupt_replay",
            detail: "internal_raw_error_should_not_leak",
          },
        }}
        onScanReplay={vi.fn()}
        onPickReplayFile={vi.fn()}
      />
    );

    const barAfter = screen.getByTestId("replay-enrichment-bar");
    expect(barAfter.textContent).toContain("Failed to parse replay file");
    expect(barAfter.textContent).not.toContain("internal_raw_error_should_not_leak");
  });

  it("hides missing-replay badge and warning bar when local incomplete replay is concluded with no teammates", () => {
    const base = makeMatch(false);
    const match: LiveMatch = {
      ...base,
      coverage: {
        ...base.coverage,
        local_replay_unavailable: true,
        local_replay_unavailable_reason: "replay_incomplete_no_results",
        local_replay_file_name: "20261202_Musashi.wowsreplay",
        pending_teammate_replays: [],
      },
    };
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{
          [match.id]: {
            phase: "incomplete-replay",
            fileName: "20261202_Musashi.wowsreplay",
            filePath: "/replays/20261202_Musashi.wowsreplay",
            awaitingBattleEnd: false,
            stillWriting: false,
            waitingTeammates: [],
          },
        }}
        onScanReplay={vi.fn()}
        onPickReplayFile={vi.fn()}
      />
    );

    expect(screen.queryByTestId("replay-enrichment-bar")).toBeNull();
    expect(screen.queryByText("缺回放")).toBeNull();
    expect(screen.queryByText("重新检查回放")).toBeNull();
    expect(screen.queryByText(/补全回放可解锁/)).toBeNull();
    // Quiet inline escape hatch remains available to manually import a teammate's replay file
    expect(screen.getByText("导入回放…")).toBeTruthy();
  });

  it("shows waiting-for-teammates indicator instead of missing-replay marker when friendly teammates may upload", () => {
    const base = makeMatch(false);
    const futureWait = Math.floor(Date.now() / 1000) + 1800;
    const match: LiveMatch = {
      ...base,
      status: "post_pending",
      outcome: "unknown",
      coverage: {
        ...base.coverage,
        local_replay_unavailable: true,
        pending_teammate_replays: ["kent5g"],
        pending_teammate_count: 1,
        teammate_wait_until: futureWait,
      },
    };
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        replayScanStates={{
          [match.id]: {
            phase: "incomplete-replay",
            fileName: "20261202_Musashi.wowsreplay",
            filePath: "/replays/20261202_Musashi.wowsreplay",
            awaitingBattleEnd: false,
            stillWriting: false,
            waitingTeammates: ["kent5g"],
            waitingCount: 1,
            waitUntil: futureWait,
          },
        }}
        onScanReplay={vi.fn()}
        onPickReplayFile={vi.fn()}
      />
    );

    expect(screen.queryByTestId("history-missing-dot-match-1")).toBeNull();
    expect(screen.getAllByTestId("history-waiting-dot-match-1").length).toBeGreaterThan(0);
    const bar = screen.getByTestId("replay-enrichment-bar");
    expect(bar.textContent).toContain("等待队友回放");
    expect(bar.textContent).toContain("kent5g");
    expect(within(bar).queryByText("重新检查")).toBeNull();
    expect(screen.queryByText(/补全回放可解锁/)).toBeNull();
  });

  it("shows waiting banner on live early-exit matches and uses count-only copy for non-guildmate allies", () => {
    const base = makeMatch(false);
    const futureWait = Math.floor(Date.now() / 1000) + 1200;
    const match: LiveMatch = {
      ...base,
      status: "live",
      outcome: "unknown",
      coverage: {
        ...base.coverage,
        local_replay_unavailable: true,
        pending_teammate_replays: [],
        pending_teammate_count: 1,
        teammate_wait_until: futureWait,
      },
    };
    render(
      <PostGameView
        lang="en"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onScanReplay={vi.fn()}
        onPickReplayFile={vi.fn()}
      />
    );

    expect(screen.queryByTestId("history-missing-dot-match-1")).toBeNull();
    expect(screen.getAllByTestId("history-waiting-dot-match-1").length).toBeGreaterThan(0);
    const bar = screen.getByTestId("replay-enrichment-bar");
    expect(bar.textContent).toContain("Waiting for 1 ally replay");
    expect(bar.textContent).not.toContain("()");
  });

  it("auto-expires waiting state when teammate_wait_until is in the past and hides own-earnings prompt after squad_shared", () => {
    const base = makeMatch(false);
    const expiredMatch: LiveMatch = {
      ...base,
      coverage: {
        ...base.coverage,
        local_replay_unavailable: true,
        pending_teammate_replays: ["kent5g"],
        pending_teammate_count: 1,
        teammate_wait_until: Math.floor(Date.now() / 1000) - 60,
      },
    };
    const { rerender } = render(
      <PostGameView
        lang="zh"
        match={expiredMatch}
        history={makeHistory(expiredMatch)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onPickReplayFile={vi.fn()}
      />
    );
    expect(screen.queryByTestId("replay-enrichment-bar")).toBeNull();
    expect(screen.queryByTestId("history-waiting-dot-match-1")).toBeNull();
    expect(screen.queryByTestId("history-missing-dot-match-1")).toBeNull();

    // v0.0.7 local-only concluded fallback without server coverage flags
    const v7Match = makeMatch(false);
    rerender(
      <PostGameView
        lang="zh"
        match={v7Match}
        history={makeHistory(v7Match)}
        concludedNoReplayIds={new Set([v7Match.id])}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onPickReplayFile={vi.fn()}
      />
    );
    expect(screen.queryByTestId("replay-enrichment-bar")).toBeNull();
    expect(screen.queryByText("缺回放")).toBeNull();

    // Squad-shared replay after local concluded hides "补全个人银币/经验"
    const squadMatch = makeMatch(true);
    squadMatch.coverage.replay_source = "squad_shared";
    squadMatch.coverage.local_replay_unavailable = true;
    squadMatch.players = squadMatch.players.map((p) =>
      p.is_self ? { ...p, earned_credits: null, earned_xp: null } : p
    );
    rerender(
      <PostGameView
        lang="zh"
        match={squadMatch}
        history={makeHistory(squadMatch)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onScanReplay={vi.fn()}
      />
    );
    expect(screen.queryByText("补全个人银币/经验")).toBeNull();
  });
});

describe("PostGameView history rating & replay regenerate", () => {
  it("shows the self rating next to the outcome in the history rail", () => {
    const match = makeMatch(true);
    const history = makeHistory(match).map((h) => ({ ...h, self_actual_rating: 7.5, self_actual_color: "#0a0" }));
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={history}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );
    const rating = screen.getAllByTestId(`history-rating-${match.id}`)[0];
    expect(rating.textContent).toBe("7.5");
    expect(rating.nextElementSibling?.textContent).toBe("胜");
  });

  it("hides the history rating when none is available", () => {
    const match = makeMatch(true);
    render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
      />
    );
    expect(screen.queryByTestId(`history-rating-${match.id}`)).toBeNull();
  });

  it("renders the re-parse button for replay-backed matches and reports its status", () => {
    const match = makeMatch(true);
    match.players = match.players.map((p) =>
      p.is_self ? { ...p, earned_credits: 1_885_400, earned_xp: 1876 } : p
    );
    const onRegen = vi.fn();
    const { rerender } = render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onScanReplay={vi.fn()}
        onRegenerateFromReplay={onRegen}
      />
    );
    const btn = screen.getByTestId("replay-regenerate-button");
    expect(btn.textContent).toContain("重新解析");
    fireEvent.click(btn);
    expect(onRegen).toHaveBeenCalledWith(match);
    expect(screen.getByTestId("replay-regenerate-status").textContent).toBe("");

    const props = {
      lang: "zh" as const,
      match,
      history: makeHistory(match),
      onSelectMatch: vi.fn(),
      onTriggerPoll: vi.fn(),
      polling: false,
      onRegenerateFromReplay: onRegen,
    };
    rerender(<PostGameView {...props} replayRegenStates={{ [match.id]: { status: "running" } }} />);
    expect((screen.getByTestId("replay-regenerate-button") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("replay-regenerate-button").textContent).toContain("解析中");

    rerender(
      <PostGameView {...props} replayRegenStates={{ [match.id]: { status: "unchanged", at: Date.now() } }} />
    );
    expect(screen.getByTestId("replay-regenerate-status").textContent).toBe("已是最新");

    rerender(
      <PostGameView
        {...props}
        replayRegenStates={{ [match.id]: { status: "failed", at: Date.now(), code: "replay_not_found" } }}
      />
    );
    expect(screen.getByTestId("replay-regenerate-status").textContent).toBe("未找到本地回放文件");
  });

  it("uses the attach-earnings label when own credits/XP are missing and hides without a replay", () => {
    const match = makeMatch(true);
    match.players = match.players.map((p) => (p.is_self ? { ...p, earned_credits: null, earned_xp: null } : p));
    const { rerender } = render(
      <PostGameView
        lang="zh"
        match={match}
        history={makeHistory(match)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onScanReplay={vi.fn()}
        onRegenerateFromReplay={vi.fn()}
      />
    );
    expect(screen.getAllByText("补全个人银币/经验")).toHaveLength(1);
    expect(screen.getByTestId("replay-regenerate-button").textContent).toContain("补全个人银币/经验");

    const noReplay = makeMatch(false);
    rerender(
      <PostGameView
        lang="zh"
        match={noReplay}
        history={makeHistory(noReplay)}
        onSelectMatch={vi.fn()}
        onTriggerPoll={vi.fn()}
        polling={false}
        onRegenerateFromReplay={vi.fn()}
      />
    );
    expect(screen.queryByTestId("replay-regenerate-button")).toBeNull();
  });
});

describe("PostGameView grouped history rail", () => {
  function makeArchive(overrides: Partial<HistoryArchive> = {}): HistoryArchive {
    return {
      bounds: computeHistoryBounds(),
      groups: {},
      open: new Set(),
      counts: [3, 0, 2, 1, 1],
      supported: true,
      toggle: vi.fn(),
      reveal: vi.fn(),
      loadMore: vi.fn(),
      ...overrides,
    };
  }

  it("shows today expanded and the older groups folded with server counts", () => {
    const match = makeMatch(true);
    const archive = makeArchive();
    render(
      <PostGameView lang="zh" match={null} history={makeHistory(match)} archive={archive}
        onSelectMatch={vi.fn()} onTriggerPoll={vi.fn()} polling={false} />
    );
    const rail = screen.getAllByTestId("history-group-today")[0].parentElement as HTMLElement;
    expect(within(rail).getAllByRole("button").filter((b) => !b.hasAttribute("aria-expanded"))).toHaveLength(1);
    const week = within(rail).getByTestId("history-group-toggle-week");
    expect(week.getAttribute("aria-expanded")).toBe("false");
    expect(week.textContent).toContain("过去一周");
    expect(week.textContent).toContain("1");
    expect(within(rail).queryByTestId("history-group-toggle-year")).toBeNull(); // count 0 -> hidden
    expect(within(rail).getByTestId("history-group-toggle-older").textContent).toContain("3");
    fireEvent.click(week);
    expect(archive.toggle).toHaveBeenCalledWith("week");
    expect(screen.getAllByText("7").length).toBeGreaterThan(0); // header total = sum of counts
  });

  it("renders loaded archive rows inside an open group and pages with load more", () => {
    const match = makeMatch(true);
    const archive = makeArchive();
    const old: MatchSummaryItem = {
      ...makeHistory(match)[0],
      id: "old-1",
      started_at: archive.bounds.todayStart - 2 * 86400,
      self_actual_rating: 6.4,
    };
    const opened = makeArchive({
      open: new Set(["week"]),
      groups: { week: { items: [old], loading: false, loaded: true, hasMore: true, error: false } },
    });
    const onSelect = vi.fn();
    render(
      <PostGameView lang="en" match={null} history={makeHistory(match)} archive={opened}
        onSelectMatch={onSelect} onTriggerPoll={vi.fn()} polling={false} />
    );
    const group = screen.getAllByTestId("history-group-week")[0];
    fireEvent.click(within(group).getByTestId("history-rating-old-1"));
    expect(onSelect).toHaveBeenCalledWith("old-1");
    fireEvent.click(within(group).getByTestId("history-load-more-week"));
    expect(opened.loadMore).toHaveBeenCalledWith("week", undefined);
  });

  it("unfolds the group that holds the selected match", () => {
    const match = { ...makeMatch(true), started_at: Math.floor(Date.now() / 1000) - 40 * 86400 };
    const archive = makeArchive();
    render(
      <PostGameView lang="en" match={match} history={[]} archive={archive}
        onSelectMatch={vi.fn()} onTriggerPoll={vi.fn()} polling={false} />
    );
    expect(archive.reveal).toHaveBeenCalledWith("year");
  });

  it("hides folded groups against an older server without range support", () => {
    const match = makeMatch(true);
    render(
      <PostGameView lang="en" match={null} history={makeHistory(match)}
        archive={makeArchive({ supported: false, counts: null })}
        onSelectMatch={vi.fn()} onTriggerPoll={vi.fn()} polling={false} />
    );
    expect(screen.queryAllByTestId(/^history-group-toggle-/)).toHaveLength(0);
    expect(screen.getAllByTestId("history-group-today").length).toBeGreaterThan(0);
  });
});

describe("objective factor with no lobby captures", () => {
  const objectives = (p: Partial<RadarPlayer>, lobby?: RadarPlayer[]) =>
    normalizeBreakdownFactors(
      makePlayer({
        post_source: "replay",
        actual_breakdown: { factors: [{ key: "O", weight: 0.06, ratio: 0, contribution: 0 }] },
        ...p,
      }),
      lobby
    )[0];

  it("reads as normal when the server flags it or nobody in the lobby captured", () => {
    expect(objectives({}).neutral).toBe(false);
    const flagged = normalizeBreakdownFactors(
      makePlayer({
        actual_breakdown: {
          factors: [{ key: "O", weight: 0.06, ratio: 1, contribution: 0.06, neutral_reason: "no_lobby_objectives" }],
        },
      })
    )[0];
    expect(flagged.neutral).toBe(true);
    const zero = makePlayer({ actual_capture_points: 0, actual_dropped_capture_points: 0 });
    expect(objectives({}, [zero, zero]).neutral).toBe(true);
    expect(objectives({}, [zero, makePlayer({ actual_capture_points: 30, actual_dropped_capture_points: 0 })]).neutral).toBe(false);
    expect(objectives({}, [zero, makePlayer({})]).neutral).toBe(false); // unknown telemetry
    expect(lobbyHadNoObjectives([])).toBe(false);
  });
});

describe("ranked battles", () => {
  it("names the mode and shows a kept star only for a lost ranked battle", () => {
    const base = makeMatch(true);
    const players = base.players.map((p) => ({
      ...p, post_status: "exact" as const, actual_base_xp: p.is_self ? 1800 : 900,
    }));
    const show = (match: LiveMatch) => (
      <PostGameView lang="zh" match={match} history={makeHistory(match)} onSelectMatch={vi.fn()} onTriggerPoll={vi.fn()} polling={false} />
    );
    const lost: LiveMatch = { ...base, players, outcome: "loss", match_group: "ranked" };
    const { rerender } = render(show(lost));
    const header = () => screen.getByTestId("postgame-match-header").textContent;
    expect(screen.getByTestId("star-kept").textContent).toBe("保星");
    expect(header()).toContain("排位战");
    rerender(show({ ...lost, outcome: "win" }));
    expect(screen.queryByTestId("star-kept")).toBeNull();
    rerender(show({ ...lost, match_group: "pvp" }));
    expect(screen.queryByTestId("star-kept")).toBeNull();
    expect(header()).toContain("随机战");
  });
});
