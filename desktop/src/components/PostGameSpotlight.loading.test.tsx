// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { PostGameSummaryResponse, RadarPlayer } from "../types";

vi.mock("../lib/bridge", async (orig) => {
  const actual = await orig<typeof import("../lib/bridge")>();
  return { ...actual, getPlayerPostGameSummary: vi.fn(), triggerPlayerPostGameSummary: vi.fn() };
});
vi.mock("../lib/postgameComments", () => ({
  composeComment: () => ({ text: "PROGRAMMATIC COMMENT", key: "k" }),
}));
import { getPlayerPostGameSummary, triggerPlayerPostGameSummary } from "../lib/bridge";
import { SquadSpotlight } from "./PostGameSpotlight";

const P = {
  nickname: "Me", team: "friendly", is_self: true, is_bot: false, ship_id: 1, ship_name: "Azuma",
  ship_name_en: "Azuma", ship_name_zh: "吾妻", ship_tier: 9, ship_type: "Cruiser", account_id: 1001,
  hidden_profile: false, actual_rating: 7.5, actual_color: "#00a699", actual_damage: 1, actual_frags: 0,
  post_status: "exact", highlight_tags: [],
} as unknown as RadarPlayer;

function resp(over: Partial<PostGameSummaryResponse>): PostGameSummaryResponse {
  return {
    match_id: "m1", battle_key: "bk", account_db_id: 1001, lang: "en", data_tier: "wg_api_exact",
    input_revision: "r", status: "ready", generator_kind: "llm", model_id: "qwen3.8-flash-next", llm_enabled: true,
    summary: { headline: "LLM HEADLINE", summary: "llm story", claims: [], role_fit: { verdict: "solid", note: "n" }, tone: "positive" },
    verified_tags: [], ship_profile: {}, evidence: [], ...over,
  };
}
const ok = (body: PostGameSummaryResponse) => ({ status: 200, ok: true, body });

function mount(auto: boolean) {
  render(
    <SquadSpotlight title="t" players={[P]} tagMap={new Map()} outcome="win" matchId="m1" lang="en" autoGenerateSelf={auto} />
  );
}

beforeEach(() => {
  vi.mocked(getPlayerPostGameSummary).mockReset();
  vi.mocked(triggerPlayerPostGameSummary).mockReset();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("fresh post-game AI review is loading-first", () => {
  it("shows a loading state (no programmatic comment) until the LLM review arrives", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const unavailable = resp({ status: "unavailable", generator_kind: "none", summary: null });
    vi.mocked(getPlayerPostGameSummary)
      .mockResolvedValueOnce(ok(unavailable))
      .mockResolvedValueOnce(ok(resp({})));
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce(
      { status: 202, ok: true, body: resp({ status: "pending", generator_kind: "none", summary: null }) } as never
    );
    mount(true);
    expect(screen.getByTestId("spotlight-ai-loading-Me")).toBeTruthy();
    expect(screen.queryByText("PROGRAMMATIC COMMENT")).toBeNull();
    await act(async () => {});
    expect(screen.getByTestId("spotlight-ai-loading-Me")).toBeTruthy();
    expect(screen.queryByText("PROGRAMMATIC COMMENT")).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("LLM HEADLINE")).toBeTruthy();
    expect(screen.queryByTestId("spotlight-ai-loading-Me")).toBeNull();
    expect(screen.queryByTestId("spotlight-ai-fallback-Me")).toBeNull();
  });

  it("LLM unavailable → programmatic comment with a fallback indicator", async () => {
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce(ok(resp({ status: "unavailable", generator_kind: "none", summary: null })));
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce(ok(resp({ status: "unavailable", generator_kind: "none", summary: null })) as never);
    mount(true);
    await act(async () => {});
    expect(screen.getByText("PROGRAMMATIC COMMENT")).toBeTruthy();
    expect(screen.getByTestId("spotlight-ai-fallback-Me").textContent).toContain("AI failed");
  });

  it("network failure and disabled LLM also fall back instead of loading forever", async () => {
    vi.mocked(getPlayerPostGameSummary).mockRejectedValueOnce(new Error("net"));
    mount(true);
    await act(async () => {});
    expect(screen.getByText("PROGRAMMATIC COMMENT")).toBeTruthy();
    expect(screen.getByTestId("spotlight-ai-fallback-Me")).toBeTruthy();
    cleanup();
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce(ok(resp({ status: "unavailable", generator_kind: "none", summary: null, llm_enabled: false })));
    mount(true);
    await act(async () => {});
    expect(screen.getByText("PROGRAMMATIC COMMENT")).toBeTruthy();
    expect(screen.getByTestId("spotlight-ai-fallback-Me")).toBeTruthy();
  });

  it("LLM failed with a deterministic fallback summary → that summary with the fallback chip", async () => {
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce(
      ok(resp({ status: "failed_cooldown", generator_kind: "deterministic_v2", model_id: "deterministic_v2" }))
    );
    mount(true);
    await act(async () => {});
    expect(screen.getByText("LLM HEADLINE")).toBeTruthy();
    expect(screen.getByText("Fallback")).toBeTruthy();
    // Going back to the short view shows the comment without the auto-fallback chip
    fireEvent.click(screen.getByTestId("spotlight-ai-back-Me"));
    expect(screen.getByText("PROGRAMMATIC COMMENT")).toBeTruthy();
    expect(screen.queryByTestId("spotlight-ai-loading-Me")).toBeNull();
  });

  it("historic matches keep the programmatic comment immediately", async () => {
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce(ok(resp({ status: "unavailable", generator_kind: "none", summary: null })));
    mount(false);
    expect(screen.getByText("PROGRAMMATIC COMMENT")).toBeTruthy();
    await act(async () => {});
    expect(screen.queryByTestId("spotlight-ai-fallback-Me")).toBeNull();
    expect(triggerPlayerPostGameSummary).not.toHaveBeenCalled();
  });

  it("while the replay is still attaching (fresh, auto-generate held back) the card already shows loading", async () => {
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue(ok(resp({ status: "unavailable", generator_kind: "none", summary: null })));
    render(
      <SquadSpotlight title="t" players={[P]} tagMap={new Map()} outcome="win" matchId="m1" lang="en"
        autoGenerateSelf={false} freshPostGame />
    );
    await act(async () => {});
    expect(screen.getByTestId("spotlight-ai-loading-Me")).toBeTruthy();
    expect(screen.queryByText("PROGRAMMATIC COMMENT")).toBeNull();
    expect(triggerPlayerPostGameSummary).not.toHaveBeenCalled();
  });
});
