import React from "react";
import { Crosshair, Lock, LockOpen, PictureInPicture2, ShieldPlus } from "lucide-react";
import { clockText, eventText } from "../lib/liveWin";
import type { LiveState } from "../lib/useLiveBattle";
import { formatDamageGoal, formatSigned, outlookBand } from "../lib/winEstimate";
import type { Lang } from "../types";
import type { DamageGoal, LiveEvent } from "../types/live";
import { WinCurve } from "./WinCurve";

export const eventColor = (e: LiveEvent) =>
  (e.kind === "streak" ? e.side === "friendly" : e.swing >= 0) ? "var(--friendly)" : "var(--enemy)";

export function goalText(goal: DamageGoal, lang: Lang): { label: string; value: string; progress: number } {
  const zh = lang === "zh";
  const dealt = formatDamageGoal(goal.dealt, lang);
  if (goal.state === "secure") return { label: zh ? "优势已稳" : "Well ahead", value: dealt, progress: 1 };
  const label = goal.target === 0.5 ? (zh ? "五五开需打到" : "Damage for 50/50") : zh ? "75% 胜率需打到" : "Damage for 75%";
  if (goal.state === "out_of_reach" || goal.total === null) {
    return { label, value: zh ? "单人难救" : "Beyond solo carry", progress: 0 };
  }
  return {
    label,
    value: `${dealt} / ${formatDamageGoal(goal.total, lang)}`,
    progress: goal.total > 0 ? Math.min(1, goal.dealt / goal.total) : 1,
  };
}

export interface LiveBattleCardProps {
  live: LiveState;
  lang: Lang;
  /** Missing outside the desktop app. */
  mini?: { open: boolean; locked: boolean; onToggle: () => void; onToggleLock: () => void };
}

/** Win chance, targets and damage goal for the battle in progress. */
export function LiveBattleCard({ live, lang, mini }: LiveBattleCardProps) {
  const zh = lang === "zh";
  const { view, events, curve } = live;
  const outlook = outlookBand(view.winProbability, lang);
  const color = outlook.side === "even" ? "var(--text-primary)" : `var(--${outlook.side})`;
  const goal = goalText(view.goal, lang);
  return (
    <section className="card shrink-0 p-2.5 space-y-2" data-testid="live-battle-card" aria-label={zh ? "实时战局" : "Live battle"}
      style={{ borderLeft: `3px solid ${color}` }}>
      <div className="flex items-center gap-1.5">
        <span className="section-label !text-[var(--text-secondary)] flex-1">{zh ? "实时胜率" : "Live win chance"}</span>
        <span className="text-[12px] num text-[var(--text-secondary)]">
          {view.alive.friendly}:{view.alive.enemy} · {clockText(view.clock)}
        </span>
        {mini?.open && (
          <button type="button" className="p-1 cursor-pointer text-[var(--text-secondary)]" onClick={mini.onToggleLock}
            aria-pressed={mini.locked}
            title={zh ? "锁定后鼠标可穿透小窗点到游戏" : "Locked: clicks pass through the overlay to the game"}
            aria-label={mini.locked ? (zh ? "解锁小窗" : "Unlock overlay") : zh ? "锁定小窗" : "Lock overlay"}>
            {mini.locked ? <Lock className="w-3.5 h-3.5" /> : <LockOpen className="w-3.5 h-3.5" />}
          </button>
        )}
        {mini && (
          <button type="button" className="p-1 cursor-pointer text-[var(--text-secondary)]" onClick={mini.onToggle}
            aria-pressed={mini.open} aria-label={mini.open ? (zh ? "关闭小窗" : "Close overlay") : zh ? "打开小窗" : "Open overlay"}
            title={zh ? "小窗" : "Mini overlay"}>
            <PictureInPicture2 className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[28px] font-bold num leading-tight" style={{ color }}>{Math.round(view.winProbability * 100)}%</span>
        <span className="text-[14px] font-bold whitespace-nowrap">{outlook.label}</span>
      </div>
      <WinCurve points={curve} lang={lang} height={44} />
      <ul className="space-y-1 text-[12px]">
        {view.targets.map((t) => (
          <li key={t.name} className="flex items-center gap-1.5">
            <Crosshair className="w-3.5 h-3.5 shrink-0 text-[var(--enemy)]" aria-label={zh ? "集火" : "Focus"} />
            <span className="truncate font-medium flex-1" title={t.name}>{t.ship}</span>
            <span className="num font-semibold">{formatSigned(t.swing, 1)}%</span>
          </li>
        ))}
        {view.protect && (
          <li className="flex items-center gap-1.5">
            <ShieldPlus className="w-3.5 h-3.5 shrink-0 text-[var(--friendly)]" aria-label={zh ? "保它" : "Protect"} />
            <span className="truncate font-medium flex-1" title={view.protect.name}>{view.protect.ship}</span>
            <span className="num font-semibold">{formatSigned(view.protect.swing, 1)}%</span>
          </li>
        )}
      </ul>
      <div>
        <div className="flex items-baseline justify-between gap-2 text-[12px]">
          <span className="text-[var(--text-secondary)]">{goal.label}</span>
          <span className="num font-semibold">{goal.value}</span>
        </div>
        <div className="mt-1 h-1.5 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
          <div className="h-full rounded-full bg-[var(--accent)] transition-[width] duration-500" style={{ width: `${goal.progress * 100}%` }} />
        </div>
      </div>
      {events.length > 0 && (
        <ol className="space-y-0.5 text-[11px]" aria-live="polite">
          {events.slice(0, 3).map((e, i) => (
            <li key={`${e.clock}-${e.kind}-${e.ship}-${i}`} className="flex gap-1.5">
              <span className="num text-[var(--text-secondary)]">{clockText(e.clock)}</span>
              <span className="truncate flex-1">{eventText(e, lang)}</span>
              {e.swing !== 0 && <span className="num font-semibold" style={{ color: eventColor(e) }}>{formatSigned(e.swing, 1)}%</span>}
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
