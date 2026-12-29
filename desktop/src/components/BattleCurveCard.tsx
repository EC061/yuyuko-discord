import React, { useMemo } from "react";
import { battleCurve, clockText, eventText } from "../lib/liveWin";
import { formatSwing } from "../lib/winEstimate";
import type { Lang, LiveMatch } from "../types";
import { eventColor } from "./LiveBattleCard";
import { WinCurve } from "./WinCurve";

/** How the win chance moved in a finished battle, and which sinkings decided it. */
export function BattleCurveCard({ match, lang }: { match: LiveMatch; lang: Lang }) {
  const zh = lang === "zh";
  const curve = useMemo(() => battleCurve(match, lang), [match, lang]);
  if (!curve) return null;
  const end = curve.points[curve.points.length - 1].clock;
  return (
    <section className="card p-3 space-y-2" data-testid="battle-curve">
      <div className="flex items-baseline gap-2">
        <h3 className="text-[13px] font-semibold">{zh ? "胜率走势" : "Win chance"}</h3>
        <span className="meta !text-[var(--text-secondary)]">
          {zh ? "按双方实力和存活舰船估算，不含血量和点数" : "Estimated from strengths and ships afloat, without health or points"}
        </span>
      </div>
      <WinCurve points={curve.points} marks={curve.turningPoints} lang={lang} height={84} />
      <div className="flex justify-between text-[11px] num text-[var(--text-secondary)]">
        <span>0:00</span><span>{clockText(end)}</span>
      </div>
      {curve.turningPoints.length > 0 && (
        <ol className="grid grid-cols-[repeat(auto-fit,minmax(240px,1fr))] gap-x-4 gap-y-1 text-[12px]" aria-label={zh ? "拐点" : "Turning points"}>
          {curve.turningPoints.map((e, i) => (
            <li key={`${e.clock}-${i}`} className="flex gap-2">
              <span className="num text-[var(--text-secondary)]">{clockText(e.clock)}</span>
              <span className="w-1.5 h-1.5 rounded-full shrink-0 self-center" style={{ background: eventColor(e) }} />
              <span className="truncate flex-1">{eventText(e, lang)}</span>
              <span className="num font-semibold whitespace-nowrap">{formatSwing(e.swing, lang)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
