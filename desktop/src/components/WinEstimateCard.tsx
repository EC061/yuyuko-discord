import React from "react";
import { damageGoalText, formatSigned, formatSwing, outlookBand, roomBand, type EstimateSide } from "../lib/winEstimate";
import type { Lang, WinEstimate } from "../types";

const SIDE_COLOR: Record<EstimateSide, string> = {
  friendly: "var(--friendly)",
  enemy: "var(--enemy)",
  even: "var(--text-secondary)",
};

function Row({ label, value, title }: { label: string; value: string; title?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-2" title={title}>
      <span className="text-[12px] text-[var(--text-secondary)] truncate">{label}</span>
      <span className="text-[14px] font-semibold num whitespace-nowrap text-[var(--text-primary)]">{value}</span>
      {title && <span className="sr-only">{title}</span>}
    </div>
  );
}

/** Pre-match forecast: matchmaking score, win chance, own contribution and damage goal. */
export function WinEstimateCard({ estimate, lang, ranked = false }: { estimate: WinEstimate; lang: Lang; ranked?: boolean }) {
  const zh = lang === "zh";
  const room = roomBand(estimate.room_score, lang);
  const outlook = outlookBand(estimate.win_probability, lang);
  const damage = damageGoalText(estimate, lang);
  const color = SIDE_COLOR[room.side];
  return (
    <section
      className="card shrink-0 p-2.5 pl-3 overflow-hidden"
      style={{
        borderLeft: `3px solid ${color}`,
        background: room.side === "even" ? undefined : `color-mix(in srgb, ${color} 9%, var(--bg-surface))`,
      }}
      data-testid="win-estimate-card"
      aria-label={zh ? "赛前预判" : "Pre-match forecast"}
    >
      <div className="flex items-center justify-between gap-2">
        <span
          className="section-label !text-[var(--text-secondary)]"
          title={
            zh
              ? "只看匹配：把你换成普通玩家后两队的差距，0 为五五开"
              : "Matchmaking only: the gap between teams with you replaced by an average player. 0 is even."
          }
        >
          {zh ? "分房优劣" : "Matchup"}
        </span>
        <span className="flex items-center gap-1">
          {ranked && (
            <span className="chip chip-neutral" title={
              zh
                ? "排位预判（实验）：实力里算进排位战绩。按玩家赛季胜率校准，还没有用实际排位对局验证过"
                : "Ranked forecast (experimental): strength includes the ranked record. Calibrated on season win rates, not yet checked against recorded ranked battles"
            }>
              {zh ? "排位·实验" : "Ranked · beta"}
            </span>
          )}
          {estimate.preliminary && <span className="chip chip-neutral">{zh ? "初步" : "Preliminary"}</span>}
        </span>
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[28px] font-bold num leading-tight" style={{ color }}>
          {formatSigned(estimate.room_score)}
        </span>
        <span className="text-[17px] font-bold whitespace-nowrap text-[var(--text-primary)]">{room.label}</span>
      </div>
      <div className="mt-1 mb-1.5 flex items-baseline justify-between gap-2 rounded-md px-2 py-1 bg-[var(--bg-subtle)]">
        <span className="text-[12px] text-[var(--text-secondary)] whitespace-nowrap">
          {zh ? "本局胜率" : "Win chance"}{" "}
          <span className="text-[15px] font-bold num text-[var(--text-primary)]">
            {Math.round(estimate.win_probability * 100)}%
          </span>
        </span>
        <span className="text-[12px] font-semibold whitespace-nowrap text-[var(--text-primary)]">{outlook.label}</span>
      </div>
      <Row
        label={zh ? "我的胜率贡献" : "My impact"}
        value={
          typeof estimate.self_contribution === "number" && Number.isFinite(estimate.self_contribution)
            ? formatSwing(estimate.self_contribution, lang)
            : "-"
        }
        title={
          zh ? "和换成普通玩家相比，你让胜率变化的百分点" : "Percentage points you add compared with an average player"
        }
      />
      <Row
        label={damage.label}
        value={damage.value}
        title={
          zh
            ? "按战绩折算的目标：场均能打这么多的玩家才能把胜率拉到这里，不是保证"
            : "A skill-based goal: what a player strong enough to reach this win chance averages. Not a guarantee."
        }
      />
      {damage.note && <div className="text-right text-[11px] text-[var(--text-secondary)]">{damage.note}</div>}
      {estimate.unknown_count > 0 && !estimate.preliminary && (
        <div className="mt-0.5 meta truncate !text-[var(--text-secondary)]">
          {zh ? `${estimate.unknown_count} 人战绩未知，按普通玩家算` : `${estimate.unknown_count} unknown, counted as average`}
        </div>
      )}
    </section>
  );
}
