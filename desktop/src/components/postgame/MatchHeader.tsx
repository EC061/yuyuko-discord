import React from "react";
import {
  AlertCircle,
  Clock,
  FileSearch,
  FileWarning,
  FolderOpen,
  Info,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { keptStar, modeLabel } from "../../lib/matchMode";
import { coverageExceptions } from "../../lib/postgameLayout";
import { formatTier, shipDisplayName } from "../../lib/radarMath";
import { formatDuration } from "../../lib/replayStats";
import type {
  Lang,
  LiveMatch,
  MatchCoverage,
  MatchReplayScanState,
  RadarPlayer,
  ReplayScanErrorCode,
} from "../../types";
import type { ReplayRegenFailureCode, ReplayRegenState } from "../../lib/replayAttach";

export function formatScanError(code: ReplayScanErrorCode, zh: boolean): string {
  switch (code) {
    case "roster_mismatch":
      return zh ? "所选回放与本局阵容不一致" : "Replay roster does not match this battle";
    case "uploader_mismatch":
      return zh ? "所选回放的录制账号与本局不匹配" : "Replay recorder does not match your account";
    case "map_mismatch":
      return zh ? "所选回放的地图与本局不一致" : "Replay map does not match this battle";
    case "mode_mismatch":
      return zh ? "所选回放的战斗模式与本局不一致" : "Replay mode does not match this battle";
    case "time_mismatch":
      return zh ? "所选回放的对局时间与本局相差过大" : "Replay timestamp does not match this battle";
    case "arena_conflict":
      return zh ? "该对局已绑定不同的权威回放对局号" : "Match is bound to a different replay arena ID";
    case "ambiguous_candidates":
      return zh ? "发现多场匹配回放，请手动选择文件" : "Multiple matching replays found; pick the file";
    case "no_constants":
      return zh ? "新版本回放字段表暂未同步，稍后自动重试" : "Replay layout constants not published yet; will retry";
    case "quota_exceeded":
      return zh ? "回放上传频率达到上限，请稍后再试" : "Replay upload rate limit reached; retry shortly";
    case "unsupported_server":
      return zh ? "服务端暂不支持回放补全" : "Server does not support replay attachment";
    case "validation_rejected":
      return zh ? "服务端回放字段校验未通过" : "Server replay validation failed";
    case "corrupt_replay":
      return zh ? "无法解析该回放文件" : "Failed to parse replay file";
    default:
      return zh ? "上传回放失败，请重试" : "Failed to upload replay; retry";
  }
}

export function formatRegenFailure(code: ReplayRegenFailureCode, zh: boolean): string {
  switch (code) {
    case "replay_not_found":
      return zh ? "未找到本地回放文件" : "Local replay file not found";
    case "replay_pending":
      return zh ? "回放仍在写入，请稍后再试" : "Replay still being written; try again shortly";
    case "path_not_configured":
      return zh ? "未设置游戏目录" : "Game folder not set";
    case "replays_disabled":
      return zh ? "游戏未开启回放录制" : "Replay recording is disabled in the game";
    case "busy":
      return zh ? "正在处理回放，请稍后再试" : "Replay is busy; try again shortly";
    default:
      return formatScanError(code, zh);
  }
}

export function getConcludedReplayState(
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

export function formatWaitingTeammateDetail(
  waitingNames: string[],
  waitingCount: number,
  zh: boolean
): string {
  const list = waitingNames.join(zh ? "、" : ", ");
  if (waitingNames.length > 0 && waitingCount > waitingNames.length) {
    return zh
      ? `等待队友回放（${list} 等 ${waitingCount} 人）`
      : `Waiting for ${waitingCount} ally replays (${list} + ${waitingCount - waitingNames.length})`;
  }
  if (waitingNames.length > 0) {
    return zh ? `等待队友回放（${list}）` : `Waiting for ally replay (${list})`;
  }
  return zh
    ? `等待 ${waitingCount} 位队友回放`
    : `Waiting for ${waitingCount === 1 ? "1 ally replay" : `${waitingCount} ally replays`}`;
}

export function outcomeMeta(outcome: string, status: string, zh: boolean) {
  if (outcome === "win") return { label: zh ? "胜利" : "Victory", short: zh ? "胜" : "W", color: "var(--success)" };
  if (outcome === "loss") return { label: zh ? "失败" : "Defeat", short: zh ? "负" : "L", color: "var(--danger)" };
  if (outcome === "draw") return { label: zh ? "平局" : "Draw", short: zh ? "平" : "D", color: "var(--text-secondary)" };
  if (status === "post_pending" || status === "live") {
    return { label: zh ? "等待结算" : "Pending", short: zh ? "待" : "…", color: "var(--text-secondary)" };
  }
  if (status === "partial") return { label: zh ? "部分结算" : "Partial", short: zh ? "部分" : "Part", color: "var(--warning)" };
  if (status === "completed") return { label: zh ? "已结算" : "Completed", short: zh ? "结" : "Done", color: "var(--text-secondary)" };
  return { label: status, short: status, color: "var(--text-secondary)" };
}

interface ReplayActionBarProps {
  match: LiveMatch;
  hasReplay: boolean;
  localReplayConcluded: boolean;
  waitingNames: string[];
  waitingCount: number;
  state: MatchReplayScanState;
  canPollApi: boolean;
  polling: boolean;
  zh: boolean;
  onTriggerPoll: (id: string) => void;
  onScanReplay?: (match: LiveMatch) => void;
  onPickReplayFile?: (match: LiveMatch) => void;
  onCancelAutoScan?: (matchId: string) => void;
  onOpenSettings?: () => void;
}

/**
 * Single canonical action bar inside the match header card.
 * Renders NOTHING when replay data is already attached (no redundant "replay attached" banner).
 */
function ReplayActionBar({
  match,
  hasReplay,
  localReplayConcluded,
  waitingNames,
  waitingCount,
  state,
  canPollApi,
  polling,
  zh,
  onTriggerPoll,
  onScanReplay,
  onPickReplayFile,
  onCancelAutoScan,
  onOpenSettings,
}: ReplayActionBarProps) {
  if (hasReplay) return null;

  const isActiveScan =
    state.phase === "auto-scanning" ||
    state.phase === "manual-scanning" ||
    state.phase === "found-and-uploading";
  const resolvedWaitingCount = Math.max(waitingCount, waitingNames.length);
  const isConcludedLocalIncomplete = !isActiveScan && state.phase !== "error" && localReplayConcluded;

  if (isConcludedLocalIncomplete) {
    if (resolvedWaitingCount === 0) return null;
    return (
      <div
        data-testid="replay-enrichment-bar"
        className="px-4 py-2 border-t border-[var(--border-color)] flex flex-wrap items-center justify-between gap-2 text-[12px] min-w-0"
      >
        <div className="flex items-center gap-2 min-w-0 flex-1 text-[var(--text-secondary)]">
          <Clock className="w-3.5 h-3.5 shrink-0 text-[var(--accent)]" />
          <span className="min-w-0 break-words">
            {formatWaitingTeammateDetail(waitingNames, resolvedWaitingCount, zh)}
          </span>
        </div>
        {onPickReplayFile && (
          <button
            type="button"
            onClick={() => onPickReplayFile(match)}
            className="btn !py-1 !px-2.5 !text-[11px] shrink-0"
          >
            <FolderOpen className="w-3.5 h-3.5" />
            {zh ? "选择文件…" : "Pick File…"}
          </button>
        )}
      </div>
    );
  }

  if (match.status === "live") return null;

  const pollButton = canPollApi ? (
    <button
      type="button"
      onClick={() => onTriggerPoll(match.id)}
      disabled={polling}
      className="btn !py-1 !px-2.5 !text-[11px]"
      title={zh ? "刷新云端差值" : "Refresh WG API diff"}
    >
      <RefreshCw className={`w-3 h-3 ${polling ? "animate-spin" : ""}`} />
      {zh ? "云端" : "API"}
    </button>
  ) : null;

  return (
    <div
      data-testid="replay-enrichment-bar"
      className="px-4 py-2 border-t border-[var(--border-color)] flex flex-wrap items-center justify-between gap-2 text-[12px] min-w-0"
    >
      <div className="flex items-center gap-2 min-w-0 flex-1">
        {state.phase === "idle" && (
          <>
            <FileWarning className="w-3.5 h-3.5 shrink-0 text-[var(--warning)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {match.coverage.unsupported_mode
                ? zh
                  ? "该模式无云端差值，需导入回放"
                  : "Mode unsupported by WG API — attach replay"
                : zh
                  ? "无本局回放 · 承伤、勋章等不可用"
                  : "No replay attached — taken DMG & ribbons unavailable"}
            </span>
          </>
        )}

        {state.phase === "auto-scanning" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-[var(--accent)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)] num">
              {zh
                ? `正在查找回放 (${state.attempt}/${state.maxAttempts})`
                : `Scanning replays (${state.attempt}/${state.maxAttempts})`}
            </span>
          </>
        )}

        {state.phase === "manual-scanning" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-[var(--accent)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {zh ? "正在扫描回放目录…" : "Scanning replays folder…"}
            </span>
          </>
        )}

        {state.phase === "found-and-uploading" && (
          <>
            <Loader2 className="w-3.5 h-3.5 shrink-0 animate-spin text-[var(--success)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {zh ? `正在解析 ${state.fileName}…` : `Uploading ${state.fileName}…`}
            </span>
          </>
        )}

        {state.phase === "incomplete-replay" && (
          <>
            {state.awaitingBattleEnd ? (
              <Clock className="w-3.5 h-3.5 shrink-0 text-[var(--accent)]" />
            ) : (
              <Info className="w-3.5 h-3.5 shrink-0 text-[var(--warning)]" />
            )}
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {state.awaitingBattleEnd
                ? zh
                  ? "已找到回放，等待对局结束写盘…"
                  : "Replay found; waiting for battle end…"
                : zh
                  ? `回放${state.fileName ? `（${state.fileName}）` : ""}仍在写入，稍后可重试`
                  : `Replay${state.fileName ? ` (${state.fileName})` : ""} still writing; retry shortly`}
            </span>
          </>
        )}

        {state.phase === "not-found" && (
          <>
            <Info className="w-3.5 h-3.5 shrink-0 text-[var(--text-muted)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)] num">
              {state.reason === "replays_disabled"
                ? zh
                  ? "游戏未开启录像保存 (isReplayEnabled=false)"
                  : "Replays disabled in preferences.xml"
                : zh
                  ? `未找到匹配回放（已查 ${state.scannedFiles} 个文件）`
                  : `No matching replay (${state.scannedFiles} checked)`}
            </span>
          </>
        )}

        {state.phase === "path-not-configured" && (
          <>
            <FolderOpen className="w-3.5 h-3.5 shrink-0 text-[var(--warning)]" />
            <span className="min-w-0 break-words text-[var(--text-secondary)]">
              {state.reason === "browser_runtime"
                ? zh
                  ? "本地回放扫描需在桌面客户端运行"
                  : "Local replay scan requires desktop app"
                : zh
                  ? "未设置游戏目录"
                  : "WoWS folder not configured"}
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
              <AlertCircle className="w-3.5 h-3.5 shrink-0 text-[var(--danger)]" />
              <span
                className="min-w-0 break-words text-[var(--text-primary)] font-medium"
                title={safeValidationDetail || undefined}
              >
                {formatScanError(state.code, zh)}
                {safeValidationDetail && (
                  <span className="ml-1.5 font-mono text-[11px] text-[var(--text-muted)] break-all">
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
                className="btn !py-1 !px-2.5 !text-[11px]"
              >
                <FileSearch className="w-3 h-3" />
                {zh ? "立即重试" : "Retry"}
              </button>
            )}
            {onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn !py-1 !px-2.5 !text-[11px]"
              >
                <FolderOpen className="w-3 h-3" />
                {zh ? "选择文件…" : "Pick File…"}
              </button>
            )}
            {onCancelAutoScan && (
              <button
                type="button"
                onClick={() => onCancelAutoScan(match.id)}
                className="px-2 py-1 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
              >
                {zh ? "取消" : "Cancel"}
              </button>
            )}
          </>
        ) : state.phase === "manual-scanning" || state.phase === "found-and-uploading" ? (
          <button type="button" disabled className="btn !py-1 !px-2.5 !text-[11px]">
            <Loader2 className="w-3 h-3 animate-spin" />
            {state.phase === "manual-scanning"
              ? zh
                ? "扫描中…"
                : "Scanning…"
              : zh
                ? "解析中…"
                : "Uploading…"}
          </button>
        ) : state.phase === "path-not-configured" ? (
          <>
            {state.reason !== "browser_runtime" && onOpenSettings && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="btn btn-primary !py-1 !px-2.5 !text-[11px]"
              >
                {zh ? "设置" : "Settings"}
              </button>
            )}
            {state.reason !== "browser_runtime" && onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn !py-1 !px-2.5 !text-[11px]"
              >
                {zh ? "选择文件…" : "Pick File…"}
              </button>
            )}
            {pollButton}
          </>
        ) : (
          <>
            {onScanReplay && (
              <button
                type="button"
                onClick={() => onScanReplay(match)}
                className="btn btn-primary !py-1 !px-2.5 !text-[11px]"
              >
                <FileSearch className="w-3 h-3" />
                {state.phase === "idle"
                  ? zh
                    ? "扫描回放"
                    : "Scan Replay"
                  : state.phase === "incomplete-replay"
                    ? zh
                      ? "重新检查"
                      : "Recheck"
                    : zh
                      ? "重新扫描"
                      : "Rescan"}
              </button>
            )}
            {onPickReplayFile && (
              <button
                type="button"
                onClick={() => onPickReplayFile(match)}
                className="btn !py-1 !px-2.5 !text-[11px]"
              >
                <FolderOpen className="w-3 h-3" />
                {zh ? "选择文件…" : "Pick File…"}
              </button>
            )}
            {pollButton}
          </>
        )}
      </div>
    </div>
  );
}

export interface MatchHeaderProps {
  match: LiveMatch;
  selfPlayer: RadarPlayer | null;
  hasReplay: boolean;
  localReplayConcluded: boolean;
  waitingNames: string[];
  waitingCount: number;
  scanState: MatchReplayScanState;
  polling: boolean;
  lang: Lang;
  onTriggerPoll: (id: string) => void;
  onScanReplay?: (match: LiveMatch) => void;
  onPickReplayFile?: (match: LiveMatch) => void;
  onCancelAutoScan?: (matchId: string) => void;
  onOpenSettings?: () => void;
  /** Re-parse the local replay so the server recomputes credits/XP etc. Omit to hide the action. */
  onRegenerateFromReplay?: (match: LiveMatch) => void;
  regenState?: ReplayRegenState;
}

/**
 * Single-band Post-Game header:
 * - Outcome word in semantic color
 * - One concise meta line: ship · realm · mode · duration · single source token · non-zero exceptions only
 * - Team actual averages on the right
 * - Optional ReplayActionBar only when an action is needed
 */
export const MatchHeader: React.FC<MatchHeaderProps> = ({
  match,
  selfPlayer,
  hasReplay,
  localReplayConcluded,
  waitingNames,
  waitingCount,
  scanState,
  polling,
  lang,
  onTriggerPoll,
  onScanReplay,
  onPickReplayFile,
  onCancelAutoScan,
  onOpenSettings,
  onRegenerateFromReplay,
  regenState,
}) => {
  const zh = lang === "zh";
  const om = outcomeMeta(match.outcome, match.status, zh);
  const exceptions = match.coverage.unsupported_mode ? [] : coverageExceptions(match.coverage, zh);

  const starKept = keptStar(match, selfPlayer);

  const canPollApi =
    !hasReplay &&
    (match.status === "post_pending" ||
      (match.status === "partial" &&
        match.coverage.unresolved_count > 0 &&
        Date.now() / 1000 - match.started_at <= 86400));

  const showQuietImport =
    !hasReplay && localReplayConcluded && waitingCount === 0 && Boolean(onPickReplayFile);
  const missingOwnEarnings =
    Boolean(selfPlayer) && (selfPlayer!.earned_credits == null || selfPlayer!.earned_xp == null);
  const showRegenerate =
    hasReplay &&
    match.status !== "live" &&
    !localReplayConcluded &&
    Boolean(selfPlayer) &&
    Boolean(onRegenerateFromReplay);
  // Legacy narrow action, superseded by the regenerate button when that is wired.
  const showAttachOwnEarnings =
    !showRegenerate &&
    hasReplay &&
    !localReplayConcluded &&
    missingOwnEarnings &&
    Boolean(onScanReplay);
  const regenRunning = regenState?.status === "running";
  const regenLabel = missingOwnEarnings
    ? zh
      ? "补全个人银币/经验"
      : "Attach own credits/XP"
    : zh
      ? "重新解析"
      : "Re-parse";

  const replayTooltip = zh
    ? `单局实测 ${match.coverage.exact_count}/${match.coverage.total_humans} · 含裸经验、承伤、命中率、伤害构成与勋章`
    : `Replay exact ${match.coverage.exact_count}/${match.coverage.total_humans} · includes Base XP, taken DMG, accuracy, DMG split & ribbons`;

  const apiTooltip = zh
    ? `WG API 单局差值 ${match.coverage.exact_count}/${match.coverage.total_humans}`
    : `WG API diff ${match.coverage.exact_count}/${match.coverage.total_humans}`;

  return (
    <div className="card overflow-hidden animate-in min-w-0" data-testid="postgame-match-header">
      <div className="px-4 py-3 flex flex-wrap items-center justify-between gap-4 min-w-0">
        <div className="min-w-0 flex-1">
          <div className="text-[20px] font-bold tracking-tight leading-none" style={{ color: om.color }}>
            {om.label}
          </div>
          <div className="meta mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 num min-w-0">
            {selfPlayer ? (
              <span className="text-[var(--text-primary)] font-medium truncate">
                <span className="text-[var(--text-muted)] font-semibold">{formatTier(selfPlayer.ship_tier)}</span>{" "}
                {shipDisplayName(selfPlayer, lang)}
              </span>
            ) : (
              <span className="text-[var(--text-primary)] font-medium truncate">
                {match.map_display_name || match.map_name}
              </span>
            )}
            <span aria-hidden="true">·</span>
            <span>{match.realm.toUpperCase()}</span>
            <span aria-hidden="true">·</span>
            <span>{modeLabel(match.match_group, lang)}</span>
            {starKept && (
              <>
                <span aria-hidden="true">·</span>
                <span className="text-[var(--success)]" title={zh ? "输了但裸经验队内第一，不掉星" : "Lost, but first on the team by base XP keeps the star"}
                  data-testid="star-kept">
                  {zh ? "保星" : "Star kept"}
                </span>
              </>
            )}
            {match.coverage.battle_duration_sec != null && match.coverage.battle_duration_sec > 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span>{formatDuration(match.coverage.battle_duration_sec)}</span>
              </>
            )}
            {hasReplay ? (
              <>
                <span aria-hidden="true">·</span>
                <span
                  className="inline-flex items-center gap-1 text-[var(--text-secondary)]"
                  title={replayTooltip}
                  data-testid="match-source-indicator"
                >
                  <ShieldCheck className="w-3 h-3 text-[var(--text-muted)] shrink-0" />
                  {zh ? "录像" : "Replay"}
                </span>
              </>
            ) : !match.coverage.unsupported_mode && match.coverage.exact_count > 0 ? (
              <>
                <span aria-hidden="true">·</span>
                <span
                  className="text-[var(--text-secondary)]"
                  title={apiTooltip}
                  data-testid="match-source-indicator"
                >
                  API
                </span>
              </>
            ) : null}
            {exceptions.map((ex) => (
              <React.Fragment key={ex.key}>
                <span aria-hidden="true">·</span>
                <span className={ex.key === "diluted" ? "text-[var(--warning)]" : ""}>
                  {ex.n} {ex.label}
                </span>
              </React.Fragment>
            ))}
            {showQuietImport && (
              <>
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  onClick={() => onPickReplayFile!(match)}
                  className="text-[var(--text-muted)] hover:text-[var(--text-primary)] underline-offset-2 hover:underline cursor-pointer"
                >
                  {zh ? "导入回放…" : "Import Replay…"}
                </button>
              </>
            )}
            {showRegenerate && (
              <>
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  onClick={() => onRegenerateFromReplay!(match)}
                  disabled={regenRunning}
                  aria-busy={regenRunning}
                  data-testid="replay-regenerate-button"
                  title={
                    zh
                      ? "从本地回放重新解析，重新计算银币、经验等结算数据"
                      : "Re-parse the local replay and recompute credits, XP and other results"
                  }
                  className="inline-flex items-center gap-1 text-[var(--accent-text)] hover:underline cursor-pointer disabled:opacity-60 disabled:cursor-default disabled:no-underline"
                >
                  {regenRunning ? (
                    <Loader2 className="w-3 h-3 animate-spin shrink-0" aria-hidden="true" />
                  ) : (
                    <RefreshCw className="w-3 h-3 shrink-0" aria-hidden="true" />
                  )}
                  {regenRunning ? (zh ? "解析中…" : "Re-parsing…") : regenLabel}
                </button>
                <span
                  role="status"
                  data-testid="replay-regenerate-status"
                  className={
                    regenState?.status === "failed" ? "text-[var(--warning)]" : "text-[var(--text-muted)]"
                  }
                >
                  {!regenState || regenState.status === "running"
                    ? ""
                    : regenState.status === "updated"
                      ? zh
                        ? "已重新计算"
                        : "Recomputed"
                      : regenState.status === "unchanged"
                        ? zh
                          ? "已是最新"
                          : "Up to date"
                        : formatRegenFailure(regenState.code, zh)}
                </span>
                {regenState?.status === "failed" && regenState.code === "path_not_configured" && onOpenSettings && (
                  <button
                    type="button"
                    onClick={onOpenSettings}
                    className="text-[var(--accent-text)] hover:underline cursor-pointer"
                  >
                    {zh ? "去设置" : "Settings"}
                  </button>
                )}
              </>
            )}
            {showAttachOwnEarnings && (
              <>
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  onClick={() => onScanReplay!(match)}
                  className="text-[var(--accent-text)] hover:underline cursor-pointer"
                >
                  {zh ? "补全个人银币/经验" : "Attach own credits/XP"}
                </button>
              </>
            )}
          </div>
        </div>

        <div className="flex items-center gap-3.5 shrink-0 num">
          <div className="text-right">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "友方" : "Ally"}</div>
            <div className="text-[26px] font-bold leading-none mt-0.5" style={{ color: "var(--friendly)" }}>
              {match.summary.friendly.avg_actual_rating?.toFixed(2) ?? "-"}
            </div>
          </div>
          <span className="text-[11px] text-[var(--text-muted)] pt-3">vs</span>
          <div className="text-left">
            <div className="text-[11px] text-[var(--text-muted)]">{zh ? "敌方" : "Enemy"}</div>
            <div className="text-[26px] font-bold leading-none mt-0.5" style={{ color: "var(--enemy)" }}>
              {match.summary.enemy.avg_actual_rating?.toFixed(2) ?? "-"}
            </div>
          </div>
        </div>
      </div>

      <ReplayActionBar
        match={match}
        hasReplay={hasReplay}
        localReplayConcluded={localReplayConcluded}
        waitingNames={waitingNames}
        waitingCount={waitingCount}
        state={scanState}
        canPollApi={canPollApi}
        polling={polling}
        zh={zh}
        onTriggerPoll={onTriggerPoll}
        onScanReplay={onScanReplay}
        onPickReplayFile={onPickReplayFile}
        onCancelAutoScan={onCancelAutoScan}
        onOpenSettings={onOpenSettings}
      />
    </div>
  );
};
