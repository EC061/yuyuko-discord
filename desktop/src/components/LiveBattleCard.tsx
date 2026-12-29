import React from "react";
import { Crosshair, ShieldPlus } from "lucide-react";
import { clockText, eventText } from "../lib/liveWin";
import type { LiveState } from "../lib/useLiveBattle";
import { formatDamageGoal, formatSwing, outlookBand } from "../lib/winEstimate";
import type { Lang } from "../types";
import type { DamageGoal, LiveEvent } from "../types/live";
import { WinCurve } from "./WinCurve";

export const eventColor = (e: LiveEvent) =>
  (e.kind === "streak" ? e.side === "friendly" : e.swing >= 0) ? "var(--friendly)" : "var(--enemy)";

export function goalText(goal: DamageGoal, lang: Lang): { label: string; value: string; progress: number } {
  const zh = lang === "zh";
  const dealt = formatDamageGoal(goal.dealt, lang);
  if (goal.state === "secure") return { label: zh ? "已占优" : "Already ahead", value: dealt, progress: 1 };
  const label = goal.target === 0.5 ? (zh ? "五五开至少打到" : "Damage for 50/50") : zh ? "75% 胜率至少打到" : "Damage for 75%";
  if (goal.state === "out_of_reach" || goal.total === null) {
    return { label, value: zh ? "单人难救" : "Beyond solo carry", progress: 0 };
  }
  return {
    label,
    value: `${dealt} / ${formatDamageGoal(goal.total, lang)}`,
    progress: goal.total > 0 ? Math.min(1, goal.dealt / goal.total) : 1,
  };
}

interface LiveBattleCardProps {
  live: LiveState;
  lang: Lang;
}

/** Win chance, targets and damage goal for the battle in progress. */
export function LiveBattleCard({ live, lang }: LiveBattleCardProps) {
  const zh = lang === "zh";
  const { view, events, curve } = live;
  const outlook = outlookBand(view.winProbability, lang);
  const color = outlook.side === "even" ? "var(--text-primary)" : `var(--${outlook.side})`;
  const goal = view.goal && goalText(view.goal, lang);
  return (
    <section className="card shrink-0 p-2.5 space-y-2" data-testid="live-battle-card" aria-label={zh ? "实时战局" : "Live battle"}
      style={{ borderLeft: `3px solid ${color}` }}>
      <div className="flex items-center gap-1.5">
        <span className="section-label !text-[var(--text-secondary)] flex-1 truncate">{zh ? "实时胜率" : "Live win chance"}</span>
        <span className="text-[12px] num whitespace-nowrap text-[var(--text-secondary)]">
          {view.alive.friendly}:{view.alive.enemy} · {clockText(view.clock)}
        </span>
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[28px] font-bold num leading-tight" style={{ color }}>{Math.round(view.winProbability * 100)}%</span>
        <span className="text-[14px] font-bold whitespace-nowrap">{outlook.label}</span>
      </div>
      <WinCurve points={curve} lang={lang} height={44} />
      <ul className="space-y-1 text-[12px]">
        {view.targets.map((t) => (
          <li key={t.name} className="flex items-center gap-1.5">
            <Crosshair className="w-3.5 h-3.5 shrink-0 text-[var(--text-secondary)]" aria-label={zh ? "集火" : "Focus"} />
            <span className="truncate font-medium flex-1" title={t.name}>{t.ship}</span>
            <span className="num font-semibold whitespace-nowrap">{formatSwing(t.swing, lang)}</span>
          </li>
        ))}
        {view.protect && (
          <li className="flex items-center gap-1.5">
            <ShieldPlus className="w-3.5 h-3.5 shrink-0 text-[var(--text-secondary)]" aria-label={zh ? "保护" : "Protect"} />
            <span className="truncate font-medium flex-1" title={view.protect.name}>{view.protect.ship}</span>
            <span className="num font-semibold whitespace-nowrap">{formatSwing(view.protect.swing, lang)}</span>
          </li>
        )}
      </ul>
      {goal && (
        <div>
          <div className="flex items-baseline justify-between gap-2 text-[12px]">
            <span className="text-[var(--text-secondary)] truncate" title={goal.label}>{goal.label}</span>
            <span className="num font-semibold whitespace-nowrap">{goal.value}</span>
          </div>
          <div className="mt-1 h-1.5 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
            <div className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-500" style={{ width: `${goal.progress * 100}%` }} />
          </div>
        </div>
      )}
      {/* Always present, so screen readers also announce the first event. */}
      <ol className="space-y-0.5 text-[11px]" aria-live="polite" aria-label={zh ? "战局事件" : "Battle events"}>
        {events.slice(0, 3).sort((a, b) => b.clock - a.clock).map((e) => (
          <li key={`${e.clock}-${e.kind}-${e.side}-${e.ship}-${e.swing}`} className="flex gap-1.5">
            <span className="num text-[var(--text-secondary)]">{clockText(e.clock)}</span>
            <span className="w-1.5 h-1.5 rounded-full shrink-0 self-center" style={{ background: eventColor(e) }} />
            <span className="truncate flex-1">{eventText(e, lang)}</span>
            {e.swing !== 0 && <span className="num font-semibold whitespace-nowrap">{formatSwing(e.swing, lang)}</span>}
          </li>
        ))}
      </ol>
    </section>
  );
}
