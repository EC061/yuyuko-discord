// @vitest-environment jsdom
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { SquadSpotlight } from "./PostGameSpotlight";
import type { EarnedBreakdown, PostGameSummaryResponse, RadarPlayer } from "../types";

vi.mock("../lib/bridge", async (orig) => {
  const actual = await orig<typeof import("../lib/bridge")>();
  return { ...actual, getPlayerPostGameSummary: vi.fn(), triggerPlayerPostGameSummary: vi.fn() };
});
import { getPlayerPostGameSummary, triggerPlayerPostGameSummary } from "../lib/bridge";

const BREAKDOWN: EarnedBreakdown = {
  premium_type: 2,
  credits: {
    base: 224774,
    penalty: 0,
    compensation: 0,
    enabled: true,
    premium_factor: 1.5,
    premium_amount: 112387,
    bonuses: [{ source: "CAMO_BONUS", bucket: "mod", factor: 0.2, amount: 67433 }],
    costs: { repair: 135000, ammo: 25180, camo: 0, signals: 0, boosters: 0 },
    repair_discounts: [{ source: "IDS_CLAN_SUPPLY_REPAIR_DISCOUNT", factor: -0.1 }],
    net: 244414,
  },
  xp: {
    base: 1828,
    penalty: 0,
    enabled: true,
    premium_factor: 1.65,
    premium_amount: 1188,
    bonuses: [
      { source: "FIRST_WIN", bucket: "base", factor: 0.5, amount: 1508 },
      { source: "CLAN_SUPPLY_BONUS", bucket: "base", factor: 0.03, amount: 91 },
    ],
    total: 4615,
  },
  free_xp: {
    base: 258,
    factor: 0.1,
    enabled: true,
    bonuses: [
      { source: "ITEM:4249874352", bucket: "mod", factor: 24, amount: 6192 },
      { source: "ITEM:4284870576", bucket: "mod", factor: 1, amount: 258 },
    ],
    total: 6708,
  },
};

function mkPlayer(overrides: Partial<RadarPlayer> = {}): RadarPlayer {
  return {
    nickname: "SelfPlayer",
    team: "friendly",
    is_self: true,
    is_bot: false,
    ship_id: 1,
    ship_name: "Azuma",
    ship_name_en: "Azuma",
    ship_name_zh: "吾妻",
    ship_tier: 9,
    ship_type: "Cruiser",
    account_id: 1001,
    hidden_profile: false,
    actual_rating: 7.5,
    actual_color: "#10b981",
    actual_damage: 139000,
    actual_frags: 0,
    actual_spotting: 27500,
    actual_potential: 1580000,
    actual_survived: false,
    actual_damage_received: 104000,
    actual_healed_hp_min: 42000,
    actual_max_health: 62000,
    actual_damage_breakdown: { he: 104000, ap: 12400, fire: 23000 },
    actual_received_damage_breakdown: { ap: 80000, secondary: 24000 },
    post_status: "exact",
    post_source: "replay",
    earned_xp: 4615,
    earned_credits: 244414,
    earned_free_xp: 302,
    earned_breakdown: BREAKDOWN,
    earned_source_names: {
      "ITEM:4249874352": { en: "Free XP +2,400%", zh: "全局经验+2400%" },
      "ITEM:4284870576": { en: "Bonus Package", zh: "加成包" },
    },
    highlight_tags: [],
    ...overrides,
  } as RadarPlayer;
}

function mkResp(overrides: Partial<PostGameSummaryResponse> = {}): PostGameSummaryResponse {
  return {
    match_id: "m1",
    battle_key: "bk",
    account_db_id: 1001,
    lang: "en",
    data_tier: "replay_results",
    input_revision: "rev1",
    status: "ready",
    generator_kind: "llm",
    model_id: "qwen3.8-flash-next",
    summary: {
      headline: "Ran a BBQ stand, nobody paid",
      summary: "You grilled their battleships all game.",
      claims: [{ text: "x", fact_refs: ["E1"] }],
      role_fit: { verdict: "solid", note: "ok" },
      tone: "positive",
    },
    verified_tags: [],
    ship_profile: {},
    evidence: [],
    ...overrides,
  };
}

function renderCard(p: RadarPlayer, extra: Partial<React.ComponentProps<typeof SquadSpotlight>> = {}) {
  const onOpenBreakdown = vi.fn();
  render(
    <SquadSpotlight
      title="Spotlight"
      players={[p]}
      tagMap={new Map()}
      outcome="win"
      matchId="m1"
      lang="en"
      onOpenBreakdown={onOpenBreakdown}
      {...extra}
    />
  );
  return onOpenBreakdown;
}

describe("Spotlight stat hover breakdowns", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({
      status: 200,
      ok: true,
      body: mkResp({ status: "unavailable", generator_kind: "none", summary: null }),
    });
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("shows raw credits with net, and the full in-game style breakdown on focus (portalled)", () => {
    renderCard(mkPlayer());
    const credits = screen.getByTestId("stat-credits-SelfPlayer");
    expect(credits.textContent).toBe("224,774");
    expect(screen.getByText(/^net 244/)).toBeTruthy();
    fireEvent.focus(credits);
    const pop = screen.getByRole("tooltip");
    expect(pop.parentElement).toBe(document.body);
    expect(credits.getAttribute("aria-describedby")).toBe(pop.id);
    const t = within(pop);
    expect(t.getByText("Earned (raw)")).toBeTruthy();
    expect(t.getByText("WoWS Premium ×1.5")).toBeTruthy();
    expect(t.getByText("+112,387")).toBeTruthy();
    expect(t.getByText("Repair")).toBeTruthy();
    expect(t.getByText("−135,000")).toBeTruthy();
    expect(t.getByText("Clan repair discount −10%")).toBeTruthy();
    expect(t.getByText("244,414")).toBeTruthy();
    fireEvent.keyDown(credits, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("explains ship XP and free XP, and damage dealt / taken by type", () => {
    renderCard(mkPlayer());
    fireEvent.focus(screen.getByTestId("stat-xp-SelfPlayer"));
    let t = within(screen.getByRole("tooltip"));
    expect(t.getByText("First victory +50%")).toBeTruthy();
    expect(t.getByText("Clan bonus +3%")).toBeTruthy();
    expect(t.getByText("4,615")).toBeTruthy();
    fireEvent.blur(screen.getByTestId("stat-xp-SelfPlayer"));

    fireEvent.focus(screen.getByTestId("stat-freexp-SelfPlayer"));
    t = within(screen.getByRole("tooltip"));
    expect(t.getByText(/Estimated from replay/)).toBeTruthy();
    // In-game names; the name already carries its % so it isn't repeated, else the % is appended
    expect(t.getByText("Free XP +2,400%")).toBeTruthy();
    expect(t.getByText("Bonus Package +100%")).toBeTruthy();
    fireEvent.blur(screen.getByTestId("stat-freexp-SelfPlayer"));

    fireEvent.focus(screen.getByTestId("stat-damage-SelfPlayer"));
    t = within(screen.getByRole("tooltip"));
    expect(t.getByText("104,000 · 75%")).toBeTruthy();
    fireEvent.blur(screen.getByTestId("stat-damage-SelfPlayer"));

    fireEvent.focus(screen.getByTestId("stat-taken-SelfPlayer"));
    t = within(screen.getByRole("tooltip"));
    expect(t.getByText("Healed (at least)")).toBeTruthy();
    expect(t.getByText("+42,000")).toBeTruthy();
  });

  it("colours stats against single-ship averages in Base XP, Kills, Damage order", () => {
    renderCard(
      mkPlayer({
        actual_win: true,
        actual_base_xp: 1800,
        actual_frags: 2,
        actual_breakdown: {
          expected_damage: 70000,
          expected_frags: 1,
          expected_spotting: 25000,
          expected_potential: 1600000,
          expected_raw_xp: 1000, // 1500 expected Base XP on a win → 1800/1500 = 1.20× (very good green)
          time_factor: 1,
          factors: [{ key: "X", ratio: 0.5, weight: 0.3 }],
        },
      })
    );
    // Order: Base XP first, Kills second, Damage third.
    const card = screen.getByTestId("spotlight-card-SelfPlayer");
    const html = card.innerHTML;
    expect(html.indexOf("Base XP")).toBeLessThan(html.indexOf("Kills"));
    expect(html.indexOf("Kills")).toBeLessThan(html.indexOf("DMG"));

    // Base XP uses the single-ship average (1,500 on win), ignoring class-adjusted factor X (0.5).
    expect(screen.getByTitle(/Avg 1,500 · 1\.20×/).style.color).toBe("rgb(43, 122, 11)");

    // 139k vs 70k avg (1.99×) → purple band; the coloured span sits inside the hover trigger.
    const dmg = screen.getByTestId("stat-damage-SelfPlayer");
    const colored = dmg.querySelector("span[style]") as HTMLElement;
    expect(colored.style.color).toBe("rgb(184, 50, 230)");
    expect(colored.getAttribute("title")).toBeNull(); // no native tooltip stacked on the popover
    fireEvent.focus(dmg);
    expect(within(screen.getByRole("tooltip")).getByText(/Avg 70k · 1\.99×/)).toBeTruthy();
    fireEvent.blur(dmg);
    // Spotting has no popover: a native title carries the average and ratio.
    expect(screen.getByTitle(/Avg 25k · 1\.10×/).style.color).toBe("rgb(66, 168, 0)");
    // Kills: log-scaled colour, tooltip shows the average only.
    expect(screen.getByTitle("Avg 1.00").style.color).toBe("rgb(0, 166, 153)");
  });

  it("cards use a 4-row subgrid without layout containment so headers, tags, stats and reviews line up", () => {
    renderCard(mkPlayer());
    const card = screen.getByTestId("spotlight-card-SelfPlayer");
    expect(card.className).toContain("grid-rows-subgrid");
    expect(card.className).toContain("row-span-4");
    // container-type (Tailwind `@container`) implies layout containment, which disables subgrid.
    expect(card.className.split(/\s+/)).not.toContain("@container");
    expect(card.parentElement!.className).toContain("grid-rows-[auto_auto_auto_auto]");
  });

  it("renders the AI review headline on its own full-width row below the model and action controls", async () => {
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce({ status: 200, ok: true, body: mkResp() });
    renderCard(mkPlayer(), { isAdmin: true });
    const heading = await screen.findByRole("heading", { level: 4, name: "Ran a BBQ stand, nobody paid" });
    const regenBtn = screen.getByTestId("spotlight-ai-regenerate-SelfPlayer");
    const backBtn = screen.getByTestId("spotlight-ai-back-SelfPlayer");
    // Controls sit in their own toolbar sibling, never sharing a flex row with the headline.
    expect(heading.parentElement).not.toBe(regenBtn.parentElement);
    expect(heading.parentElement).not.toBe(backBtn.parentElement);
  });

  it("hover opens after a short delay; stats never open the rating drawer but the rating does", () => {
    vi.useFakeTimers();
    const onOpen = renderCard(mkPlayer());
    const dmg = screen.getByTestId("stat-damage-SelfPlayer");
    fireEvent.mouseEnter(dmg);
    expect(screen.queryByRole("tooltip")).toBeNull();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.keyDown(dmg, { key: "Enter" });
    fireEvent.keyDown(dmg, { key: " " });
    fireEvent.click(dmg);
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("spotlight-rating-SelfPlayer"));
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("clicks inside a pinned popover never open the drawer; Escape anywhere closes it", () => {
    const onOpen = renderCard(mkPlayer());
    fireEvent.click(screen.getByTestId("stat-credits-SelfPlayer"));
    const pop = screen.getByRole("tooltip");
    fireEvent.click(within(pop).getByText("Repair"));
    expect(onOpen).not.toHaveBeenCalled();
    expect(screen.getByRole("tooltip")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();
    // Tap pin then outside tap closes
    fireEvent.click(screen.getByTestId("stat-credits-SelfPlayer"));
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("falls back to the plain net credits cell without a credits breakdown", () => {
    renderCard(mkPlayer({ earned_breakdown: { premium_type: 0 } }));
    expect(screen.queryByTestId("stat-credits-SelfPlayer")).toBeNull();
    expect(screen.getByText("Credits")).toBeTruthy();
  });

  it("renders plain stats without breakdown data (teammates, older matches)", () => {
    renderCard(
      mkPlayer({
        is_self: false,
        earned_breakdown: null,
        earned_free_xp: null,
        actual_received_damage_breakdown: null,
      })
    );
    expect(screen.queryByTestId("stat-credits-SelfPlayer")).toBeNull();
    expect(screen.queryByTestId("stat-freexp-SelfPlayer")).toBeNull();
    expect(screen.queryByTestId("stat-taken-SelfPlayer")).toBeNull();
    expect(screen.getByText("Credits")).toBeTruthy();
  });
});

describe("Admin AI regenerate", () => {
  beforeEach(() => {
    vi.mocked(getPlayerPostGameSummary).mockReset();
    vi.mocked(triggerPlayerPostGameSummary).mockReset();
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({ status: 200, ok: true, body: mkResp() });
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  async function mountReady(isAdmin: boolean) {
    renderCard(mkPlayer(), { isAdmin });
    await act(async () => {});
    expect(screen.getByText("Ran a BBQ stand, nobody paid")).toBeTruthy();
  }

  it("is hidden for non-admins", async () => {
    await mountReady(false);
    expect(screen.queryByTestId("spotlight-ai-regenerate-SelfPlayer")).toBeNull();
  });

  it("forces a regenerate, keeps the old review while pending, then swaps in the new one", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await mountReady(true);
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 202,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null, regenerating: true }),
    });
    vi.mocked(getPlayerPostGameSummary)
      .mockResolvedValueOnce({ status: 200, ok: true, body: mkResp({ status: "pending", generator_kind: "none", summary: null }) })
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        body: mkResp({ summary: { ...mkResp().summary!, headline: "Fresh roast just dropped" } }),
      });
    const btn = screen.getByTestId("spotlight-ai-regenerate-SelfPlayer");
    await act(async () => {
      fireEvent.click(btn);
      fireEvent.click(btn);
    });
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(triggerPlayerPostGameSummary)).toHaveBeenCalledWith("m1", 1001, "en", { force: true });
    expect(screen.getByText("Ran a BBQ stand, nobody paid")).toBeTruthy();
    expect(screen.getByText("Regenerating…")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Ran a BBQ stand, nobody paid")).toBeTruthy();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Fresh roast just dropped")).toBeTruthy();
    expect(screen.getByText("Regenerate")).toBeTruthy();
  });

  it("a WS summary_ready push mid-regenerate applies the review and clears the spinner", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const onOpenBreakdown = vi.fn();
    const props = {
      title: "Spotlight",
      players: [mkPlayer()],
      tagMap: new Map(),
      outcome: "win",
      matchId: "m1",
      lang: "en" as const,
      onOpenBreakdown,
      isAdmin: true,
    };
    const { rerender } = render(<SquadSpotlight {...props} />);
    await act(async () => {});
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 202,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null }),
    });
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({
      status: 200,
      ok: true,
      body: mkResp({ summary: { ...mkResp().summary!, headline: "Pushed over the socket" } }),
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-regenerate-SelfPlayer"));
    });
    expect(screen.getByText("Regenerating…")).toBeTruthy();
    rerender(
      <SquadSpotlight
        {...props}
        summaryReadySignal={{ match_id: "m1", account_db_id: 1001, lang: "en", status: "ready", nonce: 1 }}
      />
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Pushed over the socket")).toBeTruthy();
    expect(screen.getByText("Regenerate")).toBeTruthy();
  });

  it("shows the admin quota message on 429 and hides Retry for admins on fallback", async () => {
    vi.mocked(getPlayerPostGameSummary).mockReset();
    vi.mocked(getPlayerPostGameSummary).mockResolvedValue({
      status: 200,
      ok: true,
      body: mkResp({ status: "failed_cooldown", generator_kind: "deterministic_v2", model_id: "deterministic_v2" }),
    });
    renderCard(mkPlayer(), { isAdmin: true, autoGenerateSelf: true });
    await act(async () => {});
    expect(screen.queryByTestId("spotlight-ai-retry-SelfPlayer")).toBeNull();
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({ status: 429, ok: false, body: null as never });
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-regenerate-SelfPlayer"));
    });
    expect(screen.getByText("Regenerate limit reached — try again later.")).toBeTruthy();
  });

  it("reports a restored (unchanged) review as a failed regenerate and shows 403 text", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await mountReady(true);
    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({
      status: 202,
      ok: true,
      body: mkResp({ status: "pending", generator_kind: "none", summary: null }),
    });
    vi.mocked(getPlayerPostGameSummary).mockResolvedValueOnce({ status: 200, ok: true, body: mkResp() });
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-regenerate-SelfPlayer"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(screen.getByText("Regenerate failed — kept the previous review.")).toBeTruthy();

    vi.mocked(triggerPlayerPostGameSummary).mockResolvedValueOnce({ status: 403, ok: false, body: null as never });
    await act(async () => {
      fireEvent.click(screen.getByTestId("spotlight-ai-regenerate-SelfPlayer"));
    });
    expect(screen.getByText("Only admins can regenerate AI reviews.")).toBeTruthy();
  });
});
