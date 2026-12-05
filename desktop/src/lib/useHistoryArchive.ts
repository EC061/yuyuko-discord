/**
 * App-owned store for the post-game history rail's folded groups (past week / month / year / older).
 *
 * Lives in App (not PostGameView) so loaded pages and fold state survive tab switches, and so the same
 * live projections applied to the recent list (`matchHistory`) also reach archived rows.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MatchSummaryItem } from "../types";
import {
  computeHistoryBounds,
  historyCountBounds,
  historyGroupRange,
  msUntilNextLocalMidnight,
  type HistoryBounds,
  type HistoryGroupKey,
} from "./historyGroups";

export const HISTORY_PAGE_SIZE = 50;

export interface HistoryGroupState {
  items: MatchSummaryItem[];
  loading: boolean;
  loaded: boolean;
  hasMore: boolean;
  error: boolean;
}

export interface HistoryArchive {
  bounds: HistoryBounds;
  groups: Partial<Record<HistoryGroupKey, HistoryGroupState>>;
  open: ReadonlySet<HistoryGroupKey>;
  /** Server counts in `COUNT_ORDER`, or null until loaded. */
  counts: number[] | null;
  /** False when the server predates history ranges (counts endpoint missing): folded groups are hidden. */
  supported: boolean;
  toggle: (key: HistoryGroupKey) => void;
  reveal: (key: HistoryGroupKey) => void;
  /** Load the next page; `cursor` overrides the group's own oldest item (used by "today"). */
  loadMore: (key: HistoryGroupKey, cursor?: MatchSummaryItem | null) => void;
}

type Request = <T>(path: string) => Promise<{ ok: boolean; body: T; status?: number }>;

const EMPTY: HistoryGroupState = { items: [], loading: false, loaded: false, hasMore: true, error: false };

export function useHistoryArchive(opts: {
  enabled: boolean;
  request: Request;
  /** Changes whenever the recent list's newest match changes, to refresh counts. */
  headKey: string;
}): HistoryArchive & {
  apply: (fn: (items: MatchSummaryItem[]) => MatchSummaryItem[]) => void;
  reset: () => void;
} {
  const { enabled, request, headKey } = opts;
  const [bounds, setBounds] = useState<HistoryBounds>(() => computeHistoryBounds());
  const [groups, setGroups] = useState<Partial<Record<HistoryGroupKey, HistoryGroupState>>>({});
  const [open, setOpen] = useState<ReadonlySet<HistoryGroupKey>>(() => new Set());
  const [counts, setCounts] = useState<number[] | null>(null);
  const [supported, setSupported] = useState(true);
  // In-flight page loads keyed by `${epoch}:${group}` (state updates lag a render behind).
  const inflightRef = useRef(new Set<string>());
  // Bumped on reset / day rollover: responses from an older epoch are dropped.
  const epochRef = useRef(0);
  const groupsRef = useRef(groups);
  groupsRef.current = groups;
  const boundsRef = useRef(bounds);
  boundsRef.current = bounds;

  // Recompute boundaries at local midnight; loaded pages belong to the old boundaries, so drop them.
  useEffect(() => {
    const tid = window.setTimeout(() => {
      epochRef.current += 1;
      setGroups({});
      setCounts(null);
      setBounds(computeHistoryBounds());
    }, msUntilNextLocalMidnight());
    return () => window.clearTimeout(tid);
  }, [bounds]);

  const reset = useCallback(() => {
    epochRef.current += 1;
    setGroups({});
    setOpen(new Set());
    setCounts(null);
    setBounds(computeHistoryBounds());
  }, []);

  const apply = useCallback((fn: (items: MatchSummaryItem[]) => MatchSummaryItem[]) => {
    setGroups((prev) => {
      let changed = false;
      const next: Partial<Record<HistoryGroupKey, HistoryGroupState>> = {};
      for (const [k, g] of Object.entries(prev) as [HistoryGroupKey, HistoryGroupState][]) {
        const items = fn(g.items);
        if (items !== g.items) changed = true;
        next[k] = items === g.items ? g : { ...g, items };
      }
      return changed ? next : prev;
    });
  }, []);

  const loadMore = useCallback(
    (key: HistoryGroupKey, cursor?: MatchSummaryItem | null) => {
      if (!enabled) return;
      const cur = groupsRef.current[key] ?? EMPTY;
      const epoch = epochRef.current;
      const flightKey = `${epoch}:${key}`;
      if (cur.loading || inflightRef.current.has(flightKey)) return;
      inflightRef.current.add(flightKey);
      const range = historyGroupRange(key, boundsRef.current);
      const last = cursor === undefined ? cur.items[cur.items.length - 1] : cursor;
      const qs = new URLSearchParams({ limit: String(HISTORY_PAGE_SIZE) });
      if (range.since !== undefined) qs.set("since", String(range.since));
      if (range.until !== undefined) qs.set("until", String(range.until));
      if (last) {
        qs.set("before_started", String(last.started_at));
        qs.set("before_id", last.id);
      }
      setGroups((prev) => ({ ...prev, [key]: { ...(prev[key] ?? EMPTY), loading: true, error: false } }));
      void request<{ matches: MatchSummaryItem[] }>(`/api/v1/radar/matches?${qs.toString()}`)
        .then((res) => ({ ok: res.ok, page: res.ok ? res.body?.matches ?? [] : [] }))
        .catch(() => ({ ok: false, page: [] as MatchSummaryItem[] }))
        .then(({ ok, page }) => {
          inflightRef.current.delete(flightKey);
          if (epoch !== epochRef.current) return;
          setGroups((prev) => {
            const g = prev[key] ?? EMPTY;
            if (!ok) return { ...prev, [key]: { ...g, loading: false, error: true } };
            const seen = new Set(g.items.map((i) => i.id));
            return {
              ...prev,
              [key]: {
                items: [...g.items, ...page.filter((i) => !seen.has(i.id))],
                loading: false,
                loaded: true,
                hasMore: page.length >= HISTORY_PAGE_SIZE,
                error: false,
              },
            };
          });
        });
    },
    [enabled, request]
  );

  const toggle = useCallback((key: HistoryGroupKey) => {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const reveal = useCallback((key: HistoryGroupKey) => {
    setOpen((prev) => (prev.has(key) ? prev : new Set([...prev, key])));
  }, []);

  // Opening a folded group (or a rollover while open) loads its first page.
  useEffect(() => {
    if (!enabled) return;
    for (const key of open) {
      if (key === "today") continue;
      const g = groups[key];
      if (!g || (!g.loaded && !g.loading && !g.error)) loadMore(key);
    }
  }, [enabled, open, groups, loadMore]);

  useEffect(() => {
    if (!enabled) return;
    const epoch = epochRef.current;
    const qs = historyCountBounds(bounds).join(",");
    void request<{ counts: number[] }>(`/api/v1/radar/matches/counts?bounds=${qs}`)
      .then((res) => {
        if (epoch !== epochRef.current) return;
        const status = (res as { status?: number }).status;
        if (!res.ok && (status === 404 || status === 405)) {
          setSupported(false); // older server: range paging would just repeat the newest page
          return;
        }
        if (res.ok && Array.isArray(res.body?.counts)) {
          setSupported(true);
          setCounts(res.body.counts);
        }
      })
      .catch(() => {
        /* counts are decorative; headers fall back to loaded totals */
      });
  }, [enabled, bounds, headKey, request]);

  return useMemo(
    () => ({ bounds, groups, open, counts, supported, toggle, reveal, loadMore, apply, reset }),
    [bounds, groups, open, counts, supported, toggle, reveal, loadMore, apply, reset]
  );
}
