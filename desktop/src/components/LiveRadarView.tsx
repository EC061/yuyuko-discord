import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Camera,
  Copy,
  FolderOpen,
  RefreshCw,
  Settings,
  ShieldAlert,
  Trophy,
  X,
  Radar as RadarIcon,
  ScrollText,
  Users,
  Loader2,
} from "lucide-react";
import { WowsPathNotice, WowsSetupPrompt } from "./WowsPathNotice";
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
import {
  buildKdeSeries,
  buildSortedComparisonSeries,
  computeRosterMetrics,
  formatCompactBattles,
  formatCompactNumber,
  formatTier,
  prColor,
  shipDisplayName,
  shipStatState,
  sortTeamPlayers,
  winRateColor,
  type RadarSortMode,
  type RosterMetrics,
} from "../lib/radarMath";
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
  onOpenSettings: () => void;
  onOpenPostGame: () => void;
}


const EDGE_LABELS: Record<string, { zh: string; en: string; color: string }> = {
  strong_friendly: { zh: "我方大优", en: "Strong Ally Edge", color: "var(--friendly)" },
  slight_friendly: { zh: "我方小优", en: "Slight Ally Edge", color: "var(--friendly)" },
  even: { zh: "势均力敌", en: "Even Matchup", color: "var(--text-secondary)" },
  slight_enemy: { zh: "敌方小优", en: "Slight Enemy Edge", color: "var(--enemy)" },
  strong_enemy: { zh: "敌方大优", en: "Strong Enemy Edge", color: "var(--enemy)" },
};

/** Distinct hues per highlight so YOU / 工会 / 军团 / 上等马 / 下等马 never blur together. */
const CHIP_STYLES = {
  self: { background: "var(--accent)", color: "var(--accent-fg)" },
  guild: { color: "#7c3aed", background: "rgba(124, 58, 237, 0.12)", borderColor: "rgba(124, 58, 237, 0.35)" },
  clan: { color: "#0284c7", background: "rgba(2, 132, 199, 0.12)", borderColor: "rgba(2, 132, 199, 0.30)" },
  carry: { color: "var(--success)", background: "color-mix(in srgb, var(--success) 14%, transparent)" },
  weak: { color: "var(--danger)", background: "color-mix(in srgb, var(--danger) 13%, transparent)" },
  bot: { color: "var(--text-muted)", background: "var(--bg-subtle)", borderColor: "var(--border-color)" },
} satisfies Record<string, React.CSSProperties>;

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
  const chips: Array<{ key: string; label: string; style: React.CSSProperties }> = [];
  if (tags.includes("self")) chips.push({ key: "self", label: "YOU", style: CHIP_STYLES.self });
  if (tags.includes("guildmate")) chips.push({ key: "guild", label: zh ? "工会" : "Guild", style: CHIP_STYLES.guild });
  if (tags.includes("clanmate")) chips.push({ key: "clan", label: zh ? "军团" : "Clan", style: CHIP_STYLES.clan });
  if (tags.includes("carry_threat")) chips.push({ key: "carry", label: zh ? "上等马" : "Carry", style: CHIP_STYLES.carry });
  if (tags.includes("weak_link")) chips.push({ key: "weak", label: zh ? "下等马" : "Weak", style: CHIP_STYLES.weak });
  if (p.is_bot) chips.push({ key: "bot", label: "BOT", style: CHIP_STYLES.bot });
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
        <span key={c.key} className="chip shrink-0" style={{ ...c.style, ...sizeStyle }}>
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
    : { width: "48px", height: "40px" };
  const scoreFs = metrics ? `${metrics.badgeScoreFs}px` : "15px";
  const subFs = metrics ? `${metrics.badgeSubFs}px` : "9px";
  const base = "rounded-lg flex flex-col items-center justify-center shrink-0 tnum select-none";
  if (p.hidden_profile) {
    return (
      <div
        className={`${base} border border-dashed border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-muted)]`}
        style={badgeStyle}
        title={zh ? "隐藏战绩" : "Hidden profile"}
      >
        <span className="leading-none font-bold" style={{ fontSize: scoreFs }}>⊘</span>
        <span className="font-semibold mt-0.5 leading-none" style={{ fontSize: subFs }}>{zh ? "隐藏" : "Hidden"}</span>
      </div>
    );
  }
  if (p.is_bot) {
    return (
      <div
        className={`${base} border border-dashed border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-muted)]`}
        style={badgeStyle}
        title="BOT"
      >
        <span className="leading-none font-bold" style={{ fontSize: scoreFs }}>–</span>
        <span className="font-semibold mt-0.5 leading-none" style={{ fontSize: subFs }}>BOT</span>
      </div>
    );
  }
  if (p.predicted_rating === null) {
    if (p.stats_status === "unavailable") {
      return (
        <div
          className={`${base} border border-dashed border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-muted)]`}
          style={badgeStyle}
          title={zh ? "WG API 暂时不可用" : "WG API temporarily unavailable"}
        >
          <span className="leading-none font-bold" style={{ fontSize: scoreFs }}>–</span>
          <span className="font-semibold mt-0.5 leading-none" style={{ fontSize: subFs }}>{zh ? "暂缺" : "N/A"}</span>
        </div>
      );
    }
    if (p.stats_status === "retrying") {
      return (
        <div
          className={`${base} border border-dashed border-[var(--border-color)] bg-[var(--bg-subtle)] text-[var(--text-muted)] animate-pulse`}
          style={badgeStyle}
          title={zh ? "重试中…" : "Retrying…"}
        >
          <span className="leading-none font-bold" style={{ fontSize: scoreFs }}>…</span>
          <span className="font-semibold mt-0.5 leading-none" style={{ fontSize: subFs }}>{zh ? "重试" : "Retry"}</span>
        </div>
      );
    }
    return (
      <div
        className={`${base} bg-[var(--bg-subtle)] animate-pulse`}
        style={badgeStyle}
        title={zh ? "计算中" : "Resolving"}
      />
    );
  }
  const lowWarning = p.predicted_rating <= 3.5;
  return (
    <div
      className={`${base} text-white font-bold`}
      style={{
        ...badgeStyle,
        backgroundColor: p.predicted_color || "#64748b",
        boxShadow: "inset 0 -2px 0 rgba(0,0,0,0.14), 0 1px 2px rgba(0,0,0,0.12)",
        textShadow: "0 1px 1px rgba(0,0,0,0.25)",
      }}
      title={`${zh ? "历史预测评分" : "Predicted Rating"}: ${p.predicted_rating.toFixed(1)}/10 (${p.predicted_confidence})`}
    >
      <span className="leading-none" style={{ fontSize: scoreFs }}>{p.predicted_rating.toFixed(1)}</span>
      <span className="opacity-90 mt-0.5 flex items-center gap-0.5 font-semibold leading-none" style={{ fontSize: subFs }}>
        {lowWarning ? <ShieldAlert style={{ width: subFs, height: subFs }} /> : null}
        /10
      </span>
    </div>
  );
}

function TeamStat({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div className="text-center min-w-0">
      <div className="text-[10px] text-[var(--text-muted)] truncate">{label}</div>
      <div className="text-[13px] font-bold tnum leading-tight" style={color ? { color } : undefined}>
        {value}
      </div>
    </div>
  );
}

function ChartTooltipStyle(tokens: ThemeTokens) {
  return {
    contentStyle: {
      background: tokens.chartTooltipBg,
      border: `1px solid ${tokens.borderColor}`,
      borderRadius: 8,
      fontSize: 11,
      padding: "4px 8px",
      boxShadow: tokens.shadowCard,
      color: tokens.textPrimary,
    },
    labelStyle: { color: tokens.textMuted, fontSize: 10 },
    itemStyle: { padding: 0 },
    cursor: { stroke: tokens.chartGrid, strokeWidth: 1 },
  };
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
  onOpenSettings,
  onOpenPostGame,
}) => {
  const zh = lang === "zh";
  const captureRef = useRef<HTMLDivElement>(null);
  const rosterBodyRef = useRef<HTMLDivElement>(null);
  const { tokens } = useTheme();

  const [displayStyle, setDisplayStyle] = useState<"mirror" | "standard">("mirror");
  const [sortMode, setSortMode] = useState<RadarSortMode>("class_tier_wr");
  const [hideNames, setHideNames] = useState(false);
  const [chartMetric, setChartMetric] = useState<"wr" | "rating">("wr");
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
      match.players.find(
        (p) => p.team === selectedPlayerKey.team && p.nickname === selectedPlayerKey.nickname
      ) || null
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
  const kdeSeries = useMemo(
    () => buildKdeSeries(match?.players || [], chartMetric),
    [match, chartMetric]
  );

  const briefing = match ? (zh ? match.summary.briefing_zh : match.summary.briefing_en) : "";
  const edgeMeta = EDGE_LABELS[match?.summary.edge || "even"] || EDGE_LABELS.even;
  const tooltip = ChartTooltipStyle(tokens);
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

  function rowHighlight(p: RadarPlayer): { className: string; style: React.CSSProperties } {
    if (p.is_self) return { className: "", style: { boxShadow: "inset 3px 0 0 var(--accent)", background: "var(--accent-soft)" } };
    if (p.is_guildmate)
      return { className: "", style: { boxShadow: "inset 3px 0 0 #7c3aed", background: "rgba(124, 58, 237, 0.06)" } };
    if (p.highlight_tags.includes("carry_threat"))
      return { className: "", style: { boxShadow: "inset 3px 0 0 color-mix(in srgb, var(--success) 75%, transparent)" } };
    if (p.highlight_tags.includes("weak_link"))
      return { className: "", style: { boxShadow: "inset 3px 0 0 color-mix(in srgb, var(--danger) 65%, transparent)" } };
    return { className: "", style: {} };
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
          const align = mirrored ? "justify-end text-right" : "justify-start text-left";
          const playerBlock = (
            <div className={`min-w-0 flex-1 overflow-hidden ${mirrored ? "text-right" : "text-left"}`}>
              <div className={`flex items-baseline gap-1 min-w-0 leading-[1.15] ${align}`}>
                {p.clan_tag && (
                  <span
                    className="font-bold text-[var(--accent-text)] shrink-0 whitespace-nowrap"
                    style={{ fontSize: `${m.clanFs}px` }}
                  >
                    [{p.clan_tag}]
                  </span>
                )}
                <span className="font-semibold truncate" style={{ fontSize: `${m.nameFs}px` }}>
                  {displayName}
                </span>
                <sup
                  className="text-[var(--text-muted)] tnum shrink-0"
                  style={{ fontSize: `${Math.max(7.5, m.subStatFs - 1)}px` }}
                  title={zh ? "距上次战斗天数" : "Days since last battle"}
                >
                  {p.hidden_profile ? "-" : (p.last_battle_days ?? "")}
                </sup>
              </div>
              <div
                className={`mt-0.5 flex items-center gap-1 min-w-0 leading-[1.15] text-[var(--text-secondary)] ${align}`}
                style={{ fontSize: `${m.shipFs}px` }}
              >
                {mirrored && <PlayerChips p={p} zh={zh} metrics={m} />}
                <span className="font-bold tnum shrink-0" style={{ color: "var(--warning)" }}>
                  {formatTier(p.ship_tier)}
                </span>
                <span className="truncate min-w-[3em]">{shipDisplayName(p, lang)}</span>
                {!mirrored && <PlayerChips p={p} zh={zh} metrics={m} />}
              </div>
            </div>
          );

          const dash = <span className="text-[var(--text-muted)]">–</span>;
          const st = shipStatState(p);
          const retrySec =
            st === "retrying" && p.stats_retry_at != null
              ? Math.max(0, Math.ceil((p.stats_retry_at - nowMs) / 1000))
              : null;
          const retryingLabel = zh ? "重试中…" : "Retrying…";
          const unavailableLabel = zh ? "暂不可用" : "Unavailable";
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
                    <div className="font-bold" style={{ color: winRateColor(wr) }}>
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
                    <div className="font-bold" style={{ color: winRateColor(wr) }}>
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
                    <div className="font-bold" style={{ color: winRateColor(wr) }}>
                      {wr.toFixed(2)}%
                    </div>
                    <div className="whitespace-nowrap" style={{ fontSize: `${m.subStatFs}px` }}>
                      <span className="text-[var(--text-muted)]">{formatCompactBattles(battles)}</span>
                      <span className="text-[var(--text-muted)] opacity-60"> · </span>
                      <span className="text-[var(--text-muted)]">…</span>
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
              cellTitle = `${zh ? "单船" : "Ship"} · ${zh ? "场次" : "Battles"} 0`;
              content = (
                <span className="text-[var(--text-muted)]" style={{ fontSize: `${m.subStatFs}px` }}>
                  {zh ? "首次" : "New"}
                </span>
              );
            } else {
              content = (
                <>
                  <div className="font-bold" style={{ color: winRateColor(wr) }}>
                    {wr !== null ? `${wr.toFixed(key === "acct" ? 2 : 1)}%` : "-"}
                  </div>
                  <div className="whitespace-nowrap" style={{ fontSize: `${m.subStatFs}px` }}>
                    <span className="text-[var(--text-muted)]">{formatCompactBattles(battles)}</span>
                    <span className="text-[var(--text-muted)] opacity-60"> · </span>
                    <span className="font-semibold" style={{ color: prColor(pr) }}>
                      {pr ? pr : "-"}
                    </span>
                  </div>
                </>
              );
            }

            return (
              <div
                key={key}
                className="text-center leading-[1.18] shrink-0 tnum whitespace-nowrap"
                style={{ width: `${width}px`, fontSize: `${m.statFs}px` }}
                title={cellTitle}
              >
                {content}
              </div>
            );
          };

          const acctCell = statCell(
            "acct",
            p.account_wr,
            p.account_battles,
            p.account_pr,
            `${zh ? "账号" : "Account"} · ${zh ? "场次" : "Battles"} ${p.account_battles ?? "-"} · PR ${p.account_pr ?? "-"}`
          );
          const shipCell = statCell(
            "ship",
            p.ship_wr,
            p.ship_battles,
            p.ship_pr,
            `${zh ? "单船" : "Ship"} · ${zh ? "场次" : "Battles"} ${p.ship_battles ?? "-"} · PR ${p.ship_pr ?? "-"}`
          );

          const dmgCell = (
            <div
              className="text-center font-bold shrink-0 tnum whitespace-nowrap"
              style={{ width: `${m.dmgW}px`, fontSize: `${m.statFs}px` }}
              title={
                st === "ready"
                  ? `${zh ? "单船场均伤害" : "Ship avg damage"}: ${p.ship_avg_damage?.toLocaleString() ?? "-"}`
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
          const hl = rowHighlight(p);

          return (
            <div
              key={`${p.team}-${p.nickname}-${idx}`}
              onClick={() => setSelectedPlayerKey({ team: p.team, nickname: p.nickname })}
              style={{ ...hl.style, gap: `${m.gapPx}px` }}
              className={`row-hover min-h-0 h-full overflow-hidden flex items-center pl-2.5 pr-1.5 cursor-pointer ${p.hidden_profile ? "opacity-80" : ""}`}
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
    const title =
      side === "friendly" ? (zh ? "友方玩家 / 战舰" : "Ally Player / Ship") : zh ? "敌方玩家 / 战舰" : "Enemy Player / Ship";
    const cells = [
      <div key="acct" style={{ width: `${m.acctW}px` }} className="text-center shrink-0 whitespace-nowrap" title={zh ? "胜率 / 场次 · PR" : "WR / battles · PR"}>
        {zh ? "账号" : "Acct"}
      </div>,
      <div key="ship" style={{ width: `${m.shipW}px` }} className="text-center shrink-0 whitespace-nowrap" title={zh ? "胜率 / 场次 · PR" : "WR / battles · PR"}>
        {zh ? "单船" : "Ship"}
      </div>,
      <div key="dmg" style={{ width: `${m.dmgW}px` }} className="text-center shrink-0 whitespace-nowrap">
        {zh ? "场均" : "Avg DMG"}
      </div>,
      <div key="pred" style={{ width: `${m.badgeW}px` }} className="text-center shrink-0 whitespace-nowrap text-[var(--text-primary)]">
        {zh ? "成分" : "Pred"}
      </div>,
    ];
    const name = (
      <div key="name" className={`min-w-0 flex-1 flex items-center gap-1.5 ${mirrored ? "justify-end" : ""}`}>
        <span className="w-1.5 h-1.5 rounded-full shrink-0" style={{ background: `var(--${side})` }} />
        <span style={{ color: `var(--${side})` }} className="font-bold truncate whitespace-nowrap">
          {title}
        </span>
        <span className="text-[var(--text-muted)] tnum shrink-0 whitespace-nowrap">
          ({side === "friendly" ? friendlyRows.length : enemyRows.length})
        </span>
      </div>
    );
    return (
      <div
        className="shrink-0 flex items-center pl-2.5 pr-1.5 py-1.5 bg-[var(--bg-subtle)] border-b border-[var(--border-color)] font-semibold text-[var(--text-muted)]"
        style={{
          boxShadow: `inset 0 2px 0 var(--${side})`,
          gap: `${m.gapPx}px`,
          fontSize: `${m.headerFs}px`,
        }}
      >
        {mirrored ? [...cells].reverse().concat(name) : [name, ...cells]}
      </div>
    );
  }

  const fs = match?.summary.friendly;
  const es = match?.summary.enemy;
  const diff = match?.summary.rating_diff ?? 0;
  // Map rating diff (-3..+3) onto the edge meter; centre = even.
  const meterPct = Math.max(4, Math.min(96, 50 + (diff / 3) * 46));
  const pathOk = pathStatus.valid && watcherActive;

  return (
    <div ref={captureRef} className="flex flex-col h-full gap-2.5 p-3 overflow-hidden bg-[var(--bg-app)]">
      {/* Toolbar: path / watcher status (always clickable, even mid-match) + realm. Doubles as a window drag zone. */}
      <div data-tauri-drag-region className="chrome-safe-r flex items-center gap-2 min-h-[30px] -mt-0.5">
        <div data-tauri-drag-region className="flex items-center gap-2 min-w-0">
          <RadarIcon className="w-4 h-4 text-[var(--accent-text)] shrink-0" />
          <h1 data-tauri-drag-region className="text-[15px] font-bold tracking-tight shrink-0">
            {zh ? "实时雷达" : "Live Radar"}
          </h1>
        </div>
        <button
          type="button"
          onClick={onPickWowsFolder}
          disabled={pathBusy}
          className="pill min-w-0 max-w-[460px]"
          style={{
            color: pathOk ? "var(--success)" : "var(--warning)",
            borderColor: `color-mix(in srgb, ${pathOk ? "var(--success)" : "var(--warning)"} 35%, transparent)`,
            background: `color-mix(in srgb, ${pathOk ? "var(--success)" : "var(--warning)"} 8%, transparent)`,
          }}
          title={
            (pathStatus.path ? `${pathStatus.path}\n` : "") +
            (zh ? "点击选择 / 更换游戏目录" : "Click to choose / change the game folder")
          }
          aria-label={zh ? "选择游戏目录" : "Choose game folder"}
        >
          {pathBusy ? (
            <Loader2 className="w-3 h-3 animate-spin shrink-0" />
          ) : (
            <span className="relative flex w-1.5 h-1.5 shrink-0">
              {pathOk && <span className="absolute inset-0 rounded-full bg-[var(--success)] opacity-60 animate-ping" />}
              <span className="relative w-1.5 h-1.5 rounded-full" style={{ background: "currentColor" }} />
            </span>
          )}
          <span className="shrink-0">
            {pathOk
              ? zh
                ? "游戏路径已设置 · 监听中"
                : "Game path ready · watching"
              : pathStatus.valid
                ? zh
                  ? "游戏路径已设置 · 监听未启动"
                  : "Game path set · watcher idle"
                : zh
                  ? "未检测到游戏路径"
                  : "Game path not set"}
          </span>
          {pathStatus.valid && pathStatus.path && (
            <span className="font-mono font-normal text-[10.5px] opacity-75 truncate">{pathStatus.path}</span>
          )}
          <FolderOpen className="w-3 h-3 shrink-0 opacity-80" />
        </button>
        <div data-tauri-drag-region className="flex-1 self-stretch" />
        <select
          value={realm}
          onChange={(e) => onChangeRealm(e.target.value as Realm)}
          className="field py-1 font-semibold shrink-0"
          title="NA / EU / ASIA (CN & RU unsupported)"
          aria-label={zh ? "服务器" : "Realm"}
        >
          <option value="na">NA (美服)</option>
          <option value="eu">EU (欧服)</option>
          <option value="asia">ASIA (亚服)</option>
        </select>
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

      {/* Top Team Summary Strip matching 海猴雷达 */}
      <div className="card shrink-0 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_clamp(260px,26%,360px)] items-stretch overflow-hidden">
        {(["friendly", "enemy"] as const).map((side) => {
          const s = side === "friendly" ? fs : es;
          return (
            <div
              key={side}
              className="flex items-center justify-between gap-2 xl:gap-3 px-3 xl:px-4 py-1.5 xl:py-2 border-r border-[var(--border-color)] min-w-0"
              style={{ background: `linear-gradient(90deg, var(--${side}-soft), transparent 55%)` }}
            >
              <div className="min-w-0">
                <div className="text-sm font-extrabold" style={{ color: `var(--${side})` }}>
                  {side === "friendly" ? (zh ? "友方" : "Friendly") : zh ? "敌方" : "Enemy"}
                </div>
                <div className="text-[11px] text-[var(--text-muted)] tnum whitespace-nowrap">
                  {s
                    ? `${zh ? "可见" : "Obs"} ${s.observed_count} · ${zh ? "隐藏" : "Hid"} ${s.hidden_count}`
                    : side === "friendly"
                      ? zh
                        ? "等待进入对局..."
                        : "Waiting for match..."
                      : "-"}
                </div>
              </div>
              <div className="flex items-center gap-2.5 xl:gap-3.5 shrink-0">
                <TeamStat label={zh ? "账号" : "Acct WR"} value={s ? `${s.avg_account_wr.toFixed(2)}%` : "-"} />
                <TeamStat label={zh ? "加权" : "Weighted"} value={s ? `${s.avg_weighted_wr.toFixed(2)}%` : "-"} />
                <TeamStat label={zh ? "场次" : "Battles"} value={s ? s.avg_battles.toFixed(0) : "-"} />
                <div className="text-center pl-2.5 xl:pl-3 border-l border-[var(--border-color)]">
                  <div className="text-[10px] text-[var(--text-muted)] whitespace-nowrap">{zh ? "成分均分" : "Pred 0-10"}</div>
                  <div className="text-lg font-black tnum leading-tight" style={{ color: `var(--${side})` }}>
                    {s?.avg_predicted_rating?.toFixed(2) ?? "-"}
                  </div>
                </div>
              </div>
            </div>
          );
        })}

        <div className="flex items-center justify-between gap-3 px-3 xl:px-4 py-1.5 xl:py-2 min-w-0">
          <div className="min-w-0 flex-1">
            {match ? (
              <>
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-xs font-bold truncate" style={{ color: edgeMeta.color }}>
                    {zh ? edgeMeta.zh : edgeMeta.en}
                  </span>
                  <span className="text-xs font-bold tnum shrink-0" style={{ color: edgeMeta.color }}>
                    {diff >= 0 ? "+" : ""}
                    {diff.toFixed(2)}
                  </span>
                </div>
                <div
                  className="relative mt-1.5 h-1.5 rounded-full"
                  style={{ background: "linear-gradient(90deg, var(--enemy), var(--border-color) 50%, var(--friendly))" }}
                >
                  <span
                    className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full border-2 border-[var(--bg-surface)] shadow transition-[left] duration-500"
                    style={{ left: `${meterPct}%`, background: edgeMeta.color }}
                  />
                </div>
                <div className="mt-1 text-[10.5px] text-[var(--text-muted)] truncate">
                  {match.map_display_name || match.map_name} · {match.match_group}
                </div>
              </>
            ) : (
              <div className="text-xs text-[var(--text-muted)] leading-relaxed">
                <div className="font-semibold text-[var(--text-secondary)]">{zh ? "等待对局" : "No active match"}</div>
                {zh ? "进入战斗后自动显示双方实力对比" : "Team edge appears once a battle loads"}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Main Split Workspace: Friendly Table | Enemy Table | Right Analytics Panel (dynamic scaling, zero scrolling) */}
      <div className="flex-1 min-h-0 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_clamp(260px,26%,360px)] gap-2.5 overflow-hidden">
        {/* Friendly Roster */}
        <div className="card flex flex-col min-h-0 overflow-hidden">
          {renderTableHeader("friendly", false)}
          <div ref={rosterBodyRef} className="flex-1 min-h-0 overflow-hidden">
            {friendlyRows.length > 0 ? (
              renderTeamTable(friendlyRows, false)
            ) : (
              <div className="empty-state h-full">
                <div className="empty-state-icon relative overflow-hidden">
                  <div
                    className="absolute inset-0 radar-sweep"
                    style={{ background: "conic-gradient(from 0deg, transparent 0 75%, var(--accent-soft) 100%)" }}
                  />
                  <RadarIcon className="w-5 h-5 relative" />
                </div>
                <div className="font-semibold text-[var(--text-secondary)]">{zh ? "等待战斗开始" : "Waiting for battle"}</div>
                <div className="max-w-[260px] leading-relaxed">
                  {zh
                    ? "进入战斗加载界面后将自动监听 tempArenaInfo.json，或点击右下角「录像」加载历史录像。"
                    : "Enter a battle to auto-detect tempArenaInfo.json, or click Replay in the bottom-right corner."}
                </div>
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
                <div className="empty-state-icon" style={{ background: "var(--enemy-soft)", color: "var(--enemy)" }}>
                  <Users className="w-5 h-5" />
                </div>
                <div>{zh ? "暂无敌方阵容数据" : "No enemy roster loaded"}</div>
              </div>
            )}
          </div>
        </div>

        {/* Right Analytics Sidebar matching 海猴雷达 */}
        <div className="flex flex-col gap-2 min-h-0 overflow-y-auto pr-0.5">
          <div className="card shrink-0 grid grid-cols-2 gap-x-2 gap-y-1.5 p-2 text-xs">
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
                label: zh ? "排序方式" : "Sort",
                value: sortMode,
                set: (v: string) => setSortMode(v as RadarSortMode),
                opts: [
                  ["class_tier_wr", zh ? "舰种/等级/胜率↓" : "Class/Tier/WR↓"],
                  ["class_tier_rating", zh ? "舰种/等级/评分↓" : "Class/Tier/Rating↓"],
                  ["rating_desc", zh ? "预测评分↓" : "Pred Rating↓"],
                  ["wr_desc", zh ? "加权胜率↓" : "Weighted WR↓"],
                ],
              },
              {
                label: zh ? "玩家名称" : "Names",
                value: hideNames ? "hide" : "show",
                set: (v: string) => setHideNames(v === "hide"),
                opts: [
                  ["show", zh ? "显示" : "Show"],
                  ["hide", zh ? "隐藏（直播模式）" : "Hide (Streamer)"],
                ],
              },
              {
                label: zh ? "统计图指标" : "Chart",
                value: chartMetric,
                set: (v: string) => setChartMetric(v as "wr" | "rating"),
                opts: [
                  ["wr", zh ? "折线图: 胜率↑" : "Line: Win Rate↑"],
                  ["rating", zh ? "折线图: 预测评分↑" : "Line: Pred Rating↑"],
                ],
              },
            ].map((ctl) => (
              <label key={ctl.label} className="block min-w-0">
                <span className="block text-[10px] font-semibold text-[var(--text-muted)] mb-0.5 truncate">{ctl.label}</span>
                <select value={ctl.value} onChange={(e) => ctl.set(e.target.value)} className="field w-full py-1 px-2">
                  {ctl.opts.map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>

          {/* Chart 1: Sorted Team Line Chart */}
          <div className="card p-2.5 flex-[3] min-h-[100px] flex flex-col overflow-hidden">
            <div className="shrink-0 flex items-center justify-between gap-2 mb-1">
              <div className="text-[11px] font-semibold text-[var(--text-secondary)] truncate">
                {chartMetric === "wr"
                  ? zh
                    ? "双方加权胜率排序对比（仅可见玩家）"
                    : "Sorted Weighted WR (Observed Only)"
                  : zh
                    ? "双方 0-10 预测评分排序对比（仅可见玩家）"
                    : "Sorted 0-10 Predicted Rating (Observed)"}
              </div>
              <div className="flex items-center gap-2 text-[10px] text-[var(--text-muted)] shrink-0">
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-0.5 rounded" style={{ background: tokens.friendly }} />
                  {zh ? "友方" : "Ally"}
                </span>
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-0.5 rounded" style={{ background: tokens.enemy }} />
                  {zh ? "敌方" : "Enemy"}
                </span>
              </div>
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
                    strokeWidth={2.2}
                    dot={{ r: 2.6, fill: tokens.friendly, strokeWidth: 0 }}
                    activeDot={{ r: 4 }}
                    isAnimationActive={false}
                  />
                  <Line
                    type="monotone"
                    dataKey="enemy"
                    name={zh ? "敌方" : "Enemy"}
                    stroke={tokens.enemy}
                    strokeWidth={2.2}
                    dot={{ r: 2.6, fill: tokens.enemy, strokeWidth: 0 }}
                    activeDot={{ r: 4 }}
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Chart 2: Smooth KDE Density Distribution */}
          <div className="card p-2.5 flex-[2] min-h-[78px] flex flex-col overflow-hidden">
            <div className="shrink-0 text-[11px] font-semibold text-[var(--text-secondary)] mb-1 truncate">
              {zh ? "双方实力核密度分布 (KDE)" : "Team Skill Density (KDE)"}
            </div>
            <div className="flex-1 min-h-0">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={kdeSeries} margin={{ top: 4, right: 8, left: 8, bottom: 0 }}>
                  <defs>
                    <linearGradient id="kde-friendly" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={tokens.friendly} stopOpacity={0.35} />
                      <stop offset="100%" stopColor={tokens.friendly} stopOpacity={0.02} />
                    </linearGradient>
                    <linearGradient id="kde-enemy" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor={tokens.enemy} stopOpacity={0.32} />
                      <stop offset="100%" stopColor={tokens.enemy} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <XAxis dataKey="x" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                  <YAxis hide />
                  <Tooltip {...tooltip} />
                  <Area
                    type="monotone"
                    dataKey="friendly"
                    name={zh ? "友方" : "Ally"}
                    stroke={tokens.friendly}
                    fill="url(#kde-friendly)"
                    strokeWidth={2}
                    isAnimationActive={false}
                  />
                  <Area
                    type="monotone"
                    dataKey="enemy"
                    name={zh ? "敌方" : "Enemy"}
                    stroke={tokens.enemy}
                    fill="url(#kde-enemy)"
                    strokeWidth={2}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Copyable Tactical Briefing Box */}
          <div className="card p-2.5 flex-[2] min-h-[86px] flex flex-col overflow-hidden">
            <div className="shrink-0 flex items-center justify-between mb-1">
              <span className="text-[11px] font-semibold text-[var(--text-secondary)] truncate">
                {zh ? "局内战情播报（可复制）" : "Tactical Callout (Chat-Ready)"}
              </span>
              <button
                onClick={handleCopyBriefing}
                disabled={!briefing}
                className="btn py-0.5 px-2 text-[11px] shrink-0"
                style={copied ? { color: "var(--success)", borderColor: "var(--success)" } : undefined}
              >
                <Copy className="w-3 h-3" />
                {copied ? (zh ? "已复制" : "Copied") : zh ? "复制" : "Copy"}
              </button>
            </div>
            <textarea
              readOnly
              value={briefing}
              placeholder={zh ? "加载对局后自动生成上等马/下等马/隐藏马播报..." : "Tactical summary appears when a match loads..."}
              className="field w-full flex-1 min-h-0 resize-none p-2 leading-relaxed"
            />
          </div>
        </div>
      </div>

      {/* Bottom row: activity log under the team tables, action dock under the side panel (same column grid). */}
      <div className="shrink-0 grid grid-cols-[minmax(0,1fr)_clamp(260px,26%,360px)] gap-2.5 items-stretch">
        <div className="card h-[84px] min-w-0 flex flex-col overflow-hidden text-[11px]">
          <div className="flex items-center gap-1.5 px-2.5 py-1 border-b border-[var(--border-color)] bg-[var(--bg-subtle)] text-[10.5px] font-semibold text-[var(--text-muted)]">
            <ScrollText className="w-3 h-3" />
            {zh ? "运行日志" : "Activity Log"}
            {busy && <RefreshCw className="w-3 h-3 animate-spin text-[var(--accent-text)] ml-auto" />}
          </div>
          <div className="flex-1 overflow-y-auto">
            {logs.length === 0 ? (
              <div className="px-2.5 py-1.5 text-[var(--text-muted)]">{zh ? "暂无日志" : "No activity yet"}</div>
            ) : (
              <table className="w-full">
                <tbody>
                  {logs.map((l, i) => (
                    <tr key={i} className={i === 0 ? "text-[var(--text-primary)]" : "text-[var(--text-secondary)]"}>
                      <td className="pl-2.5 pr-2 py-0.5 font-mono text-[10.5px] text-[var(--text-muted)] whitespace-nowrap align-top w-[1%]">
                        {l.time.slice(11)}
                      </td>
                      <td className="pr-2.5 py-0.5">{l.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="card h-[84px] p-2 flex flex-col gap-1.5">
          <div className="grid grid-cols-[repeat(3,minmax(0,1fr))_auto] gap-1.5 flex-1 min-h-0">
            <button onClick={onRefresh} disabled={busy} className="btn radar-action" title={zh ? "刷新对局数据" : "Refresh match data"}>
              <RefreshCw className={`w-3.5 h-3.5 shrink-0 ${busy ? "animate-spin" : ""}`} />
              <span className="truncate">{zh ? "刷新" : "Refresh"}</span>
            </button>
            <button onClick={onOpenReplay} className="btn radar-action" title={zh ? "打开历史录像" : "Open a replay file"}>
              <FolderOpen className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{zh ? "录像" : "Replay"}</span>
            </button>
            <button onClick={handleScreenshot} className="btn radar-action" title={zh ? "截图保存" : "Save PNG"}>
              <Camera className="w-3.5 h-3.5 shrink-0" />
              <span className="truncate">{zh ? "截图" : "Capture"}</span>
            </button>
            <button
              onClick={onOpenSettings}
              className="btn radar-action w-[30px] !px-0"
              title={zh ? "设置" : "Settings"}
              aria-label={zh ? "设置" : "Settings"}
            >
              <Settings className="w-3.5 h-3.5" />
            </button>
          </div>
          <button onClick={onOpenPostGame} className="btn btn-primary radar-action w-full flex-1 min-h-0">
            <Trophy className="w-3.5 h-3.5" />
            {zh ? "战后总结" : "Post-Game"}
          </button>
        </div>
      </div>

      {/* Player Rating Breakdown Drawer */}
      {selectedPlayer && (
        <div className="fixed inset-0 bg-black/40 backdrop-blur-[1px] flex justify-end z-50" onClick={() => setSelectedPlayerKey(null)}>
          <div
            className="drawer-in w-96 max-w-full bg-[var(--bg-card)] border-l border-[var(--border-color)] h-full overflow-y-auto shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="h-1" style={{ background: `var(--${selectedPlayer.team})` }} />
            <div className="p-5 space-y-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-[10.5px] font-bold uppercase tracking-wider" style={{ color: `var(--${selectedPlayer.team})` }}>
                    {selectedPlayer.team === "friendly" ? (zh ? "友方" : "Ally") : zh ? "敌方" : "Enemy"}
                  </div>
                  <div className="text-base font-bold truncate">
                    {selectedPlayer.clan_tag ? `[${selectedPlayer.clan_tag}] ` : ""}
                    {selectedPlayer.nickname}
                  </div>
                  <div className="text-xs text-[var(--text-muted)]">
                    {formatTier(selectedPlayer.ship_tier)} {shipDisplayName(selectedPlayer, lang)} · {selectedPlayer.ship_type}
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    <PlayerChips p={selectedPlayer} zh={zh} />
                  </div>
                </div>
                <div className="flex items-start gap-2">
                  <RatingBadgeCell p={selectedPlayer} zh={zh} />
                  <button
                    onClick={() => setSelectedPlayerKey(null)}
                    className="p-1 rounded-md hover:bg-[var(--bg-subtle)] cursor-pointer text-[var(--text-muted)]"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>
              <div className="card p-3 space-y-2 text-xs tnum">
                {(() => {
                  const selState = shipStatState(selectedPlayer);
                  const statusNote =
                    selState === "retrying"
                      ? zh
                        ? "重试中…"
                        : "Retrying…"
                      : selState === "unavailable"
                        ? zh
                          ? "WG API 暂时不可用"
                          : "WG API temporarily unavailable"
                        : null;
                  const shipRowValue =
                    statusNote ??
                    (selState === "loading"
                      ? "…"
                      : selState === "first_battle"
                        ? zh
                          ? "首次"
                          : "New"
                        : `${selectedPlayer.ship_battles ?? "-"} / ${selectedPlayer.ship_wr ?? "-"}% / ${selectedPlayer.ship_avg_damage?.toLocaleString() ?? "-"}`);
                  const acctPrValue =
                    selectedPlayer.account_pr ??
                    (selState === "retrying"
                      ? zh
                        ? "重试中…"
                        : "Retrying…"
                      : selState === "unavailable"
                        ? zh
                          ? "暂不可用"
                          : "Unavailable"
                        : selState === "loading"
                          ? "…"
                          : "-");
                  return [
                    [
                      zh ? "预测表现评分 (0-10)" : "Predicted Rating (0-10)",
                      <span key="r" className="font-bold" style={{ color: selectedPlayer.predicted_color }}>
                        {selectedPlayer.predicted_rating?.toFixed(2) ?? (statusNote ?? "N/A")}{" "}
                        <span className="text-[var(--text-muted)] font-normal">({selectedPlayer.predicted_confidence})</span>
                      </span>,
                    ],
                    [
                      zh ? "总场次 / 胜率 / PR" : "Account Battles / WR / PR",
                      `${selectedPlayer.account_battles ?? "-"} / ${selectedPlayer.account_wr ?? "-"}% / ${acctPrValue}`,
                    ],
                    [zh ? "加权胜率" : "Weighted WR", `${selectedPlayer.weighted_wr ?? "-"}%`],
                    [zh ? "单船场次 / 胜率 / 场均" : "Ship Battles / WR / Avg DMG", shipRowValue],
                  ];
                })().map(([k, v], i) => (
                  <div key={i} className="flex justify-between gap-3">
                    <span className="text-[var(--text-muted)]">{k}</span>
                    <span className="font-semibold text-right">{v}</span>
                  </div>
                ))}
              </div>
              {selectedPlayer.predicted_breakdown && Object.keys(selectedPlayer.predicted_breakdown).length > 0 && (
                <div className="card p-3 space-y-1.5 text-xs">
                  <div className="section-label">{zh ? "预测模型因子分解" : "Prediction Model Breakdown"}</div>
                  {Object.entries(selectedPlayer.predicted_breakdown).map(([k, v]) => (
                    <div key={k} className="flex justify-between font-mono text-[11px]">
                      <span className="text-[var(--text-muted)]">{k}</span>
                      <span>{String(v)}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
