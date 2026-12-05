// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LiveMatch, ReplayScanOutcome, WowsPathStatus } from "../types";
import { makeMatch } from "./replayAttach.fixtures";

const bridge = vi.hoisted(() => ({
  isTauriRuntime: vi.fn(() => true),
  scanReplayForMatch: vi.fn(),
  apiRequest: vi.fn(),
  inspectReplayForMatch: vi.fn(),
  pickReplayFileDialog: vi.fn(),
}));
vi.mock("./bridge", () => bridge);

import { REGENERATE_COOLDOWN_MS, useReplayAttach } from "./replayAttach";

const VALID_PATH: WowsPathStatus = {
  path: "C:/Games/WoWS",
  valid: true,
  replays_dir: "C:/Games/WoWS/replays",
  replays_enabled: true,
  detected_realm: "na",
  source: "test",
  error: null,
  missing_items: [],
  suggested_path: null,
  has_replays_dir: true,
};

const FOUND: ReplayScanOutcome = {
  status: "found",
  replay_path: "C:/Games/WoWS/replays/a.wowsreplay",
  file_name: "a.wowsreplay",
  fingerprint: "fp1",
  client_version: "14,0,0,1",
  arena_unique_id: "123",
  replay_header: {} as any,
  results_json: "{}",
  diagnostics: {} as any,
};

function setup(pathStatus: WowsPathStatus = VALID_PATH) {
  const onMatchUpgraded = vi.fn();
  const pushLog = vi.fn();
  const hook = renderHook(() =>
    useReplayAttach({
      pathStatus,
      autoScanEnabled: false,
      lang: "zh",
      isAnotherBattleLive: () => false,
      onMatchUpgraded,
      pushLog,
    })
  );
  return { hook, onMatchUpgraded, pushLog };
}

async function regen(hook: ReturnType<typeof setup>["hook"], match: LiveMatch) {
  await act(async () => {
    await hook.result.current.regenerateFromReplay(match);
  });
}

describe("useReplayAttach.regenerateFromReplay", () => {
  beforeEach(() => {
    localStorage.clear();
    bridge.isTauriRuntime.mockReturnValue(true);
    bridge.scanReplayForMatch.mockReset();
    bridge.apiRequest.mockReset();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("re-uploads the local replay, reports updated, and enforces a cooldown", async () => {
    const match = makeMatch(true);
    const updated = { ...match, players: match.players.map((p) => ({ ...p })) };
    bridge.scanReplayForMatch.mockResolvedValue(FOUND);
    bridge.apiRequest.mockResolvedValue({ ok: true, status: 200, body: { match: updated, attachment: { state: "applied" } } });
    const { hook, onMatchUpgraded } = setup();

    await regen(hook, match);
    expect(bridge.apiRequest).toHaveBeenCalledWith(
      "POST",
      `/api/v1/radar/matches/${match.id}/replay-results`,
      expect.objectContaining({ source: "manual", results_json: "{}", arena_unique_id: "123" })
    );
    expect(onMatchUpgraded).toHaveBeenCalledWith(updated);
    expect(hook.result.current.regenStates[match.id]?.status).toBe("updated");
    // Never touches the auto-scan state machine
    expect(hook.result.current.scanStates[match.id]).toBeUndefined();

    await regen(hook, match);
    expect(bridge.scanReplayForMatch).toHaveBeenCalledTimes(1);

    vi.useFakeTimers({ now: Date.now() + REGENERATE_COOLDOWN_MS + 1 });
    await regen(hook, match);
    expect(bridge.scanReplayForMatch).toHaveBeenCalledTimes(2);
  });

  it("maps already_applied to unchanged", async () => {
    const match = makeMatch(true);
    bridge.scanReplayForMatch.mockResolvedValue(FOUND);
    bridge.apiRequest.mockResolvedValue({
      ok: true,
      status: 200,
      body: { match, attachment: { state: "already_applied" } },
    });
    const { hook } = setup();
    await regen(hook, match);
    expect(hook.result.current.regenStates[match.id]?.status).toBe("unchanged");
  });

  it("reports missing local replay, pending writes and unconfigured paths without uploading", async () => {
    const match = makeMatch(true);
    const { hook } = setup();

    bridge.scanReplayForMatch.mockResolvedValueOnce({
      status: "failed",
      reason: "replay_not_found",
      terminal: false,
      replay_path: null,
      file_name: null,
      diagnostics: { files_seen: 3 } as any,
    });
    await regen(hook, match);
    expect(hook.result.current.regenStates[match.id]).toMatchObject({ status: "failed", code: "replay_not_found" });

    bridge.scanReplayForMatch.mockResolvedValueOnce({
      status: "pending",
      reason: "replay_not_found",
      replay_path: null,
      file_name: null,
      retry_after_ms: 1000,
      diagnostics: {} as any,
    });
    await regen(hook, match);
    expect(hook.result.current.regenStates[match.id]).toMatchObject({ status: "failed", code: "replay_pending" });
    expect(bridge.apiRequest).not.toHaveBeenCalled();

    const { hook: noPath } = setup({ ...VALID_PATH, path: null, valid: false });
    await regen(noPath, match);
    expect(noPath.result.current.regenStates[match.id]).toMatchObject({
      status: "failed",
      code: "path_not_configured",
    });
  });

  it("releases the entry after a thrown scan and honours a 429 pause on the next click", async () => {
    const match = makeMatch(true);
    const { hook } = setup();

    bridge.scanReplayForMatch.mockRejectedValueOnce(new Error("boom"));
    await regen(hook, match);
    expect(hook.result.current.regenStates[match.id]).toMatchObject({ status: "failed", code: "corrupt_replay" });

    bridge.scanReplayForMatch.mockResolvedValueOnce(FOUND);
    bridge.apiRequest.mockResolvedValueOnce({ ok: false, status: 429, body: { detail: "replay_results_quota_exceeded" } });
    await regen(hook, match);
    expect(hook.result.current.regenStates[match.id]).toMatchObject({ status: "failed", code: "quota_exceeded" });
    expect(bridge.scanReplayForMatch).toHaveBeenCalledTimes(2);

    await regen(hook, match);
    expect(bridge.scanReplayForMatch).toHaveBeenCalledTimes(2);
    expect(hook.result.current.regenStates[match.id]).toMatchObject({ status: "failed", code: "quota_exceeded" });
  });

  it("clears regenerate state on resetAll (e.g. sign-out mid-flight)", async () => {
    const match = makeMatch(true);
    let resolveScan: (v: ReplayScanOutcome) => void = () => {};
    bridge.scanReplayForMatch.mockReturnValue(new Promise<ReplayScanOutcome>((r) => (resolveScan = r)));
    const { hook } = setup();
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = hook.result.current.regenerateFromReplay(match);
    });
    expect(hook.result.current.regenStates[match.id]?.status).toBe("running");
    act(() => hook.result.current.resetAll());
    await act(async () => {
      resolveScan(FOUND);
      await pending;
    });
    expect(hook.result.current.regenStates[match.id]).toBeUndefined();
    expect(bridge.apiRequest).not.toHaveBeenCalled();
  });
});
