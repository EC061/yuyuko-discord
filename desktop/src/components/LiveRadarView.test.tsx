// @vitest-environment jsdom
import React from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Lang, LiveMatch, RadarPlayer, WinEstimate, WowsPathStatus } from "../types";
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

  it("never calls an unloaded match even", () => {
    const match = makeMatch(0, 0);
    match.summary = {
      ...match.summary, edge: "even", rating_diff: 0,
      friendly: { ...match.summary.friendly, avg_predicted_rating: null },
      enemy: { ...match.summary.enemy, avg_predicted_rating: null },
    };
    render(view(match));
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("加载中");
    expect(screen.getByTestId("radar-summary-strip").textContent).not.toContain("势均力敌");
  });

  it("renders without a match", () => {
    render(view(null));
    expect(screen.queryByTestId("win-estimate-card")).toBeNull();
    expect(screen.getByTestId("radar-summary-strip").textContent).toContain("等待对局");
  });
});
