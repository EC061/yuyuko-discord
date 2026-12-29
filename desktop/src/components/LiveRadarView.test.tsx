// @vitest-environment jsdom
import React from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Lang, LiveMatch, RadarPlayer, WinEstimate, WowsPathStatus } from "../types";
import type { LiveState } from "../lib/useLiveBattle";
import { LiveRadarView } from "./LiveRadarView";

afterEach(() => {
  cleanup();
});

const validPath: WowsPathStatus = {
  path: "/games/WoWS",
  valid: true,
  replays_dir: "/games/WoWS/replays",
  replays_enabled: true,
  detected_realm: "na",
  source: "saved",
  error: null,
  missing_items: [],
  suggested_path: null,
  has_replays_dir: true,
};

function makeMatch(friendlyHidden: number, enemyHidden: number): LiveMatch {
  return {
    id: "live-1",
    realm: "na",
    map_name: "North",
    map_display_name: "北方",
    match_group: "pvp",
    game_logic: "Domination",
    started_at: 1700000000,
    ended_at: null,
    status: "live",
    outcome: "unknown",
    rating_model_version: "v2",
    coverage: {
      total_humans: 24,
      exact_count: 0,
      diluted_count: 0,
      hidden_count: friendlyHidden + enemyHidden,
      pending_count: 24,
      unresolved_count: 0,
      unsupported_mode: false,
      coverage_pct: 0,
    },
    summary: {
      friendly: {
        total_players: 12,
        observed_count: 12 - friendlyHidden,
        hidden_count: friendlyHidden,
        avg_account_wr: 52.1,
        avg_weighted_wr: 53.0,
        avg_battles: 6200,
        avg_predicted_rating: 6.12,
        imputed_predicted_rating: 6.12,
        avg_actual_rating: null,
        actual_exact_count: 0,
      },
      enemy: {
        total_players: 12,
        observed_count: 12 - enemyHidden,
        hidden_count: enemyHidden,
        avg_account_wr: 50.4,
        avg_weighted_wr: 50.9,
        avg_battles: 5100,
        avg_predicted_rating: 5.8,
        imputed_predicted_rating: 5.8,
        avg_actual_rating: null,
        actual_exact_count: 0,
      },
      rating_diff: 0.32,
      edge: "slight_friendly",
      briefing_zh: "",
      briefing_en: "",
    },
    players: [],
  };
}

describe("LiveRadarView summary strip", () => {
  it("never renders '可见' and hides zero hidden counts", () => {
    const { rerender } = render(
      <LiveRadarView
        lang="zh"
        match={makeMatch(0, 0)}
        pathStatus={validPath}
        pathNotice={null}
        watcherActive={true}
        pathBusy={false}
        onPickWowsFolder={vi.fn()}
        onSelectWowsPath={vi.fn()}
        onDismissPathNotice={vi.fn()}
        realm="na"
        logs={[]}
        busy={false}
        onChangeRealm={vi.fn()}
        onRefresh={vi.fn()}
        onOpenReplay={vi.fn()}
      />
    );

    const strip = screen.getByTestId("radar-summary-strip");
    expect(strip.textContent).not.toContain("可见");
    expect(strip.textContent).not.toContain("隐藏");

    rerender(
      <LiveRadarView
        lang="zh"
        match={makeMatch(2, 0)}
        pathStatus={validPath}
        pathNotice={null}
        watcherActive={true}
        pathBusy={false}
        onPickWowsFolder={vi.fn()}
        onSelectWowsPath={vi.fn()}
        onDismissPathNotice={vi.fn()}
        realm="na"
        logs={[]}
        busy={false}
        onChangeRealm={vi.fn()}
        onRefresh={vi.fn()}
        onOpenReplay={vi.fn()}
      />
    );

    const stripAfter = screen.getByTestId("radar-summary-strip");
    expect(stripAfter.textContent).not.toContain("可见");
    expect(stripAfter.textContent).toContain("2 隐藏");
    expect(stripAfter.textContent).not.toContain("0 隐藏");
  });
});

describe("LiveRadarView 下等马", () => {
  const player = (nickname: string, tags: string[], team: "friendly" | "enemy" = "friendly") =>
    ({
      team, relation: team === "friendly" ? 1 : 2, is_self: false, is_bot: false, is_guildmate: false,
      account_id: nickname.length, nickname, clan_tag: "", ship_id: 1, ship_name_zh: "汉诺威",
      ship_name_en: "Hannover", ship_tier: 11, ship_type: "Battleship", ship_icon: "", hidden_profile: true,
      last_battle_time: 0, last_battle_days: 0, highlight_tags: tags,
    }) as unknown as RadarPlayer;

  it("shows the weak link with a red name and a prominent badge", () => {
    const match = { ...makeMatch(0, 0), players: [player("bro_258", ["weak_link"]), player("Topfin", [])] };
    render(
      <LiveRadarView lang="zh" match={match} pathStatus={validPath} pathNotice={null} watcherActive={true}
        pathBusy={false} onPickWowsFolder={vi.fn()} onSelectWowsPath={vi.fn()} onDismissPathNotice={vi.fn()}
        realm="na" logs={[]} busy={false} onChangeRealm={vi.fn()} onRefresh={vi.fn()} onOpenReplay={vi.fn()} />
    );
    const names = screen.getAllByTestId("weak-link-name");
    expect(names.every((n) => n.textContent === "bro_258")).toBe(true);
    expect(names[0].className).toContain("text-[var(--danger)]");
    const chip = screen.getAllByTestId("chip-weak-link")[0];
    expect(chip.className).toContain("chip-danger");
    expect(chip.textContent).toContain("下等马");
    expect(chip.querySelector("svg")).not.toBeNull();
    expect(screen.getAllByText("Topfin")[0].className).not.toContain("danger");
  });
});

describe("LiveRadarView win estimate", () => {
  const estimate: WinEstimate = {
    model_version: "we1", preliminary: false, win_probability: 0.08, room_score: -83, self_contribution: 3.5,
    damage_state: "needed", damage_target: 0.5, damage_goal: 388_000, unknown_count: 2,
  };
  const view = (match: LiveMatch | null, lang: Lang = "zh") => (
    <LiveRadarView lang={lang} match={match} pathStatus={validPath} pathNotice={null} watcherActive={true}
      pathBusy={false} onPickWowsFolder={vi.fn()} onSelectWowsPath={vi.fn()} onDismissPathNotice={vi.fn()}
      realm="na" logs={[]} busy={false} onChangeRealm={vi.fn()} onRefresh={vi.fn()} onOpenReplay={vi.fn()} />
  );
  const withEstimate = (win_estimate?: WinEstimate | null): LiveMatch => {
    const match = makeMatch(0, 0);
    return { ...match, summary: { ...match.summary, win_estimate } };
  };

  it("shows the forecast and drops the rating-gap label", () => {
    const { container } = render(view(withEstimate(estimate)));
    const card = screen.getByTestId("win-estimate-card").textContent;
    for (const text of ["−83", "天崩", "8%", "大势已去", "+3.5", "五五开至少打", "38.8万", "2 人战绩未知"]) {
      expect(card).toContain(text);
    }
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("8%");
    expect(container.textContent).not.toContain("我方小优");
  });

  it("marks stage 1 as preliminary and updates when stats finish", () => {
    const early = { ...estimate, preliminary: true, damage_state: "unavailable" as const, damage_goal: null };
    const { rerender } = render(view(withEstimate(early), "en"));
    expect(screen.getByTestId("win-estimate-card").textContent).toContain("Preliminary");
    rerender(view(withEstimate(estimate), "en"));
    expect(screen.getByTestId("win-estimate-card").textContent).not.toContain("Preliminary");
    expect(screen.getByTestId("win-estimate-card").textContent).toContain("388k");
  });

  it.each([undefined, null])("keeps the rating gap when the estimate is %s", (value) => {
    render(view(withEstimate(value)));
    expect(screen.queryByTestId("win-estimate-card")).toBeNull();
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("我方小优+0.32");
  });

  it("tells loading from missing data, and never calls either one even", () => {
    const match = makeMatch(0, 0);
    match.summary = {
      ...match.summary, edge: "even", rating_diff: 0,
      enemy: { ...match.summary.enemy, avg_predicted_rating: null },
    };
    const row = (predicted_tier: string, hidden_profile = false) =>
      ({ team: "enemy", nickname: "x", ship_type: "Cruiser", ship_tier: 10, predicted_rating: null, account_wr: null, highlight_tags: [],
        predicted_tier, hidden_profile }) as unknown as RadarPlayer;
    const strip = () => screen.getByTestId("radar-summary-strip").textContent;
    const { rerender } = render(view({ ...match, players: [row("pending")] }));
    expect(strip()).toContain("加载中");
    rerender(view({ ...match, players: [row("unavailable"), row("pending", true)] }));
    expect(strip()).toContain("暂无数据");
    expect(strip()).not.toContain("势均力敌");
  });

  it.each([null, undefined])("shows a dash when own contribution is %s", (self_contribution) => {
    render(view(withEstimate({ ...estimate, self_contribution } as WinEstimate)));
    expect(screen.getByTestId("win-estimate-card").textContent).toContain("我的胜率贡献-");
  });

  it("swaps the forecast for the live battle and marks sunk ships", () => {
    const row = (nickname: string) =>
      ({ team: "friendly", nickname, ship_id: 1, ship_type: "Cruiser", ship_tier: 10, predicted_rating: null, account_wr: null,
        highlight_tags: [], predicted_tier: "pending", hidden_profile: false }) as unknown as RadarPlayer;
    const live: LiveState = {
      view: {
        clock: 300, winProbability: 0.71, alive: { friendly: 1, enemy: 2 }, targets: [], protect: null, goal: null,
        ships: { "gone:1": { alive: false, division: 1 }, "here:1": { alive: true, division: null } },
      },
      events: [], curve: [],
    };
    const props = { ...view({ ...withEstimate(estimate), players: [row("Gone"), row("Here")] }).props, live };
    const { container } = render(<LiveRadarView {...props} />);
    expect(screen.queryByTestId("win-estimate-card")).toBeNull();
    expect(screen.getByTestId("live-battle-card").textContent).toContain("71%");
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("71%");
    expect([...container.querySelectorAll("[data-sunk]")].map((e) => e.textContent?.includes("Gone"))).toEqual([true]);
    expect(screen.getByText("车1")).toBeTruthy();
  });

  it("keeps the overlay controls reachable when no battle is running", () => {
    const [onToggle, onToggleLock] = [vi.fn(), vi.fn()];
    const show = (open: boolean, locked: boolean) => <LiveRadarView {...view(null).props} mini={{ open, locked, onToggle, onToggleLock }} />;
    const { rerender } = render(show(false, false));
    expect(screen.queryByLabelText("锁定小窗")).toBeNull();
    fireEvent.click(screen.getByLabelText("打开小窗"));
    rerender(show(true, true));
    fireEvent.click(screen.getByLabelText("解锁小窗"));
    fireEvent.click(screen.getByLabelText("关闭小窗"));
    expect([onToggle.mock.calls.length, onToggleLock.mock.calls.length]).toEqual([2, 1]);
  });

  it("shows ranked records only in ranked battles, and names the mode", () => {
    const makePlayer = (nickname: string, team: "friendly" | "enemy") =>
      ({
        team, relation: team === "friendly" ? 0 : 2, nickname, account_id: nickname.length, clan_tag: "", ship_id: 1,
        ship_name_zh: "岛风", ship_name_en: "Shimakaze", ship_tier: 10, ship_type: "Destroyer", hidden_profile: false,
        highlight_tags: [], stats_status: "ok", account_battles: 5000, account_wr: 52, ship_battles: 9, ship_wr: 50,
        predicted_rating: 5, predicted_tier: "average",
      }) as unknown as RadarPlayer;
    const players = [
      { ...makePlayer("Me", "friendly"), is_self: true, ranked_battles: 1234, ranked_wr: 55.4, ranked_ship_battles: 32, ranked_ship_wr: 50 },
      { ...makePlayer("Rookie", "enemy"), ranked_battles: 0, ranked_wr: null },
      { ...makePlayer("Secret", "enemy"), hidden_profile: true, ranked_battles: 9, ranked_wr: 99 },
    ];
    const match = { ...makeMatch(0, 0), players, match_group: "ranked" };
    match.summary = { ...match.summary, win_estimate: estimate };
    const { rerender } = render(view(match));
    expect(screen.getAllByTestId("ranked-record").map((e) => e.textContent)).toEqual(["排位55.4%1234 场", "排位没打过"]);
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("排位战");
    expect(screen.getByTestId("win-estimate-card").textContent).toContain("排位·实验");
    rerender(view({ ...match, match_group: "pvp" }));
    expect(screen.queryByTestId("ranked-record")).toBeNull();
    expect(screen.getByTestId("win-estimate-card").textContent).not.toContain("排位");
  });

  it("renders without a match", () => {
    render(view(null));
    expect(screen.queryByTestId("win-estimate-card")).toBeNull();
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("等待对局");
  });
});
