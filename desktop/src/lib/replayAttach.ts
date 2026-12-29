import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiRequest,
  inspectReplayForMatch,
  isTauriRuntime,
  pickReplayFileDialog,
  scanReplayForMatch,
} from "./bridge";
import type {
  Lang,
  LiveMatch,
  MatchCoverage,
  MatchReplayScanState,
  MatchSummaryItem,
  ReplayMatchQuery,
  ReplayScanErrorCode,
  ReplayScanOutcome,
  ReplayUpgradeDiff,
  ScanReason,
  WowsPathStatus,
} from "../types";

export const AUTO_SCAN_REPLAY_STORAGE_KEY = "wows_postgame_auto_scan_replay";
const TERMINAL_MATCHES_STORAGE_KEY = "wows_replay_terminal_matches_v1";
const CONCLUDED_UNAVAILABLE_STORAGE_KEY = "wows_replay_concluded_unavailable_v1";

/** Progressive backoff schedule after battle end / summary generation (~30 min total horizon). */
export const AUTO_SCAN_BACKOFF_MS = [
  5_000,
  15_000,
  30_000,
  60_000,
  120_000,
  240_000,
  480_000,
  900_000,
] as const;

export const ACTIVE_BATTLE_WINDOW_SEC = 1500; // 25 min
export const WATCHER_MATCH_WINDOW_SEC = 2 * 3600; // 2 h
export const HISTORY_AUTO_SCAN_WINDOW_SEC = 24 * 3600; // 24 h
const MANUAL_CLICK_COOLDOWN_MS = 5_000;
/** Per-match cooldown after a completed regenerate, protecting the 20/h server replay upload quota. */
export const REGENERATE_COOLDOWN_MS = 60_000;

export type ReplayRegenFailureCode =
  | ReplayScanErrorCode
  | "replay_not_found"
  | "replay_pending"
  | "path_not_configured"
  | "replays_disabled"
  | "busy";

/** Status of an explicit "re-parse local replay" request (kept apart from the auto-scan state machine). */
export type ReplayRegenState =
  | { status: "running" }
  | { status: "updated"; at: number }
  | { status: "unchanged"; at: number }
  | { status: "failed"; at: number; code: ReplayRegenFailureCode };
const SELECT_SCAN_COOLDOWN_MS = 60_000;
const MAX_PARSE_RETRIES = 2;

export function loadAutoScanReplayPref(): boolean {
  try {
    const raw = window.localStorage.getItem(AUTO_SCAN_REPLAY_STORAGE_KEY);
    if (raw === null) return true; // default ON
    return raw !== "false" && raw !== "0";
  } catch {
    return true;
  }
}

export function saveAutoScanReplayPref(enabled: boolean): void {
  try {
    window.localStorage.setItem(AUTO_SCAN_REPLAY_STORAGE_KEY, enabled ? "true" : "false");
  } catch {
    /* storage unavailable */
  }
}

function loadTerminalMatches(): Set<string> {
  try {
    const raw = window.localStorage.getItem(TERMINAL_MATCHES_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((x): x is string => typeof x === "string").slice(-30));
  } catch {
    return new Set();
  }
}

function saveTerminalMatches(ids: Set<string>): void {
  try {
    if (ids.size === 0) {
      window.localStorage.removeItem(TERMINAL_MATCHES_STORAGE_KEY);
    } else {
      window.localStorage.setItem(TERMINAL_MATCHES_STORAGE_KEY, JSON.stringify([...ids].slice(-30)));
    }
  } catch {
    /* ignore */
  }
}

function loadConcludedUnavailableMatches(): Set<string> {
  try {
    const raw = window.localStorage.getItem(CONCLUDED_UNAVAILABLE_STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((x): x is string => typeof x === "string").slice(-50));
  } catch {
    return new Set();
  }
}

function saveConcludedUnavailableMatches(ids: Set<string>): void {
  try {
    if (ids.size === 0) {
      window.localStorage.removeItem(CONCLUDED_UNAVAILABLE_STORAGE_KEY);
    } else {
      window.localStorage.setItem(CONCLUDED_UNAVAILABLE_STORAGE_KEY, JSON.stringify([...ids].slice(-50)));
    }
  } catch {
    /* ignore */
  }
}

export function buildReplayQuery(match: LiveMatch): ReplayMatchQuery | null {
  if (!match || !Array.isArray(match.players) || match.players.length === 0) return null;
  const self = match.players.find((p) => p.is_self);
  if (!self || !self.nickname) return null;
  return {
    match_id: match.id,
    map_name: match.map_name || "",
    match_group: match.match_group || "",
    started_at: match.started_at,
    self_name: self.nickname,
    roster: match.players.map((p) => ({ name: p.nickname, ship_id: p.ship_id })),
  };
}

export function computeReplayUpgradeDiff(
  before: LiveMatch | null,
  after: LiveMatch,
  source: ReplayUpgradeDiff["source"]
): ReplayUpgradeDiff {
  const beforePlayers = before?.players || [];
  const beforeByKey = new Map(beforePlayers.map((p) => [`${p.team}:${p.nickname.toLowerCase()}:${p.ship_id}`, p]));

  let newlyExactCount = 0;
  let unlockedHiddenCount = 0;
  let undilutedCount = 0;
  let resolvedPendingCount = 0;

  for (const p of after.players || []) {
    if (p.is_bot) continue;
    const prev = beforeByKey.get(`${p.team}:${p.nickname.toLowerCase()}:${p.ship_id}`);
    if (p.post_status === "exact" && prev && prev.post_status !== "exact") {
      newlyExactCount += 1;
      if (prev.post_status === "hidden" || prev.hidden_profile) {
        unlockedHiddenCount += 1;
      } else if (prev.post_status === "diluted") {
        undilutedCount += 1;
      } else if (prev.post_status === "pending" || prev.post_status === "unresolved") {
        resolvedPendingCount += 1;
      }
    }
  }

  const selfAfter = (after.players || []).find((p) => p.is_self);
  return {
    newlyExactCount,
    unlockedHiddenCount,
    undilutedCount,
    resolvedPendingCount,
    unlockedUnsupportedMode: Boolean(before?.coverage?.unsupported_mode && !after.coverage?.unsupported_mode),
    hasSelfCredits: selfAfter?.earned_credits != null,
    source,
    upgradedAt: Date.now(),
  };
}

function hasOwnReplayEarnings(match: LiveMatch): boolean {
  const selfP = (match.players || []).find((p) => p.is_self);
  return Boolean(selfP && (selfP.earned_credits != null || selfP.earned_xp != null));
}

function shouldClearLocalUnavailableOnReplay(match: LiveMatch): boolean {
  if (match.coverage?.result_source !== "replay") return false;
  if (match.coverage.local_replay_unavailable) return false;
  if (match.coverage.replay_source === "squad_shared" && !hasOwnReplayEarnings(match)) {
    return false;
  }
  return true;
}

function mergeConcludedCoverage(
  curCov: MatchCoverage | undefined,
  nextCov: MatchCoverage
): MatchCoverage {
  if (!curCov) return nextCov;
  if (nextCov.result_source === "replay") {
    if (
      nextCov.local_replay_unavailable === undefined &&
      curCov.local_replay_unavailable &&
      nextCov.replay_source === "squad_shared"
    ) {
      return {
        ...nextCov,
        local_replay_unavailable: true,
        local_replay_unavailable_reason: curCov.local_replay_unavailable_reason,
        local_replay_file_name: curCov.local_replay_file_name,
      };
    }
    return nextCov;
  }
  const keepUnavailable =
    curCov.local_replay_unavailable && nextCov.local_replay_unavailable === undefined;
  const isUnavailable = Boolean(nextCov.local_replay_unavailable || keepUnavailable);
  if (!isUnavailable) return nextCov;
  return {
    ...nextCov,
    ...(keepUnavailable
      ? {
          local_replay_unavailable: true,
          local_replay_unavailable_reason: curCov.local_replay_unavailable_reason,
          local_replay_file_name: curCov.local_replay_file_name,
        }
      : {}),
    pending_teammate_replays:
      nextCov.pending_teammate_replays !== undefined
        ? nextCov.pending_teammate_replays
        : curCov.pending_teammate_replays,
    pending_teammate_count:
      nextCov.pending_teammate_count !== undefined
        ? nextCov.pending_teammate_count
        : curCov.pending_teammate_count,
    teammate_wait_until:
      nextCov.teammate_wait_until !== undefined
        ? nextCov.teammate_wait_until
        : curCov.teammate_wait_until,
  };
}

/** Anti-downgrade merge: never let a stale WG-only response overwrite a replay-backed match of the same ID. */
export function mergeMatchPreferReplay(cur: LiveMatch | null, next: LiveMatch): LiveMatch {
  if (!cur || cur.id !== next.id) return next;
  const curHasReplay = cur.coverage?.result_source === "replay";
  const nextHasReplay = next.coverage?.result_source === "replay";
  if (curHasReplay && !nextHasReplay) {
    return cur;
  }
  const mergedCov = mergeConcludedCoverage(cur.coverage, next.coverage);
  // Only the match detail carries sinkings; a live update without them must not drop the curve.
  // "None" from before the replay arrived says nothing about the replay: leave it open to be asked again.
  const sinkings = next.sinkings !== undefined ? next.sinkings : nextHasReplay && !curHasReplay ? undefined : cur.sinkings;
  if (mergedCov === next.coverage && sinkings === next.sinkings) return next;
  return { ...next, coverage: mergedCov, sinkings };
}

/** Self player's displayable 0–10 rating for the history rail (null unless exact/diluted). */
export function selfRatingSummary(
  match: LiveMatch
): Pick<MatchSummaryItem, "self_actual_rating" | "self_actual_color"> {
  const self = match.players?.find((p) => p.is_self);
  const rating = self?.actual_rating;
  if (
    !self ||
    (self.post_status !== "exact" && self.post_status !== "diluted") ||
    typeof rating !== "number" ||
    !Number.isFinite(rating)
  ) {
    return { self_actual_rating: null, self_actual_color: null };
  }
  return { self_actual_rating: rating, self_actual_color: self.actual_color ?? null };
}

/** Atomically project updated post-game fields into the left sidebar match history rail. */
export function projectMatchIntoHistory(
  history: MatchSummaryItem[],
  updated: LiveMatch
): MatchSummaryItem[] {
  let found = false;
  const next = history.map((item) => {
    if (item.id !== updated.id) return item;
    found = true;
    const keepReplay =
      item.coverage?.result_source === "replay" && updated.coverage?.result_source !== "replay";
    if (keepReplay) return item;
    return {
      ...item,
      ended_at: updated.ended_at,
      status: updated.status,
      outcome: updated.outcome,
      coverage: mergeConcludedCoverage(item.coverage, updated.coverage),
      summary: updated.summary,
      ...selfRatingSummary(updated),
    };
  });
  return found ? next : history;
}

export function mapScanReasonToErrorCode(reason: ScanReason): ReplayScanErrorCode {
  switch (reason) {
    case "roster_mismatch":
      return "roster_mismatch";
    case "self_mismatch":
      return "uploader_mismatch";
    case "map_mismatch":
      return "map_mismatch";
    case "mode_mismatch":
      return "mode_mismatch";
    case "time_mismatch":
      return "time_mismatch";
    case "ambiguous_candidates":
      return "ambiguous_candidates";
    default:
      return "corrupt_replay";
  }
}

export interface ServerRejectVerdict {
  code: ReplayScanErrorCode;
  retryAfterMs?: number;
  pauseAutoMs?: number;
  terminalForFile?: boolean;
  disableForSession?: boolean;
}

export function classifyServerReplayRejection(status: number, detail: string): ServerRejectVerdict {
  if (status === 404 && detail === "Not Found") {
    return { code: "unsupported_server", disableForSession: true };
  }
  if (status === 429) {
    return { code: "quota_exceeded", retryAfterMs: 10 * 60_000, pauseAutoMs: 10 * 60_000 };
  }
  if (status === 409) {
    if (detail === "replay_match_ambiguous") {
      return { code: "ambiguous_candidates", terminalForFile: true };
    }
    return { code: "arena_conflict", terminalForFile: true };
  }
  if (status === 422) {
    if (detail.includes("no_constants_available")) {
      return { code: "no_constants", retryAfterMs: 30 * 60_000 };
    }
    if (detail.includes("roster_mismatch")) {
      return { code: "roster_mismatch", terminalForFile: true };
    }
    if (detail.includes("uploader_mismatch") || detail.includes("uploader_not_in_roster")) {
      return { code: "uploader_mismatch", terminalForFile: true };
    }
    if (detail.includes("map_mismatch")) {
      return { code: "map_mismatch", terminalForFile: true };
    }
    if (detail.includes("mode_mismatch")) {
      return { code: "mode_mismatch", terminalForFile: true };
    }
    if (detail.includes("time_mismatch")) {
      return { code: "time_mismatch", terminalForFile: true };
    }
    if (
      detail.startsWith("replay_results_rejected:") &&
      !detail.includes("invalid_payload") &&
      !detail.includes("no_players")
    ) {
      // Server-side layout/field check rejection (e.g. damage_check_failed, invalid_number,
      // row_layout_mismatch, value_out_of_bounds): do not permanently mark terminal across restarts
      // so the client automatically recovers once constants or backend validation updates.
      return { code: "validation_rejected", retryAfterMs: 30 * 60_000 };
    }
    return { code: "corrupt_replay", terminalForFile: true };
  }
  return { code: "network_or_server", retryAfterMs: 60_000 };
}

interface TrackedMatch {
  match: LiveMatch;
  query: ReplayMatchQuery;
  attempts: number;
  parseErrors: number;
  lastScanAt: number;
  lastManualAt: number;
  inFlight: boolean;
  timerId: number | null;
  uploadedFingerprints: Set<string>;
  lastError?: { code: ReplayScanErrorCode; detail?: string };
}

export interface UseReplayAttachOptions {
  pathStatus: WowsPathStatus;
  autoScanEnabled: boolean;
  lang: Lang;
  isAnotherBattleLive: (matchId: string) => boolean;
  onMatchUpgraded: (updated: LiveMatch) => void;
  pushLog: (message: string) => void;
}

export function useReplayAttach({
  pathStatus,
  autoScanEnabled,
  lang,
  isAnotherBattleLive,
  onMatchUpgraded,
  pushLog,
}: UseReplayAttachOptions) {
  const [scanStates, setScanStates] = useState<Record<string, MatchReplayScanState>>({});
  const [regenStates, setRegenStates] = useState<Record<string, ReplayRegenState>>({});
  const regenStatesRef = useRef<Record<string, ReplayRegenState>>({});
  const [concludedUnavailableIds, setConcludedUnavailableIds] = useState<Set<string>>(() =>
    loadConcludedUnavailableMatches()
  );

  const sessionGenRef = useRef<number>(1);
  const trackedRef = useRef<Map<string, TrackedMatch>>(new Map());
  const terminalMatchesRef = useRef<Set<string>>(loadTerminalMatches());
  const concludedUnavailableRef = useRef<Set<string>>(loadConcludedUnavailableMatches());
  const unavailableRetryTimersRef = useRef<Map<string, number>>(new Map());
  const autoPausedUntilRef = useRef<number>(0);
  const serverUnsupportedRef = useRef<boolean>(false);
  const unavailableUnsupportedRef = useRef<boolean>(false);

  const pathStatusRef = useRef(pathStatus);
  pathStatusRef.current = pathStatus;
  const autoScanRef = useRef(autoScanEnabled);
  autoScanRef.current = autoScanEnabled;
  const langRef = useRef(lang);
  langRef.current = lang;
  const isAnotherLiveRef = useRef(isAnotherBattleLive);
  isAnotherLiveRef.current = isAnotherBattleLive;
  const onMatchUpgradedRef = useRef(onMatchUpgraded);
  onMatchUpgradedRef.current = onMatchUpgraded;
  const pushLogRef = useRef(pushLog);
  pushLogRef.current = pushLog;

  const setMatchState = useCallback((matchId: string, next: MatchReplayScanState, expectedGen?: number) => {
    if (expectedGen !== undefined && expectedGen !== sessionGenRef.current) return;
    setScanStates((prev) => ({ ...prev, [matchId]: next }));
  }, []);

  const clearTimer = useCallback((entry: TrackedMatch) => {
    if (entry.timerId !== null) {
      window.clearTimeout(entry.timerId);
      entry.timerId = null;
    }
  }, []);

  const scheduleEntryTimer = useCallback(
    (entry: TrackedMatch, delayMs: number, expectedGen: number, fn: () => void) => {
      clearTimer(entry);
      if (expectedGen !== sessionGenRef.current) return;
      entry.timerId = window.setTimeout(() => {
        entry.timerId = null;
        if (expectedGen !== sessionGenRef.current) return;
        fn();
      }, delayMs);
    },
    [clearTimer]
  );

  const ensureTracked = useCallback((match: LiveMatch): TrackedMatch | null => {
    const query = buildReplayQuery(match);
    if (!query) return null;
    const existing = trackedRef.current.get(match.id);
    if (existing) {
      existing.match = mergeMatchPreferReplay(existing.match, match);
      existing.query = query;
      return existing;
    }
    const created: TrackedMatch = {
      match,
      query,
      attempts: 0,
      parseErrors: 0,
      lastScanAt: 0,
      lastManualAt: 0,
      inFlight: false,
      timerId: null,
      uploadedFingerprints: new Set(),
    };
    trackedRef.current.set(match.id, created);
    return created;
  }, []);

  const markTerminal = useCallback((matchId: string) => {
    terminalMatchesRef.current.add(matchId);
    saveTerminalMatches(terminalMatchesRef.current);
  }, []);

  const markConcludedUnavailable = useCallback((matchId: string) => {
    if (!concludedUnavailableRef.current.has(matchId)) {
      concludedUnavailableRef.current.add(matchId);
      saveConcludedUnavailableMatches(concludedUnavailableRef.current);
      setConcludedUnavailableIds(new Set(concludedUnavailableRef.current));
    }
  }, []);

  const clearUnavailableRetryTimer = useCallback((matchId: string) => {
    const tid = unavailableRetryTimersRef.current.get(matchId);
    if (tid !== undefined) {
      window.clearTimeout(tid);
      unavailableRetryTimersRef.current.delete(matchId);
    }
  }, []);

  const clearConcludedUnavailable = useCallback(
    (matchId: string) => {
      clearUnavailableRetryTimer(matchId);
      if (concludedUnavailableRef.current.has(matchId)) {
        concludedUnavailableRef.current.delete(matchId);
        saveConcludedUnavailableMatches(concludedUnavailableRef.current);
        setConcludedUnavailableIds(new Set(concludedUnavailableRef.current));
      }
    },
    [clearUnavailableRetryTimer]
  );

  const syncReplayUnavailableToServer = useCallback(
    async (
      entry: TrackedMatch,
      fileName: string | null,
      filePath: string | null,
      gen: number,
      retryAttempt = 0
    ) => {
      const matchId = entry.match.id;
      if (gen !== sessionGenRef.current) return;
      if (unavailableUnsupportedRef.current || serverUnsupportedRef.current) return;
      if (shouldClearLocalUnavailableOnReplay(entry.match)) return;

      const scheduleQuietRetry = () => {
        const retryDelays = [15_000, 60_000];
        if (retryAttempt >= retryDelays.length || gen !== sessionGenRef.current) return;
        clearUnavailableRetryTimer(matchId);
        const tid = window.setTimeout(() => {
          unavailableRetryTimersRef.current.delete(matchId);
          if (gen !== sessionGenRef.current) return;
          void syncReplayUnavailableToServer(entry, fileName, filePath, gen, retryAttempt + 1);
        }, retryDelays[retryAttempt]);
        unavailableRetryTimersRef.current.set(matchId, tid);
      };

      try {
        const res = await apiRequest<{ match?: LiveMatch; detail?: string }>(
          "POST",
          `/api/v1/radar/matches/${matchId}/replay-unavailable`,
          {
            reason: "replay_incomplete_no_results",
            ...(fileName ? { file_name: fileName } : {}),
          }
        );
        if (gen !== sessionGenRef.current) return;
        if (res.status === 404 && res.body?.detail === "Not Found") {
          unavailableUnsupportedRef.current = true;
          clearUnavailableRetryTimer(matchId);
          return;
        }
        if (res.status === 429 || res.status >= 500) {
          scheduleQuietRetry();
          return;
        }
        clearUnavailableRetryTimer(matchId);
        if (res.ok && res.body?.match) {
          const merged = mergeMatchPreferReplay(entry.match, res.body.match);
          entry.match = merged;
          onMatchUpgradedRef.current(merged);
          if (merged.coverage?.result_source === "replay") {
            if (shouldClearLocalUnavailableOnReplay(merged)) {
              clearConcludedUnavailable(matchId);
            }
            return;
          }
          const waitingTeammates = merged.coverage?.pending_teammate_replays || [];
          const waitingCount =
            merged.coverage?.pending_teammate_count ?? waitingTeammates.length;
          const waitUntil = merged.coverage?.teammate_wait_until ?? null;
          setMatchState(
            matchId,
            {
              phase: "incomplete-replay",
              fileName,
              filePath,
              awaitingBattleEnd: false,
              stillWriting: false,
              waitingTeammates,
              waitingCount,
              waitUntil,
            },
            gen
          );
        }
      } catch {
        scheduleQuietRetry();
      }
    },
    [clearConcludedUnavailable, clearUnavailableRetryTimer, setMatchState]
  );

  const concludeLocalIncompleteReplay = useCallback(
    (
      entry: TrackedMatch,
      fileName: string | null,
      filePath: string | null,
      gen: number,
      notifyLog = false
    ) => {
      const matchId = entry.match.id;
      clearTimer(entry);
      markTerminal(matchId);
      markConcludedUnavailable(matchId);

      if (notifyLog) {
        const zh = langRef.current === "zh";
        pushLogRef.current(
          zh
            ? `ℹ️ 本机回放${fileName ? ` (${fileName})` : ""}缺少战后结算块，已结束本机扫描。`
            : `ℹ️ Local replay${fileName ? ` (${fileName})` : ""} has no post-battle block; local scan concluded.`
        );
      }

      if (entry.match.coverage?.result_source !== "replay") {
        // Optimistically show concluded state immediately while syncing with the server.
        const waitingTeammates = entry.match.coverage?.pending_teammate_replays || [];
        const waitingCount =
          entry.match.coverage?.pending_teammate_count ?? waitingTeammates.length;
        const waitUntil = entry.match.coverage?.teammate_wait_until ?? null;
        setMatchState(
          matchId,
          {
            phase: "incomplete-replay",
            fileName,
            filePath,
            awaitingBattleEnd: false,
            stillWriting: false,
            waitingTeammates,
            waitingCount,
            waitUntil,
          },
          gen
        );
      }

      // Sync to the server without holding entry.inFlight so manual file picks are never blocked.
      void syncReplayUnavailableToServer(entry, fileName, filePath, gen, 0);
    },
    [clearTimer, markConcludedUnavailable, markTerminal, setMatchState, syncReplayUnavailableToServer]
  );

  const uploadFoundOutcome = useCallback(
    async (
      entry: TrackedMatch,
      found: Extract<ReplayScanOutcome, { status: "found" }>,
      source: "auto_scan" | "manual" | "file_picker" | "watcher",
      gen: number
    ): Promise<{ ok: boolean; retryAfterMs?: number; terminal?: boolean }> => {
      if (gen !== sessionGenRef.current) return { ok: false, terminal: true };
      const zh = langRef.current === "zh";
      if (serverUnsupportedRef.current) {
        setMatchState(entry.match.id, { phase: "error", code: "unsupported_server" }, gen);
        return { ok: false, terminal: true };
      }
      if (source !== "manual" && source !== "file_picker" && Date.now() < autoPausedUntilRef.current) {
        const remainingMs = Math.max(10_000, autoPausedUntilRef.current - Date.now());
        setMatchState(entry.match.id, { phase: "error", code: "quota_exceeded" }, gen);
        return { ok: false, retryAfterMs: remainingMs };
      }
      if (
        source !== "manual" &&
        source !== "file_picker" &&
        entry.uploadedFingerprints.has(found.fingerprint)
      ) {
        setMatchState(
          entry.match.id,
          entry.lastError ? { phase: "error", ...entry.lastError } : { phase: "idle" },
          gen
        );
        return { ok: false, terminal: true };
      }

      setMatchState(
        entry.match.id,
        {
          phase: "found-and-uploading",
          fileName: found.file_name,
          source,
        },
        gen
      );

      const apiSource = source === "file_picker" ? "manual" : source;
      let res;
      try {
        res = await apiRequest<{ match: LiveMatch; attachment?: { state?: string } }>(
          "POST",
          `/api/v1/radar/matches/${entry.match.id}/replay-results`,
          {
            client_version: found.client_version,
            results_json: found.results_json,
            arena_unique_id: found.arena_unique_id,
            source: apiSource,
            replay_header: found.replay_header,
          }
        );
      } catch (e: any) {
        if (gen !== sessionGenRef.current) return { ok: false, terminal: true };
        const msg = String(e?.message ?? e);
        entry.lastError = { code: "network_or_server", detail: msg };
        setMatchState(entry.match.id, { phase: "error", code: "network_or_server", detail: msg }, gen);
        return { ok: false, retryAfterMs: 60_000 };
      }

      if (gen !== sessionGenRef.current) return { ok: false, terminal: true };

      if (res.ok && res.body?.match) {
        const before = entry.match;
        const updated = res.body.match;
        const alreadyApplied = res.body.attachment?.state === "already_applied";
        entry.match = updated;
        entry.lastError = undefined;
        entry.uploadedFingerprints.add(found.fingerprint);
        clearConcludedUnavailable(entry.match.id);
        clearTimer(entry);
        onMatchUpgradedRef.current(updated);
        if (alreadyApplied) {
          setMatchState(entry.match.id, { phase: "idle" }, gen);
          pushLogRef.current(
            zh
              ? `ℹ️ 本局回放结算已是最新 (${found.file_name})。`
              : `ℹ️ Replay results were already attached (${found.file_name}).`
          );
        } else {
          const diff = computeReplayUpgradeDiff(before, updated, source);
          setMatchState(entry.match.id, { phase: "upgraded", diff, dismissed: false }, gen);
          pushLogRef.current(
            zh
              ? `✅ 已通过本地回放补全精确战后数据 (${found.file_name})。`
              : `✅ Post-game summary upgraded from local replay (${found.file_name}).`
          );
        }
        return { ok: true };
      }

      const rawDetail = (res.body as any)?.detail;
      const detail =
        typeof rawDetail === "string" && rawDetail.trim()
          ? rawDetail
          : `HTTP ${res.status}`;
      const verdict = classifyServerReplayRejection(res.status, detail);
      if (verdict.disableForSession) {
        serverUnsupportedRef.current = true;
      }
      if (verdict.pauseAutoMs) {
        autoPausedUntilRef.current = Date.now() + verdict.pauseAutoMs;
      }
      if (verdict.terminalForFile) {
        entry.uploadedFingerprints.add(found.fingerprint);
        markTerminal(entry.match.id);
      }
      entry.lastError = { code: verdict.code, detail };
      setMatchState(entry.match.id, { phase: "error", code: verdict.code, detail }, gen);
      pushLogRef.current(
        `⚠️ ${zh ? "录像结算未采用" : "Replay results rejected"} (${found.file_name}): ${detail}`
      );
      return {
        ok: false,
        retryAfterMs: verdict.retryAfterMs,
        terminal: verdict.terminalForFile || verdict.disableForSession,
      };
    },
    [clearTimer, markTerminal, setMatchState]
  );

  const runScanForEntry = useCallback(
    async (
      entry: TrackedMatch,
      mode: "auto" | "manual",
      allowBackoff: boolean
    ): Promise<void> => {
      const gen = sessionGenRef.current;
      if (entry.inFlight) return;
      const matchId = entry.match.id;
      const selfPlayer = entry.match.players.find((p) => p.is_self);
      const needsOwnEconomics =
        entry.match.coverage?.result_source === "replay" &&
        (selfPlayer?.earned_credits == null || selfPlayer?.earned_xp == null);
      if (entry.match.coverage?.result_source === "replay" && !(mode === "manual" && needsOwnEconomics)) {
        clearTimer(entry);
        return;
      }

      if (!isTauriRuntime()) {
        if (mode === "manual") {
          setMatchState(matchId, { phase: "path-not-configured", reason: "browser_runtime" }, gen);
        }
        return;
      }

      const ps = pathStatusRef.current;
      if (!ps.valid || !ps.path) {
        setMatchState(
          matchId,
          {
            phase: "path-not-configured",
            reason: ps.path ? "invalid_path" : "no_path",
          },
          gen
        );
        return;
      }

      if (mode === "auto" && isAnotherLiveRef.current(matchId)) {
        if (!autoScanRef.current || !allowBackoff) return;
        const delayMs = 30_000;
        setMatchState(
          matchId,
          {
            phase: "auto-scanning",
            attempt: Math.max(1, entry.attempts),
            maxAttempts: AUTO_SCAN_BACKOFF_MS.length,
            nextRetryAt: Date.now() + delayMs,
          },
          gen
        );
        scheduleEntryTimer(entry, delayMs, gen, () => {
          void runScanForEntry(entry, "auto", allowBackoff);
        });
        return;
      }

      entry.inFlight = true;
      entry.lastScanAt = Date.now();
      clearTimer(entry);

      const attemptNum = mode === "auto" ? entry.attempts + 1 : entry.attempts;
      if (mode === "manual") {
        setMatchState(matchId, { phase: "manual-scanning" }, gen);
      } else {
        setMatchState(
          matchId,
          {
            phase: "auto-scanning",
            attempt: attemptNum,
            maxAttempts: allowBackoff ? AUTO_SCAN_BACKOFF_MS.length : 1,
            nextRetryAt: null,
          },
          gen
        );
      }

      let outcome: ReplayScanOutcome;
      try {
        outcome = await scanReplayForMatch(ps.path, entry.query);
      } catch (e: any) {
        entry.inFlight = false;
        if (gen !== sessionGenRef.current) return;
        const detail = String(e?.message ?? e);
        entry.lastError = { code: "corrupt_replay", detail };
        setMatchState(matchId, { phase: "error", code: "corrupt_replay", detail }, gen);
        return;
      }

      try {
        if (gen !== sessionGenRef.current) return;
        // Guard against a teammate's squad_shared replay arriving over WS while the local scan ran.
        if (mode === "auto" && entry.match.coverage?.result_source === "replay") {
          clearTimer(entry);
          return;
        }

        if (outcome.status === "found") {
          const uploadRes = await uploadFoundOutcome(
            entry,
            outcome,
            mode === "manual" ? "manual" : "auto_scan",
            gen
          );
          if (
            gen === sessionGenRef.current &&
            !uploadRes.ok &&
            mode === "auto" &&
            allowBackoff &&
            autoScanRef.current &&
            uploadRes.retryAfterMs &&
            !uploadRes.terminal
          ) {
            scheduleEntryTimer(entry, uploadRes.retryAfterMs, gen, () => {
              void runScanForEntry(entry, "auto", true);
            });
          }
          return;
        }

        const ageSec = Math.floor(Date.now() / 1000) - entry.match.started_at;
        if (outcome.status === "pending") {
          const awaitingBattleEnd = ageSec <= ACTIVE_BATTLE_WINDOW_SEC;
          setMatchState(
            matchId,
            {
              phase: "incomplete-replay",
              fileName: outcome.file_name,
              filePath: outcome.replay_path,
              awaitingBattleEnd,
              stillWriting: true,
            },
            gen
          );
          if (autoScanRef.current && (awaitingBattleEnd || entry.attempts < 2)) {
            const delayMs = Math.max(10_000, outcome.retry_after_ms || 15_000);
            if (!awaitingBattleEnd) entry.attempts += 1;
            scheduleEntryTimer(entry, delayMs, gen, () => {
              void runScanForEntry(entry, "auto", allowBackoff);
            });
          }
          return;
        }

        // outcome.status === "failed"
        if (outcome.reason === "replay_incomplete_no_results") {
          if (outcome.terminal) {
            concludeLocalIncompleteReplay(
              entry,
              outcome.file_name,
              outcome.replay_path,
              gen,
              mode === "manual"
            );
            return;
          }
          // Non-terminal incomplete match (e.g. wide-window rematch from hours earlier):
          // never conclude this match permanently; fall through to retry / not-found handling.
        }

        if (outcome.reason === "wows_path_missing") {
          setMatchState(matchId, { phase: "path-not-configured", reason: "invalid_path" }, gen);
          return;
        }

        if (outcome.reason === "unsupported_path") {
          markTerminal(matchId);
          setMatchState(matchId, { phase: "path-not-configured", reason: "invalid_path" }, gen);
          return;
        }

        if (outcome.reason === "replays_disabled" || outcome.reason === "replays_dir_missing") {
          if (outcome.terminal) markTerminal(matchId);
          setMatchState(
            matchId,
            {
              phase: "not-found",
              reason: outcome.reason,
              scannedFiles: outcome.diagnostics.files_seen,
            },
            gen
          );
          return;
        }

        if (outcome.reason === "ambiguous_candidates") {
          markTerminal(matchId);
          entry.lastError = { code: "ambiguous_candidates" };
          setMatchState(matchId, { phase: "error", code: "ambiguous_candidates" }, gen);
          return;
        }

        if (outcome.reason === "replay_parse_error") {
          entry.parseErrors += 1;
          if (mode === "auto" && allowBackoff && autoScanRef.current && entry.parseErrors <= MAX_PARSE_RETRIES) {
            scheduleEntryTimer(entry, 20_000, gen, () => {
              void runScanForEntry(entry, "auto", true);
            });
            return;
          }
          entry.lastError = { code: "corrupt_replay" };
          setMatchState(matchId, { phase: "error", code: "corrupt_replay" }, gen);
          return;
        }

        // replay_not_found
        if (mode === "auto" && allowBackoff && autoScanRef.current) {
          entry.attempts += 1;
          if (entry.attempts < AUTO_SCAN_BACKOFF_MS.length && ageSec <= 90 * 60) {
            const delayMs = AUTO_SCAN_BACKOFF_MS[entry.attempts];
            setMatchState(
              matchId,
              {
                phase: "auto-scanning",
                attempt: entry.attempts + 1,
                maxAttempts: AUTO_SCAN_BACKOFF_MS.length,
                nextRetryAt: Date.now() + delayMs,
              },
              gen
            );
            scheduleEntryTimer(entry, delayMs, gen, () => {
              void runScanForEntry(entry, "auto", true);
            });
            return;
          }
        }

        setMatchState(
          matchId,
          {
            phase: "not-found",
            reason: outcome.reason,
            scannedFiles: outcome.diagnostics.files_seen,
          },
          gen
        );
      } finally {
        entry.inFlight = false;
      }
    },
    [clearTimer, concludeLocalIncompleteReplay, markTerminal, scheduleEntryTimer, setMatchState, uploadFoundOutcome]
  );

  const registerMatch = useCallback(
    (match: LiveMatch) => {
      const entry = ensureTracked(match);
      if (match.coverage?.result_source === "replay") {
        if (shouldClearLocalUnavailableOnReplay(match)) {
          clearConcludedUnavailable(match.id);
        } else if (match.coverage.local_replay_unavailable) {
          markConcludedUnavailable(match.id);
        }
        if (entry) clearTimer(entry);
        return;
      }
      if (match.coverage?.local_replay_unavailable) {
        if (entry) clearTimer(entry);
        markTerminal(match.id);
        markConcludedUnavailable(match.id);
        const hasWaitUpdate =
          match.coverage.pending_teammate_replays !== undefined ||
          match.coverage.pending_teammate_count !== undefined ||
          match.coverage.teammate_wait_until !== undefined;
        if (hasWaitUpdate) {
          const waitingTeammates = match.coverage.pending_teammate_replays || [];
          const waitingCount =
            match.coverage.pending_teammate_count ?? waitingTeammates.length;
          const waitUntil = match.coverage.teammate_wait_until ?? null;
          setScanStates((prev) => {
            const cur = prev[match.id];
            if (cur && cur.phase === "incomplete-replay" && !cur.stillWriting && !cur.awaitingBattleEnd) {
              const sameList =
                (cur.waitingTeammates || []).length === waitingTeammates.length &&
                (cur.waitingTeammates || []).every((name, idx) => name === waitingTeammates[idx]) &&
                (cur.waitingCount ?? (cur.waitingTeammates || []).length) === waitingCount &&
                (cur.waitUntil ?? null) === waitUntil;
              if (sameList) return prev;
              return { ...prev, [match.id]: { ...cur, waitingTeammates, waitingCount, waitUntil } };
            }
            return prev;
          });
        }
      }
    },
    [clearConcludedUnavailable, clearTimer, ensureTracked, markConcludedUnavailable, markTerminal]
  );

  const applyTeammateReplayStatus = useCallback(
    (
      matchId: string,
      pendingNames: string[],
      pendingCount: number,
      waitUntil: number | null
    ) => {
      const entry = trackedRef.current.get(matchId);
      if (entry && entry.match.coverage?.result_source !== "replay") {
        entry.match = {
          ...entry.match,
          coverage: {
            ...entry.match.coverage,
            pending_teammate_replays: pendingNames,
            pending_teammate_count: pendingCount,
            teammate_wait_until: waitUntil,
          },
        };
      }
      setScanStates((prev) => {
        const cur = prev[matchId];
        if (!cur || cur.phase !== "incomplete-replay" || cur.stillWriting || cur.awaitingBattleEnd) {
          return prev;
        }
        return {
          ...prev,
          [matchId]: {
            ...cur,
            waitingTeammates: pendingNames,
            waitingCount: pendingCount,
            waitUntil,
          },
        };
      });
    },
    []
  );

  const notifyBattleEndedOrSummary = useCallback(
    (match: LiveMatch) => {
      const gen = sessionGenRef.current;
      const entry = ensureTracked(match);
      if (!entry) return;
      if (match.coverage?.result_source === "replay") {
        if (shouldClearLocalUnavailableOnReplay(match)) {
          clearConcludedUnavailable(match.id);
        }
        clearTimer(entry);
        return;
      }
      if (match.coverage?.local_replay_unavailable || concludedUnavailableRef.current.has(match.id)) {
        clearTimer(entry);
        markTerminal(match.id);
        return;
      }
      if (!autoScanRef.current || !isTauriRuntime()) return;
      if (terminalMatchesRef.current.has(match.id)) return;
      const ageSec = Math.floor(Date.now() / 1000) - match.started_at;
      if (ageSec > ACTIVE_BATTLE_WINDOW_SEC) return;
      if (entry.inFlight || entry.timerId !== null) return;

      const delayMs = AUTO_SCAN_BACKOFF_MS[0];
      setMatchState(
        match.id,
        {
          phase: "auto-scanning",
          attempt: 1,
          maxAttempts: AUTO_SCAN_BACKOFF_MS.length,
          nextRetryAt: Date.now() + delayMs,
        },
        gen
      );
      scheduleEntryTimer(entry, delayMs, gen, () => {
        void runScanForEntry(entry, "auto", true);
      });
    },
    [clearConcludedUnavailable, clearTimer, ensureTracked, markTerminal, runScanForEntry, scheduleEntryTimer, setMatchState]
  );

  const notifyMatchSelected = useCallback(
    (match: LiveMatch) => {
      const entry = ensureTracked(match);
      if (!entry) return;
      if (match.coverage?.result_source === "replay") return;
      if (match.coverage?.local_replay_unavailable || concludedUnavailableRef.current.has(match.id)) {
        clearTimer(entry);
        markTerminal(match.id);
        return;
      }
      if (!autoScanRef.current || !isTauriRuntime()) return;
      if (terminalMatchesRef.current.has(match.id)) return;
      if (entry.inFlight || entry.timerId !== null) return;

      const ageSec = Math.floor(Date.now() / 1000) - match.started_at;
      if (ageSec > HISTORY_AUTO_SCAN_WINDOW_SEC) return;
      if (Date.now() - entry.lastScanAt < SELECT_SCAN_COOLDOWN_MS) return;

      const allowBackoff = ageSec <= ACTIVE_BATTLE_WINDOW_SEC;
      void runScanForEntry(entry, "auto", allowBackoff);
    },
    [clearTimer, ensureTracked, markTerminal, runScanForEntry]
  );

  const notifySquadReplaySync = useCallback(
    (before: LiveMatch | null, after: LiveMatch) => {
      if (after.coverage?.result_source !== "replay") return;
      if (shouldClearLocalUnavailableOnReplay(after)) {
        clearConcludedUnavailable(after.id);
      } else if (after.coverage.local_replay_unavailable) {
        markConcludedUnavailable(after.id);
      }
      const entry = trackedRef.current.get(after.id);
      const alreadyUploadedLocally = Boolean(
        entry && (entry.uploadedFingerprints.size > 0 || entry.match.coverage?.result_source === "replay")
      );
      if (entry) {
        entry.match = mergeMatchPreferReplay(entry.match, after);
        clearTimer(entry);
      }
      if (alreadyUploadedLocally) return;
      if (before && before.coverage?.result_source !== "replay") {
        const diff = computeReplayUpgradeDiff(before, after, "squad_ws");
        setMatchState(after.id, { phase: "upgraded", diff, dismissed: false });
      }
    },
    [clearConcludedUnavailable, clearTimer, markConcludedUnavailable, setMatchState]
  );

  /** T1: Route watcher `wows://replay-created(path)` to the exact matching recent battle (not blind liveMatchIdRef). */
  const handleWatcherReplayCreated = useCallback(
    async (replayPath: string) => {
      const gen = sessionGenRef.current;
      if (!isTauriRuntime()) return;
      const nowSec = Math.floor(Date.now() / 1000);
      const candidates = [...trackedRef.current.values()]
        .filter(
          (e) =>
            e.match.coverage?.result_source !== "replay" &&
            !e.match.coverage?.local_replay_unavailable &&
            !concludedUnavailableRef.current.has(e.match.id) &&
            nowSec - e.match.started_at <= WATCHER_MATCH_WINDOW_SEC
        )
        .sort((a, b) => b.match.started_at - a.match.started_at);

      for (const entry of candidates) {
        if (gen !== sessionGenRef.current) return;
        if (entry.inFlight) continue;
        entry.inFlight = true;
        try {
          const outcome = await inspectReplayForMatch(replayPath, entry.query);
          if (gen !== sessionGenRef.current) return;
          if (outcome.status === "found") {
            const uploadRes = await uploadFoundOutcome(entry, outcome, "watcher", gen);
            if (
              gen === sessionGenRef.current &&
              !uploadRes.ok &&
              autoScanRef.current &&
              uploadRes.retryAfterMs &&
              !uploadRes.terminal
            ) {
              scheduleEntryTimer(entry, uploadRes.retryAfterMs, gen, () => {
                void runScanForEntry(entry, "auto", true);
              });
            }
            return;
          }
          if (outcome.status === "pending") {
            const ageSec = nowSec - entry.match.started_at;
            setMatchState(
              entry.match.id,
              {
                phase: "incomplete-replay",
                fileName: outcome.file_name,
                filePath: outcome.replay_path,
                awaitingBattleEnd: ageSec <= ACTIVE_BATTLE_WINDOW_SEC,
                stillWriting: true,
              },
              gen
            );
            if (autoScanRef.current && ageSec <= ACTIVE_BATTLE_WINDOW_SEC && entry.timerId === null) {
              const delayMs = Math.max(10_000, outcome.retry_after_ms || 15_000);
              scheduleEntryTimer(entry, delayMs, gen, () => {
                void runScanForEntry(entry, "auto", true);
              });
            }
            return;
          }
          if (outcome.status === "failed" && outcome.reason === "replay_incomplete_no_results") {
            if (outcome.terminal) {
              concludeLocalIncompleteReplay(entry, outcome.file_name, outcome.replay_path, gen);
              return;
            }
            // Non-terminal wide-window match (e.g. earlier rematch): keep scanning other candidates.
            continue;
          }
        } catch {
          /* continue checking other recent tracked matches */
        } finally {
          entry.inFlight = false;
        }
      }
    },
    [concludeLocalIncompleteReplay, runScanForEntry, scheduleEntryTimer, setMatchState, uploadFoundOutcome]
  );

  /** T4: On watcher startup, catch up the 3 most recent non-replay matches from the last 2 hours. */
  const runStartupCatchUp = useCallback(
    async (history: MatchSummaryItem[]) => {
      const gen = sessionGenRef.current;
      if (!autoScanRef.current || !isTauriRuntime()) return;
      const ps = pathStatusRef.current;
      if (!ps.valid || !ps.path) return;
      const nowSec = Math.floor(Date.now() / 1000);
      const targets = history
        .filter(
          (item) =>
            item.status !== "live" &&
            item.coverage?.result_source !== "replay" &&
            !item.coverage?.local_replay_unavailable &&
            !concludedUnavailableRef.current.has(item.id) &&
            nowSec - item.started_at <= WATCHER_MATCH_WINDOW_SEC &&
            !terminalMatchesRef.current.has(item.id)
        )
        .slice(0, 3);

      for (const item of targets) {
        if (gen !== sessionGenRef.current) return;
        try {
          const res = await apiRequest<{ match: LiveMatch }>("GET", `/api/v1/radar/matches/${item.id}`);
          if (gen !== sessionGenRef.current) return;
          if (!res.ok || !res.body?.match) continue;
          const entry = ensureTracked(res.body.match);
          if (!entry || entry.match.coverage?.result_source === "replay") continue;
          const allowBackoff = nowSec - entry.match.started_at <= ACTIVE_BATTLE_WINDOW_SEC;
          await runScanForEntry(entry, "auto", allowBackoff);
        } catch {
          /* best-effort startup catch-up */
        }
      }
    },
    [ensureTracked, runScanForEntry]
  );

  const triggerManualScan = useCallback(
    async (match: LiveMatch) => {
      const entry = ensureTracked(match);
      if (!entry) return;
      const now = Date.now();
      if (now - entry.lastManualAt < MANUAL_CLICK_COOLDOWN_MS) return;
      entry.lastManualAt = now;
      // Clear terminal flag, uploaded fingerprints & parse error counter on explicit manual user retry
      terminalMatchesRef.current.delete(match.id);
      saveTerminalMatches(terminalMatchesRef.current);
      entry.uploadedFingerprints.clear();
      entry.parseErrors = 0;
      await runScanForEntry(entry, "manual", false);
    },
    [ensureTracked, runScanForEntry]
  );

  const setRegenState = useCallback((matchId: string, next: ReplayRegenState) => {
    regenStatesRef.current = { ...regenStatesRef.current, [matchId]: next };
    setRegenStates(regenStatesRef.current);
  }, []);

  /**
   * Re-parse the local `.wowsreplay` of a match that already has replay results and re-upload it so the
   * server recomputes derived numbers (net credits, total XP, …) with its current logic.
   * Deliberately bypasses the auto-scan state machine: never marks terminal/concluded state, never
   * schedules retries, and never sets the "upgraded" phase.
   */
  const regenerateFromReplay = useCallback(
    async (match: LiveMatch) => {
      const gen = sessionGenRef.current;
      const zh = langRef.current === "zh";
      const cur = regenStatesRef.current[match.id];
      if (cur?.status === "running") return;
      if (
        (cur?.status === "updated" || cur?.status === "unchanged") &&
        Date.now() - cur.at < REGENERATE_COOLDOWN_MS
      ) {
        return;
      }
      const fail = (code: ReplayRegenFailureCode) => {
        if (gen !== sessionGenRef.current) return;
        setRegenState(match.id, { status: "failed", at: Date.now(), code });
      };
      if (!isTauriRuntime()) {
        fail("path_not_configured");
        return;
      }
      const entry = ensureTracked(match);
      if (!entry) {
        fail("replay_not_found");
        return;
      }
      if (entry.inFlight) {
        fail("busy");
        return;
      }
      const ps = pathStatusRef.current;
      if (!ps.valid || !ps.path) {
        fail("path_not_configured");
        return;
      }
      if (Date.now() < autoPausedUntilRef.current) {
        fail("quota_exceeded");
        return;
      }

      entry.inFlight = true;
      // Replay-backed entries never hold a pending auto-scan timer; clearing is defensive.
      clearTimer(entry);
      setRegenState(match.id, { status: "running" });
      try {
        let outcome: ReplayScanOutcome;
        try {
          outcome = await scanReplayForMatch(ps.path, entry.query);
        } catch {
          fail("corrupt_replay");
          return;
        }
        if (gen !== sessionGenRef.current) return;
        if (outcome.status === "pending") {
          fail("replay_pending");
          return;
        }
        if (outcome.status === "failed") {
          if (outcome.reason === "replay_parse_error") fail("corrupt_replay");
          else if (outcome.reason === "ambiguous_candidates") fail("ambiguous_candidates");
          else if (outcome.reason === "wows_path_missing" || outcome.reason === "unsupported_path")
            fail("path_not_configured");
          else if (outcome.reason === "replays_disabled") fail("replays_disabled");
          else if (
            outcome.reason === "replay_not_found" ||
            outcome.reason === "replays_dir_missing" ||
            outcome.reason === "replay_incomplete_no_results"
          )
            fail("replay_not_found");
          else fail(mapScanReasonToErrorCode(outcome.reason));
          return;
        }

        let res;
        try {
          res = await apiRequest<{ match: LiveMatch; attachment?: { state?: string } }>(
            "POST",
            `/api/v1/radar/matches/${entry.match.id}/replay-results`,
            {
              client_version: outcome.client_version,
              results_json: outcome.results_json,
              arena_unique_id: outcome.arena_unique_id,
              source: "manual",
              replay_header: outcome.replay_header,
            }
          );
        } catch {
          fail("network_or_server");
          return;
        }
        if (gen !== sessionGenRef.current) return;
        if (res.ok && res.body?.match) {
          const updated = res.body.match;
          const unchanged = res.body.attachment?.state === "already_applied";
          entry.match = updated;
          entry.uploadedFingerprints.add(outcome.fingerprint);
          onMatchUpgradedRef.current(updated);
          setRegenState(match.id, { status: unchanged ? "unchanged" : "updated", at: Date.now() });
          pushLogRef.current(
            unchanged
              ? zh
                ? `ℹ️ 已重新解析本地回放，结算数据无变化 (${outcome.file_name})。`
                : `ℹ️ Re-parsed local replay; results unchanged (${outcome.file_name}).`
              : zh
                ? `✅ 已从本地回放重新计算战后数据 (${outcome.file_name})。`
                : `✅ Post-game results recomputed from local replay (${outcome.file_name}).`
          );
          return;
        }
        const rawDetail = (res.body as any)?.detail;
        const detail = typeof rawDetail === "string" && rawDetail.trim() ? rawDetail : `HTTP ${res.status}`;
        const verdict = classifyServerReplayRejection(res.status, detail);
        if (verdict.pauseAutoMs) {
          autoPausedUntilRef.current = Date.now() + verdict.pauseAutoMs;
        }
        fail(verdict.code);
        pushLogRef.current(
          `⚠️ ${zh ? "重新解析回放失败" : "Replay re-parse rejected"} (${outcome.file_name}): ${detail}`
        );
      } finally {
        entry.inFlight = false;
      }
    },
    [clearTimer, ensureTracked, setRegenState]
  );

  /** Lossless explicit `.wowsreplay` attachment used by both Post-Game file picker and Live Radar Open Replay. */
  const attachExplicitReplayFile = useCallback(
    async (filePath: string, match: LiveMatch) => {
      const gen = sessionGenRef.current;
      const entry = ensureTracked(match);
      if (!entry) return;
      if (!isTauriRuntime()) {
        setMatchState(match.id, { phase: "path-not-configured", reason: "browser_runtime" }, gen);
        return;
      }
      if (entry.inFlight) return;
      entry.inFlight = true;
      clearTimer(entry);
      setMatchState(match.id, { phase: "manual-scanning" }, gen);
      try {
        const outcome = await inspectReplayForMatch(filePath, entry.query);
        if (gen !== sessionGenRef.current) return;
        if (outcome.status === "found") {
          await uploadFoundOutcome(entry, outcome, "file_picker", gen);
        } else if (outcome.status === "pending") {
          setMatchState(
            match.id,
            {
              phase: "incomplete-replay",
              fileName: outcome.file_name,
              filePath: outcome.replay_path,
              awaitingBattleEnd: true,
              stillWriting: true,
            },
            gen
          );
        } else if (outcome.reason === "replay_incomplete_no_results") {
          if (outcome.terminal) {
            concludeLocalIncompleteReplay(entry, outcome.file_name, outcome.replay_path, gen, true);
          } else {
            entry.lastError = { code: "time_mismatch", detail: outcome.reason };
            setMatchState(
              match.id,
              { phase: "error", code: "time_mismatch", detail: outcome.reason },
              gen
            );
          }
        } else {
          const code = mapScanReasonToErrorCode(outcome.reason);
          entry.lastError = { code, detail: outcome.reason };
          setMatchState(match.id, { phase: "error", code, detail: outcome.reason }, gen);
        }
      } catch (e: any) {
        if (gen !== sessionGenRef.current) return;
        const detail = String(e?.message ?? e);
        entry.lastError = { code: "corrupt_replay", detail };
        setMatchState(match.id, { phase: "error", code: "corrupt_replay", detail }, gen);
      } finally {
        entry.inFlight = false;
      }
    },
    [clearTimer, concludeLocalIncompleteReplay, ensureTracked, setMatchState, uploadFoundOutcome]
  );

  const pickReplayFileForMatch = useCallback(
    async (match: LiveMatch) => {
      if (!isTauriRuntime()) {
        setMatchState(match.id, { phase: "path-not-configured", reason: "browser_runtime" });
        return;
      }
      const fp = await pickReplayFileDialog();
      if (!fp) return;
      await attachExplicitReplayFile(fp, match);
    },
    [attachExplicitReplayFile, setMatchState]
  );

  const cancelAutoScan = useCallback(
    (matchId: string) => {
      const entry = trackedRef.current.get(matchId);
      if (entry) clearTimer(entry);
      setMatchState(matchId, { phase: "idle" });
    },
    [clearTimer, setMatchState]
  );

  const dismissUpgradeBanner = useCallback((matchId: string) => {
    setScanStates((prev) => {
      const cur = prev[matchId];
      if (!cur || cur.phase !== "upgraded") return prev;
      return { ...prev, [matchId]: { ...cur, dismissed: true } };
    });
  }, []);

  const resetAll = useCallback(() => {
    sessionGenRef.current += 1;
    regenStatesRef.current = {};
    setRegenStates({});
    for (const entry of trackedRef.current.values()) {
      clearTimer(entry);
    }
    for (const tid of unavailableRetryTimersRef.current.values()) {
      window.clearTimeout(tid);
    }
    unavailableRetryTimersRef.current.clear();
    trackedRef.current.clear();
    terminalMatchesRef.current.clear();
    saveTerminalMatches(terminalMatchesRef.current);
    // Keep concludedUnavailableRef in localStorage across sign-out/sign-in (match IDs are random UUID4s)
    // so older servers without /replay-unavailable don't regress to showing "Missing Replay" after re-login.
    autoPausedUntilRef.current = 0;
    serverUnsupportedRef.current = false;
    unavailableUnsupportedRef.current = false;
    setScanStates({});
  }, [clearTimer]);

  // Cancel pending auto-scan timers if user disables auto-scan in Settings
  useEffect(() => {
    if (!autoScanEnabled) {
      for (const [id, entry] of trackedRef.current.entries()) {
        if (entry.timerId !== null) {
          clearTimer(entry);
          setScanStates((prev) =>
            prev[id]?.phase === "auto-scanning" ? { ...prev, [id]: { phase: "idle" } } : prev
          );
        }
      }
    }
  }, [autoScanEnabled, clearTimer]);

  useEffect(() => {
    return () => {
      sessionGenRef.current += 1;
      for (const entry of trackedRef.current.values()) {
        if (entry.timerId !== null) window.clearTimeout(entry.timerId);
      }
      for (const tid of unavailableRetryTimersRef.current.values()) {
        window.clearTimeout(tid);
      }
      unavailableRetryTimersRef.current.clear();
    };
  }, []);

  return {
    scanStates,
    regenStates,
    regenerateFromReplay,
    concludedUnavailableIds,
    registerMatch,
    applyTeammateReplayStatus,
    notifyBattleEndedOrSummary,
    notifyMatchSelected,
    notifySquadReplaySync,
    handleWatcherReplayCreated,
    runStartupCatchUp,
    triggerManualScan,
    attachExplicitReplayFile,
    pickReplayFileForMatch,
    cancelAutoScan,
    dismissUpgradeBanner,
    resetAll,
  };
}
