// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import {
  VIEW_CACHE_REFRESH_MS,
  VIEW_CACHE_STALE_BACKOFF_MS,
  bumpViewCacheSessionGen,
  clearAccountViewCache,
  clearAllViewCaches,
  getViewCacheSessionGen,
  isViewCacheStale,
  readViewCache,
  removeViewCache,
  removeViewCacheByPrefix,
  serverSecondsToMs,
  writeViewCache,
} from "./viewCache";

beforeEach(() => {
  window.localStorage.clear();
});

describe("viewCache", () => {
  it("persists entries scoped per account and respects the 5-minute refresh window", () => {
    const now = 1_800_000_000_000;
    const saved = writeViewCache("acc-1", "overview:en:bound", { nickname: "Alpha" }, now - 60_000);
    expect(saved.data).toEqual({ nickname: "Alpha" });

    // Readable for acc-1, isolated from acc-2
    const hit = readViewCache<{ nickname: string }>("acc-1", "overview:en:bound");
    expect(hit?.data.nickname).toBe("Alpha");
    expect(readViewCache("acc-2", "overview:en:bound")).toBeNull();

    // Fresh before 5 minutes, stale at >= 5 minutes
    expect(isViewCacheStale(hit, hit!.fetchedAt + VIEW_CACHE_REFRESH_MS - 1)).toBe(false);
    expect(isViewCacheStale(hit, hit!.fetchedAt + VIEW_CACHE_REFRESH_MS)).toBe(true);
    expect(isViewCacheStale(null, now)).toBe(true);
  });

  it("clears only the targeted account's cached entries on logout", () => {
    writeViewCache("acc-1", "festive:snapshot:default", { a: 1 });
    writeViewCache("acc-1", "recent:zh:bound:preset:7", { b: 2 });
    writeViewCache("acc-2", "festive:snapshot:default", { c: 3 });

    clearAccountViewCache("acc-1");

    expect(readViewCache("acc-1", "festive:snapshot:default")).toBeNull();
    expect(readViewCache("acc-1", "recent:zh:bound:preset:7")).toBeNull();
    expect(readViewCache("acc-2", "festive:snapshot:default")?.data).toEqual({ c: 3 });
  });

  it("removes single keys and converts server epoch seconds safely", () => {
    writeViewCache("acc-1", "k1", { ok: true });
    removeViewCache("acc-1", "k1");
    expect(readViewCache("acc-1", "k1")).toBeNull();

    expect(serverSecondsToMs(1700000000)).toBe(1700000000000);
    expect(serverSecondsToMs(0)).toBeUndefined();
    expect(serverSecondsToMs(null)).toBeUndefined();
  });

  it("blocks late async writes after session generation bumps and supports clearAll/prefix removal", () => {
    const gen = getViewCacheSessionGen();
    bumpViewCacheSessionGen();
    writeViewCache("acc-1", "festive:snapshot:default", { gold: 9999 }, undefined, gen);
    expect(readViewCache("acc-1", "festive:snapshot:default")).toBeNull();

    writeViewCache("acc-1", "feed:items:en", { items: [1] });
    writeViewCache("acc-1", "feed:items:zh", { items: [2] });
    writeViewCache("acc-2", "overview:en:bound", { nickname: "Two" });
    removeViewCacheByPrefix("acc-1", "feed:items:");
    expect(readViewCache("acc-1", "feed:items:en")).toBeNull();
    expect(readViewCache("acc-1", "feed:items:zh")).toBeNull();
    expect(readViewCache("acc-2", "overview:en:bound")).not.toBeNull();

    clearAllViewCaches();
    expect(readViewCache("acc-2", "overview:en:bound")).toBeNull();
  });

  it("applies stale-backoff when the server returned stale fetchedAt so tab switches don't loop", () => {
    const now = Date.now();
    const staleEntry = {
      fetchedAt: now - VIEW_CACHE_REFRESH_MS * 10,
      savedAt: now,
    };
    expect(isViewCacheStale(staleEntry, now + 5_000)).toBe(false);
    expect(isViewCacheStale(staleEntry, now + VIEW_CACHE_STALE_BACKOFF_MS)).toBe(true);
  });
});
