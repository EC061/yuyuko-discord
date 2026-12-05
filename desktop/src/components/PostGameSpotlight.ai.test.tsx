// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { SquadSpotlight } from "./PostGameSpotlight";
import type { PostGameSummaryResponse, RadarPlayer } from "../types";

vi.mock("../lib/bridge", async (orig) => {
  const actual = await orig<typeof import("../lib/bridge")>();
  return {
    ...actual,
    getPlayerPostGameSummary: vi.fn(),
    triggerPlayerPostGameSummary: vi.fn(),
  };
});

import { getPlayerPostGameSummary, triggerPlayerPostGameSummary } from "../lib/bridge";

function mkPlayer(overrides: Partial<RadarPlayer> = {}): RadarPlayer {
  return {
    nickname: "SelfPlayer",
    clan_tag: "CLAN",
    team: "friendly",
    is_self: true,
    is_bot: false,
    ship_id: 1,
    ship_name: "Minotaur",
    ship_name_en: "Minotaur",
    ship_name_zh: "米诺陶",
    ship_tier: 10,
    ship_type: "Cruiser",
    ship_nation: "uk",
    account_id: 1001,
    hidden_profile: false,
    battles: 100,
    win_rate: 55,
    avg_damage: 80000,
    pr: 1500,
    pr_color: "#22c55e",
    predicted_rating: 6.5,
    predicted_color: "#22c55e",
    actual_rating: 8.1,
    actual_color: "#10b981",
    actual_damage: 112000,
    actual_frags: 2,
    actual_spotting: 25000,
    actual_potential: 900000,
    actual_survived: true,
    post_status: "exact",
    highlight_tags: [],
    ...overrides,
  } as RadarPlayer;
}

function mkResp(overrides: Partial<PostGameSummaryResponse> = {}): PostGameSummaryResponse {
  return {
    match_id: "m1",
    battle_key: "arena:na:rk:1",
    account_db_id: 1001,
    lang: "en",
    data_tier: "replay_results",
    input_revision: "rev1",
    status: "ready",
    generator_kind: "llm",
    model_id: "qwen3.8-flash-next",
    summary: {
      headline: "Minotaur carries with radar ambushes",
      summary: "Strong AP damage and DD control.",
      claims: [{ text: "Dealt 112k damage with 2 frags", fact_refs: ["E1"] }],
      role_fit: { verdict: "exemplary", note: "Text-book radar CL play." },
      coaching_tip: "Keep an island escape angle.",
      tone: "positive",
    },
    verified_tags: ["mvp"],
    ship_profile: {},
    evidence: [],
    ...overrides,
  };
}

describe("PostGameSpotlight AI Review", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // Default mount cache check returns uncached/unavailable so click tests start in short view
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({
      status: 200,
      ok: true,
      body: mkResp({ status: "unavailable", llm_enabled: true, generator_kind: "none", model_id: "", summary: null }),
    });
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("shows AI Review button only for exact self/friendly players and not enemy players", () => {
    const selfP = mkPlayer({ nickname: "SelfPlayer", team: "friendly", is_self: true });
    const enemyP = mkPlayer({ nickname: "EnemyPlayer", team: "enemy", is_self: false, account_id: 2002 });
    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP, enemyP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    expect(screen.getByTestId("spotlight-ai-review-SelfPlayer")).toBeTruthy();
    expect(screen.queryByTestId("spotlight-ai-review-EnemyPlayer")).toBeNull();
  });

  it("transitions pending -> ready via polling and renders headline, body and model label (no role-fit line)", async () => {
    vi.useFakeTimers();
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 202,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null }),
    });

    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      await Promise.resolve();
    });

    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ status: "ready", generator_kind: "llm" }),
    });

    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("Generating…")).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3600);
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
    expect(screen.getByText("Qwen 3.8 Flash")).toBeTruthy();
    // Title + body only: a legacy cached role-fit note is never rendered
    expect(screen.queryByText(/Text-book radar CL play/)).toBeNull();
  });

  it("toggles back to short comment and reopens cached AI review with zero extra fetches", async () => {
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ status: "ready", generator_kind: "llm" }),
    });

    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledTimes(1);

    // Legacy cached summaries may still carry coaching_tip: it is never rendered
    expect(screen.queryByText("Coaching tip")).toBeNull();
    expect(screen.queryByText(/战术建议/)).toBeNull();
    expect(screen.queryByText("Keep an island escape angle.")).toBeNull();

    fireEvent.click(screen.getByTestId("spotlight-ai-back-SelfPlayer"));
    expect(screen.queryByText("Minotaur carries with radar ambushes")).toBeNull();
    expect(screen.getByTestId("spotlight-ai-view-SelfPlayer")).toBeTruthy();

    // Toggle back to AI view without triggering another API call
    const getCountBefore = vi.mocked(getPlayerPostGameSummary).mock.calls.length;
    fireEvent.click(screen.getByTestId("spotlight-ai-view-SelfPlayer"));
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
    expect(screen.queryByText("Keep an island escape angle.")).toBeNull();
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(getPlayerPostGameSummary)).toHaveBeenCalledTimes(getCountBefore);
  });

  it("never displays non-LLM feedback when LLM is disabled/unavailable", async () => {
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({
        status: "unavailable",
        llm_enabled: false,
        generator_kind: "none",
        model_id: "",
        summary: null,
      }),
    });

    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("AI review not enabled")).toBeTruthy();
    expect(screen.queryByText("Minotaur carries with radar ambushes")).toBeNull();
  });

  it("restarts polling when clicking Refresh after timeout and still pending", async () => {
    vi.useFakeTimers();
    const selfP = mkPlayer();
    const pendingRes = {
      status: 200,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null }),
    };
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 202,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null }),
    });
    // Exhaust all 180 poll attempts + 1 pending Refresh GET, then resolve ready on the resumed poll
    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      await Promise.resolve();
    });
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue(pendingRes);

    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });

    // Advance past 180 poll attempts so timeout triggers
    await act(async () => {
      await vi.advanceTimersByTimeAsync(181 * 3600);
    });
    expect(screen.getByText("Refresh")).toBeTruthy();

    // Refresh GET still returns pending, then next poll returns ready
    vi.mocked(getPlayerPostGameSummary)
      .mockResolvedValueOnce(pendingRes)
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        body: mkResp({ status: "ready", generator_kind: "llm" }),
      });

    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("Generating…")).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3600);
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
  });

  it("shows fallback review with Fallback badge only when endpoint failed (failed_cooldown)", async () => {
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({
        status: "failed_cooldown",
        llm_enabled: true,
        generator_kind: "deterministic_v2",
        model_id: "deterministic_v2",
      }),
    });

    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
    expect(screen.getByText("Fallback")).toBeTruthy();
    expect(screen.getByTestId("spotlight-ai-back-SelfPlayer")).toBeTruthy();
    expect(screen.getByTestId("spotlight-ai-retry-SelfPlayer")).toBeTruthy();
  });

  it("auto-generates AI summary for self on fresh matches without clicking, but stays on-click for historic matches", async () => {
    const selfP = mkPlayer({ nickname: "SelfPlayer", is_self: true, account_id: 1001 });
    const mateP = mkPlayer({ nickname: "MatePlayer", is_self: false, account_id: 1002 });

    // 1. Historic match (autoGenerateSelf=false): checks cache only, does NOT auto-POST
    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP, mateP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m_old"
        lang="en"
        autoGenerateSelf={false}
      />
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(vi.mocked(triggerPlayerPostGameSummary)).not.toHaveBeenCalled();

    cleanup();
    vi.clearAllMocks();
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({
      status: 200,
      ok: true,
      body: mkResp({
        match_id: "m_fresh",
        status: "unavailable",
        llm_enabled: true,
        generator_kind: "none",
        model_id: "",
        summary: null,
      }),
    });
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ match_id: "m_fresh", status: "ready", generator_kind: "llm" }),
    });

    // 2. Fresh match (autoGenerateSelf=true): auto-POSTs ONLY for self, displays ready review
    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP, mateP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m_fresh"
        lang="en"
        autoGenerateSelf={true}
      />
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledWith("m_fresh", 1001, "en");
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
  });

  it("refreshes immediately when WebSocket summaryReadySignal arrives", async () => {
    const selfP = mkPlayer();
    const { rerender } = render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
        summaryReadySignal={null}
      />
    );
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.queryByText("Minotaur carries with radar ambushes")).toBeNull();

    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ status: "ready", generator_kind: "llm" }),
    });
    await act(async () => {
      rerender(
        <SquadSpotlight
          title="Spotlight"
          players={[selfP]}
          tagMap={new Map()}
          outcome="win"
          matchId="m1"
          lang="en"
          summaryReadySignal={{ match_id: "m1", account_db_id: 1001, lang: "en", status: "ready", nonce: 1 }}
        />
      );
      await Promise.resolve();
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();
  });

  it("clicking or pressing Enter on review controls does not open player breakdown drawer", async () => {
    const selfP = mkPlayer();
    const onOpenBreakdown = vi.fn();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ status: "ready", generator_kind: "llm" }),
    });

    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
        onOpenBreakdown={onOpenBreakdown}
      />
    );

    const whyArea = screen.getByTestId("spotlight-why-SelfPlayer");
    const aiBtn = screen.getByTestId("spotlight-ai-review-SelfPlayer");
    expect(whyArea.contains(aiBtn)).toBe(false);
    fireEvent.keyDown(aiBtn, { key: "Enter" });
    await act(async () => {
      fireEvent.click(aiBtn);
    });
    expect(onOpenBreakdown).not.toHaveBeenCalled();

    const backBtn = screen.getByTestId("spotlight-ai-back-SelfPlayer");
    expect(whyArea.contains(backBtn)).toBe(false);
    fireEvent.keyDown(backBtn, { key: "Enter" });
    fireEvent.click(backBtn);
    expect(onOpenBreakdown).not.toHaveBeenCalled();

    // Clicking the card stats body itself still opens the breakdown drawer
    fireEvent.click(whyArea);
    expect(onOpenBreakdown).toHaveBeenCalledTimes(1);
  });

  it("resets AI review view when matchId changes", async () => {
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 200,
      ok: true,
      body: mkResp({ status: "ready", generator_kind: "llm" }),
    });

    const { rerender } = render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText("Minotaur carries with radar ambushes")).toBeTruthy();

    rerender(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m2"
        lang="en"
      />
    );
    expect(screen.queryByText("Minotaur carries with radar ambushes")).toBeNull();
    expect(screen.getByTestId("spotlight-ai-review-SelfPlayer")).toBeTruthy();
  });

  it("displays explicit quota error on HTTP 429", async () => {
    const selfP = mkPlayer();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 429,
      ok: false,
      body: {} as PostGameSummaryResponse,
    });
    render(
      <SquadSpotlight
        title="Spotlight"
        players={[selfP]}
        tagMap={new Map()}
        outcome="win"
        matchId="m1"
        lang="en"
      />
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-review-SelfPlayer"));
    });
    expect(screen.getByText(/quota reached/i)).toBeTruthy();
  });
});
