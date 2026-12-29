import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Camera,
  ChevronDown,
  ChevronUp,
  Copy,
  FolderOpen,
  Loader2,
  Lock,
  LockOpen,
  PictureInPicture2,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
  TrendingDown,
} from "lucide-react";
import { WowsPathNotice, WowsSetupPrompt } from "./WowsPathNotice";
import { noteTooltip, tagLabel, usePlayerNotes } from "../lib/playerNotes";
import type { LiveState } from "../lib/useLiveBattle";
import type { MiniControls } from "../lib/useMiniWindow";
import { LiveBattleCard } from "./LiveBattleCard";
import { WinEstimateCard } from "./WinEstimateCard";
import { PlayerBreakdownDrawer } from "./PlayerBreakdownDrawer";
import { describeExpectedSource, isExpectedFallback, usePrFocus } from "./SignalQualityBadge";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  AreaChart,
  Area,
} from "recharts";
import { domToBlob } from "modern-screenshot";
import { chartTooltipStyle } from "../lib/chartStyle";
import {
  buildKdeSeries,
  buildSortedComparisonSeries,
  computeRosterMetrics,
  formatCompactBattles,
  formatCompactNumber,
  formatTier,
  prColor,
  damageRatioColor,
  shipDisplayName,
  shipStatState,
  sortTeamPlayers,
  winRateColor,
  type RadarSortMode,
  type RosterMetrics,
} from "../lib/radarMath";
import { shipKey } from "../lib/liveWin";
import { isRanked, modeLabel } from "../lib/matchMode";
import { outlookBand, usableEstimate } from "../lib/winEstimate";
import { useTheme, type ThemeTokens } from "../lib/themes";
import type { Lang, LiveMatch, LogEntry, RadarPlayer, Realm, WowsPathStatus } from "../types";

interface Props {
  lang: Lang;
  match: LiveMatch | null;
  pathStatus: WowsPathStatus;
  /** Last rejected folder pick (does not replace a valid `pathStatus`). */
  pathNotice: WowsPathStatus | null;
  watcherActive: boolean;
  pathBusy: boolean;
  onPickWowsFolder: () => void;
  onSelectWowsPath: (dir: string) => void;
  onDismissPathNotice: () => void;
  realm: Realm;
  logs: LogEntry[];
  busy: boolean;
  onChangeRealm: (r: Realm) => void;
  onRefresh: () => void;
  onOpenReplay: () => void;
  /** Battle in progress; replaces the pre-match forecast while present. */
  live?: LiveState | null;
  /** Overlay controls; missing when live battle is off or outside the desktop app. */
  mini?: MiniControls;
}

const EDGE_LABELS: Record<string, { zh: string; en: string; color: string }> = {
  strong_friendly: { zh: "我方大优", en: "Strong Ally Edge", color: "var(--friendly)" },
  slight_friendly: { zh: "我方小优", en: "Slight Ally Edge", color: "var(--friendly)" },
  even: { zh: "势均力敌", en: "Even", color: "var(--text-secondary)" },
  slight_enemy: { zh: "敌方小优", en: "Slight Enemy Edge", color: "var(--enemy)" },
  strong_enemy: { zh: "敌方大优", en: "Strong Enemy Edge", color: "var(--enemy)" },
};

/** 下等马: flagged as the roster's weak link. */
function isWeakLink(p: RadarPlayer): boolean {
  return (p.highlight_tags || []).includes("weak_link");
}

function PlayerChips({
  p,
  zh,
  metrics,
}: {
  p: RadarPlayer;
  zh: boolean;
  metrics?: RosterMetrics;
}) {
  const tags = p.highlight_tags || [];
  const chips: Array<{ key: string; label: string; dotColor?: string; danger?: boolean }> = [];
  if (tags.includes("guildmate")) chips.push({ key: "guild", label: zh ? "工会" : "Guild" });
  if (tags.includes("carry_threat")) chips.push({ key: "carry", label: zh ? "上等马" : "Carry", dotColor: "var(--success)" });
  if (isWeakLink(p)) chips.push({ key: "weak", label: zh ? "下等马" : "Weak link", danger: true });
  if (p.is_bot) chips.push({ key: "bot", label: "BOT" });
  if (chips.length === 0) return null;

  const sizeStyle: React.CSSProperties | undefined = metrics
    ? {
        fontSize: `${metrics.chipFs}px`,
        height: `${metrics.chipH}px`,
        padding: "0 0.35em",
      }
    : undefined;

  return (
    <>
      {chips.map((c) => (
        <span
          key={c.key}
          className={`chip ${c.danger ? "chip-danger" : "chip-neutral"} shrink-0`}
          style={sizeStyle}
          data-testid={c.danger ? "chip-weak-link" : undefined}
        >
          {c.danger && <TrendingDown className="shrink-0" style={{ width: "1.25em", height: "1.25em" }} strokeWidth={2.5} aria-hidden="true" />}
          {c.dotColor && (
            <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: c.dotColor }} />
          )}
          {c.label}
        </span>
      ))}
    </>
  );
}

function RatingBadgeCell({
  p,
  zh,
  metrics,
}: {
  p: RadarPlayer;
  zh: boolean;
  metrics?: RosterMetrics;
}) {
  const badgeStyle: React.CSSProperties = metrics
    ? { width: `${metrics.badgeW}px`, height: `${metrics.badgeH}px` }
    : { width: "48px", height: "38px" };
  const scoreFs = metrics ? `${metrics.badgeScoreFs}px` : "15px";
  const subFs = metrics ? `${metrics.badgeSubFs}px` : "9px";
  const base = "rounded-[6px] flex flex-col items-center justify-center shrink-0 num select-none";

  const mutedText = (label: string, title: string, pulse = false) => (
    <div
      className={`${base} text-[var(--text-muted)] ${pulse ? "animate-pulse" : ""}`}
      style={badgeStyle}
      title={title}
    >
      <span className="font-medium leading-none" style={{ fontSize: `${Math.max(10, metrics?.subStatFs ?? 10)}px` }}>
        {label}
      </span>
    </div>
  );

  if (p.hidden_profile) return mutedText(zh ? "隐藏" : "Hid", zh ? "隐藏战绩" : "Hidden profile");
  if (p.is_bot) return mutedText("BOT", "BOT");
  if (p.predicted_rating === null) {
    if (p.stats_status === "unavailable") return mutedText(zh ? "暂缺" : "N/A", zh ? "WG API 不可用" : "WG API unavailable");
    if (p.stats_status === "retrying") return mutedText(zh ? "重试" : "Retry", zh ? "重试中…" : "Retrying…", true);
    if (p.stats_status === "ok") return mutedText(zh ? "新号" : "New", zh ? "无随机战历史" : "No random battle history");
    return mutedText("…", zh ? "计算中" : "Resolving", true);
  }

  const lowWarning = p.predicted_rating <= 3.5;
  const fallback = isExpectedFallback(p);
  const expectedSrc = p.expected_source ?? (p.predicted_breakdown?.expected_source as string | undefined);
  const baselineLabel = describeExpectedSource(expectedSrc, fallback, zh ? "zh" : "en");

  return (
    <div
      className={`${base} text-white font-semibold`}
      style={{
        ...badgeStyle,
        backgroundColor: p.predicted_color || "#64748b",
      }}
      title={`${zh ? "预测评分" : "Predicted"}: ${fallback ? "~" : ""}${p.predicted_rating.toFixed(1)}/10 (${p.predicted_confidence}) · ${baselineLabel}`}
    >
      <span className="leading-none" style={{ fontSize: scoreFs }}>
        {fallback ? "~" : ""}
        {p.predicted_rating.toFixed(1)}
      </span>
      <span className="opacity-90 mt-0.5 flex items-center gap-0.5 font-medium leading-none" style={{ fontSize: subFs }}>
        {lowWarning ? <ShieldAlert style={{ width: subFs, height: subFs }} /> : null}
        /10
      </span>
    </div>
  );
}

/** Ranked record over all seasons, overall and in this ship. */
function rankedRecordTitle(p: RadarPlayer, lang: Lang): string {
  const zh = lang === "zh";
  const row = (label: string, battles: number | null | undefined, wr: number | null | undefined) =>
    `${label}: ${battles ?? "-"} ${zh ? "场" : "games"}${typeof wr === "number" ? ` · ${wr.toFixed(1)}%` : ""}`;
  const damage = p.ranked_ship_avg_damage ? ` · ${zh ? "场均" : "avg damage"} ${p.ranked_ship_avg_damage.toLocaleString()}` : "";
  return `${row(zh ? "排位全部赛季" : "Ranked, all seasons", p.ranked_battles, p.ranked_wr)}\n${row(zh ? "本船排位" : "Ranked in this ship", p.ranked_ship_battles, p.ranked_ship_wr)}${damage}`;
}

function TeamStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="text-center min-w-0">
      <div className="text-[11px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[13px] font-semibold num leading-tight text-[var(--text-primary)]">{value}</div>
    </div>
  );
}


export const LiveRadarView: React.FC<Props> = ({
  lang,
  match,
  pathStatus,
  pathNotice,
  watcherActive,
  pathBusy,
  onPickWowsFolder,
  onSelectWowsPath,
  onDismissPathNotice,
  realm,
  logs,
  busy,
  onChangeRealm,
  onRefresh,
  onOpenReplay,
  live,
  mini,
}) => {
  const zh = lang === "zh";
  const captureRef = useRef<HTMLDivElement>(null);
  const rosterBodyRef = useRef<HTMLDivElement>(null);
  const viewMenuRef = useRef<HTMLDivElement>(null);
  const { tokens } = useTheme();
  const [prFocus] = usePrFocus();
  const notebook = usePlayerNotes();

  const [displayStyle, setDisplayStyle] = useState<"mirror" | "standard">("mirror");
  const [sortMode, setSortMode] = useState<RadarSortMode>("class_tier_wr");
  const [hideNames, setHideNames] = useState(false);
  const [chartMetric, setChartMetric] = useState<"wr" | "rating">("wr");
  const [viewMenuOpen, setViewMenuOpen] = useState(false);
  const [logExpanded, setLogExpanded] = useState(false);
  const [selectedPlayerKey, setSelectedPlayerKey] = useState<{ team: string; nickname: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [rosterBox, setRosterBox] = useState<{ width: number; height: number }>({ width: 420, height: 600 });
  const [nowMs, setNowMs] = useState(() => Date.now());

  const hasRetryingPlayers = useMemo(
    () => (match?.players || []).some((p) => p.stats_status === "retrying" && p.stats_retry_at != null),
    [match]
  );

  useEffect(() => {
    if (!hasRetryingPlayers) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [hasRetryingPlayers]);

  useEffect(() => {
    if (!viewMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (viewMenuRef.current && !viewMenuRef.current.contains(e.target as Node)) {
        setViewMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setViewMenuOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [viewMenuOpen]);

  useEffect(() => {
    const el = rosterBodyRef.current;
    if (!el) return;
    const measure = () => {
      const rect = el.getBoundingClientRect();
      const width = Math.round(rect.width);
      const height = Math.round(rect.height);
      if (width > 0 && height > 0) {
        setRosterBox((prev) => (prev.width === width && prev.height === height ? prev : { width, height }));
      }
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const width = Math.round(entry.contentRect.width);
        const height = Math.round(entry.contentRect.height);
        if (width > 0 && height > 0) {
          setRosterBox((prev) => (prev.width === width && prev.height === height ? prev : { width, height }));
        }
      }
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const selectedPlayer = useMemo(() => {
    if (!selectedPlayerKey || !match) return null;
    return (
      match.players.find((p) => p.team === selectedPlayerKey.team && p.nickname === selectedPlayerKey.nickname) || null
    );
  }, [match, selectedPlayerKey]);

  const friendlyRows = useMemo(
    () => sortTeamPlayers((match?.players || []).filter((p) => p.team === "friendly"), sortMode),
    [match, sortMode]
  );
  const enemyRows = useMemo(
    () => sortTeamPlayers((match?.players || []).filter((p) => p.team === "enemy"), sortMode),
    [match, sortMode]
  );
  const rowCount = Math.max(friendlyRows.length, enemyRows.length, 1);
  const rosterMetrics = useMemo(
    () => computeRosterMetrics(rosterBox.width, rosterBox.height, rowCount),
    [rosterBox.width, rosterBox.height, rowCount]
  );

  const lineSeries = useMemo(
    () => buildSortedComparisonSeries(match?.players || [], chartMetric),
    [match, chartMetric]
  );
  const kdeSeries = useMemo(() => buildKdeSeries(match?.players || [], chartMetric), [match, chartMetric]);

  const briefing = match ? (zh ? match.summary.briefing_zh : match.summary.briefing_en) : "";
  const edgeMeta = EDGE_LABELS[match?.summary.edge || "even"] || EDGE_LABELS.even;
  const tooltip = chartTooltipStyle(tokens);
  const axisTick = { fontSize: 10, fill: tokens.chartAxis };

  async function handleScreenshot() {
    if (!captureRef.current) return;
    const blob = await domToBlob(captureRef.current, { scale: 2, backgroundColor: tokens.bgApp });
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    try {
      const a = document.createElement("a");
      a.href = url;
      a.download = `radar_${match?.id?.slice(0, 8) || "snapshot"}.png`;
      a.click();
    } finally {
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  }

  async function handleCopyBriefing() {
    if (!briefing) return;
    await navigator.clipboard.writeText(briefing);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  }

  function rowStyle(p: RadarPlayer): React.CSSProperties {
    if (p.is_self) {
      return { boxShadow: "inset 2px 0 0 var(--accent)", background: "var(--bg-subtle)" };
    }
    return {};
  }

  function renderTeamTable(rows: RadarPlayer[], mirrored: boolean) {
    const m = rosterMetrics;
    return (
      <div
        className="h-full w-full grid divide-y divide-[var(--border-color)] overflow-hidden"
        style={{ gridTemplateRows: `repeat(${rowCount}, minmax(0, 1fr))` }}
      >
        {rows.map((p, idx) => {
          const displayName = hideNames && !p.is_self ? `Player #${idx + 1}` : p.nickname;
          const ship = live?.view.ships[shipKey(p.nickname, p.ship_id)];
          const note = match ? notebook?.find(match.realm, p.account_id) ?? null : null;
          const align = mirrored ? "justify-end text-right" : "justify-start text-left";
          const playerBlock = (
            <div className={`min-w-0 flex-1 overflow-hidden ${mirrored ? "text-right" : "text-left"}`}>
              <div className={`flex items-baseline gap-1 min-w-0 leading-[1.15] ${align}`}>
                {p.clan_tag && (
                  <span
                    className="font-normal text-[var(--text-muted)] shrink-0 whitespace-nowrap"
                    style={{ fontSize: `${m.clanFs}px` }}
                  >
                    [{p.clan_tag}]
                  </span>
                )}
                <span
                  className={`truncate ${isWeakLink(p) ? "font-semibold text-[var(--danger)]" : "font-medium text-[var(--text-primary)]"}`}
                  style={{ fontSize: `${m.nameFs}px` }}
                  data-testid={isWeakLink(p) ? "weak-link-name" : undefined}
                >
                  {displayName}
                </span>
                {ship?.division && (
                  <span className="chip chip-neutral shrink-0 num" title={zh ? `${ship.division} 号车队` : `Division ${ship.division}`}
                    style={{ fontSize: `${m.chipFs}px`, height: `${m.chipH}px`, padding: "0 0.35em" }}>
                    {zh ? `车${ship.division}` : `D${ship.division}`}
                  </span>
                )}
                {ship?.alive === false && <span className="sr-only">{zh ? "已沉没" : "Sunk"}</span>}
                {!hideNames && note && (
                  <span className="chip chip-neutral min-w-[2.6em] max-w-[4.6em] shrink-[2] overflow-hidden" title={noteTooltip(note, lang)}
                    style={{ fontSize: `${m.chipFs}px`, height: `${m.chipH}px`, padding: "0 0.35em" }} data-testid="note-badge">
                    <span className="truncate" aria-hidden="true">{note.tags[0] ? tagLabel(note.tags[0], lang) : zh ? "有记录" : "Note"}</span>
                    <span className="sr-only">{noteTooltip(note, lang)}</span>
                  </span>
                )}
                {!p.hidden_profile && p.last_battle_days != null && (
                  <sup
                    className="text-[var(--text-muted)] num shrink-0"
                    style={{ fontSize: `${Math.max(8, m.subStatFs - 1)}px` }}
                    title={zh ? "距上次战斗天数" : "Days since last battle"}
                  >
                    {p.last_battle_days}
                  </sup>
                )}
              </div>
              <div
                className={`mt-0.5 flex items-center gap-1 min-w-0 leading-[1.15] text-[var(--text-secondary)] ${align}`}
                style={{ fontSize: `${m.shipFs}px` }}
              >
                {mirrored && <PlayerChips p={p} zh={zh} metrics={m} />}
                <span className="font-semibold num text-[var(--text-muted)] shrink-0">
                  {formatTier(p.ship_tier)}
                </span>
                <span className="truncate min-w-[3em]">{shipDisplayName(p, lang)}</span>
                {!mirrored && <PlayerChips p={p} zh={zh} metrics={m} />}
              </div>
              {isRanked(match?.match_group) && typeof p.ranked_battles === "number" && !p.hidden_profile && (
                <div className={`mt-0.5 flex items-baseline gap-1 min-w-0 leading-[1.15] num text-[var(--text-secondary)] ${align}`}
                  style={{ fontSize: `${m.subStatFs}px` }} title={rankedRecordTitle(p, lang)} data-testid="ranked-record">
                  <span className="shrink-0">{zh ? "排位" : "Ranked"}</span>
                  {typeof p.ranked_wr === "number" ? (
                    <>
                      <span className="font-semibold" style={{ color: winRateColor(p.ranked_wr) }}>{p.ranked_wr.toFixed(1)}%</span>
                      <span className="truncate">{zh ? `${formatCompactBattles(p.ranked_battles)} 场` : `${formatCompactBattles(p.ranked_battles)} games`}</span>
                    </>
                  ) : (
                    <span className="truncate">{zh ? "没打过" : "never played"}</span>
                  )}
                </div>
              )}
            </div>
          );

          const dash = <span className="text-[var(--text-muted)]">–</span>;
          const st = shipStatState(p);
          const retrySec =
            st === "retrying" && p.stats_retry_at != null
              ? Math.max(0, Math.ceil((p.stats_retry_at - nowMs) / 1000))
              : null;
          const retryingLabel = zh ? "重试中…" : "Retrying…";
          const unavailableLabel = zh ? "暂不可用" : "N/A";
          const unavailableTooltip = zh ? "WG API 暂时不可用" : "WG API temporarily unavailable";
          const retryingTooltip =
            retrySec && retrySec > 0
              ? zh
                ? `WG API 暂时不可用，${retrySec}s 后重试`
                : `WG API temporarily unavailable, retrying in ${retrySec}s`
              : retryingLabel;
          const loadingTooltip = zh ? "加载中…" : "Loading…";

          const statCell = (
            key: "acct" | "ship",
            wr: number | null,
            battles: number | null,
            pr: number | null,
            defaultTitle: string | undefined
          ) => {
            const width = key === "acct" ? m.acctW : m.shipW;
            let cellTitle = defaultTitle;
            let content: React.ReactNode;

            if (st === "hidden" || st === "bot") {
              cellTitle = undefined;
              content = dash;
            } else if (st === "retrying") {
              cellTitle = retryingTooltip;
              if (key === "acct" && wr !== null) {
                content = (
                  <>
                    <div className="font-semibold" style={{ color: winRateColor(wr) }}>
                      {wr.toFixed(2)}%
                    </div>
                    <div className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                      {retryingLabel}
                    </div>
                  </>
                );
              } else {
                content = (
                  <div className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                    <div>{retryingLabel}</div>
                    {retrySec !== null && retrySec > 0 && (
                      <div className="opacity-75" style={{ fontSize: `${Math.max(8, m.subStatFs - 1)}px` }}>
                        {retrySec}s
                      </div>
                    )}
                  </div>
                );
              }
            } else if (st === "unavailable") {
              cellTitle = unavailableTooltip;
              if (key === "acct" && wr !== null) {
                content = (
                  <>
                    <div className="font-semibold" style={{ color: winRateColor(wr) }}>
                      {wr.toFixed(2)}%
                    </div>
                    <div className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                      {unavailableLabel}
                    </div>
                  </>
                );
              } else {
                content = (
                  <span className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                    {unavailableLabel}
                  </span>
                );
              }
            } else if (st === "loading") {
              cellTitle = loadingTooltip;
              if (key === "acct" && wr !== null) {
                content = (
                  <>
                    <div className="font-semibold" style={{ color: winRateColor(wr) }}>
                      {wr.toFixed(2)}%
                    </div>
                    <div className="whitespace-nowrap text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                      {formatCompactBattles(battles)} · …
                    </div>
                  </>
                );
              } else {
                content = (
                  <span className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                    …
                  </span>
                );
              }
            } else if (key === "ship" && st === "first_battle") {
              cellTitle = `${zh ? "单船" : "Ship"} · 0`;
              content = (
                <span className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                  {p.ranked_ship_battles ? (zh ? "仅排位" : "Ranked only") : zh ? "首次" : "New"}
                </span>
              );
            } else {
              content = (
                <>
                  <div className="font-semibold" style={{ color: winRateColor(wr) }}>
                    {wr !== null ? `${wr.toFixed(key === "acct" ? 2 : 1)}%` : "-"}
                  </div>
                  <div className="whitespace-nowrap" style={{ fontSize: `${m.subStatFs}px` }}>
                    <span className="text-[var(--text-muted)]">{formatCompactBattles(battles)}</span>
                    <span className="text-[var(--text-muted)] opacity-60"> · </span>
                    <span className="font-medium" style={{ color: prColor(pr) }}>
                      {pr ? pr : "-"}
                    </span>
                  </div>
                </>
              );
            }

            return (
              <div
                key={key}
                className="text-center leading-[1.18] shrink-0 num whitespace-nowrap"
                style={{ width: `${width}px`, fontSize: `${m.statFs}px` }}
                title={cellTitle}
              >
                {content}
              </div>
            );
          };

          const primaryAcctPr =
            prFocus === "impact" && p.account_ship_norm_pr != null ? p.account_ship_norm_pr : p.account_pr;
          const acctPrTooltip =
            p.account_ship_norm_pr != null
              ? `${zh ? "均权PR" : "Ship-Norm PR"} ${Math.round(p.account_ship_norm_pr)} · ${zh ? "经典PR" : "Classic PR"} ${p.account_pr ?? "-"}`
              : `PR ${p.account_pr ?? "-"}`;
          const shipBaselineNote = describeExpectedSource(
            p.expected_source ?? (p.predicted_breakdown?.expected_source as string | undefined),
            isExpectedFallback(p),
            lang,
            true
          );

          const acctCell = statCell(
            "acct",
            p.account_wr,
            p.account_battles,
            primaryAcctPr != null ? Math.round(primaryAcctPr) : null,
            `${zh ? "账号" : "Account"} · ${p.account_battles ?? "-"} · ${acctPrTooltip}`
          );
          const shipCell = statCell(
            "ship",
            p.ship_wr,
            p.ship_battles,
            p.ship_pr,
            `${zh ? "单船" : "Ship"} · ${p.ship_battles ?? "-"} · PR ${p.ship_pr ?? "-"} (${shipBaselineNote})`
          );

          const expDmg = (p.predicted_breakdown as { expected_damage?: unknown } | null | undefined)?.expected_damage;
          const dmgColor = st === "ready" ? damageRatioColor(p.ship_avg_damage, expDmg) : null;
          const dmgCell = (
            <div
              className={`text-center shrink-0 num whitespace-nowrap ${dmgColor ? "font-semibold" : "font-medium text-[var(--text-primary)]"}`}
              style={{ width: `${m.dmgW}px`, fontSize: `${m.statFs}px`, ...(dmgColor ? { color: dmgColor } : {}) }}
              title={
                st === "ready"
                  ? `${zh ? "单船场均" : "Ship avg DMG"}: ${p.ship_avg_damage?.toLocaleString() ?? "-"}` +
                    (typeof expDmg === "number" && expDmg > 0
                      ? ` · ${zh ? "该船期望" : "ship expected"} ${Math.round(expDmg).toLocaleString()} (${Math.round(((p.ship_avg_damage ?? 0) / expDmg) * 100)}%)`
                      : "")
                  : st === "unavailable"
                    ? unavailableTooltip
                    : st === "retrying"
                      ? retryingTooltip
                      : st === "loading"
                        ? loadingTooltip
                        : undefined
              }
            >
              {st === "ready" ? (
                formatCompactNumber(p.ship_avg_damage)
              ) : st === "retrying" || st === "loading" ? (
                <span className="text-[var(--text-muted)] font-normal">…</span>
              ) : (
                dash
              )}
            </div>
          );

          const ratingCell = <RatingBadgeCell p={p} zh={zh} metrics={m} />;

          return (
            <div
              key={`${p.team}-${p.nickname}-${idx}`}
              onClick={() => setSelectedPlayerKey({ team: p.team, nickname: p.nickname })}
              style={{ ...rowStyle(p), gap: `${m.gapPx}px` }}
              className={`row-hover min-h-0 h-full overflow-hidden flex items-center pl-2.5 pr-1.5 cursor-pointer ${
                ship?.alive === false ? "opacity-40" : p.hidden_profile ? "opacity-75" : ""
              }`}
              data-sunk={ship?.alive === false || undefined}
            >
              {mirrored ? (
                <>
                  {ratingCell}
                  {dmgCell}
                  {shipCell}
                  {acctCell}
                  {playerBlock}
                </>
              ) : (
                <>
                  {playerBlock}
                  {acctCell}
                  {shipCell}
                  {dmgCell}
                  {ratingCell}
                </>
              )}
            </div>
          );
        })}
      </div>
    );
  }

  function renderTableHeader(side: "friendly" | "enemy", mirrored: boolean) {
    const m = rosterMetrics;
    const count = side === "friendly" ? friendlyRows.length : enemyRows.length;
    const label = side === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy";
    const cells = [
      <div key="acct" style={{ width: `${m.acctW}px` }} className="text-center shrink-0 whitespace-nowrap">
        {zh ? "账号" : "Acct"}
      </div>,
      <div key="ship" style={{ width: `${m.shipW}px` }} className="text-center shrink-0 whitespace-nowrap">
        {zh ? "单船" : "Ship"}
      </div>,
      <div key="dmg" style={{ width: `${m.dmgW}px` }} className="text-center shrink-0 whitespace-nowrap">
        {zh ? "场均" : "DMG"}
      </div>,
      <div key="pred" style={{ width: `${m.badgeW}px` }} className="text-center shrink-0 whitespace-nowrap">
        {zh ? "评分" : "Pred"}
      </div>,
    ];
    const name = (
      <div key="name" className={`min-w-0 flex-1 flex items-center gap-1.5 ${mirrored ? "justify-end" : ""}`}>
        {!mirrored && <span className="team-mark" data-side={side} />}
        <span style={{ color: `var(--${side})` }} className="font-semibold whitespace-nowrap">
          {label}
        </span>
        {count > 0 && <span className="text-[var(--text-muted)] num shrink-0">{count}</span>}
        {mirrored && <span className="team-mark" data-side={side} />}
      </div>
    );
    return (
      <div
        className="shrink-0 flex items-center pl-2.5 pr-1.5 py-1.5 border-b border-[var(--border-color)] font-medium text-[var(--text-muted)]"
        style={{ gap: `${m.gapPx}px`, fontSize: `${m.headerFs}px` }}
      >
        {mirrored ? [...cells].reverse().concat(name) : [name, ...cells]}
      </div>
    );
  }

  const fs = match?.summary.friendly;
  const es = match?.summary.enemy;
  const diff = match?.summary.rating_diff ?? 0;
  const ranked = isRanked(match?.match_group);
  const estimate = usableEstimate(match?.summary.win_estimate);
  const chance = live?.view.winProbability ?? estimate?.win_probability;
  const outlook = estimate && chance !== undefined ? outlookBand(chance, lang) : null;
  // Without an estimate, a rating gap only means something once both teams have rated players.
  const stillLoading = (match?.players || []).some((p) => !p.hidden_profile && p.predicted_tier === "pending");
  const ratingsLoaded = !stillLoading && fs?.avg_predicted_rating != null && es?.avg_predicted_rating != null;
  const meter = outlook && chance !== undefined
    ? {
        label: outlook.label,
        value: `${Math.round(chance * 100)}%`,
        color: outlook.side === "even" ? "var(--text-secondary)" : `var(--${outlook.side})`,
        pct: chance * 100,
      }
    : ratingsLoaded
      ? {
          label: zh ? edgeMeta.zh : edgeMeta.en,
          value: `${diff >= 0 ? "+" : ""}${diff.toFixed(2)}`,
          color: edgeMeta.color,
          pct: 50 + (diff / 3) * 46,
        }
      : { label: stillLoading ? (zh ? "加载中" : "Loading") : zh ? "暂无数据" : "No data", value: "", color: "var(--text-muted)", pct: 50 };
  const meterPct = Math.max(4, Math.min(96, meter.pct));
  const pathOk = pathStatus.valid && watcherActive;
  const latestLog = logs[0] || null;

  return (
    <div ref={captureRef} className="flex flex-col h-full gap-2.5 p-3 overflow-hidden bg-[var(--bg-app)]">
      {/* Compact single-row toolbar (window drag region) */}
      <div data-tauri-drag-region className="chrome-safe-r flex items-center gap-2 min-h-[30px]">
        {pathStatus.valid && (
          <button
            type="button"
            onClick={onPickWowsFolder}
            disabled={pathBusy}
            className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md text-[12px] text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors"
            title={
              (pathStatus.path ? `${pathStatus.path}\n` : "") +
              (zh ? "点击更换游戏目录" : "Click to change game folder")
            }
            aria-label={zh ? "游戏目录状态" : "Game folder status"}
          >
            {pathBusy ? (
              <Loader2 className="w-3 h-3 animate-spin text-[var(--text-muted)]" />
            ) : (
              <span
                className="w-1.5 h-1.5 rounded-full shrink-0"
                style={{ background: pathOk ? "var(--success)" : "var(--warning)" }}
              />
            )}
            <span className="font-medium">
              {pathOk ? (zh ? "监听中" : "Watching") : zh ? "未监听" : "Idle"}
            </span>
          </button>
        )}

        <select
          value={realm}
          onChange={(e) => onChangeRealm(e.target.value as Realm)}
          className="field !py-1 !px-2 text-[12px] font-medium shrink-0"
          title="NA / EU / ASIA"
          aria-label={zh ? "服务器" : "Realm"}
        >
          <option value="na">NA</option>
          <option value="eu">EU</option>
          <option value="asia">ASIA</option>
        </select>

        <div data-tauri-drag-region className="flex-1 self-stretch" />

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={onRefresh}
            disabled={busy}
            className="btn !px-2 !py-1"
            title={zh ? "刷新对局" : "Refresh"}
            aria-label={zh ? "刷新对局" : "Refresh"}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} />
          </button>
          <button
            type="button"
            onClick={onOpenReplay}
            className="btn !px-2 !py-1"
            title={zh ? "打开回放" : "Open Replay"}
            aria-label={zh ? "打开回放" : "Open Replay"}
          >
            <FolderOpen className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={handleScreenshot}
            className="btn !px-2 !py-1"
            title={zh ? "截图保存" : "Capture PNG"}
            aria-label={zh ? "截图保存" : "Capture PNG"}
          >
            <Camera className="w-3.5 h-3.5" />
          </button>

          {mini && (
            <button type="button" onClick={mini.onToggle} aria-pressed={mini.open} title={zh ? "小窗" : "Mini overlay"}
              className={`btn !px-2 !py-1 ${mini.open ? "!text-[var(--accent)] !border-[var(--accent)]" : ""}`}
              aria-label={mini.open ? (zh ? "关闭小窗" : "Close overlay") : zh ? "打开小窗" : "Open overlay"}>
              <PictureInPicture2 className="w-3.5 h-3.5" />
            </button>
          )}
          {mini?.open && (
            <button type="button" onClick={mini.onToggleLock} aria-pressed={mini.locked}
              className={`btn !px-2 !py-1 ${mini.locked ? "!text-[var(--accent)] !border-[var(--accent)]" : ""}`}
              title={zh ? "锁定后鼠标可穿透小窗点到游戏" : "Locked: clicks pass through the overlay to the game"}
              aria-label={mini.locked ? (zh ? "解锁小窗" : "Unlock overlay") : zh ? "锁定小窗" : "Lock overlay"}>
              {mini.locked ? <Lock className="w-3.5 h-3.5" /> : <LockOpen className="w-3.5 h-3.5" />}
            </button>
          )}

          {/* View options popover */}
          <div ref={viewMenuRef} className="relative">
            <button
              type="button"
              onClick={() => setViewMenuOpen((v) => !v)}
              aria-expanded={viewMenuOpen}
              className="btn !px-2.5 !py-1"
              data-testid="radar-view-menu-btn"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              <span>{zh ? "视图" : "View"}</span>
            </button>
            {viewMenuOpen && (
              <div
                className="absolute right-0 mt-1.5 w-60 rounded-lg border border-[var(--border-color)] bg-[var(--bg-surface)] p-3 space-y-2.5 z-40"
                style={{ boxShadow: "var(--shadow-popover)" }}
              >
                {[
                  {
                    label: zh ? "显示风格" : "Layout",
                    value: displayStyle,
                    set: (v: string) => setDisplayStyle(v as "mirror" | "standard"),
                    opts: [
                      ["mirror", zh ? "镜像" : "Mirror"],
                      ["standard", zh ? "并排" : "Standard"],
                    ],
                  },
                  {
                    label: zh ? "排序" : "Sort",
                    value: sortMode,
                    set: (v: string) => setSortMode(v as RadarSortMode),
                    opts: [
                      ["class_tier_wr", zh ? "舰种 / 等级 / 胜率" : "Class / Tier / WR"],
                      ["class_tier_rating", zh ? "舰种 / 等级 / 评分" : "Class / Tier / Rating"],
                      ["rating_desc", zh ? "预测评分" : "Pred Rating"],
                      ["wr_desc", zh ? "加权胜率" : "Weighted WR"],
                    ],
                  },
                  {
                    label: zh ? "玩家名称" : "Names",
                    value: hideNames ? "hide" : "show",
                    set: (v: string) => setHideNames(v === "hide"),
                    opts: [
                      ["show", zh ? "显示" : "Show"],
                      ["hide", zh ? "隐藏" : "Hide"],
                    ],
                  },
                  {
                    label: zh ? "图表指标" : "Chart",
                    value: chartMetric,
                    set: (v: string) => setChartMetric(v as "wr" | "rating"),
                    opts: [
                      ["wr", zh ? "胜率" : "Win Rate"],
                      ["rating", zh ? "评分" : "Rating"],
                    ],
                  },
                ].map((ctl) => (
                  <label key={ctl.label} className="block space-y-1">
                    <span className="block text-[11px] font-medium text-[var(--text-muted)]">{ctl.label}</span>
                    <select value={ctl.value} onChange={(e) => ctl.set(e.target.value)} className="field w-full !py-1 !px-2">
                      {ctl.opts.map(([v, l]) => (
                        <option key={v} value={v}>
                          {l}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {pathNotice && (
        <WowsPathNotice
          lang={lang}
          notice={pathNotice}
          keptPath={pathStatus.valid ? pathStatus.path : null}
          onUseSuggested={onSelectWowsPath}
          onPickAgain={onPickWowsFolder}
          onDismiss={onDismissPathNotice}
          compact
        />
      )}
      {!pathNotice && !pathStatus.valid && pathStatus.source !== "init" && (
        <WowsSetupPrompt lang={lang} onPick={onPickWowsFolder} busy={pathBusy} />
      )}

      {/* Clean Team Summary Strip (no gradients, no zero-count "可见 X · 隐藏 0") */}
      <div
        className="card shrink-0 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_clamp(240px,25%,340px)] items-stretch overflow-hidden"
        data-testid="radar-summary-strip"
      >
        {(["friendly", "enemy"] as const).map((side) => {
          const s = side === "friendly" ? fs : es;
          const hiddenCount = s?.hidden_count ?? 0;
          return (
            <div
              key={side}
              className="flex items-center justify-between gap-2 xl:gap-3 px-3 xl:px-4 py-2 border-r border-[var(--border-color)] min-w-0"
            >
              <div className="flex items-center gap-2 min-w-0">
                <span className="team-mark" data-side={side} />
                <div className="min-w-0">
                  <div className="text-[13px] font-semibold" style={{ color: `var(--${side})` }}>
                    {side === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy"}
                  </div>
                  {hiddenCount > 0 && (
                    <div className="meta num whitespace-nowrap">
                      {hiddenCount} {zh ? "隐藏" : "hidden"}
                    </div>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-2.5 xl:gap-3.5 shrink-0">
                <TeamStat label={zh ? "账号" : "WR"} value={s ? `${s.avg_account_wr.toFixed(1)}%` : "-"} />
                <TeamStat label={zh ? "加权" : "W-WR"} value={s ? `${s.avg_weighted_wr.toFixed(1)}%` : "-"} />
                <TeamStat label={zh ? "场次" : "Games"} value={s ? formatCompactBattles(s.avg_battles) : "-"} />
                <div className="text-right pl-2.5 xl:pl-3 border-l border-[var(--border-color)]">
                  <div className="text-[11px] text-[var(--text-muted)] whitespace-nowrap">{zh ? "均分" : "Avg"}</div>
                  <div className="text-[20px] font-bold num leading-tight" style={{ color: `var(--${side})` }}>
                    {s?.avg_predicted_rating?.toFixed(2) ?? "-"}
                  </div>
                </div>
              </div>
            </div>
          );
        })}

        <div className="flex items-center px-3 xl:px-4 py-2 min-w-0">
          <div className="min-w-0 flex-1">
            {match ? (
              <>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-[12px] font-semibold truncate" style={{ color: meter.color }}>
                    {meter.label}
                  </span>
                  <span className="text-[12px] font-semibold num shrink-0" style={{ color: meter.color }}>
                    {meter.value}
                  </span>
                </div>
                <div className="relative mt-1.5 h-1.5 rounded-full bg-[var(--bg-subtle)]">
                  <div className="absolute left-1/2 top-0 bottom-0 w-px bg-[var(--border-color)]" />
                  <span
                    className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-2.5 h-2.5 rounded-full border-2 border-[var(--bg-surface)] transition-[left] duration-500"
                    style={{ left: `${meterPct}%`, background: meter.color }}
                  />
                </div>
                <div className="mt-1 meta truncate">
                  {match.map_display_name || match.map_name} · {modeLabel(match.match_group, lang)}
                </div>
              </>
            ) : (
              <div className="text-[12px] text-[var(--text-muted)]">{zh ? "等待对局" : "Waiting for match"}</div>
            )}
          </div>
        </div>
      </div>

      {/* Main Split Workspace */}
      <div className="flex-1 min-h-0 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_clamp(240px,25%,340px)] gap-2.5 overflow-hidden">
        {/* Friendly Roster */}
        <div className="card flex flex-col min-h-0 overflow-hidden">
          {renderTableHeader("friendly", false)}
          <div ref={rosterBodyRef} className="flex-1 min-h-0 overflow-hidden">
            {friendlyRows.length > 0 ? (
              renderTeamTable(friendlyRows, false)
            ) : (
              <div className="empty-state h-full">
                <span>{zh ? "等待对局" : "Waiting for match"}</span>
              </div>
            )}
          </div>
        </div>

        {/* Enemy Roster */}
        <div className="card flex flex-col min-h-0 overflow-hidden">
          {renderTableHeader("enemy", displayStyle === "mirror")}
          <div className="flex-1 min-h-0 overflow-hidden">
            {enemyRows.length > 0 ? (
              renderTeamTable(enemyRows, displayStyle === "mirror")
            ) : (
              <div className="empty-state h-full">
                <span>{zh ? "等待对局" : "Waiting for match"}</span>
              </div>
            )}
          </div>
        </div>

        {/* Right Analytics Sidebar */}
        <div className="flex flex-col gap-2 min-h-0 overflow-y-auto">
          {live ? (
            <LiveBattleCard live={live} lang={lang} />
          ) : (
            estimate && <WinEstimateCard estimate={estimate} lang={lang} ranked={ranked} />
          )}

          {/* Chart 1: Sorted Comparison */}
          <div className="card p-2.5 flex-[3] min-h-[110px] flex flex-col overflow-hidden">
            <div className="shrink-0 section-label mb-1">
              {chartMetric === "wr" ? (zh ? "胜率" : "Win Rate") : zh ? "评分" : "Rating"}
            </div>
            <div className="flex-1 min-h-0">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={lineSeries} margin={{ top: 6, right: 8, left: -20, bottom: 0 }}>
                  <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="index" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                  <YAxis
                    domain={chartMetric === "wr" ? [38, 65] : [0, 10]}
                    tick={axisTick}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip {...tooltip} />
                  <Line
                    type="monotone"
                    dataKey="friendly"
                    name={zh ? "友方" : "Ally"}
                    stroke={tokens.friendly}
                    strokeWidth={2}
                    dot={{ r: 2.2, fill: tokens.friendly, strokeWidth: 0 }}
                    activeDot={{ r: 3.5 }}
                    isAnimationActive={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="enemy"
                    name={zh ? "敌方" : "Enemy"}
                    stroke={tokens.enemy}
                    strokeWidth={2}
                    dot={{ r: 2.2, fill: tokens.enemy, strokeWidth: 0 }}
                    activeDot={{ r: 3.5 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Chart 2: KDE Density (flat 12% fills, no linearGradient) */}
          <div className="card p-2.5 flex-[2] min-h-[90px] flex flex-col overflow-hidden">
            <div className="shrink-0 section-label mb-1">{zh ? "分布 (KDE)" : "Density (KDE)"}</div>
            <div className="flex-1 min-h-0">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={kdeSeries} margin={{ top: 4, right: 8, left: 8, bottom: 0 }}>
                  <XAxis dataKey="x" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                  <YAxis hide />
                  <Tooltip {...tooltip} />
                  <Area
                    type="monotone"
                    dataKey="friendly"
                    name={zh ? "友方" : "Ally"}
                    stroke={tokens.friendly}
                    fill={tokens.friendly}
                    fillOpacity={0.12}
                    strokeWidth={1.8}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="enemy"
                    name={zh ? "敌方" : "Enemy"}
                    stroke={tokens.enemy}
                    fill={tokens.enemy}
                    fillOpacity={0.12}
                    strokeWidth={1.8}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Copyable Tactical Callout */}
          <div className="card p-2.5 flex-[2] min-h-[90px] flex flex-col overflow-hidden">
            <div className="shrink-0 flex items-center justify-between mb-1">
              <span className="section-label">{zh ? "播报" : "Callout"}</span>
              <button
                type="button"
                onClick={handleCopyBriefing}
                disabled={!briefing}
                className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer disabled:opacity-40 transition-colors"
                style={copied ? { color: "var(--success)" } : undefined}
                title={copied ? (zh ? "已复制" : "Copied") : zh ? "复制" : "Copy"}
                aria-label={zh ? "复制播报" : "Copy callout"}
              >
                <Copy className="w-3.5 h-3.5" />
              </button>
            </div>
            <textarea
              readOnly
              value={briefing}
              className="field w-full flex-1 min-h-0 resize-none p-2 leading-relaxed text-[12px]"
            />
          </div>
        </div>
      </div>

      {/* Expandable 1-line Activity Status Bar */}
      <div className="card shrink-0 overflow-hidden text-[11px]">
        <button
          type="button"
          onClick={() => setLogExpanded((v) => !v)}
          aria-expanded={logExpanded}
          className="w-full px-3 py-1.5 flex items-center gap-2 text-left hover:bg-[var(--bg-subtle)] cursor-pointer transition-colors"
        >
          {busy && <Loader2 className="w-3 h-3 animate-spin text-[var(--accent)] shrink-0" />}
          {latestLog ? (
            <>
              <span className="font-mono text-[var(--text-muted)] shrink-0">{latestLog.time.slice(11)}</span>
              <span className="truncate text-[var(--text-secondary)] flex-1">{latestLog.message}</span>
            </>
          ) : (
            <span className="text-[var(--text-muted)] flex-1">{zh ? "就绪" : "Ready"}</span>
          )}
          {logs.length > 1 && (
            <span className="text-[var(--text-muted)] shrink-0 inline-flex items-center">
              {logExpanded ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}
            </span>
          )}
        </button>
        {logExpanded && logs.length > 0 && (
          <div className="max-h-36 overflow-y-auto border-t border-[var(--border-color)] px-3 py-1.5 space-y-0.5">
            {logs.map((l, i) => (
              <div key={i} className="flex gap-2 text-[11px]">
                <span className="font-mono text-[var(--text-muted)] shrink-0">{l.time.slice(11)}</span>
                <span className={i === 0 ? "text-[var(--text-primary)]" : "text-[var(--text-secondary)]"}>
                  {l.message}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>

      <PlayerBreakdownDrawer
        player={selectedPlayer}
        noteContext={match ? { realm: match.realm, mapName: match.map_display_name || match.map_name } : undefined}
        mode="pregame"
        lang={lang}
        onClose={() => setSelectedPlayerKey(null)}
      />
    </div>
  );
};
