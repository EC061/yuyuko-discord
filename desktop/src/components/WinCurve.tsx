import React from "react";
import { clockText, eventText } from "../lib/liveWin";
import type { Lang } from "../types";
import type { CurvePoint, LiveEvent } from "../types/live";

const W = 300;
const H = 64;

/** Win chance over time with a 50% line; `marks` are drawn as dots. */
export function WinCurve({ points, marks = [], lang, height = 64 }: {
  points: CurvePoint[]; marks?: LiveEvent[]; lang: Lang; height?: number;
}) {
  if (points.length < 2) return null;
  const [first, last] = [points[0].clock, points[points.length - 1].clock];
  const x = (clock: number) => ((Math.min(last, Math.max(first, clock)) - first) / Math.max(1, last - first)) * W;
  const y = (p: number) => H - p * H;
  const at = (clock: number) => points.find((p) => p.clock >= clock) ?? points[points.length - 1];
  const now = points[points.length - 1].winProbability;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="w-full block" style={{ height }} role="img"
      aria-label={
        lang === "zh"
          ? `胜率走势，从 ${Math.round(points[0].winProbability * 100)}% 到 ${Math.round(now * 100)}%`
          : `Win chance over time, from ${Math.round(points[0].winProbability * 100)}% to ${Math.round(now * 100)}%`
      }>
      <line x1={0} x2={W} y1={H / 2} y2={H / 2} stroke="var(--border-color)" strokeDasharray="4 4" vectorEffect="non-scaling-stroke" />
      <polyline fill="none" stroke="var(--accent)" strokeWidth={2} vectorEffect="non-scaling-stroke"
        points={points.map((p) => `${x(p.clock).toFixed(1)},${y(p.winProbability).toFixed(1)}`).join(" ")} />
      {marks.map((m, i) => (
        <line key={i} x1={x(m.clock)} x2={x(m.clock)} y1={y(at(m.clock).winProbability) - 6} y2={y(at(m.clock).winProbability) + 6}
          stroke={m.swing >= 0 ? "var(--friendly)" : "var(--enemy)"} strokeWidth={3} vectorEffect="non-scaling-stroke">
          <title>{`${clockText(m.clock)} ${eventText(m, lang)}`}</title>
        </line>
      ))}
    </svg>
  );
}
