import React, { useEffect, useMemo, useState } from "react";
import {
  RefreshCw,
  TrendingUp,
  TrendingDown,
  Ban,
  Info,
  Clock,
  Trophy,
  ArrowRight,
  ShieldCheck,
  Swords,
  Inbox,
  ChevronDown,
  ChevronsDown,
  ChevronsUp,
  History,
  BarChart2,
  Loader2,
  FileWarning,
  FolderOpen,
  CheckCircle2,
  AlertCircle,
  FileSearch,
  X,
} from "lucide-react";
import { formatCompactNumber, formatTier, prColor, shipDisplayName, showsPrediction } from "../lib/radarMath";
import { formatDuration, isReplaySourced } from "../lib/replayStats";
import { computeMatchTags, tagsFor, type PlayerTag } from "../lib/postgameTags";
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
import { SquadSpotlight, TagPill } from "./PostGameSpotlight";
import { PlayerBreakdownDrawer } from "./PlayerBreakdownDrawer";
import { SignalQualityBadge, usePrFocus } from "./SignalQualityBadge";
import type {
  Lang,
  LiveMatch,
  MatchCoverage,
  MatchReplayScanState,
  MatchSummaryItem,
  PrFocusMode,
  RadarPlayer,
  ReplayScanErrorCode,
  TeamAggregate,
} from "../types";

interface Props {
  lang: Lang;
  match: LiveMatch | null;
  history: MatchSummaryItem[];
  onSelectMatch: (id: string) => void;
  onTriggerPoll: (id: string) => void;
  polling: boolean;
  replayScanStates?: Record<string, MatchReplayScanState>;
  concludedNoReplayIds?: ReadonlySet<string>;
  onScanReplay?: (match: LiveMatch) => void;
  onPickReplayFile?: (match: LiveMatch) => void;
  onCancelAutoScan?: (matchId: string) => void;
  onDismissUpgrade?: (matchId: string) => void;
  onOpenSettings?: () => void;
}

/**
 * Literal Tailwind v4 container-query visibility classes synced with `BOARD_BREAKPOINTS`
 * in `desktop/src/lib/postgameLayout.ts`. Kept as static strings so Tailwind's scanner emits them.
 */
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
  replay: "grid-cols-[minmax(0,1fr)_48px_56px_32px_44px_44px_44px_42px_108px_60px]",
  standard: "grid-cols-[minmax(0,1fr)_58px_36px_46px_46px_110px_64px]",
} as const;

const MEDIUM_GRID_COLS = {
  replay: "grid-cols-[minmax(0,1fr)_62px_48px_54px_110px]",
  standard: "grid-cols-[minmax(0,1fr)_64px_52px_110px]",
} as const;

function DeltaBadge({ p, zh, large, compact }: { p: RadarPlayer; zh: boolean; large?: boolean; compact?: boolean }) {
  if (p.post_status !== "exact" || p.rating_delta === null) {
    return <span className="text-[11px] text-[var(--text-muted)]">—</span>;
  }
  const d = p.rating_delta;
  const sign = d >= 0 ? "+" : "";
  const size = large ? "text-sm px-2.5 py-1" : "text-[11px] px-1.5 py-0.5";
  if (p.performance_tag === "overperformer" || p.performance_tag === "underperformer") {
    const over = p.performance_tag === "overperformer";
    const c = over ? "var(--success)" : "var(--danger)";
    return (
      <span
        className={`inline-flex items-center gap-0.5 rounded-full font-bold tnum whitespace-nowrap ${size}`}
        style={{ color: c, background: `color-mix(in srgb, ${c} 14%, transparent)` }}
      >
        {over ? <TrendingUp className="w-3 h-3 shrink-0" /> : <TrendingDown className="w-3 h-3 shrink-0" />}
        Δ{sign}
        {d.toFixed(1)}
        {!compact && (
          <span className="ml-0.5 text-[10px] font-semibold">{over ? (zh ? "超常" : "Over") : zh ? "失常" : "Under"}</span>
        )}
      </span>
    );
  }
  return (
    <span className={`inline-flex items-center rounded-full font-mono whitespace-nowrap text-[var(--text-secondary)] bg-[var(--bg-subtle)] ${size}`}>
      Δ{sign}
      {d.toFixed(1)}
    </span>
  );
}

function ScoreBadge({ value, color, muted }: { value: number | null; color?: string | null; muted?: boolean }) {
  if (value === null) return <span className="inline-block w-9 text-center text-[var(--text-muted)]">⊘</span>;
  if (muted) {
    return (
      <span className="inline-block w-9 py-0.5 rounded-md text-center text-[11px] font-semibold tnum border border-[var(--border-color)] text-[var(--text-secondary)] bg-[var(--bg-subtle)]">
        {value.toFixed(1)}
      </span>
    );
  }
  return (
    <span
      className="inline-block w-10 py-0.5 rounded-md text-center text-white text-xs font-bold tnum"
      style={{ backgroundColor: color || "#64748b", textShadow: "0 1px 1px rgba(0,0,0,0.25)" }}
    >
      {value.toFixed(1)}
    </span>
  );
}

function ActualScore({ p, zh }: { p: RadarPlayer; zh: boolean }) {
  if (p.post_status === "hidden") {
    return (
      <span className="inline-flex w-10 justify-center items-center gap-0.5 text-[11px] text-[var(--text-muted)] whitespace-nowrap">
        <Ban className="w-3 h-3 shrink-0" /> {zh ? "隐藏" : "Hid"}
      </span>
    );
  }
  if (p.post_status === "pending") {
    return (
      <span className="inline-flex w-10 justify-center items-center gap-0.5 text-[11px] text-[var(--accent-text)] whitespace-nowrap">
        <Clock className="w-3 h-3 shrink-0 animate-pulse" /> {zh ? "等待" : "…"}
      </span>
    );
  }
  if (p.actual_rating !== null) {
    return <ScoreBadge value={p.actual_rating} color={p.actual_color} />;
  }
  return <span className="inline-block w-10 text-center text-[11px] text-[var(--text-muted)]">N/A</span>;
}

/** Compact micro-line displaying Impact PR & Classic PR simultaneously inside the score cell. */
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
      ? `贡献 PR ${impactPr.toLocaleString()} · 经典 PR (WN) ${classicPr.toLocaleString()}${
          divergence ? ` (${divergence > 0 ? "+" : ""}${divergence})` : ""
        }`
      : `Impact PR ${impactPr.toLocaleString()} · Classic PR (WN) ${classicPr.toLocaleString()}${
          divergence ? ` (${divergence > 0 ? "+" : ""}${divergence})` : ""
        }`;
    return (
      <div
        className="text-[9.5px] leading-tight tnum max-w-full flex flex-wrap items-center justify-center gap-x-1 gap-y-0"
        title={tip}
        data-testid="row-pr-micro"
      >
        <span className="font-bold whitespace-nowrap" style={{ color: prColor(firstVal) }}>
          {firstTag} {firstVal.toLocaleString()}
        </span>
        {!same && (
          <span className="text-[var(--text-muted)] whitespace-nowrap">
            · {secondTag} {secondVal.toLocaleString()}
          </span>
        )}
        {hasFlashDivergence && (
          <span className="text-[9px]" style={{ color: "var(--warning)" }} aria-hidden="true">
            ⚡
          </span>
        )}
      </div>
    );
  }

  const singleVal = impactPr ?? classicPr!;
  const singleTag = impactPr !== null ? (zh ? "贡献" : "IPR") : "PR";
  return (
    <div
      className="text-[9.5px] leading-tight tnum whitespace-nowrap text-center font-bold"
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
  const rankColor =
    rank === 1 ? "#d97706" : rank === 2 ? "#64748b" : rank === 3 ? "#b45309" : undefined;
  return (
    <span
      className="inline-flex items-baseline justify-end gap-0.5 whitespace-nowrap tnum"
      title={
        zh
          ? `裸经验（不含高账与涂装加成）：${bxp.toLocaleString()}${rank ? ` · 队内 #${rank}` : ""}`
          : `Base XP (Premium-invariant): ${bxp.toLocaleString()}${rank ? ` · Team #${rank}` : ""}`
      }
    >
      <span className="font-semibold text-[var(--text-primary)]">{bxp.toLocaleString()}</span>
      {rank !== undefined && rank >= 1 && rank <= 3 && (
        <sup className="text-[8.5px] font-black leading-none" style={{ color: rankColor }}>
          #{rank}
        </sup>
      )}
    </span>
  );
}

function PlayerChips({ p, zh }: { p: RadarPlayer; zh: boolean }) {
  const isClanmate = p.highlight_tags.includes("clanmate");
  return (
    <>
      {p.is_self && (
        <span className="chip" style={{ background: "var(--accent)", color: "var(--accent-fg)" }}>
          YOU
        </span>
      )}
      {p.is_guildmate && (
        <span className="chip" style={{ color: "#7c3aed", background: "rgba(124, 58, 237, 0.12)" }}>
          {zh ? "工会" : "Guild"}
        </span>
      )}
      {isClanmate && (
        <span className="chip" style={{ color: "#0284c7", background: "rgba(14, 165, 233, 0.12)" }}>
          {zh ? "军团" : "Clan"}
        </span>
      )}
      {p.post_status === "diluted" && (
        <span
          className="chip"
          style={{ color: "var(--warning)", background: "color-mix(in srgb, var(--warning) 14%, transparent)" }}
        >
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
          title={zh ? `展开其余 ${hiddenCount} 个称号` : `Show ${hiddenCount} more badge${hiddenCount > 1 ? "s" : ""}`}
          className="inline-flex items-center h-[17px] px-1.5 rounded-full text-[10px] font-bold leading-none whitespace-nowrap cursor-pointer border border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] transition-colors tnum"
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
          className="inline-flex items-center h-[17px] px-1.5 rounded-full text-[10px] font-semibold leading-none whitespace-nowrap cursor-pointer border border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
        >
          {zh ? "收起" : "Less"}
        </button>
      )}
    </div>
  );
}

function rowHighlightStyle(p: RadarPlayer, rowTags: PlayerTag[]): React.CSSProperties {
  const isMvp = rowTags.some((t) => t.id === "mvp" || t.id === "svp");
  const isClanmate = p.highlight_tags.includes("clanmate");
  if (p.is_self) {
    return { boxShadow: "inset 3px 0 0 var(--accent)", background: "var(--accent-soft)" };
  }
  if (isMvp) {
    return { boxShadow: "inset 3px 0 0 var(--warning)", background: "color-mix(in srgb, var(--warning) 7%, transparent)" };
  }
  if (p.is_guildmate) {
    return { boxShadow: "inset 3px 0 0 #7c3aed", background: "rgba(124, 58, 237, 0.05)" };
  }
  if (isClanmate) {
    return { boxShadow: "inset 3px 0 0 #0ea5e9", background: "rgba(14, 165, 233, 0.05)" };
  }
  return {};
}

function NarrowDetailStat({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="mt-0.5 text-[11.5px] font-semibold tnum text-[var(--text-secondary)]">{children}</div>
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

  const title =
    side === "friendly"
      ? zh
        ? "友方战后榜单"
        : "Friendly Post-Game"
      : zh
        ? "敌方战后榜单"
        : "Enemy Post-Game";

  const handleToggleRow = (key: string) => setExpandedRows((prev) => toggleKeyInSet(prev, key));
  const handleToggleAll = () => setExpandedRows((prev) => toggleAllKeysInSet(rowKeys, prev));
  const handleToggleTags = (key: string) => setExpandedTags((prev) => toggleKeyInSet(prev, key));

  return (
    <div className="@container card overflow-hidden min-w-0" data-testid={`team-board-${side}`}>
      <div className="card-header flex-wrap" style={{ boxShadow: `inset 0 2px 0 var(--${side})` }}>
        <span
          className="flex items-center gap-x-2 gap-y-0.5 flex-wrap text-xs font-bold min-w-0"
          style={{ color: `var(--${side})` }}
        >
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: `var(--${side})` }} />
            {title}
          </span>
          <span className="text-[var(--text-muted)] font-semibold tnum whitespace-nowrap">
            {zh ? "均分" : "Avg"} {agg?.avg_actual_rating?.toFixed(2) ?? "-"}
            {agg?.avg_predicted_rating != null && (
              <span className="ml-1 font-normal">
                ({zh ? "预测" : "pred"} {agg.avg_predicted_rating.toFixed(2)})
              </span>
            )}
          </span>
        </span>
        <div className="flex items-center gap-1.5 shrink-0">
          <SignalQualityBadge
            signalTier={hasReplay ? "replay_verified" : rows.some((r) => r.post_status === "exact") ? "api_exact" : null}
            lang={lang}
            compact
          />
          {rows.length > 0 && (
            <button
              type="button"
              onClick={handleToggleAll}
              aria-pressed={allExpanded}
              data-testid={`expand-all-${side}`}
              className={`${densityCls.narrow} inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[10.5px] font-semibold border border-[var(--border-color)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:border-[var(--accent)] cursor-pointer transition-colors whitespace-nowrap`}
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
      </div>

      {/* Wide density: full multi-column CSS grid */}
      <div className={`${densityCls.wide} text-xs min-w-0`} data-density="wide">
        <div
          className={`grid ${wideCols} items-center gap-x-1 px-2.5 py-1.5 text-[10.5px] font-semibold text-[var(--text-muted)] border-b border-[var(--border-color)]`}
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
          <div className="text-center whitespace-nowrap">{zh ? "评分 · PR" : "Pred → Act · PR"}</div>
          <div className="text-center whitespace-nowrap">Δ</div>
        </div>
        <div className="divide-y divide-[var(--border-color)]">
          {rows.map((p, idx) => {
            const key = rowKeys[idx];
            const rowTags = tagsFor(tagMap, p);
            const rowStyle = rowHighlightStyle(p, rowTags);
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
                title={zh ? "点击查看评分因子明细" : "Click to inspect score breakdown"}
                style={rowStyle}
                className={`grid ${wideCols} items-center gap-x-1 px-2.5 py-1.5 row-hover cursor-pointer min-w-0`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1 flex-wrap min-w-0">
                    <span className="font-semibold wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] truncate">
                    <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                      {formatTier(p.ship_tier)}
                    </span>{" "}
                    {shipDisplayName(p, lang)}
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
                <div className="text-right tnum font-semibold whitespace-nowrap" title={dmgTitle}>
                  {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                </div>
                <div className="text-right tnum whitespace-nowrap">{p.actual_frags ?? "-"}</div>
                <div className="text-right tnum text-[var(--text-secondary)] whitespace-nowrap">
                  {formatCompactNumber(p.actual_spotting)}
                </div>
                <div className="text-right tnum text-[var(--text-secondary)] whitespace-nowrap">
                  {formatCompactNumber(p.actual_potential)}
                </div>
                {hasReplay && (
                  <>
                    <div className="text-right tnum text-[var(--text-secondary)] whitespace-nowrap">
                      {isReplaySourced(p) ? formatCompactNumber(p.actual_damage_received) : "-"}
                    </div>
                    <div
                      className="text-right tnum whitespace-nowrap"
                      style={{ color: p.actual_survived ? "var(--success)" : "var(--text-secondary)" }}
                    >
                      {formatSurvivalCell(p, zh)}
                    </div>
                  </>
                )}
                <div className="flex flex-col items-center justify-center gap-0.5 whitespace-nowrap">
                  <div className="flex items-center justify-center gap-1">
                    <ScoreBadge value={showsPrediction(p) ? p.predicted_rating : null} muted />
                    <ArrowRight className="w-3 h-3 shrink-0 text-[var(--text-muted)]" />
                    <ActualScore p={p} zh={zh} />
                  </div>
                  <RowPrMicroLine p={p} zh={zh} prFocus={prFocus} />
                </div>
                <div className="flex justify-center whitespace-nowrap">
                  <DeltaBadge p={p} zh={zh} compact />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Medium density: stacked two-line paired cells */}
      <div className={`${densityCls.medium} text-xs min-w-0`} data-density="medium">
        <div
          className={`grid ${mediumCols} items-center gap-x-1.5 px-2.5 py-1.5 text-[10.5px] font-semibold text-[var(--text-muted)] border-b border-[var(--border-color)]`}
        >
          <div className="text-left min-w-0 truncate">{zh ? "玩家 / 战舰" : "Player / Ship"}</div>
          <div className="text-right leading-tight whitespace-nowrap">
            <div>{zh ? "伤害" : "DMG"}</div>
            <div className="text-[9.5px] font-normal opacity-80">{zh ? "击杀" : "Frags"}</div>
          </div>
          <div className="text-right leading-tight whitespace-nowrap">
            <div>{zh ? "点亮" : "Spot"}</div>
            <div className="text-[9.5px] font-normal opacity-80">{zh ? "潜在" : "Pot"}</div>
          </div>
          {hasReplay && (
            <div className="text-right leading-tight whitespace-nowrap">
              <div>{zh ? "裸经验" : "BXP"}</div>
              <div className="text-[9.5px] font-normal opacity-80">{zh ? "存活" : "Alive"}</div>
            </div>
          )}
          <div className="text-center leading-tight whitespace-nowrap">
            <div>{zh ? "评分 · PR" : "Score · PR"}</div>
            <div className="text-[9.5px] font-normal opacity-80">Δ</div>
          </div>
        </div>
        <div className="divide-y divide-[var(--border-color)]">
          {rows.map((p, idx) => {
            const key = rowKeys[idx];
            const rowTags = tagsFor(tagMap, p);
            const rowStyle = rowHighlightStyle(p, rowTags);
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
                title={zh ? "点击查看评分因子明细" : "Click to inspect score breakdown"}
                style={rowStyle}
                className={`grid ${mediumCols} items-center gap-x-1.5 px-2.5 py-1.5 row-hover cursor-pointer min-w-0`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1 flex-wrap min-w-0">
                    <span className="font-semibold wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                  </div>
                  <div className="text-[11px] text-[var(--text-muted)] truncate">
                    <span className="font-bold tnum" style={{ color: "var(--warning)" }}>
                      {formatTier(p.ship_tier)}
                    </span>{" "}
                    {shipDisplayName(p, lang)}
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
                  <div className="tnum font-semibold">
                    {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                  </div>
                  <div className="text-[10.5px] text-[var(--text-muted)] tnum">
                    {formatFragsLabel(p.actual_frags, zh)}
                  </div>
                </div>
                <div className="text-right leading-tight whitespace-nowrap">
                  <div className="tnum text-[var(--text-secondary)]">{formatCompactNumber(p.actual_spotting)}</div>
                  <div className="text-[10.5px] text-[var(--text-muted)] tnum">
                    {formatCompactNumber(p.actual_potential)}
                  </div>
                </div>
                {hasReplay && (
                  <div className="text-right leading-tight whitespace-nowrap">
                    <div>
                      <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                    </div>
                    <div
                      className="text-[10.5px] tnum"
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
                  <div className="flex items-center justify-center gap-1">
                    <ScoreBadge value={showsPrediction(p) ? p.predicted_rating : null} muted />
                    <ArrowRight className="w-3 h-3 shrink-0 text-[var(--text-muted)]" />
                    <ActualScore p={p} zh={zh} />
                  </div>
                  <RowPrMicroLine p={p} zh={zh} prFocus={prFocus} />
                  <DeltaBadge p={p} zh={zh} compact />
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Narrow density: compact foldable card rows */}
      <div className={`${densityCls.narrow} divide-y divide-[var(--border-color)] text-xs min-w-0`} data-density="narrow">
        {rows.map((p, idx) => {
          const key = rowKeys[idx];
          const rowTags = tagsFor(tagMap, p);
          const rowStyle = rowHighlightStyle(p, rowTags);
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
                className="w-full text-left px-2.5 py-2 row-hover cursor-pointer flex flex-col gap-1 min-w-0"
              >
                {/* Line 1: name, chips, tier + ship, actual ScoreBadge + PR right-aligned */}
                <div className="flex items-start justify-between gap-2 min-w-0 w-full">
                  <div className="flex items-center gap-x-1.5 gap-y-0.5 flex-wrap min-w-0 flex-1 leading-snug">
                    <span className="font-semibold wrap-anywhere min-w-0">
                      {p.clan_tag && <span className="text-[var(--accent-text)]">[{p.clan_tag}] </span>}
                      {p.nickname}
                    </span>
                    <PlayerChips p={p} zh={zh} />
                    <span className="text-[11px] text-[var(--text-muted)] min-w-0">
                      <span className="font-bold tnum whitespace-nowrap" style={{ color: "var(--warning)" }}>
                        {formatTier(p.ship_tier)}
                      </span>{" "}
                      {shipDisplayName(p, lang)}
                    </span>
                  </div>
                  <div className="shrink-0 flex items-center gap-1">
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

                {/* Line 2: damage, frags, BXP (replay), and Δ badge */}
                <div className="flex items-center justify-between gap-2 flex-wrap min-w-0 w-full">
                  <div className="flex items-center gap-2.5 flex-wrap min-w-0">
                    <span className="font-semibold tnum" title={dmgTitle}>
                      <span className="text-[10.5px] font-normal text-[var(--text-muted)] mr-1">
                        {zh ? "伤害" : "DMG"}
                      </span>
                      {p.actual_damage !== null ? p.actual_damage.toLocaleString() : "-"}
                    </span>
                    <span className="text-[11px] text-[var(--text-secondary)] tnum">
                      {formatFragsLabel(p.actual_frags, zh)}
                    </span>
                    {hasReplay && resolveBaseXp(p) !== null && (
                      <span className="text-[11px] text-[var(--text-secondary)] tnum">
                        <span className="text-[10px] text-[var(--text-muted)] mr-0.5">{zh ? "裸经验" : "BXP"}</span>
                        <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                      </span>
                    )}
                  </div>
                  <div className="shrink-0">
                    <DeltaBadge p={p} zh={zh} compact />
                  </div>
                </div>
              </button>

              {isExpanded && (
                <div
                  id={detailId}
                  className="px-2.5 pb-2.5 pt-2 border-t border-[color-mix(in_srgb,var(--border-color)_60%,transparent)] space-y-2 min-w-0"
                >
                  <div className="grid grid-cols-2 @[320px]:grid-cols-3 gap-x-3 gap-y-2 min-w-0">
                    <NarrowDetailStat label={zh ? "预测评分" : "Predicted"}>
                      <ScoreBadge value={showsPrediction(p) ? p.predicted_rating : null} muted />
                    </NarrowDetailStat>
                    <NarrowDetailStat label={zh ? "点亮伤害" : "Spotting"}>
                      {formatCompactNumber(p.actual_spotting)}
                    </NarrowDetailStat>
                    <NarrowDetailStat label={zh ? "潜在伤害" : "Potential"}>
                      {formatCompactNumber(p.actual_potential)}
                    </NarrowDetailStat>
                    {hasReplay && (
                      <>
                        <NarrowDetailStat label={zh ? "裸经验" : "Base XP"}>
                          <BaseXpValue p={p} rank={bxpRank} zh={zh} />
                        </NarrowDetailStat>
                        <NarrowDetailStat label={zh ? "承受伤害" : "Damage Taken"}>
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
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10.5px] font-semibold border border-[var(--border-color)] bg-[var(--bg-surface)] text-[var(--accent-text)] hover:border-[var(--accent)] cursor-pointer transition-colors shrink-0"
                    >
                      <BarChart2 className="w-3 h-3 shrink-0" />
                      {zh ? "评分明细" : "Breakdown"}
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

function CoverageStrip({ c, zh }: { c: LiveMatch["coverage"]; zh: boolean }) {
  const segs = [
    { key: "exact", n: c.exact_count, color: "var(--success)", label: zh ? "精确" : "Exact" },
    { key: "diluted", n: c.diluted_count, color: "var(--warning)", label: zh ? "多局稀释" : "Diluted" },
    { key: "pending", n: c.pending_count, color: "var(--accent)", label: zh ? "等待" : "Pending" },
    { key: "hidden", n: c.hidden_count, color: "var(--text-muted)", label: zh ? "隐藏" : "Hidden" },
    { key: "unresolved", n: c.unresolved_count, color: "var(--border-color)", label: zh ? "未解析" : "Unresolved" },
  ];
  const segSum = segs.reduce((sum, s) => sum + Math.max(0, s.n), 0);
  const total = Math.max(1, c.total_humans, segSum);
  return (
    <div className="min-w-0">
      <div className="flex h-2 rounded-full overflow-hidden bg-[var(--bg-subtle)]">
        {segs.map((s) =>
          s.n > 0 ? (
            <div
              key={s.key}
              title={`${s.label}: ${s.n}`}
              style={{ width: `${(s.n / total) * 100}%`, background: s.color }}
              className="transition-[width] duration-500"
            />
          ) : null
        )}
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--text-secondary)] tnum">
        {segs.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-1 whitespace-nowrap">
            <span className="w-2 h-2 rounded-sm shrink-0" style={{ background: s.color }} />
            {s.label} <b className="text-[var(--text-primary)]">{s.n}</b>
          </span>
        ))}
      </div>
    </div>
  );
}

/** Compact battle start time for the history rail: "20:12", "昨天 20:12" / "Yday 20:12", or "11-28 20:12". */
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

function formatScanError(code: ReplayScanErrorCode, zh: boolean): string {
  switch (code) {
    case "roster_mismatch":
      return zh ? "所选回放与本局阵容不一致，已拦截" : "Selected replay does not match this battle's roster";
    case "uploader_mismatch":
      return zh ? "所选回放的录制玩家与本局账号不匹配" : "Replay recorder does not match your account in this battle";
    case "map_mismatch":
      return zh ? "所选回放的地图与本局不一致" : "Selected replay map does not match this battle";
    case "mode_mismatch":
      return zh ? "所选回放的战斗模式与本局不一致" : "Selected replay battle mode does not match this battle";
    case "time_mismatch":
      return zh ? "所选回放的对局时间与本局相差过大" : "Selected replay timestamp does not match this battle";
    case "arena_conflict":
      return zh ? "该对局已绑定不同的权威回放对局号" : "This match is already bound to a different replay arena ID";
    case "ambiguous_candidates":
      return zh
        ? "本地发现多场相同阵容的匹配回放，请手动选择对应文件"
        : "Multiple matching replays found for this roster; please pick the exact file";
    case "no_constants":
      return zh
        ? "新游戏版本字段表暂未同步，将在稍后自动重试"
        : "Game build replay layout constants are not published yet; will retry later";
    case "quota_exceeded":
      return zh ? "回放上传频率达到上限，请稍后再试" : "Replay upload rate limit reached; please retry shortly";
    case "unsupported_server":
      return zh ? "当前服务端版本暂不支持录像补全接口" : "Server does not support replay attachment yet";
    case "validation_rejected":
      return zh
        ? "服务端回放字段校验未通过（可能因版本字段变化或数据异常，可在服务端更新后重新扫描）"
        : "Server replay field validation failed (build layout may have changed; rescan after server update)";
    case "corrupt_replay":
      return zh ? "无法解析该回放文件（可能已损坏或格式异常）" : "Failed to parse replay file (corrupted or invalid format)";
    default:
      return zh ? "上传回放结算失败，请检查网络后重试" : "Failed to upload replay results; check connection and retry";
  }
}

function getConcludedReplayState(
  coverage: MatchCoverage | undefined,
  scanState: MatchReplayScanState | undefined,
  concludedIds: ReadonlySet<string> | undefined,
  matchId: string,
  nowSec: number
): {
  concluded: boolean;
  waitingNames: string[];
  waitingCount: number;
  waitUntil: number | null;
} {
  const hasReplay = coverage?.result_source === "replay";
  const scanConcluded =
    scanState?.phase === "incomplete-replay" &&
    !scanState.stillWriting &&
    !scanState.awaitingBattleEnd;
  const concluded = Boolean(
    coverage?.local_replay_unavailable || concludedIds?.has(matchId) || scanConcluded
  );
  if (hasReplay || !concluded) {
    return { concluded, waitingNames: [], waitingCount: 0, waitUntil: null };
  }
  const waitUntil =
    coverage?.teammate_wait_until !== undefined
      ? coverage.teammate_wait_until
      : scanConcluded
        ? (scanState.waitUntil ?? null)
        : null;
  if (waitUntil != null && nowSec >= waitUntil) {
    return { concluded: true, waitingNames: [], waitingCount: 0, waitUntil };
  }
  const waitingNames =
    coverage?.pending_teammate_replays ??
    (scanConcluded ? scanState.waitingTeammates : undefined) ??
    [];
  const rawCount =
    coverage?.pending_teammate_count ??
    (scanConcluded ? scanState.waitingCount : undefined) ??
    waitingNames.length;
  const waitingCount = Math.max(rawCount, waitingNames.length);
  return { concluded: true, waitingNames, waitingCount, waitUntil };
}

function formatWaitingTeammateDetail(
  waitingNames: string[],
  waitingCount: number,
  zh: boolean
): string {
  const list = waitingNames.join(zh ? "、" : ", ");
  if (waitingNames.length > 0 && waitingCount > waitingNames.length) {
    const extra = waitingCount - waitingNames.length;
    return zh
      ? `本机回放因提前退出缺少结算块，正在等待同队队友（${list} 等 ${waitingCount} 人）上传本局回放…`
      : `Your local replay has no results block (left early); waiting for ${waitingCount} ally replays (${list} + ${extra} more)…`;
  }
  if (waitingNames.length > 0) {
    return zh
      ? `本机回放因提前退出缺少结算块，正在等待同队队友（${list}）上传本局回放…`
      : `Your local replay has no results block (left early); waiting for ally replay (${list})…`;
  }
  return zh
    ? `本机回放因提前退出缺少结算块，正在等待 ${waitingCount} 位同队队友上传本局回放…`
    : `Your local replay has no results block (left early); waiting for ${
        waitingCount === 1 ? "1 ally replay" : `${waitingCount} ally replays`
      }…`;
}

function ReplayEnrichmentBar({
  match,
  hasReplay,
  localReplayConcluded,
  waitingNames,
  waitingCount,
  state,
  zh,
  onScanReplay,
  onPickReplayFile,
  onCancelAutoScan,
  onDismissUpgrade,
  onOpenSettings,
}: {
  match: LiveMatch;
  hasReplay: boolean;
  localReplayConcluded?: boolean;
  waitingNames?: string[];
  waitingCount?: number;
  state: MatchReplayScanState;
  zh: boolean;
  onScanReplay?: (match: LiveMatch) => void;
  onPickReplayFile?: (match: LiveMatch) => void;
  onCancelAutoScan?: (matchId: string) => void;
  onDismissUpgrade?: (matchId: string) => void;
  onOpenSettings?: () => void;
}) {
  if (hasReplay) {
    if (state.phase !== "upgraded" || state.dismissed) return null;
    const { diff } = state;
    const isSquad = diff.source === "squad_ws";
    return (
      <div
        data-testid="replay-enrichment-bar"
        className="px-3.5 @[560px]:px-4 py-2.5 border-t border-[var(--border-color)] flex flex-wrap items-center justify-between gap-2 text-xs replay-unlock"
        style={{ background: "color-mix(in srgb, var(--success) 9%, var(--bg-card))" }}
      >
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--success)" }} />
          <span className="font-semibold text-[var(--text-primary)]">
            {isSquad
              ? zh
                ? "已同步队友上传的回放结算"
                : "Synced squadmate replay results"
              : zh
                ? "已补全回放数据"
                : "Replay data attached"}
          </span>
          {diff.unlockedHiddenCount > 0 && (
            <span
              className="chip"
              style={{ color: "var(--success)", background: "color-mix(in srgb, var(--success) 14%, transparent)" }}
            >
              {zh ? `+隐藏破译 ${diff.unlockedHiddenCount}` : `+${diff.unlockedHiddenCount} hidden`}
            </span>
          )}
          {diff.undilutedCount > 0 && (
            <span
              className="chip"
              style={{ color: "var(--success)", background: "color-mix(in srgb, var(--success) 14%, transparent)" }}
            >
              {zh ? `+多局还原 ${diff.undilutedCount}` : `+${diff.undilutedCount} undiluted`}
            </span>
          )}
          {diff.resolvedPendingCount > 0 && (
            <span
              className="chip"
              style={{ color: "var(--success)", background: "color-mix(in srgb, var(--success) 14%, transparent)" }}
            >
              {zh ? `+未解析 ${diff.resolvedPendingCount}` : `+${diff.resolvedPendingCount} resolved`}
            </span>
          )}
          <span className="text-[11px] text-[var(--text-secondary)]">
            {zh ? "· 已解锁承伤 / 命中率 / 伤害构成 / 勋章" : "· Unlocked taken DMG, accuracy, DMG split & ribbons"}
          </span>
        </div>
        {onDismissUpgrade && (
          <button
            type="button"
            onClick={() => onDismissUpgrade(match.id)}
            aria-label={zh ? "关闭提示" : "Dismiss"}
            className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>
    );
  }

  const isActiveScan =
    state.phase === "auto-scanning" ||
    state.phase === "manual-scanning" ||
    state.phase === "found-and-uploading";
  const resolvedWaitingNames = waitingNames ?? [];
  const resolvedWaitingCount = Math.max(waitingCount ?? 0, resolvedWaitingNames.length);
  const isConcludedLocalIncomplete =
    !isActiveScan &&
    state.phase !== "error" &&
    Boolean(localReplayConcluded);

  if (isConcludedLocalIncomplete) {
    // Local replay scanning for this user is concluded (early exit / closed client).
    // Hide the missing-replay warning unless friendly desktop teammates may still upload a replay
    // (shown even while `match.status === "live"` so rail & detail stay consistent).
    if (resolvedWaitingCount === 0) return null;
    return (
      <div
        data-testid="replay-enrichment-bar"
        className="px-3.5 @[560px]:px-4 py-2.5 border-t border-[var(--border-color)] flex flex-wrap items-center justify-between gap-2.5 text-xs min-w-0"
        style={{ background: "color-mix(in srgb, var(--accent) 7%, var(--bg-card))" }}
      >
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <Clock className="w-3.5 h-3.5 shrink-0 animate-pulse text-[var(--accent-text)]" />
          <span className="min-w-0 break-words text-[var(--text-secondary)]">
            <b className="text-[var(--text-primary)]">
              {zh ? "本机回放扫描已结束" : "Local replay scan concluded"}
            </b>
            {" · "}
            {formatWaitingTeammateDetail(resolvedWaitingNames, resolvedWaitingCount, zh)}
          </span>
        </div>
        {onPickReplayFile && (
          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => onPickReplayFile(match)}
              className="btn py-1 px-2.5 text-[11.5px]"
            >
              <FolderOpen className="w-3.5 h-3.5" />
              {zh ? "选择回放文件…" : "Pick Replay…"}
            </button>
          </div>
        )}
      </div>
    );
  }

  // Only show missing-replay bar once the match is no longer live (or has summary info)
  if (match.status === "live") return null;

  let toneBg = "color-mix(in srgb, var(--warning) 8%, var(--bg-card))";
  if (state.phase === "auto-scanning" || state.phase === "manual-scanning" || state.phase === "found-and-uploading") {
    toneBg = "color-mix(in srgb, var(--accent) 7%, var(--bg-card))";
  } else if (state.phase === "error") {
    toneBg = "color-mix(in srgb, var(--danger) 8%, var(--bg-card))";
  }

  return (
    <div
      data-testid="replay-enrichment-bar"
      className="px-3.5 @[560px]:px-4 py-2.5 border-t border-[var(--border-color)] flex flex-wrap items-center justify-between gap-2.5 text-xs min-w-0"
      style={{ background: toneBg }}
    >
      <div className="flex items-center gap-2 min-w-0 flex-1">
        {state.phase === "idle" && (
          <>
            <FileWarning className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--warning)" }} />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              <b className="text-[var(--text-primary)]">{zh ? "缺少本地回放数据" : "Missing local replay data"}</b>
              {" · "}
              {zh
                ? "仅显示云端差值，未含隐藏玩家、承伤、命中率、伤害构成与勋章"
                : "WG API diff only — missing hidden profiles, taken DMG, accuracy, DMG split & ribbons"}
            </span>
          </>
        )}

        {state.phase === "auto-scanning" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-[var(--accent-text)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              <b className="text-[var(--text-primary)]">
                {zh
                  ? `正在自动扫描本地回放…（第 ${state.attempt}/${state.maxAttempts} 次）`
                  : `Auto-scanning replays folder… (${state.attempt}/${state.maxAttempts})`}
              </b>
              {" · "}
              {zh ? "等待游戏完成战后写盘" : "Waiting for WoWS to flush post-battle replay"}
            </span>
          </>
        )}

        {state.phase === "manual-scanning" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-[var(--accent-text)]" />
            <span className="min-w-0 break-words font-semibold text-[var(--text-primary)]">
              {zh ? "正在扫描游戏 replays 目录匹配本局录像…" : "Scanning WoWS replays directory for this battle…"}
            </span>
          </>
        )}

        {state.phase === "found-and-uploading" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin" style={{ color: "var(--success)" }} />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              <b className="text-[var(--text-primary)]">
                {zh ? `已匹配 ${state.fileName}` : `Matched ${state.fileName}`}
              </b>
              {" · "}
              {zh ? "正在提取精确战报并更新总结…" : "Extracting exact results and upgrading summary…"}
            </span>
          </>
        )}

        {state.phase === "incomplete-replay" && (
          <>
            {state.awaitingBattleEnd ? (
              <Clock className="w-3.5 h-3.5 shrink-0 animate-pulse text-[var(--accent-text)]" />
            ) : (
              <Info className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--warning)" }} />
            )}
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {state.awaitingBattleEnd
                ? zh
                  ? "已定位本局回放，等待对局完全结束写入结算数据（提前回港需等本局结束）…"
                  : "Replay located; waiting for battle to finish writing results (early exit waits for match end)…"
                : zh
                  ? `本局回放${state.fileName ? `（${state.fileName}）` : ""}仍在写入或被游戏占用，请稍后点击重新检查`
                  : `Replay${state.fileName ? ` (${state.fileName})` : ""} is still being written or locked by the game; recheck shortly`}
            </span>
          </>
        )}

        {state.phase === "not-found" && (
          <>
            <Info className="w-3.5 h-3.5 shrink-0 text-[var(--text-muted)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {state.reason === "replays_disabled"
                ? zh
                  ? "检测到游戏未开启录像保存（preferences.xml: isReplayEnabled=false），无法自动补全"
                  : "Replays are disabled in preferences.xml (isReplayEnabled=false)"
                : zh
                  ? `未在 replays 目录找到匹配回放（已检查 ${state.scannedFiles} 个文件）`
                  : `No matching .wowsreplay found (${state.scannedFiles} files checked)`}
            </span>
          </>
        )}

        {state.phase === "path-not-configured" && (
          <>
            <FolderOpen className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--warning)" }} />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {state.reason === "browser_runtime"
                ? zh
                  ? "本地回放扫描需在桌面客户端运行"
                  : "Local replay scanning requires the desktop app"
                : zh
                  ? "尚未配置有效的战舰世界安装目录，无法自动扫描本地回放"
                  : "WoWS install folder is not configured; cannot auto-scan local replays"}
            </span>
          </>
        )}

        {state.phase === "error" && (() => {
          const safeValidationDetail =
            state.code === "validation_rejected" && state.detail
              ? state.detail
                  .replace(/^replay_results_rejected:/, "")
                  .replace(/[\u0000-\u001f\u007f]/g, "")
                  .trim()
                  .slice(0, 80)
              : "";
          return (
            <>
              <AlertCircle className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--danger)" }} />
              <span
                className="min-w-0 break-words text-[var(--text-primary)] font-medium"
                title={safeValidationDetail || undefined}
              >
                {formatScanError(state.code, zh)}
                {safeValidationDetail && (
                  <span className="ml-1.5 font-mono text-[10.5px] text-[var(--text-muted)] break-all">
                    ({safeValidationDetail})
                  </span>
                )}
              </span>
            </>
          );
        })()}
      </div>

      <div className="flex flex-wrap items-center gap-1.5 shrink-0">
        {state.phase === "auto-scanning" ? (
          <>
            {onScanReplay && (
              <button
                type="button"
                onClick={() => onScanReplay(match)}
                className="btn py-1 px-2.5 text-[11.5px]"
              >
                <FileSearch className="w-3.5 h-3.5" />
                {zh ? "立即重试" : "Scan Now"}
              </button>
            )}
            {onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn py-1 px-2.5 text-[11.5px]"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                {zh ? "选择文件…" : "Pick File…"}
              </button>
            )}
            {onCancelAutoScan && (
              <button
                type="button"
                onClick={() => onCancelAutoScan(match.id)}
                className="px-2 py-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                {zh ? "停止" : "Stop"}
              </button>
            )}
          </>
        ) : state.phase === "manual-scanning" || state.phase === "found-and-uploading" ? (
          <button type="button" disabled className="btn btn-primary py-1 px-2.5 text-[11.5px]">
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            {state.phase === "manual-scanning"
              ? zh
                ? "扫描中…"
                : "Scanning…"
              : zh
                ? "补全中…"
                : "Uploading…"}
          </button>
        ) : state.phase === "path-not-configured" ? (
          <>
            {state.reason !== "browser_runtime" && onOpenSettings && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="btn btn-primary py-1 px-2.5 text-[11.5px]"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                {zh ? "设置游戏目录" : "Set WoWS Folder"}
              </button>
            )}
            {state.reason !== "browser_runtime" && onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn py-1 px-2.5 text-[11.5px]"
              >
                {zh ? "手动选择 .wowsreplay…" : "Choose .wowsreplay…"}
              </button>
            )}
          </>
        ) : (
          <>
            {onScanReplay && (
              <button
                type="button"
                onClick={() => onScanReplay(match)}
                className="btn btn-primary py-1 px-2.5 text-[11.5px]"
              >
                <FileSearch className="w-3.5 h-3.5" />
                {state.phase === "idle"
                  ? zh
                    ? "扫描本地回放"
                    : "Scan Local Replay"
                  : state.phase === "incomplete-replay"
                    ? zh
                      ? "重新检查回放"
                      : "Recheck Replay"
                    : zh
                      ? "重新扫描"
                      : "Rescan"}
              </button>
            )}
            {onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn py-1 px-2.5 text-[11.5px]"
              >
                <FolderOpen className="w-3.5 h-3.5" />
                {zh ? "选择回放文件…" : "Select File…"}
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export const PostGameView: React.FC<Props> = ({
  lang,
  match,
  history,
  onSelectMatch,
  onTriggerPoll,
  polling,
  replayScanStates,
  concludedNoReplayIds,
  onScanReplay,
  onPickReplayFile,
  onCancelAutoScan,
  onDismissUpgrade,
  onOpenSettings,
}) => {
  const zh = lang === "zh";
  const [historyOpen, setHistoryOpen] = useState(false);
  const [breakdownKey, setBreakdownKey] = useState<{ team: string; nickname: string } | null>(null);
  const [prFocus] = usePrFocus();

  const breakdownPlayer = useMemo(() => {
    if (!breakdownKey || !match) return null;
    return (
      match.players.find(
        (p) => p.team === breakdownKey.team && p.nickname === breakdownKey.nickname
      ) || null
    );
  }, [match, breakdownKey]);

  const handleOpenBreakdown = (p: RadarPlayer) => {
    setBreakdownKey({ team: p.team, nickname: p.nickname });
  };

  const selfPlayer = useMemo(
    () => (match?.players || []).find((p) => p.is_self) || null,
    [match]
  );

  const squadPlayers = useMemo(() => {
    const allies = (match?.players || []).filter(
      (p) =>
        p.team === "friendly" &&
        (p.is_self || p.is_guildmate || p.highlight_tags.includes("clanmate"))
    );
    return [...allies].sort((a, b) => {
      if (a.is_self !== b.is_self) return a.is_self ? -1 : 1;
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });
  }, [match]);

  const tagMap = useMemo(() => computeMatchTags(match?.players || [], match?.outcome || "unknown"), [match]);

  /** You first, then up to two squadmates/guildmates (best resolved first). */
  const spotlightPlayers = useMemo(() => {
    const isSoloMode = ["pvp_solo", "rank_solo", "ranked", "rank", "ranked_solo"].includes(
      (match?.match_group || "").toLowerCase()
    );
    const mates = squadPlayers.filter((p) => !p.is_self);
    const preferred = isSoloMode ? mates : [...mates.filter((p) => p.is_guildmate), ...mates.filter((p) => !p.is_guildmate)];
    return [...(selfPlayer ? [selfPlayer] : []), ...preferred.slice(0, 2)];
  }, [squadPlayers, selfPlayer, match]);

  const sortPost = (rows: RadarPlayer[]) =>
    [...rows].sort((a, b) => {
      const ra = a.post_status === "exact" ? (a.actual_rating ?? -1) : -2;
      const rb = b.post_status === "exact" ? (b.actual_rating ?? -1) : -2;
      if (ra !== rb) return rb - ra;
      return (b.actual_damage ?? -1) - (a.actual_damage ?? -1);
    });

  const friendly = useMemo(
    () => sortPost((match?.players || []).filter((p) => p.team === "friendly")),
    [match]
  );
  const enemy = useMemo(
    () => sortPost((match?.players || []).filter((p) => p.team === "enemy")),
    [match]
  );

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

  const outcomeMeta = (outcome: string, status: string) =>
    outcome === "win"
      ? { label: zh ? "胜利" : "VICTORY", short: zh ? "胜利" : "WIN", color: "var(--success)" }
      : outcome === "loss"
        ? { label: zh ? "失败" : "DEFEAT", short: zh ? "失败" : "LOSS", color: "var(--danger)" }
        : outcome === "draw"
          ? { label: zh ? "平局" : "DRAW", short: zh ? "平局" : "DRAW", color: "var(--text-secondary)" }
          : status === "post_pending" || status === "live"
            ? { label: zh ? "等待结算" : "Awaiting Results", short: zh ? "进行中" : "Live", color: "var(--accent-text)" }
            : status === "partial"
              ? { label: zh ? "部分结算" : "Partial", short: zh ? "部分" : "Partial", color: "var(--warning)" }
              : status === "completed"
                ? { label: zh ? "已结算" : "Completed", short: zh ? "已结算" : "Done", color: "var(--accent-text)" }
                : { label: status, short: status, color: "var(--accent-text)" };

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
          <span className="font-bold tnum shrink-0" style={{ color: "var(--warning)" }}>
            {formatTier(item.self_ship_tier!)}
          </span>
          <span className="truncate">{shipName}</span>
        </span>
      );
    }
    return <span className="truncate">{item.map_display_name || item.map_name || (zh ? "对局" : "Battle")}</span>;
  }

  function renderHistoryList(onPicked?: () => void) {
    return (
      <>
        {history.length === 0 && (
          <div className="empty-state">
            <div className="empty-state-icon">
              <Inbox className="w-5 h-5" />
            </div>
            {zh ? "暂无历史对局记录" : "No recorded matches yet"}
          </div>
        )}
        {history.map((item) => {
          const active = match?.id === item.id;
          const om = outcomeMeta(item.outcome, item.status);
          const itemScan = replayScanStates?.[item.id];
          const itemHasReplay = item.coverage?.result_source === "replay";
          const itemScanning =
            itemScan?.phase === "auto-scanning" ||
            itemScan?.phase === "manual-scanning" ||
            itemScan?.phase === "found-and-uploading";
          const itemJustUpgraded = itemScan?.phase === "upgraded" && !itemScan.dismissed;
          const itemConcluded = getConcludedReplayState(
            item.coverage,
            itemScan,
            concludedNoReplayIds,
            item.id,
            nowSec
          );
          const itemConcludedNoReplay = !itemHasReplay && itemConcluded.concluded;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelectMatch(item.id);
                onPicked?.();
              }}
              className={`w-full text-left px-3 py-2 rounded-lg cursor-pointer transition-colors border min-w-0 ${
                active
                  ? "bg-[var(--accent-soft)] border-[color-mix(in_srgb,var(--accent)_35%,transparent)]"
                  : "border-transparent hover:bg-[var(--bg-subtle)]"
              }`}
              style={{ boxShadow: `inset 3px 0 0 ${om.color}` }}
            >
              <div className="flex items-center justify-between gap-2 text-xs font-semibold min-w-0">
                {renderHistoryTitle(item)}
                <span
                  className="chip shrink-0"
                  style={{ color: om.color, background: `color-mix(in srgb, ${om.color} 13%, transparent)` }}
                >
                  {om.short}
                </span>
              </div>
              <div className="text-[11px] text-[var(--text-muted)] mt-0.5 flex items-center justify-between gap-1.5 tnum min-w-0">
                <span className="truncate">
                  {item.realm.toUpperCase()} · {item.match_group}
                </span>
                <span className="inline-flex items-center gap-1 shrink-0">
                  {itemScanning ? (
                    <Loader2
                      role="img"
                      className="w-3 h-3 animate-spin text-[var(--accent-text)] shrink-0"
                      aria-label={zh ? "正在扫描回放" : "Scanning replay"}
                    />
                  ) : itemJustUpgraded ? (
                    <span
                      className="chip shrink-0"
                      style={{
                        height: "14px",
                        fontSize: "9.5px",
                        padding: "0 4px",
                        color: "var(--success)",
                        background: "color-mix(in srgb, var(--success) 13%, transparent)",
                      }}
                    >
                      {zh ? "已补全" : "Replay ✓"}
                    </span>
                  ) : itemConcluded.waitingCount > 0 ? (
                    <span
                      className="chip shrink-0"
                      style={{
                        height: "14px",
                        fontSize: "9.5px",
                        padding: "0 4px",
                        color: "var(--accent-text)",
                        background: "color-mix(in srgb, var(--accent) 13%, transparent)",
                      }}
                      title={formatWaitingTeammateDetail(
                        itemConcluded.waitingNames,
                        itemConcluded.waitingCount,
                        zh
                      )}
                    >
                      {zh ? "等队友回放" : "Ally replay…"}
                    </span>
                  ) : itemConcludedNoReplay ? null : !itemHasReplay && item.status !== "live" ? (
                    <span
                      className="chip shrink-0"
                      style={{
                        height: "14px",
                        fontSize: "9.5px",
                        padding: "0 4px",
                        color: "var(--warning)",
                        background: "color-mix(in srgb, var(--warning) 12%, transparent)",
                      }}
                      title={
                        zh
                          ? `未解析本地回放（当前仅云端差值 ${item.coverage.exact_count}/${item.coverage.total_humans} 精确）`
                          : `Missing replay data (WG API diff only: ${item.coverage.exact_count}/${item.coverage.total_humans} exact)`
                      }
                    >
                      {zh ? "缺回放" : "No Replay"}
                    </span>
                  ) : null}
                  <span
                    className="shrink-0"
                    title={`${new Date(item.started_at * 1000).toLocaleString(zh ? "zh-CN" : "en-US")} · ${
                      zh
                        ? `归因 ${item.coverage.exact_count}/${item.coverage.total_humans} 精确${itemHasReplay ? " · 录像精确" : ""}`
                        : `${item.coverage.exact_count}/${item.coverage.total_humans} exact${itemHasReplay ? " · Replay" : ""}`
                    }`}
                  >
                    {formatMatchTime(item.started_at, zh)}
                  </span>
                </span>
              </div>
            </button>
          );
        })}
      </>
    );
  }

  const activeHistoryItem = useMemo(
    () => history.find((h) => h.id === match?.id) || null,
    [history, match]
  );

  return (
    <div className="@container h-full min-w-0 overflow-hidden">
      <div className="flex flex-col @[820px]:flex-row h-full min-w-0 overflow-hidden">
        {/* Narrow Match History Drawer Bar (shown when PostGameView container < 820px) */}
        <div className="@[820px]:hidden shrink-0 border-b border-[var(--border-color)] bg-[var(--bg-card)] min-w-0">
          <button
            type="button"
            onClick={() => setHistoryOpen((v) => !v)}
            aria-expanded={historyOpen}
            aria-controls="postgame-history-drawer"
            data-testid="history-drawer-toggle"
            className="chrome-safe-r w-full px-3 py-2.5 flex items-center justify-between gap-2 text-left cursor-pointer hover:bg-[var(--bg-subtle)] transition-colors min-w-0"
          >
            <span className="flex items-center gap-2 min-w-0 text-xs font-bold">
              <History className="w-3.5 h-3.5 shrink-0 text-[var(--accent-text)]" />
              <span className="shrink-0">{zh ? "对局记录" : "Match History"}</span>
              <span className="text-[10.5px] font-semibold text-[var(--text-muted)] tnum shrink-0">
                ({history.length})
              </span>
              {activeHistoryItem && (
                <span className="inline-flex items-baseline gap-1 text-[11px] font-medium text-[var(--text-secondary)] min-w-0">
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
              className="max-h-56 overflow-y-auto p-1.5 space-y-1 border-t border-[var(--border-color)] min-w-0"
            >
              {renderHistoryList(() => setHistoryOpen(false))}
            </div>
          )}
        </div>

        {/* Wide Match History Rail (shown when PostGameView container >= 820px) */}
        <div className="hidden @[820px]:flex w-56 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)] flex-col h-full min-h-0">
          <div className="px-3.5 py-3 border-b border-[var(--border-color)] flex items-center justify-between">
            <span className="text-xs font-bold">{zh ? "对局记录" : "Match History"}</span>
            <span className="text-[10.5px] text-[var(--text-muted)] tnum">{history.length}</span>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5 space-y-1 min-w-0">
            {renderHistoryList()}
          </div>
        </div>

        {/* Main Post-Game Dashboard */}
        <div className="chrome-safe-t flex-1 min-w-0 overflow-y-auto p-3 @[560px]:p-4 space-y-3.5">
          {!match ? (
            <div className="empty-state h-full">
              <div className="empty-state-icon">
                <Trophy className="w-5 h-5" />
              </div>
              <div className="font-semibold text-[var(--text-secondary)]">{zh ? "尚未选择对局" : "No match selected"}</div>
              {zh ? "请先从左侧选择一场对局，或在「实时雷达」中加载战斗。" : "Select a match from the left or load one in Live Radar."}
            </div>
          ) : (
            <>
              {/* Top Match Header with Victory/Defeat framing + Coverage Honesty Strip */}
              {(() => {
                const om = outcomeMeta(match.outcome, match.status);
                return (
                  <div className="card overflow-hidden animate-in min-w-0">
                    <div
                      className="px-3.5 @[560px]:px-4 py-3 flex flex-wrap items-center justify-between gap-3 min-w-0"
                      style={{ background: `linear-gradient(100deg, color-mix(in srgb, ${om.color} 16%, transparent), transparent 60%)` }}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className="w-10 h-10 rounded-xl flex items-center justify-center shrink-0"
                          style={{ background: om.color, color: "#fff" }}
                        >
                          {match.outcome === "win" ? <Trophy className="w-5 h-5" /> : <Swords className="w-5 h-5" />}
                        </div>
                        <div className="min-w-0">
                          <div className="text-xl font-black tracking-wide leading-none" style={{ color: om.color }}>
                            {om.label}
                          </div>
                          <div className="text-xs text-[var(--text-secondary)] mt-1 truncate">
                            {selfPlayer ? (
                              <b className="text-[var(--text-primary)]">
                                <span className="tnum" style={{ color: "var(--warning)" }}>
                                  {formatTier(selfPlayer.ship_tier)}
                                </span>{" "}
                                {shipDisplayName(selfPlayer, lang)}
                              </b>
                            ) : (
                              <b className="text-[var(--text-primary)]">{match.map_display_name || match.map_name}</b>
                            )}{" "}
                            · {match.realm.toUpperCase()} · {match.match_group}
                            {match.coverage.battle_duration_sec != null && match.coverage.battle_duration_sec > 0 && (
                              <span className="tnum"> · {formatDuration(match.coverage.battle_duration_sec)}</span>
                            )}
                          </div>
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 min-w-0">
                        <div className="flex items-center gap-4 shrink-0">
                          <div className="text-center">
                            <div className="text-[10px] text-[var(--text-muted)]">{zh ? "友方实际" : "Ally actual"}</div>
                            <div className="text-lg font-black tnum" style={{ color: "var(--friendly)" }}>
                              {match.summary.friendly.avg_actual_rating?.toFixed(2) ?? "-"}
                            </div>
                          </div>
                          <div className="text-[var(--text-muted)] text-xs font-bold">vs</div>
                          <div className="text-center">
                            <div className="text-[10px] text-[var(--text-muted)]">{zh ? "敌方实际" : "Enemy actual"}</div>
                            <div className="text-lg font-black tnum" style={{ color: "var(--enemy)" }}>
                              {match.summary.enemy.avg_actual_rating?.toFixed(2) ?? "-"}
                            </div>
                          </div>
                        </div>
                        {!hasReplay &&
                          (match.status === "post_pending" ||
                            (match.status === "partial" &&
                              match.coverage.unresolved_count > 0 &&
                              Date.now() / 1000 - match.started_at <= 86400)) && (
                            <button
                              onClick={() => onTriggerPoll(match.id)}
                              disabled={polling}
                              className="btn py-1 px-2.5 text-[11.5px]"
                              title={
                                zh
                                  ? "重新向 WG 官方云端接口查询未结算玩家差值（不含隐藏玩家、勋章与命中率；完整数据请扫描本地回放）"
                                  : "Re-poll WG cloud API for pending/unresolved players (excludes hidden profiles, ribbons & accuracy; scan local replay for complete data)"
                              }
                            >
                              <RefreshCw className={`w-3.5 h-3.5 ${polling ? "animate-spin" : ""}`} />
                              {zh ? "刷新云端差值" : "Check WG API"}
                            </button>
                          )}
                      </div>
                    </div>
                    <div className="px-3.5 @[560px]:px-4 py-3 border-t border-[var(--border-color)] bg-[var(--bg-card)] min-w-0">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-semibold text-[var(--text-secondary)] mb-2 min-w-0">
                        <div className="flex items-start gap-1.5 min-w-0">
                          {match.coverage.unsupported_mode ? (
                            <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                          ) : (
                            <ShieldCheck
                              className="w-3.5 h-3.5 shrink-0 mt-0.5"
                              style={hasReplay ? { color: "var(--success)" } : undefined}
                            />
                          )}
                          <span className="min-w-0 break-words">
                            {match.coverage.unsupported_mode
                              ? activeLocalConcluded && !hasReplay
                                ? zh
                                  ? "该战斗模式不受 WG /ships/stats/ 战后差值支持；本机回放缺少结算块，如有队友回放可手动导入。"
                                  : "This battle mode is not tracked by WG /ships/stats/; local replay has no results block (you can still import a teammate's replay)."
                                : zh
                                  ? "该战斗模式不受 WG /ships/stats/ 战后差值支持（扫描本地回放可解锁完整战后数据）。"
                                  : "This battle mode is not tracked by WG /ships/stats/ (scan local replay to unlock full post-game stats)."
                              : hasReplay
                                ? zh
                                  ? `本地回放精确结算 · 全员 ${match.coverage.exact_count}/${match.coverage.total_humans} 单局实测数据（含裸经验、伤害构成与勋章），点击任意行看评分明细`
                                  : `Exact replay results · ${match.coverage.exact_count}/${match.coverage.total_humans} single-battle records (Base XP, DMG split & ribbons); click any row for score breakdown`
                                : zh
                                  ? `归因覆盖率 ${match.coverage.exact_count}/${match.coverage.total_humans} 精确（${match.coverage.coverage_pct}%）· 评分不含高账加成经验，点击任意行看评分明细`
                                  : `Attribution coverage ${match.coverage.exact_count}/${match.coverage.total_humans} exact (${match.coverage.coverage_pct}%) · Premium-XP invariant; click any row for score breakdown`}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {!match.coverage.unsupported_mode && (
                            <SignalQualityBadge
                              signalTier={
                                hasReplay
                                  ? "replay_verified"
                                  : match.coverage.exact_count > 0
                                    ? "api_exact"
                                    : match.coverage.diluted_count > 0
                                      ? "api_diluted"
                                      : null
                              }
                              lang={lang}
                            />
                          )}
                          {!hasReplay &&
                            activeLocalConcluded &&
                            activeWaitingCount === 0 &&
                            onPickReplayFile && (
                              <button
                                type="button"
                                onClick={() => onPickReplayFile(match)}
                                className="text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--accent-text)] hover:underline cursor-pointer shrink-0"
                                title={
                                  zh
                                    ? "本机回放扫描已结束；如有队友完整回放文件可手动导入"
                                    : "Local replay scan concluded; manually import a teammate's complete replay file if available"
                                }
                              >
                                {zh ? "导入回放…" : "Import Replay…"}
                              </button>
                            )}
                          {hasReplay &&
                            !activeLocalConcluded &&
                            selfPlayer &&
                            (selfPlayer.earned_credits == null || selfPlayer.earned_xp == null) &&
                            onScanReplay && (
                              <button
                                type="button"
                                onClick={() => onScanReplay(match)}
                                className="text-[11px] font-semibold text-[var(--accent-text)] hover:underline cursor-pointer shrink-0"
                              >
                                {zh ? "补全个人银币/经验" : "Attach own credits/XP"}
                              </button>
                            )}
                        </div>
                      </div>
                      {!match.coverage.unsupported_mode && <CoverageStrip c={match.coverage} zh={zh} />}
                    </div>
                    <ReplayEnrichmentBar
                      match={match}
                      hasReplay={hasReplay}
                      localReplayConcluded={activeLocalConcluded}
                      waitingNames={activeWaitingNames}
                      waitingCount={activeWaitingCount}
                      state={activeScanState}
                      zh={zh}
                      onScanReplay={onScanReplay}
                      onPickReplayFile={onPickReplayFile}
                      onCancelAutoScan={onCancelAutoScan}
                      onDismissUpgrade={onDismissUpgrade}
                      onOpenSettings={onOpenSettings}
                    />
                  </div>
                );
              })()}

              {/* Squad spotlight: badges + generated match review for you and up to two squadmates */}
              <SquadSpotlight
                players={spotlightPlayers}
                tagMap={tagMap}
                outcome={match.outcome}
                matchId={match.id}
                lang={lang}
                onOpenBreakdown={handleOpenBreakdown}
                hasReplay={hasReplay}
                justUpgraded={justUpgraded}
                suppressReplayHint={activeLocalConcluded || match.status === "live"}
                title={
                  spotlightPlayers.length > 1
                    ? zh
                      ? "车队高光 · 对局评价"
                      : "Squad Spotlight · Match Review"
                    : zh
                      ? "你的高光 · 对局评价"
                      : "Your Spotlight · Match Review"
                }
              />

              {/* Friendly & Enemy Post-Game Scoreboards (container-driven side-by-side at >= 1400px) */}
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
        mode="postgame"
        lang={lang}
        onClose={() => setBreakdownKey(null)}
      />
    </div>
  );
};
