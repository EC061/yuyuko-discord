// @vitest-environment jsdom
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { AdminCalibrationResponse, AdminWhatIfResponse } from "../../types";

vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return { ...actual, ResponsiveContainer: () => <div data-testid="chart" /> };
});

import { AdminCalibration } from "./AdminCalibration";

const W = { X: 0.4, D: 0.24, K: 0.1, S: 0.08, O: 0.06, T: 0.07, A: 0.05 };
const dist = { count: 2, mean: 4.4, median: 4.4, p10: 3.9, p90: 4.9, histogram: [0, 0, 0, 1, 1, 0, 0, 0, 0, 0] };
const CAL: AdminCalibrationResponse = {
  days: 30, account_id: null, since: 0, until: 1, truncated: false, overall: dist,
  by_class: { Cruiser: dist }, by_class_tier: [{ ship_type: "Cruiser", signal_tier: "api_exact", ...dist }],
  expected_source_mix: { wows_numbers_exact: 3, tier_class_median: 1 }, factor_keys: ["X", "D", "K", "S", "O", "T", "A"],
  current_weights: { Destroyer: W, Cruiser: W, Battleship: W, AirCarrier: W, Submarine: W },
};
const WHATIF: AdminWhatIfResponse = {
  approximate: true, days: 30, account_id: null, truncated: false, unsupported_rows: 1, unusable_rows: 0, incompatible_rows: 2, skipped_rows: 0,
  by_class: { Cruiser: { count: 2, current_mean: 4.4, candidate_mean: 5.1, current_median: 4.4, candidate_median: 5.0, delta_histogram: {} } },
};

afterEach(() => cleanup());

function mount(call: any, accountId: string | null = null) {
  return render(<AdminCalibration lang="en" call={call} accountId={accountId} refreshNonce={0} />);
}

describe("AdminCalibration", () => {
  it("renders distribution table and source mix; scoped requests carry account_id", async () => {
    const call = vi.fn().mockResolvedValue({ status: 200, ok: true, body: CAL });
    mount(call, "u1");
    await act(async () => {});
    expect(call).toHaveBeenCalledWith("GET", "/api/v1/admin/rating/calibration?days=30&account_id=u1");
    const t = screen.getByTestId("admin-calib-table");
    expect(within(t).getByText("API exact")).toBeTruthy();
    expect(within(t).getAllByText("4.40").length).toBe(2); // mean & median
    expect(t.textContent).toContain("exact expected 75%");
  });

  it("validates weights (NaN, empty, out of range, zero sum) and posts per-class drafts", async () => {
    const call = vi.fn(async (method: string, ..._rest: unknown[]) =>
      method === "GET" ? { status: 200, ok: true, body: CAL } : { status: 200, ok: true, body: WHATIF }
    );
    mount(call, "u1");
    await act(async () => {});
    const run = screen.getByRole("button", { name: "Run what-if" }) as HTMLButtonElement;
    const dmg = screen.getByLabelText("Damage") as HTMLInputElement;
    fireEvent.change(dmg, { target: { value: "" } });
    expect(dmg.getAttribute("aria-invalid")).toBe("true");
    expect(run.disabled).toBe(true);
    fireEvent.change(dmg, { target: { value: "1.5" } });
    expect(run.disabled).toBe(true);
    for (const k of ["XP (replay)", "Damage", "Kills", "Spotting", "Objectives", "Tanking", "Anti-air"]) {
      fireEvent.change(screen.getByLabelText(k), { target: { value: "0" } });
    }
    expect(screen.getByText(/must be > 0/)).toBeTruthy();
    expect(run.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Damage"), { target: { value: "0.5" } });
    expect(run.disabled).toBe(false);
    expect(screen.getByText(/Edited: Cruiser/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(run);
    });
    const post = call.mock.calls.find(([m]) => m === "POST")! as unknown[];
    expect(post[1]).toBe("/api/v1/admin/rating/whatif");
    const body = (post as any)[2];
    expect(body.account_id).toBe("u1");
    expect(body.weights.Cruiser.D).toBe(0.5);
    expect(body.weights.Destroyer).toEqual(W); // untouched classes keep current weights
    const res = screen.getByTestId("admin-whatif-result");
    expect(res.textContent).toContain("5.10");
    expect(res.textContent).toContain("1 rows had weight on factors");
    expect(res.textContent).toContain("2 rows were rated by an earlier model revision");
    // Changing a weight marks the result stale
    fireEvent.change(screen.getByLabelText("Kills"), { target: { value: "0.1" } });
    expect(screen.getByText(/result is stale/)).toBeTruthy();
  });

  it("shows the 429 message and an empty state", async () => {
    const call = vi.fn(async (method: string) =>
      method === "GET" ? { status: 200, ok: true, body: CAL } : { status: 429, ok: false, body: { detail: "whatif_quota_exceeded" } }
    );
    mount(call);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Run what-if" }));
    });
    expect(screen.getByRole("alert").textContent).toContain("30 per hour");
    cleanup();
    const empty = vi.fn().mockResolvedValue({ status: 200, ok: true, body: { ...CAL, overall: { ...dist, count: 0 } } });
    mount(empty);
    await act(async () => {});
    expect(screen.getByText("No v2 ratings in this window")).toBeTruthy();
  });

  it("days change refetches and stales a result; old responses and in-flight runs never overwrite", async () => {
    let slowGet: (v: unknown) => void = () => {};
    let n = 0;
    const call = vi.fn((method: string, path: string, ..._r: unknown[]) => {
      if (method === "POST") return Promise.resolve({ status: 200, ok: true, body: WHATIF });
      n += 1;
      if (n === 2) return new Promise((r) => (slowGet = r)); // days=7 load, resolved late
      return Promise.resolve({ status: 200, ok: true, body: { ...CAL, overall: { ...dist, count: path.includes("days=90") ? 9 : 2 } } });
    });
    mount(call);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Run what-if" }));
    });
    expect(screen.getByTestId("admin-whatif-result")).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox", { name: /Last/ }), { target: { value: "7" } });
    await act(async () => {});
    expect(call.mock.calls.some(([, p]) => String(p).includes("days=7"))).toBe(true);
    fireEvent.change(screen.getByRole("combobox", { name: /Last/ }), { target: { value: "90" } });
    await act(async () => {});
    await act(async () => slowGet({ status: 200, ok: true, body: { ...CAL, overall: { ...dist, count: 7 } } }));
    expect(screen.getByText(/n=9/)).toBeTruthy(); // the late days=7 response was dropped
    expect(screen.getByText(/result is stale/)).toBeTruthy();
  });

  it("invalid field in another class blocks Run with a reason; per-class reset works for zero weights", async () => {
    const zeroA = { ...CAL, current_weights: { ...CAL.current_weights, Submarine: { ...W, A: 0 } } };
    const call = vi.fn().mockResolvedValue({ status: 200, ok: true, body: zeroA });
    mount(call);
    await act(async () => {});
    fireEvent.change(screen.getByRole("combobox", { name: /Class/ }), { target: { value: "Submarine" } });
    const reset = screen.getByRole("button", { name: "Reset to current" }) as HTMLButtonElement;
    expect(reset.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Anti-air"), { target: { value: "" } });
    expect(screen.getByText("Required")).toBeTruthy();
    expect(reset.disabled).toBe(false);
    fireEvent.change(screen.getByRole("combobox", { name: /Class/ }), { target: { value: "Cruiser" } });
    const run = screen.getByRole("button", { name: "Run what-if" }) as HTMLButtonElement;
    expect(run.disabled).toBe(true);
    expect(screen.getByText(/Fix: Submarine/)).toBeTruthy();
    fireEvent.change(screen.getByRole("combobox", { name: /Class/ }), { target: { value: "Submarine" } });
    fireEvent.click(screen.getByRole("button", { name: "Reset to current" }));
    expect((screen.getByLabelText("Anti-air") as HTMLInputElement).value).toBe("0");
    expect(run.disabled).toBe(false);
  });

  it("a failed load shows an error with Retry", async () => {
    const call = vi
      .fn()
      .mockResolvedValueOnce({ status: 500, ok: false, body: { detail: "boom" } })
      .mockResolvedValueOnce({ status: 200, ok: true, body: CAL });
    mount(call);
    await act(async () => {});
    expect(screen.getByRole("alert").textContent).toContain("boom");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
    });
    expect(screen.getByTestId("admin-calib-table")).toBeTruthy();
  });
});
