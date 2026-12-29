// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { closeMiniWindow, listenMiniWindow, openMiniWindow, sendToMini, setMiniLocked } from "./bridge";
import { useMiniWindow } from "./useMiniWindow";

vi.mock("./bridge", () => ({
  closeMiniWindow: vi.fn(async () => undefined), openMiniWindow: vi.fn(async () => undefined),
  sendToMini: vi.fn(async () => undefined), setMiniLocked: vi.fn(async () => undefined), listenMiniWindow: vi.fn(),
}));
let ready: () => void;
let closed: () => void;
const stop = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listenMiniWindow).mockImplementation(async (onReady, onClosed) => {
    [ready, closed] = [onReady, onClosed];
    return stop;
  });
});
afterEach(cleanup);
const setup = () =>
  renderHook(({ enabled, lang }: { enabled: boolean; lang: "zh" | "en" }) => useMiniWindow(enabled, { lang, view: null, event: null }), {
    initialProps: { enabled: true, lang: "en" },
  });
const click = (fn: () => void) => act(async () => fn());

describe("useMiniWindow", () => {
  it("answers a ready overlay with the current state", async () => {
    const { result } = setup();
    await click(() => result.current.onToggle());
    expect(openMiniWindow).toHaveBeenCalledTimes(1);
    vi.mocked(sendToMini).mockClear();
    act(() => ready());
    expect(sendToMini).toHaveBeenCalledWith({ lang: "en", view: null, event: null, locked: false });
  });

  it("follows a window closed from outside, so one click opens it again", async () => {
    const { result } = setup();
    await click(() => result.current.onToggle());
    await click(() => result.current.onToggleLock());
    expect([result.current.open, result.current.locked]).toEqual([true, true]);
    act(() => closed());
    expect([result.current.open, result.current.locked]).toEqual([false, false]);
    await click(() => result.current.onToggle());
    expect(openMiniWindow).toHaveBeenCalledTimes(2);
  });

  it("closes when live battle is turned off or the account signs out", async () => {
    const { result, rerender } = setup();
    await click(() => result.current.onToggle());
    rerender({ enabled: false, lang: "en" });
    await waitFor(() => expect(closeMiniWindow).toHaveBeenCalledTimes(1));
    expect(result.current.open).toBe(false);
  });

  it("keeps its state when the window refuses, and stops listening when unmounted", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.mocked(openMiniWindow).mockRejectedValueOnce(new Error("no"));
    const { result, unmount } = setup();
    await click(() => result.current.onToggle());
    expect(result.current.open).toBe(false);
    unmount();
    expect(stop).toHaveBeenCalledTimes(1);
    expect(setMiniLocked).not.toHaveBeenCalled();
  });
});
