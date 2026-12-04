import { createContext, useContext } from "react";

export type ThemeMode = "light" | "dark";
export type ThemeId = "porcelain" | "tactical" | "sakura" | "imperial";

export interface ThemePrefs {
  mode: ThemeMode;
  theme: ThemeId;
}

/** Every token here is emitted as a `--kebab-case` CSS custom property on <html>. */
export interface ThemeTokens {
  bgApp: string;
  bgCard: string;
  bgSurface: string;
  bgSubtle: string;
  borderColor: string;
  textPrimary: string;
  textSecondary: string;
  textMuted: string;
  /** Solid fill for primary buttons / focus ring / active accents. */
  accent: string;
  /** Foreground on top of `accent` fills. */
  accentFg: string;
  /** Accent-coloured text/icons on surfaces (contrast-tuned per mode). */
  accentText: string;
  /** Soft accent tint reserved strictly for focus rings and text selection. */
  accentSoft: string;
  friendly: string;
  enemy: string;
  success: string;
  warning: string;
  danger: string;
  shadowCard: string;
  shadowPopover: string;
  /** Recharts tokens (SVG presentation attributes can't resolve var(), so charts read these directly). */
  chartGrid: string;
  chartAxis: string;
  chartTooltipBg: string;
  /** Categorical chart series colours: accent-independent, distinct from each other and from danger. */
  chartSeries: [string, string, string, string, string];
}

export interface ThemeDefinition {
  id: ThemeId;
  nameZh: string;
  nameEn: string;
  light: ThemeTokens;
  dark: ThemeTokens;
}

type NeutralTokens = Omit<ThemeTokens, "accent" | "accentFg" | "accentText" | "accentSoft">;
type AccentTokens = Pick<ThemeTokens, "accent" | "accentFg" | "accentText" | "accentSoft">;

const NEUTRAL: Record<ThemeMode, NeutralTokens> = {
  light: {
    bgApp: "#f6f7f9",
    bgCard: "#f6f7f9",
    bgSurface: "#ffffff",
    bgSubtle: "#f1f3f5",
    borderColor: "#e4e7ec",
    textPrimary: "#111827",
    textSecondary: "#4b5563",
    textMuted: "#8a919c",
    friendly: "#0f9488",
    enemy: "#dc2626",
    success: "#16a34a",
    warning: "#d97706",
    danger: "#dc2626",
    shadowCard: "none",
    shadowPopover: "0 8px 24px rgba(17, 24, 39, 0.12)",
    chartGrid: "#eceef1",
    chartAxis: "#8a919c",
    chartTooltipBg: "#ffffff",
    chartSeries: ["#3b82f6", "#f59e0b", "#10b981", "#8b5cf6", "#ec4899"],
  },
  dark: {
    bgApp: "#0e0f12",
    bgCard: "#0e0f12",
    bgSurface: "#15171b",
    bgSubtle: "#1b1e23",
    borderColor: "#262a31",
    textPrimary: "#ececef",
    textSecondary: "#a1a7b3",
    textMuted: "#6b7280",
    friendly: "#2dd4bf",
    enemy: "#f87171",
    success: "#4ade80",
    warning: "#fbbf24",
    danger: "#f87171",
    shadowCard: "none",
    shadowPopover: "0 8px 24px rgba(0, 0, 0, 0.5)",
    chartGrid: "#22262c",
    chartAxis: "#6b7280",
    chartTooltipBg: "#15171b",
    chartSeries: ["#60a5fa", "#fbbf24", "#34d399", "#a78bfa", "#f472b6"],
  },
};

const ACCENTS: Record<
  ThemeId,
  { nameZh: string; nameEn: string; light: AccentTokens; dark: AccentTokens }
> = {
  porcelain: {
    nameZh: "蓝",
    nameEn: "Blue",
    light: {
      accent: "#2563eb",
      accentFg: "#ffffff",
      accentText: "#1d4ed8",
      accentSoft: "rgba(37, 99, 235, 0.14)",
    },
    dark: {
      accent: "#3b82f6",
      accentFg: "#ffffff",
      accentText: "#60a5fa",
      accentSoft: "rgba(59, 130, 246, 0.22)",
    },
  },
  tactical: {
    nameZh: "青",
    nameEn: "Teal",
    light: {
      accent: "#0e7490",
      accentFg: "#ffffff",
      accentText: "#0e7490",
      accentSoft: "rgba(14, 116, 144, 0.14)",
    },
    dark: {
      accent: "#06b6d4",
      accentFg: "#0e0f12",
      accentText: "#22d3ee",
      accentSoft: "rgba(34, 211, 238, 0.20)",
    },
  },
  sakura: {
    nameZh: "樱",
    nameEn: "Rose",
    light: {
      accent: "#be185d",
      accentFg: "#ffffff",
      accentText: "#be185d",
      accentSoft: "rgba(190, 24, 93, 0.14)",
    },
    dark: {
      accent: "#ec4899",
      accentFg: "#ffffff",
      accentText: "#f472b6",
      accentSoft: "rgba(244, 114, 182, 0.20)",
    },
  },
  imperial: {
    nameZh: "金",
    nameEn: "Amber",
    light: {
      accent: "#b45309",
      accentFg: "#ffffff",
      accentText: "#b45309",
      accentSoft: "rgba(180, 83, 9, 0.14)",
    },
    dark: {
      accent: "#f59e0b",
      accentFg: "#0e0f12",
      accentText: "#fbbf24",
      accentSoft: "rgba(245, 158, 11, 0.20)",
    },
  },
};

function buildThemes(): Record<ThemeId, ThemeDefinition> {
  const out = {} as Record<ThemeId, ThemeDefinition>;
  for (const id of Object.keys(ACCENTS) as ThemeId[]) {
    const a = ACCENTS[id];
    out[id] = {
      id,
      nameZh: a.nameZh,
      nameEn: a.nameEn,
      light: { ...NEUTRAL.light, ...a.light },
      dark: { ...NEUTRAL.dark, ...a.dark },
    };
  }
  return out;
}

export const THEMES: Record<ThemeId, ThemeDefinition> = buildThemes();

export const THEME_ORDER: ThemeId[] = ["porcelain", "tactical", "sakura", "imperial"];

export const DEFAULT_THEME_PREFS: ThemePrefs = { mode: "light", theme: "porcelain" };

const STORAGE_KEY = "wsp.theme.v1";

function isThemeId(v: unknown): v is ThemeId {
  return typeof v === "string" && v in THEMES;
}

export function loadThemePrefs(): ThemePrefs {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_THEME_PREFS };
    const parsed = JSON.parse(raw);
    return {
      mode: parsed?.mode === "dark" ? "dark" : "light",
      theme: isThemeId(parsed?.theme) ? parsed.theme : DEFAULT_THEME_PREFS.theme,
    };
  } catch {
    return { ...DEFAULT_THEME_PREFS };
  }
}

export function saveThemePrefs(prefs: ThemePrefs): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // storage unavailable (private mode etc.) — theme still applies for this session
  }
}

export function getThemeTokens(prefs: ThemePrefs): ThemeTokens {
  const def = THEMES[prefs.theme] ?? THEMES.porcelain;
  return prefs.mode === "dark" ? def.dark : def.light;
}

function toCssVar(key: string): string {
  return "--" + key.replace(/[A-Z]/g, (m) => "-" + m.toLowerCase());
}

/** Write every token onto <html> as CSS custom properties and sync `.dark` / data attributes. */
export function applyTheme(prefs: ThemePrefs): ThemeTokens {
  const tokens = getThemeTokens(prefs);
  if (typeof document === "undefined") return tokens;
  const root = document.documentElement;
  for (const [k, v] of Object.entries(tokens)) {
    if (typeof v !== "string") continue; // chart-only arrays (e.g. chartSeries) aren't CSS variables
    root.style.setProperty(toCssVar(k), v);
  }
  root.classList.toggle("dark", prefs.mode === "dark");
  root.dataset.theme = prefs.theme;
  root.dataset.mode = prefs.mode;
  root.style.colorScheme = prefs.mode;
  return tokens;
}

export interface ThemeContextValue {
  prefs: ThemePrefs;
  tokens: ThemeTokens;
  setTheme: (theme: ThemeId) => void;
  setMode: (mode: ThemeMode) => void;
  toggleMode: () => void;
}

export const ThemeContext = createContext<ThemeContextValue>({
  prefs: DEFAULT_THEME_PREFS,
  tokens: THEMES.porcelain.light,
  setTheme: () => {},
  setMode: () => {},
  toggleMode: () => {},
});

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
