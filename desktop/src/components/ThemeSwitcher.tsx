import React from "react";
import { Check, Moon, Sun } from "lucide-react";
import { THEMES, THEME_ORDER, useTheme, type ThemeMode } from "../lib/themes";
import type { Lang } from "../types";

/** Light/Dark segmented toggle. */
export const ModeToggle: React.FC<{ lang: Lang; compact?: boolean }> = ({ lang, compact }) => {
  const { prefs, setMode } = useTheme();
  const zh = lang === "zh";
  const opts: Array<{ id: ThemeMode; icon: React.ReactNode; label: string }> = [
    { id: "light", icon: <Sun className="w-3.5 h-3.5" />, label: zh ? "浅色" : "Light" },
    { id: "dark", icon: <Moon className="w-3.5 h-3.5" />, label: zh ? "深色" : "Dark" },
  ];
  return (
    <div className="segmented">
      {opts.map((o) => {
        const active = prefs.mode === o.id;
        return (
          <button
            key={o.id}
            onClick={() => setMode(o.id)}
            title={o.label}
            aria-pressed={active}
            className={`flex items-center gap-1 ${compact ? "!px-1.5 !py-1" : ""}`}
          >
            {o.icon}
            {!compact && o.label}
          </button>
        );
      })}
    </div>
  );
};

/** Compact single-button mode toggle for the sidebar footer. */
export const ModeIconButton: React.FC<{ lang: Lang }> = ({ lang }) => {
  const { prefs, toggleMode } = useTheme();
  const zh = lang === "zh";
  const isDark = prefs.mode === "dark";
  const label = isDark
    ? zh
      ? "切换为浅色"
      : "Switch to light"
    : zh
      ? "切换为深色"
      : "Switch to dark";
  return (
    <button
      onClick={toggleMode}
      title={label}
      aria-label={label}
      className="p-1.5 rounded-md text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] transition-colors cursor-pointer"
    >
      {isDark ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
    </button>
  );
};

/** Minimal accent swatches for Settings. */
export const ThemePicker: React.FC<{ lang: Lang }> = ({ lang }) => {
  const { prefs, setTheme } = useTheme();
  const zh = lang === "zh";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {THEME_ORDER.map((id) => {
        const def = THEMES[id];
        const t = def[prefs.mode];
        const active = prefs.theme === id;
        return (
          <button
            key={id}
            onClick={() => setTheme(id)}
            aria-pressed={active}
            className={`inline-flex items-center gap-2 px-3 py-1.5 rounded-md border text-[12px] cursor-pointer transition-colors ${
              active
                ? "border-[var(--text-primary)] bg-[var(--bg-surface)] text-[var(--text-primary)] font-semibold"
                : "border-[var(--border-color)] bg-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
            }`}
          >
            <span
              className="w-3 h-3 rounded-full shrink-0"
              style={{ backgroundColor: t.accent }}
            />
            <span>{zh ? def.nameZh : def.nameEn}</span>
            {active && <Check className="w-3 h-3 text-[var(--text-primary)]" />}
          </button>
        );
      })}
    </div>
  );
};
