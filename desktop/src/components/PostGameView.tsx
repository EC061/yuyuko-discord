import React, { useEffect, useMemo, useState } from "react";
import {
  Ban,
  Clock,
  Trophy,
  ArrowRight,
  Inbox,
  ChevronDown,
  ChevronsDown,
  ChevronsUp,
  History,
  BarChart2,
  Loader2,
  Zap,
} from "lucide-react";
import { formatCompactNumber, formatTier, prColor, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { isRanked, modeLabel } from "../lib/matchMode";
import { isReplaySourced } from "../lib/replayStats";
import type { ReplayRegenState } from "../lib/replayAttach";
import { computeMatchTags, tagsFor, type PlayerTag } from "../lib/postgameTags";
import {
  FOLDED_HISTORY_GROUPS,
  computeHistoryBounds,
  countsByGroup,
  historyGroupLabel,
  historyGroupOf,
  mergeHistoryItems,
  type HistoryGroupKey,
} from "../lib/historyGroups";
import type { HistoryArchive } from "../lib/useHistoryArchive";
import {
  areAllRowsExpanded,
  computeTeamBaseXpRanks,
  damageBreakdownTitle,
  formatFragsLabel,
  formatSurvivalCell,
  playerRowKey,
  resolveBaseXp,
  resolveRowPrPair,
  sliceVisibleTags,
  toggleAllKeysInSet,
  toggleKeyInSet,
  type BoardDensity,
} from "../lib/postgameLayout";
import { SquadSpotlight, TagPill, type SummaryReadySignal } from "./PostGameSpotlight";
import { BattleCurveCard } from "./BattleCurveCard";
import { PlayerBreakdownDrawer } from "./PlayerBreakdownDrawer";
import { usePrFocus } from "./SignalQualityBadge";
import {
  MatchHeader,
  formatWaitingTeammateDetail,
  getConcludedReplayState,
  outcomeMeta,
} from "./postgame/MatchHeader";
import type {
  Lang,
  LiveMatch,
  MatchReplayScanState,
  MatchSummaryItem,
  PrFocusMode,
  RadarPlayer,
  TeamAggregate,
} from "../types";

interface Props {
  lang: Lang;
  match: LiveMatch | null;
  history: MatchSummaryItem[];
  /** App-owned folded history groups (past week / month / year / older). Without it, groups use `history` only. */
  archive?: HistoryArchive;
  onSelectMatch: (id: string) => void;
  onTriggerPoll: (id: string) => void;
  polling: boolean;
  replayScanStates?: Record<string, MatchReplayScanState>;
  concludedNoReplayIds?: ReadonlySet<string>;
  onScanReplay?: (match: LiveMatch) => void;
  onPickReplayFile?: (match: LiveMatch) => void;
  onCancelAutoScan?: (matchId: string) => void;
  onOpenSettings?: () => void;
  summaryReadySignal?: SummaryReadySignal | null;
  onRegenerateFromReplay?: (match: LiveMatch) => void;
  replayRegenStates?: Record<string, ReplayRegenState>;
  /** Shows admin-only controls (forced AI review regenerate). */
  isAdmin?: boolean;
}

const DENSITY_CLASSES = {
  replay: {
    wide: "hidden @[680px]:block",
    medium: "hidden @[480px]:block @[680px]:hidden",
    narrow: "@[480px]:hidden",
  },
  standard: {
    wide: "hidden @[580px]:block",
    medium: "hidden @[440px]:block @[580px]:hidden",
    narrow: "@[440px]:hidden",
  },
} as const;

const WIDE_GRID_COLS = {
  replay: "grid-cols-[minmax(0,1fr)_50px_58px_34px_46px_46px_46px_42px_104px_48px]",
  standard: "grid-cols-[minmax(0,1fr)_60px_38px_48px_48px_104px_48px]",
} as const;

const MEDIUM_GRID_COLS = {
  replay: "grid-cols-[minmax(0,1fr)_64px_48px_54px_104px]",
  standard: "grid-cols-[minmax(0,1fr)_64px_52px_104px]",
} as const;

function DeltaText({ p }: { p: RadarPlayer }) {
  if (p.post_status !== "exact" || p.rating_delta === null) {
    return <span className="text-[11px] text-[var(--text-muted)] num">—</span>;
  }
  const d = p.rating_delta;
  const sign = d >= 0 ? "+" : "";
  const isOver = p.performance_tag === "overperformer";
  const isUnder = p.performance_tag === "underperformer";
  const color = isOver ? "var(--success)" : isUnder ? "var(--danger)" : "var(--text-muted)";
  return (
    <span
      className={`text-[12px] num whitespace-nowrap ${isOver || isUnder ? "font-semibold" : "font-normal"}`}
      style={{ color }}
    >
      {sign}
      {d.toFixed(1)}
    </span>
  );
}

function ActualScore({ p, zh }: { p: RadarPlayer; zh: boolean }) {
  if (p.post_status === "hidden") {
    return (
      <span className="inline-flex items-center gap-0.5 text-[11px] text-[var(--text-muted)] whitespace-nowrap">
        <Ban className="w-3 h-3 shrink-0" /> {zh ? "隐藏" : "Hid"}
      </span>
    );
  }
  if (p.post_status === "pending") {
    return (
      <span className="inline-flex items-center gap-0.5 text-[11px] text-[var(--text-muted)] whitespace-nowrap">
        <Clock className="w-3 h-3 shrink-0" /> {zh ? "等待" : "…"}
      </span>
    );
  }
  if (p.actual_rating !== null) {
    return (
      <span
        className="text-[13px] font-semibold num whitespace-nowrap"
        style={{ color: p.actual_color || "var(--text-primary)" }}
      >
        {p.actual_rating.toFixed(1)}
      </span>
    );
  }
  return <span className="text-[11px] text-[var(--text-muted)]">—</span>;
}

function RowPrMicroLine({ p, zh, prFocus }: { p: RadarPlayer; zh: boolean; prFocus: PrFocusMode }) {
  if (p.post_status !== "exact" && p.post_status !== "diluted") return null;
  const { impactPr, classicPr, divergence, hasFlashDivergence } = resolveRowPrPair(p);
  if (impactPr === null && classicPr === null) return null;

  if (impactPr !== null && classicPr !== null) {
    const impactFirst = prFocus === "impact";
    const firstVal = impactFirst ? impactPr : classicPr;
    const firstTag = impactFirst ? (zh ? "贡献" : "IPR") : "WN";
    const secondVal = impactFirst ? classicPr : impactPr;
    const secondTag = impactFirst ? "WN" : zh ? "贡献" : "IPR";
    const same = Math.abs(impactPr - classicPr) < 15;
    const tip = zh
      ? `贡献 PR ${impactPr.toLocaleString()} · 经典 PR ${classicPr.toLocaleString()}${
          divergence ? ` (${divergence > 0 ? "+" : ""}${divergence})` : ""
        }`
      : `Impact PR ${impactPr.toLocaleString()} · Classic PR ${classicPr.toLocaleString()}${
          divergence ? ` (${divergence > 0 ? "+" : ""}${divergence})` : ""
        }`;
    return (
      <div
        className="text-[11px] leading-tight num max-w-full flex flex-wrap items-center justify-center gap-x-1"
        title={tip}
        data-testid="row-pr-micro"
      >
        <span className="font-medium whitespace-nowrap" style={{ color: prColor(firstVal) }}>
          {firstTag} {firstVal.toLocaleString()}
        </span>
        {!same && (
          <span className="text-[var(--text-muted)] whitespace-nowrap">
            · {secondTag} {secondVal.toLocaleString()}
          </span>
        )}
        {hasFlashDivergence && <Zap className="w-2.5 h-2.5 text-[var(--warning)] shrink-0" aria-hidden="true" />}
      </div>
    );
  }

  const singleVal = impactPr ?? classicPr!;
  const singleTag = impactPr !== null ? (zh ? "贡献" : "IPR") : "PR";
  return (
    <div
      className="text-[11px] leading-tight num whitespace-nowrap text-center font-medium"
      style={{ color: prColor(singleVal) }}
      data-testid="row-pr-micro"
    >
      {singleTag} {singleVal.toLocaleString()}
    </div>
  );
}

function BaseXpValue({ p, rank, zh }: { p: RadarPlayer; rank?: number; zh: boolean }) {
  const bxp = resolveBaseXp(p);
  if (bxp === null) return <span className="text-[var(--text-muted)]">-</span>;
  return (
    <span
      className="inline-flex items-baseline justify-end gap-0.5 whitespace-nowrap num"
      title={
        zh
          ? `裸经验 ${bxp.toLocaleString()}${rank ? ` · 队内 #${rank}` : ""}`
          : `Base XP ${bxp.toLocaleString()}${rank ? ` · Team #${rank}` : ""}`
      }
    >
      <span className="font-medium text-[var(--text-primary)]">{bxp.toLocaleString()}</span>
      {rank === 1 && <sup className="text-[10px] font-medium leading-none text-[var(--text-muted)]">#1</sup>}
    </span>
  );
}

function PlayerChips({ p, zh }: { p: RadarPlayer; zh: boolean }) {
  return (
    <>
      {p.is_guildmate && <span className="chip chip-neutral">{zh ? "工会" : "Guild"}</span>}
      {p.post_status === "diluted" && (
        <span className="chip chip-warn">
          {p.actual_battles_delta > 1
            ? zh
              ? `${p.actual_battles_delta}局均值`
              : `${p.actual_battles_delta}g avg`
            : zh
              ? "多局稀释"
              : "Diluted"}
        </span>
      )}
    </>
  );
}

function ExpandableTags({
  tags,
  density,
  expanded,
  onToggle,
  zh,
}: {
  tags: PlayerTag[];
  density: BoardDensity;
  expanded: boolean;
  onToggle: () => void;
  zh: boolean;
}) {
  if (tags.length === 0) return null;
  const { visible, hiddenCount, canExpand, canCollapse } = sliceVisibleTags(tags, density, expanded);
  return (
    <div className="mt-1 flex flex-wrap items-center gap-1">
      {visible.map((t) => (
        <TagPill key={t.id} tag={t} zh={zh} size="sm" />
      ))}
      {canExpand && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onToggle();
          }}
          aria-expanded={false}
          title={zh ? `展开其余 ${hiddenCount} 个称号` : `Show ${hiddenCount} more`}
          className="chip chip-neutral hover:border-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer transition-colors num"
        >
          +{hiddenCount}
        </button>
      )}
      {canCollapse && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onToggle();
          }}
          aria-expanded={true}
          title={zh ? "收起称号" : "Collapse badges"}
          className="chip chip-neutral hover:text-[var(--text-primary)] cursor-pointer transition-colors"
        >
          {zh ? "收起" : "Less"}
        </button>
      )}
    </div>
  );
}

function selfRowStyle(p: RadarPlayer): React.CSSProperties {
  if (p.is_self) {
    return { boxShadow: "inset 2px 0 0 var(--accent)", background: "var(--bg-subtle)" };
  }
  return {};
}

function NarrowDetailStat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="meta truncate">{label}</div>
      <div className="mt-0.5 text-[12px] font-medium num text-[var(--text-primary)]">{children}</div>
    </div>
  );
}

interface TeamBoardProps {
  side: "friendly" | "enemy";
  rows: RadarPlayer[];
  agg?: TeamAggregate;
  hasReplay: boolean;
  tagMap: Map<string, PlayerTag[]>;
  lang: Lang;
  prFocus: PrFocusMode;
  onSelectPlayer: (p: RadarPlayer) => void;
}

function TeamBoard({ side, rows, agg, hasReplay, tagMap, lang, prFocus, onSelectPlayer }: TeamBoardProps) {
  const zh = lang === "zh";
  const [expandedRows, setExpandedRows] = useState<Set<string>>(() => new Set());
  const [expandedTags, setExpandedTags] = useState<Set<string>>(() => new Set());

  const rowKeys = useMemo(() => rows.map((p, idx) => playerRowKey(p, idx)), [rows]);
  const bxpRanks = useMemo(() => (hasReplay ? computeTeamBaseXpRanks(rows) : new Map<string, number>()), [rows, hasReplay]);
  const allExpanded = useMemo(() => areAllRowsExpanded(rowKeys, expandedRows), [rowKeys, expandedRows]);

  const densityCls = hasReplay ? DENSITY_CLASSES.replay : DENSITY_CLASSES.standard;
  const wideCols = hasReplay ? WIDE_GRID_COLS.replay : WIDE_GRID_COLS.standard;
  const mediumCols = hasReplay ? MEDIUM_GRID_COLS.replay : MEDIUM_GRID_COLS.standard;

  const sideLabel = side === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy";

  const handleToggleRow = (key: string) => setExpandedRows((prev) => toggleKeyInSet(prev, key));
  const handleToggleAll = () => setExpandedRows((prev) => toggleAllKeysInSet(rowKeys, prev));
  const handleToggleTags = (key: string) => setExpandedTags((prev) => toggleKeyInSet(prev, key));

  return (
    <div className="@container card overflow-hidden min-w-0" data-testid={`team-board-${side}`}>
      <div className="card-header flex-wrap">
        <div className="flex items-center gap-2 min-w-0 num">
          <span className="team-mark" data-side={side} />
          <span className="text-[13px] font-semibold whitespace-nowrap" style={{ color: `var(--${side})` }}>
            {sideLabel} · {agg?.avg_actual_rating?.toFixed(2) ?? "-"}
          </span>
          {agg?.avg_predicted_rating != null && (
            <span className="meta whitespace-nowrap">
              {zh ? "预测" : "pred"} {agg.avg_predicted_rating.toFixed(1)}
            </span>
          )}
        </div>
        {rows.length > 0 && (
          <button
            type="button"
            onClick={handleToggleAll}
            aria-pressed={allExpanded}
            data-testid={`expand-all-${side}`}
            className={`${densityCls.narrow} inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border border-[var(--border-color)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors whitespace-nowrap`}
          >
            {allExpanded ? (
              <>
                <ChevronsUp className="w-3 h-3 shrink-0" />
                {zh ? "全部收起" : "Collapse all"}
              </>
            ) : (
              <>
                <ChevronsDown className="w-3 h-3 shrink-0" />
                {zh ? "全部展开" : "Expand all"}
              </>
            )}
          </button>
        )}
      </div>

      {/* Wide density */}
      <div className={`${densityCls.wide} text-[12px] min-w-0`} data-density="wide">
        <div
          className={`grid ${wideCols} items-center gap-x-1.5 px-3 py-1.5 text-[11px] font-medium text-[var(--text-muted)] border-b border-[var(--border-color)]`}
        >
          <div className="text-left min-w-0 truncate">{zh ? "玩家 / 战舰" : "Player / Ship"}</div>
          {hasReplay && <div className="text-right whitespace-nowrap">{zh ? "裸经验" : "BXP"}</div>}
          <div className="text-right whitespace-nowrap">{zh ? "伤害" : "DMG"}</div>
          <div className="text-right whitespace-nowrap">{zh ? "击杀" : "Frags"}</div>
          <div className="text-right whitespace-nowrap">{zh ? "点亮" : "Spot"}</div>
          <div className="text-right whitespace-nowrap">{zh ? "潜在" : "Pot"}</div>
          {hasReplay && (
            <>
              <div className="text-right whitespace-nowrap">{zh ? "承伤" : "Taken"}</div>
              <div className="text-right whitespace-nowrap">{zh ? "存活" : "Alive"}</div>
            </>
          )}
          <div className="text-center whitespace-nowrap">{zh ? "评分 · PR" : "Score · PR"}</div>
          <div className="text-right whitespace-nowrap">Δ</div>
        </div>
        <div className="divide-y divide-[var(--border-color)]">
          {rows.map((p, idx) => {
            const key = rowKeys[idx];
            const rowTags = tagsFor(tagMap, p);
            const rowStyle = selfRowStyle(p);
            const dmgTitle = damageBreakdownTitle(p, zh);
            const bxpRank = bxpRanks.get(`${p.team}:${p.nickname}`);
            return (
              <div
                key={key}
                role="button"
                tabIndex={0}
                onClick={() => onSelectPlayer(p)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectPlayer(p);
                  }
                }}
                style={rowStyle}
                className={`grid ${wideCols} items-center gap-x-1.5 px-3 py-2 row-hover cursor-pointer min-w-0`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 flex-wrap min-w-0">
                    <span className="font-medium text-[var(--text-primary)] wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--text-muted)] font-normal">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                  </div>
                  <div className="meta truncate mt-0.5">
                    <span className="font-semibold num">{formatTier(p.ship_tier)}</span> {shipDisplayName(p, lang)}
                  </div>
                  <ExpandableTags
                    tags={rowTags}
                    density="wide"
                    expanded={expandedTags.has(key)}
                    onToggle={() => handleToggleTags(key)}
                    zh={zh}
                  />
                </div>
                {hasReplay && (
                  <div className="text-right whitespace-nowrap">
                    <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                  </div>
                )}
                <div className="text-right num font-medium text-[var(--text-primary)] whitespace-nowrap" title={dmgTitle}>
                  {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                </div>
                <div className="text-right num text-[var(--text-secondary)] whitespace-nowrap">{p.actual_frags ?? "-"}</div>
                <div className="text-right num text-[var(--text-secondary)] whitespace-nowrap">
                  {formatCompactNumber(p.actual_spotting)}
                </div>
                <div className="text-right num text-[var(--text-secondary)] whitespace-nowrap">
                  {formatCompactNumber(p.actual_potential)}
                </div>
                {hasReplay && (
                  <>
                    <div className="text-right num text-[var(--text-secondary)] whitespace-nowrap">
                      {isReplaySourced(p) ? formatCompactNumber(p.actual_damage_received) : "-"}
                    </div>
                    <div
                      className="text-right num whitespace-nowrap"
                      style={{ color: p.actual_survived ? "var(--success)" : "var(--text-muted)" }}
                    >
                      {formatSurvivalCell(p, zh)}
                    </div>
                  </>
                )}
                <div className="flex flex-col items-center justify-center gap-0.5 whitespace-nowrap">
                  <div className="flex items-center justify-center gap-1 num">
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {showsPrediction(p) && p.predicted_rating !== null ? p.predicted_rating.toFixed(1) : "—"}
                    </span>
                    <ArrowRight className="w-2.5 h-2.5 shrink-0 text-[var(--text-muted)]" />
                    <ActualScore p={p} zh={zh} />
                  </div>
                  <RowPrMicroLine p={p} zh={zh} prFocus={prFocus} />
                </div>
                <div className="text-right whitespace-nowrap">
                  <DeltaText p={p} />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Medium density */}
      <div className={`${densityCls.medium} text-[12px] min-w-0`} data-density="medium">
        <div
          className={`grid ${mediumCols} items-center gap-x-1.5 px-3 py-1.5 text-[11px] font-medium text-[var(--text-muted)] border-b border-[var(--border-color)]`}
        >
          <div className="text-left min-w-0 truncate">{zh ? "玩家 / 战舰" : "Player / Ship"}</div>
          <div className="text-right leading-tight whitespace-nowrap">
            <div>{zh ? "伤害" : "DMG"}</div>
            <div className="font-normal opacity-80">{zh ? "击杀" : "Frags"}</div>
          </div>
          <div className="text-right leading-tight whitespace-nowrap">
            <div>{zh ? "点亮" : "Spot"}</div>
            <div className="font-normal opacity-80">{zh ? "潜在" : "Pot"}</div>
          </div>
          {hasReplay && (
            <div className="text-right leading-tight whitespace-nowrap">
              <div>{zh ? "裸经验" : "BXP"}</div>
              <div className="font-normal opacity-80">{zh ? "存活" : "Alive"}</div>
            </div>
          )}
          <div className="text-center leading-tight whitespace-nowrap">
            <div>{zh ? "评分 · PR" : "Score · PR"}</div>
            <div className="font-normal opacity-80">Δ</div>
          </div>
        </div>
        <div className="divide-y divide-[var(--border-color)]">
          {rows.map((p, idx) => {
            const key = rowKeys[idx];
            const rowTags = tagsFor(tagMap, p);
            const rowStyle = selfRowStyle(p);
            const dmgTitle = damageBreakdownTitle(p, zh);
            const bxpRank = bxpRanks.get(`${p.team}:${p.nickname}`);
            return (
              <div
                key={key}
                role="button"
                tabIndex={0}
                onClick={() => onSelectPlayer(p)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectPlayer(p);
                  }
                }}
                style={rowStyle}
                className={`grid ${mediumCols} items-center gap-x-1.5 px-3 py-2 row-hover cursor-pointer min-w-0`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5 flex-wrap min-w-0">
                    <span className="font-medium text-[var(--text-primary)] wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--text-muted)] font-normal">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                  </div>
                  <div className="meta truncate mt-0.5">
                    <span className="font-semibold num">{formatTier(p.ship_tier)}</span> {shipDisplayName(p, lang)}
                  </div>
                  <ExpandableTags
                    tags={rowTags}
                    density="medium"
                    expanded={expandedTags.has(key)}
                    onToggle={() => handleToggleTags(key)}
                    zh={zh}
                  />
                </div>
                <div className="text-right leading-tight whitespace-nowrap" title={dmgTitle}>
                  <div className="num font-medium">{p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}</div>
                  <div className="meta num">{formatFragsLabel(p.actual_frags, zh)}</div>
                </div>
                <div className="text-right leading-tight whitespace-nowrap">
                  <div className="num text-[var(--text-secondary)]">{formatCompactNumber(p.actual_spotting)}</div>
                  <div className="meta num">{formatCompactNumber(p.actual_potential)}</div>
                </div>
                {hasReplay && (
                  <div className="text-right leading-tight whitespace-nowrap">
                    <div>
                      <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                    </div>
                    <div
                      className="meta num"
                      style={{ color: p.actual_survived ? "var(--success)" : "var(--text-muted)" }}
                      title={
                        isReplaySourced(p)
                          ? `${zh ? "承伤" : "Taken"} ${formatCompactNumber(p.actual_damage_received)}`
                          : undefined
                      }
                    >
                      {formatSurvivalCell(p, zh)}
                    </div>
                  </div>
                )}
                <div className="flex flex-col items-center gap-0.5 whitespace-nowrap">
                  <div className="flex items-center justify-center gap-1 num">
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {showsPrediction(p) && p.predicted_rating !== null ? p.predicted_rating.toFixed(1) : "—"}
                    </span>
                    <ArrowRight className="w-2.5 h-2.5 shrink-0 text-[var(--text-muted)]" />
                    <ActualScore p={p} zh={zh} />
                  </div>
                  <RowPrMicroLine p={p} zh={zh} prFocus={prFocus} />
                  <DeltaText p={p} />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Narrow density */}
      <div className={`${densityCls.narrow} divide-y divide-[var(--border-color)] text-[12px] min-w-0`} data-density="narrow">
        {rows.map((p, idx) => {
          const key = rowKeys[idx];
          const rowTags = tagsFor(tagMap, p);
          const rowStyle = selfRowStyle(p);
          const dmgTitle = damageBreakdownTitle(p, zh);
          const isExpanded = expandedRows.has(key);
          const detailId = `postgame-detail-${side}-${idx}`;
          const bxpRank = bxpRanks.get(`${p.team}:${p.nickname}`);

          return (
            <div key={key} style={rowStyle} className="min-w-0">
              <button
                type="button"
                onClick={() => handleToggleRow(key)}
                aria-expanded={isExpanded}
                aria-controls={detailId}
                className="w-full text-left px-3 py-2 row-hover cursor-pointer flex flex-col gap-1 min-w-0"
              >
                <div className="flex items-start justify-between gap-2 min-w-0 w-full">
                  <div className="flex items-center gap-x-1.5 gap-y-0.5 flex-wrap min-w-0 flex-1 leading-snug">
                    <span className="font-medium text-[var(--text-primary)] wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--text-muted)] font-normal">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                    <span className="meta min-w-0">
                      <span className="font-semibold num whitespace-nowrap">{formatTier(p.ship_tier)}</span>{" "}
                      {shipDisplayName(p, lang)}
                    </span>
                  </div>
                  <div className="shrink-0 flex items-center gap-1.5">
                    <div className="flex flex-col items-end gap-0.5">
                      <ActualScore p={p} zh={zh} />
                      <RowPrMicroLine p={p} zh={zh} prFocus={prFocus} />
                    </div>
                    <ChevronDown
                      className={`w-3.5 h-3.5 text-[var(--text-muted)] transition-transform duration-150 ${
                        isExpanded ? "rotate-180" : ""
                      }`}
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 flex-wrap min-w-0 w-full">
                  <div className="flex items-center gap-2.5 flex-wrap min-w-0">
                    <span className="font-medium num" title={dmgTitle}>
                      <span className="meta mr-1">{zh ? "伤害" : "DMG"}</span>
                      {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                    </span>
                    <span className="meta num">{formatFragsLabel(p.actual_frags, zh)}</span>
                    {hasReplay && resolveBaseXp(p) !== null && (
                      <span className="meta num">
                        <span className="mr-0.5">{zh ? "裸经验" : "BXP"}</span>
                        <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                      </span>
                    )}
                  </div>
                  <div className="shrink-0">
                    <DeltaText p={p} />
                  </div>
                </div>
              </button>

              {isExpanded && (
                <div
                  id={detailId}
                  className="px-3 pb-2.5 pt-2 border-t border-[var(--border-color)] space-y-2 min-w-0"
                >
                  <div className="grid grid-cols-2 @[320px]:grid-cols-3 gap-x-3 gap-y-2 min-w-0">
                    <NarrowDetailStat label={zh ? "预测评分" : "Predicted"}>
                      {showsPrediction(p) && p.predicted_rating !== null ? p.predicted_rating.toFixed(1) : "—"}
                    </NarrowDetailStat>
                    <NarrowDetailStat label={zh ? "点亮" : "Spotting"}>
                      {formatCompactNumber(p.actual_spotting)}
                    </NarrowDetailStat>
                    <NarrowDetailStat label={zh ? "潜在" : "Potential"}>
                      {formatCompactNumber(p.actual_potential)}
                    </NarrowDetailStat>
                    {hasReplay && (
                      <>
                        <NarrowDetailStat label={zh ? "裸经验" : "Base XP"}>
                          <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                        </NarrowDetailStat>
                        <NarrowDetailStat label={zh ? "承伤" : "Damage Taken"}>
                          {isReplaySourced(p) ? formatCompactNumber(p.actual_damage_received) : "-"}
                        </NarrowDetailStat>
                        <NarrowDetailStat label={zh ? "存活" : "Survival"}>
                          <span style={{ color: p.actual_survived ? "var(--success)" : "var(--text-secondary)" }}>
                            {formatSurvivalCell(p, zh, true)}
                          </span>
                        </NarrowDetailStat>
                      </>
                    )}
                  </div>
                  <div className="flex items-center justify-between gap-2 flex-wrap pt-0.5">
                    <div className="min-w-0 flex-1">
                      {rowTags.length > 0 && (
                        <ExpandableTags
                          tags={rowTags}
                          density="narrow"
                          expanded={expandedTags.has(key)}
                          onToggle={() => handleToggleTags(key)}
                          zh={zh}
                        />
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => onSelectPlayer(p)}
                      aria-label={zh ? "查看评分明细" : "Inspect score breakdown"}
                      title={zh ? "评分明细" : "Breakdown"}
                      className="p-1.5 rounded-md border border-[var(--border-color)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors shrink-0"
                    >
                      <BarChart2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Compact battle start time for the history rail. */
function formatMatchTime(startedAtSec: number, zh: boolean): string {
  const d = new Date(startedAtSec * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const startOfToday = new Date();
  startOfToday.setHours(0, 0, 0, 0);
  const dayDiff = Math.round((startOfToday.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000);
  if (dayDiff <= 0) return hm;
  if (dayDiff === 1) return `${zh ? "昨天" : "Yday"} ${hm}`;
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return d.getFullYear() === startOfToday.getFullYear() ? `${md} ${hm}` : `${d.getFullYear()}-${md}`;
}

export const PostGameView: React.FC<Props> = ({
  lang,
  match,
  history,
  archive,
  onSelectMatch,
  onTriggerPoll,
  polling,
  replayScanStates,
  concludedNoReplayIds,
  onScanReplay,
  onPickReplayFile,
  onCancelAutoScan,
  onOpenSettings,
  summaryReadySignal,
  onRegenerateFromReplay,
  isAdmin = false,
  replayRegenStates,
}) => {
  const zh = lang === "zh";
  const [historyOpen, setHistoryOpen] = useState(false);
  const [breakdownKey, setBreakdownKey] = useState<{ team: string; nickname: string } | null>(null);
  const [prFocus] = usePrFocus();

  const breakdownPlayer = useMemo(() => {
    if (!breakdownKey || !match) return null;
    return (
      match.players.find((p) => p.team === breakdownKey.team && p.nickname === breakdownKey.nickname) || null
    );
  }, [match, breakdownKey]);

  const handleOpenBreakdown = (p: RadarPlayer) => {
    setBreakdownKey({ team: p.team, nickname: p.nickname });
  };

  const selfPlayer = useMemo(() => (match?.players || []).find((p) => p.is_self) || null, [match]);

  const squadPlayers = useMemo(() => {
    const allies = (match?.players || []).filter(
      (p) => p.team === "friendly" && (p.is_self || p.is_guildmate || p.highlight_tags.includes("clanmate"))
    );
    return [...allies].sort((a, b) => {
      if (a.is_self !== b.is_self) return a.is_self ? -1 : 1;
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });
  }, [match]);

  const tagMap = useMemo(() => computeMatchTags(match?.players || [], match?.outcome || "unknown", isRanked(match?.match_group)), [match]);

  const spotlightPlayers = useMemo(() => {
    const isSoloMode = match?.match_group === "pvp_solo" || isRanked(match?.match_group);
    const mates = squadPlayers.filter((p) => !p.is_self);
    const preferred = isSoloMode
      ? mates
      : [...mates.filter((p) => p.is_guildmate), ...mates.filter((p) => !p.is_guildmate)];
    return [...(selfPlayer ? [selfPlayer] : []), ...preferred.slice(0, 2)];
  }, [squadPlayers, selfPlayer, match]);

  const sortPost = (rows: RadarPlayer[]) =>
    [...rows].sort((a, b) => {
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });

  const friendly = useMemo(() => sortPost((match?.players || []).filter((p) => p.team === "friendly")), [match]);
  const enemy = useMemo(() => sortPost((match?.players || []).filter((p) => p.team === "enemy")), [match]);

  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const earliestWaitUntil = useMemo(() => {
    let minTs: number | null = null;
    const consider = (ts: number | null | undefined) => {
      if (typeof ts === "number" && ts > nowSec && ts - nowSec <= 24 * 3600) {
        if (minTs === null || ts < minTs) minTs = ts;
      }
    };
    consider(match?.coverage?.teammate_wait_until);
    if (match) {
      const st = replayScanStates?.[match.id];
      if (st?.phase === "incomplete-replay") consider(st.waitUntil);
    }
    for (const item of history) {
      consider(item.coverage?.teammate_wait_until);
      const st = replayScanStates?.[item.id];
      if (st?.phase === "incomplete-replay") consider(st.waitUntil);
    }
    return minTs;
  }, [match, history, replayScanStates, nowSec]);

  useEffect(() => {
    if (earliestWaitUntil === null) return;
    const delayMs = Math.max(500, (earliestWaitUntil - Math.floor(Date.now() / 1000)) * 1000 + 250);
    const tid = window.setTimeout(() => {
      setNowSec(Math.floor(Date.now() / 1000));
    }, delayMs);
    return () => window.clearTimeout(tid);
  }, [earliestWaitUntil]);

  const hasReplay = match?.coverage?.result_source === "replay";
  const activeScanState: MatchReplayScanState = (match && replayScanStates?.[match.id]) || { phase: "idle" };
  const justUpgraded = activeScanState.phase === "upgraded" && !activeScanState.dismissed;
  const activeConcludedState = match
    ? getConcludedReplayState(match.coverage, activeScanState, concludedNoReplayIds, match.id, nowSec)
    : { concluded: false, waitingNames: [], waitingCount: 0, waitUntil: null };
  const activeLocalConcluded = activeConcludedState.concluded;
  const activeWaitingNames = activeConcludedState.waitingNames;
  const activeWaitingCount = activeConcludedState.waitingCount;

  const [localOpen, setLocalOpen] = useState<ReadonlySet<HistoryGroupKey>>(() => new Set());
  const fallbackBounds = useMemo(() => computeHistoryBounds(), []);
  const historyBounds = archive?.bounds ?? fallbackBounds;
  const openGroups = archive?.open ?? localOpen;
  const groupCounts = useMemo(() => countsByGroup(archive?.counts), [archive?.counts]);
  const toggleGroup = (key: HistoryGroupKey) => {
    if (archive) archive.toggle(key);
    else
      setLocalOpen((prev) => {
        const next = new Set(prev);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      });
  };
  const groupedHistory = useMemo(() => {
    const out = { today: [], week: [], month: [], year: [], older: [] } as Record<HistoryGroupKey, MatchSummaryItem[]>;
    for (const key of Object.keys(out) as HistoryGroupKey[]) {
      const live = history.filter((h) => historyGroupOf(h.started_at, historyBounds) === key);
      const extra = (archive?.groups[key]?.items ?? []).filter(
        (h) => historyGroupOf(h.started_at, historyBounds) === key
      );
      out[key] = mergeHistoryItems(live, extra);
    }
    return out;
  }, [history, archive?.groups, historyBounds]);
  const loadedCount = Object.values(groupedHistory).reduce((n, items) => n + items.length, 0);
  const knownCounts = archive?.counts;
  const totalCount =
    Array.isArray(knownCounts) && knownCounts.length > 0
      ? Math.max(loadedCount, knownCounts.reduce((a, b) => a + b, 0))
      : loadedCount;

  // Keep the selected match visible: unfold the group that holds it.
  const selectedGroup = match ? historyGroupOf(match.started_at, historyBounds) : null;
  const revealGroup = archive?.reveal;
  useEffect(() => {
    if (!selectedGroup || selectedGroup === "today") return;
    if (revealGroup) revealGroup(selectedGroup);
    else setLocalOpen((prev) => (prev.has(selectedGroup) ? prev : new Set([...prev, selectedGroup])));
  }, [match?.id, selectedGroup, revealGroup]);

  function renderHistoryTitle(item: MatchSummaryItem) {
    const shipName =
      item.self_ship_tier && item.self_ship_tier > 0
        ? zh
          ? item.self_ship_name_zh || item.self_ship_name_en
          : item.self_ship_name_en || item.self_ship_name_zh
        : "";
    if (shipName) {
      return (
        <span className="truncate flex items-baseline gap-1 min-w-0">
          <span className="font-semibold text-[var(--text-muted)] num shrink-0">
            {formatTier(item.self_ship_tier!)}
          </span>
          <span className="truncate">{shipName}</span>
        </span>
      );
    }
    return <span className="truncate">{item.map_display_name || item.map_name || (zh ? "对局" : "Battle")}</span>;
  }

  function renderHistoryItem(item: MatchSummaryItem, onPicked?: () => void) {
          const active = match?.id === item.id;
          const om = outcomeMeta(item.outcome, item.status, zh);
          const itemScan = replayScanStates?.[item.id];
          const itemHasReplay = item.coverage?.result_source === "replay";
          const itemScanning =
            itemScan?.phase === "auto-scanning" ||
            itemScan?.phase === "manual-scanning" ||
            itemScan?.phase === "found-and-uploading";
          const itemConcluded = getConcludedReplayState(
            item.coverage,
            itemScan,
            concludedNoReplayIds,
            item.id,
            nowSec
          );
          const itemConcludedNoReplay = !itemHasReplay && itemConcluded.concluded;
          const needsReplayDot = !itemHasReplay && !itemConcludedNoReplay && item.status !== "live";
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectMatch(item.id);
                onPicked?.();
              }}
              className={`w-full text-left px-2.5 py-2 rounded-md cursor-pointer transition-colors min-w-0 ${
                active ? "bg-[var(--bg-subtle)]" : "hover:bg-[var(--bg-subtle)]"
              }`}
            >
              <div className="flex items-center justify-between gap-2 text-[12px] font-medium min-w-0">
                {renderHistoryTitle(item)}
                <span className="inline-flex items-baseline gap-1.5 shrink-0">
                  {typeof item.self_actual_rating === "number" && Number.isFinite(item.self_actual_rating) && (
                    <span
                      className="text-[11px] font-semibold num"
                      style={{ color: item.self_actual_color || "var(--text-secondary)" }}
                      title={zh ? `评分 ${item.self_actual_rating.toFixed(1)}` : `Rating ${item.self_actual_rating.toFixed(1)}`}
                      data-testid={`history-rating-${item.id}`}
                    >
                      {item.self_actual_rating.toFixed(1)}
                    </span>
                  )}
                  <span className="text-[11px] font-semibold" style={{ color: om.color }}>
                    {om.short}
                  </span>
                </span>
              </div>
              <div className="meta mt-0.5 flex items-center justify-between gap-1.5 num min-w-0">
                <span className="truncate">
                  {item.realm.toUpperCase()} · {modeLabel(item.match_group, lang)}
                </span>
                <span className="inline-flex items-center gap-1.5 shrink-0">
                  {itemScanning ? (
                    <Loader2
                      role="img"
                      className="w-3 h-3 animate-spin text-[var(--accent)] shrink-0"
                      aria-label={zh ? "正在扫描回放" : "Scanning replay"}
                    />
                  ) : itemConcluded.waitingCount > 0 ? (
                    <span
                      className="w-1.5 h-1.5 rounded-full shrink-0"
                      style={{ background: "var(--accent)" }}
                      data-testid={`history-waiting-dot-${item.id}`}
                      title={formatWaitingTeammateDetail(
                        itemConcluded.waitingNames,
                        itemConcluded.waitingCount,
                        zh
                      )}
                      aria-label={zh ? "等待队友回放" : "Waiting for ally replay"}
                    />
                  ) : needsReplayDot ? (
                    <span
                      className="w-1.5 h-1.5 rounded-full shrink-0"
                      style={{ background: "var(--warning)" }}
                      data-testid={`history-missing-dot-${item.id}`}
                      title={
                        zh
                          ? `无本地回放（API ${item.coverage.exact_count}/${item.coverage.total_humans}）`
                          : `No replay (API ${item.coverage.exact_count}/${item.coverage.total_humans})`
                      }
                      aria-label={zh ? "无本地回放" : "No replay"}
                    />
                  ) : null}
                  <span className="shrink-0" title={new Date(item.started_at * 1000).toLocaleString(zh ? "zh-CN" : "en-US")}>
                    {formatMatchTime(item.started_at, zh)}
                  </span>
                </span>
              </div>
            </button>
          );
  }

  function renderHistoryList(onPicked?: () => void, listId = "history-rail") {
    const todayCount = groupCounts.today;
    const todayItems = groupedHistory.today;
    const todayState = archive?.groups.today;
    const showTodayMore =
      !!archive &&
      typeof todayCount === "number" &&
      todayCount > todayItems.length &&
      todayState?.hasMore !== false &&
      !todayState?.error;
    if (totalCount === 0) {
      return (
        <div className="empty-state">
          <div className="empty-state-icon">
            <Inbox className="w-5 h-5" />
          </div>
          {zh ? "暂无对局" : "No matches"}
        </div>
      );
    }
    return (
      <>
        <div className="px-2.5 pt-1 pb-0.5 flex items-center justify-between meta" data-testid="history-group-today">
          <span className="font-semibold">{historyGroupLabel("today", zh)}</span>
          <span className="num">{todayCount ?? todayItems.length}</span>
        </div>
        {todayItems.length === 0 && (
          <div className="px-2.5 py-1.5 meta">{zh ? "今天暂无对局" : "No matches today"}</div>
        )}
        {todayItems.map((item) => renderHistoryItem(item, onPicked))}
        {showTodayMore && renderLoadMore("today", todayItems[todayItems.length - 1] ?? null)}
        {todayState?.error && !todayState.loading && (
          <button
            type="button"
            className="w-full px-2.5 py-1.5 meta text-left text-[var(--danger)] hover:bg-[var(--bg-subtle)] rounded-md cursor-pointer"
            onClick={() => archive?.loadMore("today", todayItems[todayItems.length - 1] ?? null)}
          >
            {zh ? "加载失败，点击重试" : "Failed to load · retry"}
          </button>
        )}
        {(archive?.supported ?? true) && FOLDED_HISTORY_GROUPS.map((key) => {
          const items = groupedHistory[key];
          const known = groupCounts[key];
          if (known === 0 && items.length === 0) return null;
          if (known === undefined && !archive && items.length === 0) return null;
          const isOpen = openGroups.has(key);
          const g = archive?.groups[key];
          return (
            <div key={key} className="min-w-0" data-testid={`history-group-${key}`}>
              <button
                type="button"
                onClick={() => toggleGroup(key)}
                aria-expanded={isOpen}
                aria-controls={`${listId}-${key}`}
                data-testid={`history-group-toggle-${key}`}
                className="sticky -top-1.5 z-10 w-full mt-1 px-2.5 py-1.5 rounded-md flex items-center justify-between gap-2 meta bg-[var(--bg-app)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors"
              >
                <span className="inline-flex items-center gap-1 font-semibold">
                  <ChevronDown
                    className={`w-3 h-3 transition-transform duration-150 ${isOpen ? "" : "-rotate-90"}`}
                  />
                  {historyGroupLabel(key, zh)}
                </span>
                <span className="num">{known ?? (g?.loaded || !archive ? items.length : "")}</span>
              </button>
              {isOpen && (
                <div id={`${listId}-${key}`} className="space-y-0.5">
                  {items.map((item) => renderHistoryItem(item, onPicked))}
                  {g?.loading && (
                    <div className="px-2.5 py-1.5 meta inline-flex items-center gap-1.5" role="status" aria-live="polite">
                      <Loader2 className="w-3 h-3 animate-spin" aria-hidden="true" />
                      {zh ? "加载中…" : "Loading…"}
                    </div>
                  )}
                  {g?.error && !g.loading && (
                    <button
                      type="button"
                      className="w-full px-2.5 py-1.5 meta text-left text-[var(--danger)] hover:bg-[var(--bg-subtle)] rounded-md cursor-pointer"
                      onClick={() => archive?.loadMore(key)}
                    >
                      {zh ? "加载失败，点击重试" : "Failed to load · retry"}
                    </button>
                  )}
                  {g?.loaded && !g.loading && !g.error && g.hasMore && renderLoadMore(key)}
                  {!g?.loading && items.length === 0 && (g?.loaded || !archive) && (
                    <div className="px-2.5 py-1.5 meta">{zh ? "暂无对局" : "No matches"}</div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </>
    );
  }

  function renderLoadMore(key: HistoryGroupKey, cursor?: MatchSummaryItem | null) {
    const loading = archive?.groups[key]?.loading;
    return (
      <button
        type="button"
        disabled={loading}
        onClick={() => archive?.loadMore(key, cursor)}
        data-testid={`history-load-more-${key}`}
        className="w-full px-2.5 py-1.5 meta text-left rounded-md hover:bg-[var(--bg-subtle)] cursor-pointer disabled:opacity-60"
      >
        {loading ? (zh ? "加载中…" : "Loading…") : zh ? "加载更多" : "Load more"}
      </button>
    );
  }

  const activeHistoryItem = useMemo(() => {
    if (!match) return null;
    for (const items of Object.values(groupedHistory)) {
      const hit = items.find((h) => h.id === match.id);
      if (hit) return hit;
    }
    return null;
  }, [groupedHistory, match]);

  return (
    <div className="@container h-full min-w-0 overflow-hidden">
      <div className="flex flex-col @[820px]:flex-row h-full min-w-0 overflow-hidden">
        {/* Narrow Match History Drawer Bar */}
        <div className="@[820px]:hidden shrink-0 border-b border-[var(--border-color)] bg-[var(--bg-app)] min-w-0">
          <button
            type="button"
            onClick={() => setHistoryOpen((v) => !v)}
            aria-expanded={historyOpen}
            aria-controls="postgame-history-drawer"
            data-testid="history-drawer-toggle"
            className="chrome-safe-r w-full px-3 py-2 flex items-center justify-between gap-2 text-left cursor-pointer hover:bg-[var(--bg-subtle)] transition-colors min-w-0"
          >
            <span className="flex items-center gap-2 min-w-0 text-[12px] font-semibold">
              <History className="w-3.5 h-3.5 shrink-0 text-[var(--text-muted)]" />
              <span className="shrink-0">{zh ? "对局记录" : "History"}</span>
              <span className="meta num shrink-0">({totalCount})</span>
              {activeHistoryItem && (
                <span className="inline-flex items-baseline gap-1 text-[12px] font-normal text-[var(--text-secondary)] min-w-0">
                  <span aria-hidden="true">·</span>
                  {renderHistoryTitle(activeHistoryItem)}
                </span>
              )}
            </span>
            <ChevronDown
              className={`w-4 h-4 shrink-0 text-[var(--text-muted)] transition-transform duration-150 ${
                historyOpen ? "rotate-180" : ""
              }`}
            />
          </button>
          {historyOpen && (
            <div
              id="postgame-history-drawer"
              className="max-h-[60vh] overflow-y-auto [scrollbar-gutter:stable] p-1.5 space-y-0.5 border-t border-[var(--border-color)] min-w-0"
            >
              {renderHistoryList(() => setHistoryOpen(false), "history-drawer")}
            </div>
          )}
        </div>

        {/* Wide Match History Rail */}
        <div className="hidden @[820px]:flex w-52 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-app)] flex-col h-full min-h-0">
          <div className="px-3 py-2.5 border-b border-[var(--border-color)] flex items-center justify-between">
            <span className="section-label">{zh ? "对局记录" : "History"}</span>
            <span className="meta num">{totalCount}</span>
          </div>
          <div className="flex-1 overflow-y-auto [scrollbar-gutter:stable] p-1.5 space-y-0.5 min-w-0">{renderHistoryList()}</div>
        </div>

        {/* Main Post-Game Dashboard */}
        <div className="chrome-safe-t flex-1 min-w-0 overflow-y-auto p-3 @[560px]:p-4 space-y-3.5">
          {!match ? (
            <div className="empty-state h-full">
              <div className="empty-state-icon">
                <Trophy className="w-5 h-5" />
              </div>
              <div className="font-medium text-[var(--text-secondary)]">{zh ? "尚未选择对局" : "No match selected"}</div>
            </div>
          ) : (
            <>
              <MatchHeader
                match={match}
                selfPlayer={selfPlayer}
                hasReplay={hasReplay}
                localReplayConcluded={activeLocalConcluded}
                waitingNames={activeWaitingNames}
                waitingCount={activeWaitingCount}
                scanState={activeScanState}
                polling={polling}
                lang={lang}
                onTriggerPoll={onTriggerPoll}
                onScanReplay={onScanReplay}
                onPickReplayFile={onPickReplayFile}
                onCancelAutoScan={onCancelAutoScan}
                onOpenSettings={onOpenSettings}
                onRegenerateFromReplay={onRegenerateFromReplay}
                regenState={replayRegenStates?.[match.id]}
              />

              <BattleCurveCard match={match} lang={lang} />

              <SquadSpotlight
                players={spotlightPlayers}
                tagMap={tagMap}
                outcome={match.outcome}
                matchId={match.id}
                ranked={isRanked(match.match_group)}
                lang={lang}
                onOpenBreakdown={handleOpenBreakdown}
                justUpgraded={justUpgraded}
                freshPostGame={(() => {
                  if (justUpgraded) return true;
                  const refTs = match.ended_at ?? match.started_at;
                  return typeof refTs === "number" && refTs > 0 && Date.now() / 1000 - refTs <= 15 * 60;
                })()}
                autoGenerateSelf={(() => {
                  const scanInFlight =
                    activeScanState.phase === "auto-scanning" ||
                    activeScanState.phase === "manual-scanning" ||
                    activeScanState.phase === "found-and-uploading";
                  if (scanInFlight) return false;
                  if (justUpgraded) return true;
                  const refTs = match.ended_at ?? match.started_at;
                  return typeof refTs === "number" && refTs > 0 && Date.now() / 1000 - refTs <= 15 * 60;
                })()}
                summaryReadySignal={summaryReadySignal}
                isAdmin={isAdmin}
                title={
                  spotlightPlayers.length > 1
                    ? zh
                      ? "车队"
                      : "Squad"
                    : zh
                      ? "你的表现"
                      : "Your Performance"
                }
              />

              <div className="@container min-w-0">
                <div className="grid grid-cols-1 @[1400px]:grid-cols-2 gap-3.5 items-start min-w-0">
                  <TeamBoard
                    key={`${match.id}-friendly`}
                    side="friendly"
                    rows={friendly}
                    agg={match.summary.friendly}
                    hasReplay={hasReplay}
                    tagMap={tagMap}
                    lang={lang}
                    prFocus={prFocus}
                    onSelectPlayer={handleOpenBreakdown}
                  />
                  <TeamBoard
                    key={`${match.id}-enemy`}
                    side="enemy"
                    rows={enemy}
                    agg={match.summary.enemy}
                    hasReplay={hasReplay}
                    tagMap={tagMap}
                    lang={lang}
                    prFocus={prFocus}
                    onSelectPlayer={handleOpenBreakdown}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      <PlayerBreakdownDrawer
        player={breakdownPlayer}
        noteContext={match ? { realm: match.realm, mapName: match.map_display_name || match.map_name } : undefined}
        mode="postgame"
        lang={lang}
        lobbyPlayers={match?.players}
        onClose={() => setBreakdownKey(null)}
      />
    </div>
  );
};
