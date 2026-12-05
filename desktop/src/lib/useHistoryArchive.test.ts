// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { MatchSummaryItem } from "../types";
import { HISTORY_PAGE_SIZE, useHistoryArchive } from "./useHistoryArchive";

const row = (id: string, started_at: number) => ({ id, started_at }) as MatchSummaryItem;

describe("useHistoryArchive", () => {
  it("loads a folded group on open, pages with a keyset cursor, and applies live projections", async () => {
    const old = Math.floor(Date.now() / 1000) - 3 * 86400;
    const page1 = Array.from({ length: HISTORY_PAGE_SIZE }, (_, i) => row(`m${i}`, old - i));
    const request = vi.fn(async (path: string) => {
      if (path.includes("/counts")) return { ok: true, body: { counts: [0, 0, 0, 51, 0] } };
      if (path.includes("before_id")) return { ok: true, body: { matches: [row("last", old - 999)] } };
      return { ok: true, body: { matches: page1 } };
    }) as any;
    const { result } = renderHook(() => useHistoryArchive({ enabled: true, request, headKey: "x" }));
    await waitFor(() => expect(result.current.counts).toEqual([0, 0, 0, 51, 0]));

    act(() => result.current.toggle("week"));
    await waitFor(() => expect(result.current.groups.week?.items).toHaveLength(HISTORY_PAGE_SIZE));
    const first = request.mock.calls.find((c: string[]) => c[0].includes("since="))[0] as string;
    const b = result.current.bounds;
    expect(first).toContain(`since=${b.weekStart}`);
    expect(first).toContain(`until=${b.todayStart}`);
    expect(result.current.groups.week?.hasMore).toBe(true);

    act(() => result.current.loadMore("week"));
    await waitFor(() => expect(result.current.groups.week?.items).toHaveLength(HISTORY_PAGE_SIZE + 1));
    const paged = request.mock.calls.at(-1)[0] as string;
    expect(paged).toContain(`before_started=${old - (HISTORY_PAGE_SIZE - 1)}`);
    expect(paged).toContain(`before_id=m${HISTORY_PAGE_SIZE - 1}`);
    expect(result.current.groups.week?.hasMore).toBe(false);

    act(() => result.current.apply((items) => items.map((i) => (i.id === "m0" ? { ...i, outcome: "loss" } : i))));
    expect(result.current.groups.week?.items[0].outcome).toBe("loss");
  });

  it("drops responses that arrive after a reset", async () => {
    let resolve: (v: unknown) => void = () => {};
    const request = vi.fn((path: string) =>
      path.includes("/counts")
        ? Promise.resolve({ ok: true, body: { counts: [0, 0, 0, 0, 0] } })
        : new Promise((r) => {
            resolve = r;
          })
    ) as any;
    const { result } = renderHook(() => useHistoryArchive({ enabled: true, request, headKey: "x" }));
    act(() => result.current.toggle("month"));
    await waitFor(() => expect(result.current.groups.month?.loading).toBe(true));
    act(() => result.current.reset());
    await act(async () => resolve({ ok: true, body: { matches: [row("stale", 1)] } }));
    expect(result.current.groups.month).toBeUndefined();
    expect(result.current.open.size).toBe(0);
  });
});
