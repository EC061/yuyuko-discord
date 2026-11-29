import React from "react";
import { Check, Moon, Sun } from "lucide-react";
import { THEMES, THEME_ORDER, useTheme, type ThemeId, type ThemeMode } from "../lib/themes";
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
    <div className="inline-flex p-0.5 rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)]">
      {opts.map((o) => {
        const active = prefs.mode === o.id;
        return (
          <button
            key={o.id}
            onClick={() => setMode(o.id)}
            title={o.label}
            aria-pressed={active}
            className={`flex items-center gap-1 rounded-md text-[11px] font-semibold cursor-pointer transition-colors ${
              compact ? "px-1.5 py-1" : "px-2.5 py-1"
            } ${
              active
                ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-sm"
                : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
            }`}
          >
            {o.icon}
            {!compact && o.label}
          </button>
        );
      })}
    </div>
  );
};

/** Four small swatch dots for the sidebar footer. */
export const ThemeDots: React.FC<{ lang: Lang }> = ({ lang }) => {
  const { prefs, setTheme } = useTheme();
  return (
    <div className="flex items-center gap-1.5">
      {THEME_ORDER.map((id) => {
        const t = THEMES[id][prefs.mode];
        const active = prefs.theme === id;
        return (
          <button
            key={id}
            onClick={() => setTheme(id)}
            title={lang === "zh" ? THEMES[id].nameZh : THEMES[id].nameEn}
            aria-pressed={active}
            className={`w-4.5 h-4.5 rounded-full cursor-pointer transition-transform hover:scale-110 ${
              active ? "ring-2 ring-offset-1 ring-[var(--accent)] ring-offset-[var(--bg-card)]" : ""
            }`}
            style={{ background: `linear-gradient(135deg, ${t.accent} 0 50%, ${t.bgApp} 50% 100%)`, border: `1px solid ${t.borderColor}` }}
          />
        );
      })}
    </div>
  );
};

function SwatchPreview({ id, mode }: { id: ThemeId; mode: ThemeMode }) {
  const t = THEMES[id][mode];
  return (
    <div className="rounded-lg overflow-hidden border" style={{ borderColor: t.borderColor, background: t.bgApp }}>
      <div className="h-1" style={{ background: t.stripeGradient }} />
      <div className="p-2 flex gap-1.5">
        <div className="w-5 rounded" style={{ background: t.bgCard, border: `1px solid ${t.borderColor}` }}>
          <div className="m-1 h-1.5 rounded-sm" style={{ background: t.accent }} />
        </div>
        <div className="flex-1 rounded p-1.5 space-y-1" style={{ background: t.bgSurface, border: `1px solid ${t.borderColor}` }}>
          <div className="flex gap-1">
            <div className="h-1.5 flex-1 rounded-sm" style={{ background: t.friendly }} />
            <div className="h-1.5 flex-1 rounded-sm" style={{ background: t.enemy }} />
          </div>
          <div className="h-1 w-3/4 rounded-sm" style={{ background: t.textMuted, opacity: 0.45 }} />
          <div className="h-1 w-1/2 rounded-sm" style={{ background: t.textMuted, opacity: 0.3 }} />
        </div>
      </div>
    </div>
  );
}

/** Full visual swatch picker for Settings. */
export const ThemePicker: React.FC<{ lang: Lang }> = ({ lang }) => {
  const { prefs, setTheme } = useTheme();
  const zh = lang === "zh";
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
      {THEME_ORDER.map((id) => {
        const def = THEMES[id];
        const active = prefs.theme === id;
        return (
          <button
            key={id}
            onClick={() => setTheme(id)}
            aria-pressed={active}
            className={`relative text-left p-2 rounded-xl border cursor-pointer transition-all ${
              active
                ? "border-[var(--accent)] ring-2 ring-[var(--accent-soft)] bg-[var(--accent-soft)]"
                : "border-[var(--border-color)] hover:border-[var(--text-muted)] bg-[var(--bg-card)]"
            }`}
          >
            <SwatchPreview id={id} mode={prefs.mode} />
            <div className="mt-2 px-0.5">
              <div className="text-xs font-bold text-[var(--text-primary)] flex items-center gap-1">
                {zh ? def.nameZh : def.nameEn}
              </div>
              <div className="text-[10.5px] text-[var(--text-muted)] truncate">{zh ? def.taglineZh : def.taglineEn}</div>
            </div>
            {active && (
              <span className="absolute top-3 right-3 w-4.5 h-4.5 rounded-full bg-[var(--accent)] text-[var(--accent-fg)] flex items-center justify-center">
                <Check className="w-3 h-3" />
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
};
