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
  /** Solid fill for primary buttons / active nav. */
  accent: string;
  /** Foreground on top of `accent` fills. */
  accentFg: string;
  /** Accent-coloured text/icons on surfaces (contrast-tuned per mode). */
  accentText: string;
  accentSoft: string;
  friendly: string;
  friendlySoft: string;
  enemy: string;
  enemySoft: string;
  success: string;
  warning: string;
  danger: string;
  stripeGradient: string;
  shadowCard: string;
  /** Recharts tokens (SVG presentation attributes can't resolve var(), so charts read these directly). */
  chartGrid: string;
  chartAxis: string;
  chartTooltipBg: string;
}

export interface ThemeDefinition {
  id: ThemeId;
  nameZh: string;
  nameEn: string;
  taglineZh: string;
  taglineEn: string;
  light: ThemeTokens;
  dark: ThemeTokens;
}

const LIGHT_SHADOW = "0 1px 2px rgba(15, 23, 42, 0.05), 0 1px 3px rgba(15, 23, 42, 0.04)";
const DARK_SHADOW = "0 1px 2px rgba(0, 0, 0, 0.35), 0 0 0 1px rgba(255, 255, 255, 0.015)";

export const THEMES: Record<ThemeId, ThemeDefinition> = {
  porcelain: {
    id: "porcelain",
    nameZh: "水表警察 · 浅瓷",
    nameEn: "Porcelain Police",
    taglineZh: "清爽海军蓝，高可读性",
    taglineEn: "Clean naval blues, crisp borders",
    light: {
      bgApp: "#e8eef6",
      bgCard: "#f8fafd",
      bgSurface: "#ffffff",
      bgSubtle: "#f1f5fb",
      borderColor: "#d7e0ec",
      textPrimary: "#0f172a",
      textSecondary: "#475569",
      textMuted: "#64748b",
      accent: "#2563eb",
      accentFg: "#ffffff",
      accentText: "#1d4ed8",
      accentSoft: "rgba(37, 99, 235, 0.10)",
      friendly: "#0d9488",
      friendlySoft: "rgba(13, 148, 136, 0.10)",
      enemy: "#dc2626",
      enemySoft: "rgba(220, 38, 38, 0.09)",
      success: "#059669",
      warning: "#d97706",
      danger: "#dc2626",
      stripeGradient: "linear-gradient(90deg, #1d4ed8 0%, #2563eb 48%, #0284c7 52%, #dc2626 100%)",
      shadowCard: LIGHT_SHADOW,
      chartGrid: "#e2e8f0",
      chartAxis: "#64748b",
      chartTooltipBg: "#ffffff",
    },
    dark: {
      bgApp: "#0a101d",
      bgCard: "#0f1727",
      bgSurface: "#141e31",
      bgSubtle: "#0c1422",
      borderColor: "#24324a",
      textPrimary: "#eef2f8",
      textSecondary: "#c1cbdb",
      textMuted: "#8696ad",
      accent: "#3b82f6",
      accentFg: "#ffffff",
      accentText: "#7cb0ff",
      accentSoft: "rgba(59, 130, 246, 0.16)",
      friendly: "#2dd4bf",
      friendlySoft: "rgba(45, 212, 191, 0.12)",
      enemy: "#f87171",
      enemySoft: "rgba(248, 113, 113, 0.12)",
      success: "#34d399",
      warning: "#fbbf24",
      danger: "#f87171",
      stripeGradient: "linear-gradient(90deg, #1e40af 0%, #3b82f6 48%, #0ea5e9 52%, #ef4444 100%)",
      shadowCard: DARK_SHADOW,
      chartGrid: "#22304a",
      chartAxis: "#8696ad",
      chartTooltipBg: "#141e31",
    },
  },
  tactical: {
    id: "tactical",
    nameZh: "战术雷达",
    nameEn: "Tactical Radar",
    taglineZh: "海钢 · 声呐青，久战护眼",
    taglineEn: "Ocean-steel & sonar teal",
    light: {
      bgApp: "#e4ecee",
      bgCard: "#f4f8f9",
      bgSurface: "#ffffff",
      bgSubtle: "#ecf2f4",
      borderColor: "#cddbe0",
      textPrimary: "#0b1a21",
      textSecondary: "#3d535e",
      textMuted: "#5d7380",
      accent: "#0e7490",
      accentFg: "#ffffff",
      accentText: "#0e7490",
      accentSoft: "rgba(14, 116, 144, 0.10)",
      friendly: "#059669",
      friendlySoft: "rgba(5, 150, 105, 0.10)",
      enemy: "#e11d48",
      enemySoft: "rgba(225, 29, 72, 0.08)",
      success: "#059669",
      warning: "#c2850c",
      danger: "#e11d48",
      stripeGradient: "linear-gradient(90deg, #155e75 0%, #0e7490 45%, #14b8a6 55%, #e11d48 100%)",
      shadowCard: LIGHT_SHADOW,
      chartGrid: "#dbe6ea",
      chartAxis: "#5d7380",
      chartTooltipBg: "#ffffff",
    },
    dark: {
      bgApp: "#061115",
      bgCard: "#0a181d",
      bgSurface: "#0e2026",
      bgSubtle: "#08151a",
      borderColor: "#1c3740",
      textPrimary: "#e0f0f3",
      textSecondary: "#a6c2ca",
      textMuted: "#6f8f9b",
      accent: "#0891b2",
      accentFg: "#ffffff",
      accentText: "#3dd6ee",
      accentSoft: "rgba(34, 211, 238, 0.12)",
      friendly: "#34d399",
      friendlySoft: "rgba(52, 211, 153, 0.11)",
      enemy: "#fb7185",
      enemySoft: "rgba(251, 113, 133, 0.11)",
      success: "#34d399",
      warning: "#fbbf24",
      danger: "#fb7185",
      stripeGradient: "linear-gradient(90deg, #0e7490 0%, #06b6d4 45%, #2dd4bf 55%, #f43f5e 100%)",
      shadowCard: DARK_SHADOW,
      chartGrid: "#173039",
      chartAxis: "#6f8f9b",
      chartTooltipBg: "#0e2026",
    },
  },
  sakura: {
    id: "sakura",
    nameZh: "樱花舰队",
    nameEn: "Sakura Fleet",
    taglineZh: "玫瑰石板 · 暮色海军",
    taglineEn: "Rose-slate & warm dusk",
    light: {
      bgApp: "#f4ecea",
      bgCard: "#fbf7f5",
      bgSurface: "#ffffff",
      bgSubtle: "#f6edeb",
      borderColor: "#e8d6d4",
      textPrimary: "#2a1822",
      textSecondary: "#5c4450",
      textMuted: "#876c77",
      accent: "#be185d",
      accentFg: "#ffffff",
      accentText: "#a3164f",
      accentSoft: "rgba(190, 24, 93, 0.09)",
      friendly: "#0f8a7e",
      friendlySoft: "rgba(15, 138, 126, 0.10)",
      enemy: "#d9381e",
      enemySoft: "rgba(217, 56, 30, 0.09)",
      success: "#0f8a7e",
      warning: "#c27309",
      danger: "#d9381e",
      stripeGradient: "linear-gradient(90deg, #9d174d 0%, #db2777 45%, #f9a8d4 55%, #475569 100%)",
      shadowCard: "0 1px 2px rgba(80, 30, 50, 0.06), 0 1px 3px rgba(80, 30, 50, 0.04)",
      chartGrid: "#efe1df",
      chartAxis: "#876c77",
      chartTooltipBg: "#ffffff",
    },
    dark: {
      bgApp: "#130d19",
      bgCard: "#1a1222",
      bgSurface: "#21182b",
      bgSubtle: "#17101e",
      borderColor: "#372a43",
      textPrimary: "#f6eaf0",
      textSecondary: "#d4c0cb",
      textMuted: "#9e8898",
      accent: "#db2777",
      accentFg: "#ffffff",
      accentText: "#f58cbd",
      accentSoft: "rgba(244, 114, 182, 0.13)",
      friendly: "#2dd4bf",
      friendlySoft: "rgba(45, 212, 191, 0.11)",
      enemy: "#fb8a6e",
      enemySoft: "rgba(251, 138, 110, 0.12)",
      success: "#2dd4bf",
      warning: "#fbbf24",
      danger: "#fb7185",
      stripeGradient: "linear-gradient(90deg, #831843 0%, #db2777 45%, #f472b6 55%, #6366f1 100%)",
      shadowCard: DARK_SHADOW,
      chartGrid: "#30243b",
      chartAxis: "#9e8898",
      chartTooltipBg: "#21182b",
    },
  },
  imperial: {
    id: "imperial",
    nameZh: "帝国金章",
    nameEn: "Imperial Gold",
    taglineZh: "黄铜琥珀 · 深炭指挥舱",
    taglineEn: "Brass, amber & charcoal",
    light: {
      bgApp: "#efeae0",
      bgCard: "#faf7f1",
      bgSurface: "#ffffff",
      bgSubtle: "#f4eee2",
      borderColor: "#e0d5bf",
      textPrimary: "#1c1917",
      textSecondary: "#57534e",
      textMuted: "#7a716a",
      accent: "#b45309",
      accentFg: "#ffffff",
      accentText: "#92400e",
      accentSoft: "rgba(180, 83, 9, 0.10)",
      friendly: "#0f766e",
      friendlySoft: "rgba(15, 118, 110, 0.10)",
      enemy: "#b91c1c",
      enemySoft: "rgba(185, 28, 28, 0.08)",
      success: "#15803d",
      warning: "#b45309",
      danger: "#b91c1c",
      stripeGradient: "linear-gradient(90deg, #78350f 0%, #b45309 45%, #f59e0b 55%, #1c1917 100%)",
      shadowCard: "0 1px 2px rgba(60, 40, 10, 0.06), 0 1px 3px rgba(60, 40, 10, 0.04)",
      chartGrid: "#ebe3d3",
      chartAxis: "#7a716a",
      chartTooltipBg: "#ffffff",
    },
    dark: {
      bgApp: "#0e0d0b",
      bgCard: "#161411",
      bgSurface: "#1d1a16",
      bgSubtle: "#12110e",
      borderColor: "#352f27",
      textPrimary: "#f5efe3",
      textSecondary: "#d3c8b4",
      textMuted: "#a09583",
      accent: "#d97706",
      accentFg: "#1c1206",
      accentText: "#fbbf24",
      accentSoft: "rgba(251, 191, 36, 0.12)",
      friendly: "#34d399",
      friendlySoft: "rgba(52, 211, 153, 0.11)",
      enemy: "#f87171",
      enemySoft: "rgba(248, 113, 113, 0.11)",
      success: "#34d399",
      warning: "#fbbf24",
      danger: "#f87171",
      stripeGradient: "linear-gradient(90deg, #92400e 0%, #d97706 45%, #fcd34d 55%, #57534e 100%)",
      shadowCard: DARK_SHADOW,
      chartGrid: "#2e2922",
      chartAxis: "#a09583",
      chartTooltipBg: "#1d1a16",
    },
  },
};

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
