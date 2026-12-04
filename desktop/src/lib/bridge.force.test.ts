import { describe, expect, it, vi } from "vitest";

const calls: Array<[string, string]> = [];
vi.mock("@tauri-apps/api/core", () => ({ invoke: vi.fn() }));

describe("triggerPlayerPostGameSummary force flag", () => {
  it("appends &force=true to the existing ?lang query", async () => {
    const bridge = await import("./bridge");
    const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push([String(init?.method), String(input)]);
      return new Response(JSON.stringify({}), { status: 200, headers: { "content-type": "application/json" } });
    });
    await bridge.triggerPlayerPostGameSummary("m 1", 1001, "zh", { force: true }).catch(() => undefined);
    await bridge.triggerPlayerPostGameSummary("m 1", 1001, "zh").catch(() => undefined);
    spy.mockRestore();
    const urls = calls.map(([, u]) => u);
    expect(urls.some((u) => u.endsWith("/players/1001/summary?lang=zh&force=true"))).toBe(true);
    expect(urls.some((u) => u.endsWith("/players/1001/summary?lang=zh"))).toBe(true);
  });
});
