import type { ThemeTokens } from "./themes";

/** Shared recharts tooltip styling (SVG attributes can't resolve CSS vars, so charts read theme tokens). */
export function chartTooltipStyle(tokens: ThemeTokens) {
  return {
    contentStyle: {
      background: tokens.chartTooltipBg,
      border: `1px solid ${tokens.borderColor}`,
      borderRadius: 6,
      fontSize: 11,
      padding: "4px 8px",
      boxShadow: tokens.shadowPopover,
      color: tokens.textPrimary,
    },
    labelStyle: { color: tokens.textMuted, fontSize: 10 },
    itemStyle: { padding: 0 },
    cursor: { stroke: tokens.chartGrid, strokeWidth: 1 },
  };
}

/** Ordered categorical series colours derived from the active theme (light/dark aware). */
export function seriesColors(tokens: ThemeTokens): string[] {
  return [tokens.accent, tokens.warning, tokens.friendly, tokens.enemy, tokens.success, tokens.textMuted];
}
