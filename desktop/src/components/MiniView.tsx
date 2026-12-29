import React, { useEffect, useState } from "react";
import { Crosshair, Lock } from "lucide-react";
import { listenMini } from "../lib/bridge";
import { eventText } from "../lib/liveWin";
import { applyTheme, loadThemePrefs } from "../lib/themes";
import { formatSwing, outlookBand } from "../lib/winEstimate";
import type { MiniPayload } from "../types/live";
import { eventColor, goalText } from "./LiveBattleCard";

/** Overlay content; always dark so it stays readable over the game. */
export function MiniPanel({ payload }: { payload: MiniPayload | null }) {
  const zh = payload?.lang !== "en";
  const view = payload?.view;
  if (!payload || !view) {
    return (
      <div data-tauri-drag-region className="h-screen flex items-center justify-center text-[13px] bg-[var(--bg-app)] text-[var(--text-secondary)] select-none">
        {zh ? "等待对局" : "Waiting for match"}
      </div>
    );
  }
  const outlook = outlookBand(view.winProbability, payload.lang);
  const color = outlook.side === "even" ? "var(--text-secondary)" : `var(--${outlook.side})`;
  const goal = view.goal && goalText(view.goal, payload.lang);
  return (
    <div data-tauri-drag-region className="h-screen p-1.5 flex flex-col gap-1 overflow-hidden bg-[var(--bg-app)] text-[var(--text-primary)] select-none" data-testid="mini-panel">
      <div data-tauri-drag-region className="flex items-baseline gap-2 rounded px-2 py-0.5" style={{ background: `color-mix(in srgb, ${color} 26%, var(--bg-app))` }}>
        <span className="text-[26px] font-bold num leading-tight pointer-events-none">{Math.round(view.winProbability * 100)}%</span>
        <span className="text-[13px] font-semibold flex-1 truncate pointer-events-none">{outlook.label}</span>
        <span className="text-[12px] num pointer-events-none">{view.alive.friendly}:{view.alive.enemy}</span>
        {payload.locked && <Lock className="w-3 h-3 self-center" aria-label={zh ? "已锁定" : "Locked"} />}
      </div>
      {view.targets.map((t) => (
        <div key={t.name} className="flex items-center gap-1.5 rounded border border-[var(--border-color)] px-2 py-0.5 text-[13px] font-semibold pointer-events-none">
          <Crosshair className="w-3.5 h-3.5 shrink-0" />
          <span className="truncate flex-1">{t.ship}</span>
          <span className="num whitespace-nowrap">{formatSwing(t.swing, payload.lang)}</span>
        </div>
      ))}
      {goal && (
        <div className="px-2 text-[12px] pointer-events-none">
          <div className="flex justify-between gap-2"><span className="truncate">{goal.label}</span><span className="num font-semibold whitespace-nowrap">{goal.value}</span></div>
          <div className="mt-0.5 h-1 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
            <div className="h-full bg-[var(--accent)]" style={{ width: `${goal.progress * 100}%` }} />
          </div>
        </div>
      )}
      {payload.event && (
        <div className="px-2 text-[12px] font-semibold flex justify-between gap-2 pointer-events-none" style={{ color: eventColor(payload.event) }}>
          <span className="truncate">{eventText(payload.event, payload.lang)}</span>
          {payload.event.swing !== 0 && <span className="num whitespace-nowrap">{formatSwing(payload.event.swing, payload.lang)}</span>}
        </div>
      )}
    </div>
  );
}

export const MiniView: React.FC = () => {
  const [payload, setPayload] = useState<MiniPayload | null>(null);
  useEffect(() => {
    applyTheme({ ...loadThemePrefs(), mode: "dark" });
    let stop: (() => void) | null = null;
    let gone = false;
    void listenMini(setPayload).then((off) => {
      if (gone) off();
      else stop = off;
    });
    return () => {
      gone = true;
      stop?.();
    };
  }, []);
  return <MiniPanel payload={payload} />;
};
