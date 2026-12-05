import { describe, expect, it } from "vitest";
import { DEFAULT_THEME_PREFS, THEMES, THEME_ORDER, getThemeTokens, loadThemePrefs } from "./themes";
import { formatBytes, updateProgressPct } from "./updater";

describe("themes", () => {
  it("defines every token for every theme in both modes", () => {
    const keys = Object.keys(THEMES.porcelain.light).sort();
    for (const id of THEME_ORDER) {
      for (const mode of ["light", "dark"] as const) {
        const t = THEMES[id][mode];
        expect(Object.keys(t).sort()).toEqual(keys);
        for (const v of Object.values(t)) expect(v).toBeTruthy();
      }
    }
  });

  it("keeps friendly and enemy distinct from each other and invariant across themes per mode", () => {
    for (const mode of ["light", "dark"] as const) {
      const baseFriendly = THEMES[THEME_ORDER[0]][mode].friendly;
      const baseEnemy = THEMES[THEME_ORDER[0]][mode].enemy;
      for (const id of THEME_ORDER) {
        const t = THEMES[id][mode];
        expect(t.friendly).toBe(baseFriendly);
        expect(t.enemy).toBe(baseEnemy);
        expect(t.friendly).not.toBe(t.enemy);
        expect(t.accent).not.toBe(t.enemy);
      }
    }
  });

  it("has distinct categorical chart series per theme and mode, never equal to danger", () => {
    for (const theme of Object.values(THEMES)) {
      for (const mode of ["light", "dark"] as const) {
        const t = theme[mode];
        expect(new Set(t.chartSeries.map((c) => c.toLowerCase())).size).toBe(t.chartSeries.length);
        expect(t.chartSeries.map((c) => c.toLowerCase())).not.toContain(t.danger.toLowerCase());
      }
    }
  });

  it("resolves tokens by mode", () => {
    expect(getThemeTokens({ theme: "sakura", mode: "dark" })).toBe(THEMES.sakura.dark);
    expect(getThemeTokens({ theme: "imperial", mode: "light" })).toBe(THEMES.imperial.light);
  });

  it("falls back to defaults when storage is unavailable", () => {
    expect(loadThemePrefs()).toEqual(DEFAULT_THEME_PREFS);
  });
});

describe("updater helpers", () => {
  it("computes clamped progress, or null without a content length", () => {
    expect(updateProgressPct(50, 200)).toBe(25);
    expect(updateProgressPct(500, 200)).toBe(100);
    expect(updateProgressPct(10, null)).toBeNull();
    expect(updateProgressPct(10, 0)).toBeNull();
  });

  it("formats byte counts", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
  });
});
