"""Admin console analytics: platform overview (and, later, players & rating calibration).

All functions are synchronous and read-only; routes run them off the event loop behind a small bounded
TTL cache. Windows are half-open `[since, until)` in epoch seconds; daily buckets are UTC days.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from wows_bot.db.history_codec import decode_history

WINDOWS: dict[str, int] = {
    "24h": 86_400, "7d": 7 * 86_400, "30d": 30 * 86_400, "90d": 90 * 86_400, "365d": 365 * 86_400,
}
# "all": unbounded lower edge, no previous-period comparison.
ALL_WINDOW = "all"
WINDOW_PATTERN = "^(24h|7d|30d|90d|365d|all)$"
DAY = 86_400
WEEK = 7 * DAY
MAX_SERIES_BUCKETS = 160
# Owner-scoped AI attribution: summaries are generated shortly after a battle, but may be regenerated
# later; battles that started up to this long before the window are considered.
AI_ATTRIBUTION_LOOKBACK = 7 * DAY
# Aggregates (KPIs, rating trend, AI attribution) walk the full requested history in keyset pages;
# this ceiling only guards against pathological accounts and is reported as `truncated`.
AGGREGATE_SCAN_CAP = 200_000
AGGREGATE_PAGE = 500


# ------------------------------------------------------------------ cache


class TTLCache:
    """Bounded LRU + TTL cache; concurrent misses share one computation task.

    Every caller awaits the shared task through `asyncio.shield`, so a cancelled caller never cancels
    the computation for the others; the task itself publishes the result and clears the in-flight slot.
    """

    def __init__(self, *, ttl_seconds: float = 60.0, max_entries: int = 64) -> None:
        self.ttl = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[Any, asyncio.Task[Any]] = {}

    def clear(self) -> None:
        self._data.clear()

    async def _run(self, key: Any, compute: Callable[[], Any]) -> Any:
        try:
            value = await asyncio.to_thread(compute)
            self._data[key] = (time.monotonic() + self.ttl, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
            return value
        finally:
            self._inflight.pop(key, None)

    async def get_or_compute(self, key: Any, compute: Callable[[], Any]) -> Any:
        hit = self._data.get(key)
        if hit is not None and hit[0] > time.monotonic():
            self._data.move_to_end(key)
            return hit[1]
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._run(key, compute))
            # Consume a failure even if every waiter was cancelled (no "never retrieved" warning).
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._inflight[key] = task
        return await asyncio.shield(task)


# ------------------------------------------------------------------ helpers


def _ratio(num: int | float, den: int | float) -> float | None:
    return round(float(num) / float(den), 4) if den else None


def _day(ts: int) -> int:
    return int(ts) - int(ts) % DAY


def bucket_seconds(span: int) -> int:
    """Daily buckets up to ~90 days, then whole weeks sized so the series stays <= MAX_SERIES_BUCKETS."""
    if span <= 92 * DAY:
        return DAY
    weeks = max(1, -(-span // (WEEK * MAX_SERIES_BUCKETS)))
    return WEEK * weeks


def _bucket(ts: int, width: int) -> int:
    return int(ts) - int(ts) % width


def owner_keys(acc: Any) -> list[str]:
    """Same owner keys the WG-auth endpoints use: primary binding owner plus legacy `app:<id>`."""
    keys = [acc.binding_owner_id]
    if acc.discord_user_id:
        keys.append(f"app:{acc.id}")
    return keys


def owner_scope(accounts_repo: Any, account_id: str | None) -> dict[str, Any] | None:
    """Resolve an app account into its ownership keys, or None when unfiltered.

    Raises KeyError when the account does not exist.
    """
    if not account_id:
        return None
    acc = accounts_repo.get_account_by_id(account_id)
    if acc is None:
        raise KeyError(account_id)
    rows = accounts_repo.db.query(
        "SELECT realm, account_id, nickname FROM user_bindings WHERE discord_user_id = ? ORDER BY is_default DESC",
        [acc.binding_owner_id],
    )
    return {
        "account_id": acc.id,
        "binding_owner_id": acc.binding_owner_id,
        "owner_keys": owner_keys(acc),
        "label": acc.display_name or acc.email or acc.discord_username or acc.id,
        "bindings": [
            {"realm": str(r["realm"]), "account_id": int(r["account_id"]), "nickname": str(r["nickname"])}
            for r in rows
        ],
    }


def _local_players(players_json: Any, has_shared: bool) -> list[dict[str, Any]]:
    """Per-owner player payloads; compacted rows keep identity (is_self, account_id, nickname, ship_id) locally."""
    decoded = decode_history(players_json)
    if has_shared:
        return [loc for _idx, loc in decoded if isinstance(loc, dict)]
    return [p for p in decoded if isinstance(p, dict)]


def _canonical_battle_key(realm: str, corr: str, coverage: dict[str, Any], players: list[dict[str, Any]]) -> str:
    """One key per match, mirroring `compute_battle_key` (arena key once a replay is attached)."""
    from wows_bot.services.replay_results import roster_key

    realm = (realm or "na").lower()
    raw = coverage.get("replay_arena_unique_id")
    try:
        arena = int(raw or 0)
    except (TypeError, ValueError):
        arena = 0
    if arena > 0:
        rk = roster_key(realm, [(str(p.get("nickname") or ""), int(p.get("ship_id") or 0)) for p in players])
        return f"arena:{realm}:{rk}:{arena}"
    return f"corr:{realm}:{corr}"


class _OwnerScan:
    """Iterate an owner's matches in `[since, until)`, newest first, in bounded keyset pages."""

    def __init__(self, db: Any, columns: str, account_id: str, since: int, until: int,
                 cap: int | None = None) -> None:
        self.db, self.columns, self.account_id = db, columns, account_id
        self.since, self.until = since, until
        self.cap = AGGREGATE_SCAN_CAP if cap is None else cap
        self.truncated = False

    def __iter__(self) -> Any:
        seen = 0
        cursor: tuple[int, str] | None = None
        while True:
            cur_sql, cur_args = "", []
            if cursor is not None:
                cur_sql = " AND (started_at, id) < (?, ?)"
                cur_args = [cursor[0], cursor[1]]
            rows = self.db.query(
                f"""SELECT {self.columns} FROM live_matches
                    WHERE owner_account_id = ? AND started_at >= ? AND started_at < ?{cur_sql}
                    ORDER BY started_at DESC, id DESC LIMIT ?""",
                [self.account_id, self.since, self.until, *cur_args, AGGREGATE_PAGE],
            )
            for r in rows:
                if seen >= self.cap:
                    self.truncated = True
                    return
                seen += 1
                yield r
            if len(rows) < AGGREGATE_PAGE:
                return
            cursor = (int(rows[-1]["started_at"]), str(rows[-1]["id"]))


def owner_ai_keys(db: Any, account_id: str, since: int, until: int) -> tuple[list[tuple[str, int]], bool]:
    """Deduplicated (battle_key, self account) pairs for the owner's matches started in [since, until).

    Returns `(pairs, truncated)`; scans the whole range in pages (up to AGGREGATE_SCAN_CAP matches).
    """
    scan = _OwnerScan(
        db,
        "id, realm, started_at, correlation_key, coverage_json, players_json, "
        "shared_players_key IS NOT NULL AS has_shared",
        account_id, since, until,
    )
    seen: set[tuple[str, int]] = set()
    out: list[tuple[str, int]] = []
    for r in scan:
        players = _local_players(r["players_json"], bool(r["has_shared"]))
        me = next((p for p in players if p.get("is_self")), None)
        if not me or not me.get("account_id"):
            continue
        cov = json.loads(r["coverage_json"] or "{}")
        pair = (_canonical_battle_key(str(r["realm"]), str(r["correlation_key"] or r["id"]), cov, players),
                int(me["account_id"]))
        if pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out, scan.truncated


def _ai_rows(
    db: Any, ai_scope: str, since: int, until: int, pairs: list[tuple[str, int]] | None
) -> list[dict[str, Any]]:
    """(day, status, generator_kind, count) for summaries updated in [since, until), optionally limited to pairs."""
    if pairs is None:
        return [
            dict(r)
            for r in db.query(
                """
                SELECT (updated_at - updated_at % 86400) AS day, status, generator_kind, COUNT(*) AS c
                FROM match_ai_summaries WHERE deployment_scope = ? AND updated_at >= ? AND updated_at < ?
                GROUP BY day, status, generator_kind
                """,
                [ai_scope, since, until],
            )
        ]
    out: list[dict[str, Any]] = []
    for start in range(0, len(pairs), 200):
        chunk = pairs[start : start + 200]
        values = ",".join("(?, ?)" for _ in chunk)
        args: list[Any] = [x for pair in chunk for x in pair]
        out.extend(
            dict(r)
            for r in db.query(
                f"""
                WITH k(bk, sub) AS (VALUES {values})
                SELECT (s.updated_at - s.updated_at % 86400) AS day, s.status, s.generator_kind, COUNT(*) AS c
                FROM k CROSS JOIN match_ai_summaries s
                WHERE s.deployment_scope = ? AND s.battle_key = k.bk AND s.subject_account_db_id = k.sub
                  AND s.updated_at >= ? AND s.updated_at < ?
                GROUP BY day, s.status, s.generator_kind
                """,
                [*args, ai_scope, since, until],
            )
        )
    return out


def _ai_bucket(row: dict[str, Any]) -> str | None:
    st, kind = str(row["status"]), row["generator_kind"]
    if st == "ready" and kind == "llm":
        return "ready"
    if st == "failed_cooldown":
        return "failed"
    if st == "pending":
        return "pending"
    return None


# ------------------------------------------------------------------ overview


def _window_counts(
    db: Any, since: int, until: int, scope: dict[str, Any] | None, ai_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    owner_sql = " AND owner_account_id = ?" if scope else ""
    owner_args: list[Any] = [scope["account_id"]] if scope else []
    sess_sql = " AND account_id = ?" if scope else ""
    active = db.query(
        f"SELECT COUNT(DISTINCT account_id) AS c FROM app_sessions WHERE last_used_at >= ? AND last_used_at < ?{sess_sql}",
        [since, until, *owner_args],
    )[0]["c"]
    m = db.query(
        f"""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN status IN ('completed','partial') THEN 1 ELSE 0 END) AS finished,
               SUM(CASE WHEN status IN ('completed','partial')
                         AND json_extract(coverage_json, '$.result_source') = 'replay' THEN 1 ELSE 0 END) AS replay
        FROM live_matches WHERE started_at >= ? AND started_at < ?{owner_sql}
        """,
        [since, until, *owner_args],
    )[0]
    total, finished, replay = int(m["total"] or 0), int(m["finished"] or 0), int(m["replay"] or 0)
    ai = {"ready": 0, "failed": 0, "pending": 0}
    for r in ai_rows:
        b = _ai_bucket(r)
        if b:
            ai[b] += int(r["c"])
    acc_sql = " AND id = ?" if scope else ""
    new_accounts = int(
        db.query(
            f"SELECT COUNT(*) AS c FROM app_accounts WHERE created_at >= ? AND created_at < ?{acc_sql}",
            [since, until, *owner_args],
        )[0]["c"]
    )
    return {
        "session_activity": int(active or 0),
        "matches": total,
        "finished_matches": finished,
        "replay_matches": replay,
        "replay_attach_rate": _ratio(replay, finished),
        "ai_ready": ai["ready"],
        "ai_failed": ai["failed"],
        "ai_pending": ai["pending"],
        "ai_fallback_state_ratio": _ratio(ai["failed"], ai["ready"] + ai["failed"]),
        "new_accounts": new_accounts,
    }


def _series(
    db: Any,
    since: int,
    until: int,
    scope: dict[str, Any] | None,
    ai_rows: list[dict[str, Any]],
    width: int = DAY,
) -> list[dict[str, Any]]:
    owner_sql = " AND owner_account_id = ?" if scope else ""
    owner_args: list[Any] = [scope["account_id"]] if scope else []
    days: dict[int, dict[str, Any]] = {}
    d = _bucket(since, width)
    while d < until:
        days[d] = {"day": d, "by_realm": {}, "finished": 0, "replay": 0, "ai_ready": 0, "ai_failed": 0}
        d += width
    for r in db.query(
        f"""
        SELECT (started_at - started_at % {int(width)}) AS day, realm, COUNT(*) AS c,
               SUM(CASE WHEN status IN ('completed','partial') THEN 1 ELSE 0 END) AS finished,
               SUM(CASE WHEN status IN ('completed','partial')
                         AND json_extract(coverage_json, '$.result_source') = 'replay' THEN 1 ELSE 0 END) AS replay
        FROM live_matches WHERE started_at >= ? AND started_at < ?{owner_sql}
        GROUP BY day, realm
        """,
        [since, until, *owner_args],
    ):
        bucket = days.get(int(r["day"]))
        if bucket is None:
            continue
        bucket["by_realm"][str(r["realm"])] = int(r["c"])
        bucket["finished"] += int(r["finished"] or 0)
        bucket["replay"] += int(r["replay"] or 0)
    for r in ai_rows:
        bucket = days.get(_bucket(int(r["day"]), width))
        b = _ai_bucket(r)
        if bucket is not None and b in ("ready", "failed"):
            bucket[f"ai_{b}"] += int(r["c"])
    out = []
    for b in days.values():
        b["replay_attach_rate"] = _ratio(b["replay"], b["finished"])
        b["matches"] = sum(b["by_realm"].values())
        out.append(b)
    return out


def _wg_auth_counts(db: Any, origin: str, now: int, scope: dict[str, Any] | None) -> dict[str, int]:
    table = "wg_authorizations" if origin == "prod" else "wg_origin_authorizations"
    args: list[Any] = [now, now, now + 7 * DAY, origin]
    owner_sql = ""
    if scope:
        keys = scope["owner_keys"]
        owner_sql = f" AND owner_key IN ({','.join('?' for _ in keys)})"
        args.extend(keys)
    r = db.query(
        f"""
        SELECT SUM(CASE WHEN status = 'active' AND token_expires_at > ? THEN 1 ELSE 0 END) AS active,
               SUM(CASE WHEN status = 'active' AND token_expires_at > ? AND token_expires_at <= ? THEN 1 ELSE 0 END)
                   AS expiring
        FROM {table} WHERE origin = ?{owner_sql}
        """,
        args,
    )[0]
    return {"active": int(r["active"] or 0), "expiring_7d": int(r["expiring"] or 0)}


def _earliest_activity(db: Any, scope: dict[str, Any] | None, until: int) -> int:
    """Start of the all-time series: the oldest match / account creation in scope (>= 1 day back)."""
    if scope:
        r = db.query(
            """SELECT MIN(t) AS t FROM (
                 SELECT MIN(started_at) AS t FROM live_matches WHERE owner_account_id = ?1
                 UNION ALL SELECT MIN(created_at) FROM app_accounts WHERE id = ?1)""",
            [scope["account_id"]],
        )
    else:
        r = db.query(
            """SELECT MIN(t) AS t FROM (
                 SELECT MIN(started_at) AS t FROM live_matches
                 UNION ALL SELECT MIN(created_at) FROM app_accounts)"""
        )
    t = r[0]["t"] if r else None
    earliest = int(t) if t is not None and int(t) > 0 else until - DAY
    return min(earliest, until - DAY)


def compute_overview(
    accounts_repo: Any,
    *,
    window: str,
    ai_scope: str,
    wg_origin: str,
    scope: dict[str, Any] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    db = accounts_repo.db
    until = int(now if now is not None else time.time())
    is_all = window == ALL_WINDOW
    if is_all:
        since = 0  # no lower bound for KPIs: every source (matches, accounts, sessions, AI) counts
        series_start = _earliest_activity(db, scope, until)
        prev_since = None
    else:
        span = WINDOWS[window]
        since = series_start = until - span
        prev_since = since - span
    width = bucket_seconds(until - series_start)

    truncated = False
    pairs: list[tuple[str, int]] | None = None
    if scope:
        lower = 0 if prev_since is None else prev_since - AI_ATTRIBUTION_LOOKBACK
        pairs, truncated = owner_ai_keys(db, scope["account_id"], lower, until)
    ai_cur = _ai_rows(db, ai_scope, since, until, pairs)
    current = _window_counts(db, since, until, scope, ai_cur)
    previous = None
    if prev_since is not None:
        previous = _window_counts(db, prev_since, since, scope, _ai_rows(db, ai_scope, prev_since, since, pairs))
    series = _series(db, series_start, until, scope, ai_cur, width)

    backlog_args: list[Any] = [until]
    backlog_sql = ""
    if scope:
        backlog_sql = " AND owner_account_id = ?"
        backlog_args.append(scope["account_id"])
    backlog = int(
        db.query(
            "SELECT COUNT(*) AS c FROM live_matches WHERE status = 'post_pending' AND deadline_at IS NOT NULL"
            f" AND deadline_at < ?{backlog_sql}",
            backlog_args,
        )[0]["c"]
    )
    page = db.query("PRAGMA page_count")[0]
    size = db.query("PRAGMA page_size")[0]
    db_bytes = int(next(iter(dict(page).values()))) * int(next(iter(dict(size).values())))
    return {
        "window": window,
        "since": series_start,
        "until": until,
        "bucket_sec": width,
        "kpis": {"current": current, "previous": previous},
        "series": series,
        "ai_attribution": (
            {"basis": "owner_battles", "lookback_sec": AI_ATTRIBUTION_LOOKBACK, "truncated": truncated}
            if scope
            else {"basis": "deployment", "truncated": False}
        ),
        "wg_auth": _wg_auth_counts(db, wg_origin, until, scope),
        "postgame_backlog": backlog,
        "db_bytes": db_bytes,
    }


# ------------------------------------------------------------------ players

SELF_FIELDS = (
    "post_status", "post_source", "actual_rating", "actual_color", "actual_win", "actual_impact_pr",
    "actual_damage", "actual_frags", "ship_id", "ship_name_en", "ship_name_zh", "ship_tier", "ship_type",
    "account_id", "nickname",
)


def _self_row(players_json: Any, shared_blob: Any, has_shared: bool) -> dict[str, Any] | None:
    """The owner's stored `is_self` row (merged with shared replay facts), restricted to safe fields."""
    decoded = decode_history(players_json)
    me: dict[str, Any] | None = None
    if has_shared:
        for idx, loc in decoded:
            if isinstance(loc, dict) and loc.get("is_self"):
                me = dict(loc)
                if idx is not None and idx >= 0 and shared_blob is not None:
                    shared = decode_history(shared_blob)
                    if 0 <= idx < len(shared) and isinstance(shared[idx], dict):
                        me = {**shared[idx], **loc}
                break
    else:
        me = next((dict(p) for p in decoded if isinstance(p, dict) and p.get("is_self")), None)
    if me is None:
        return None
    return {k: me.get(k) for k in SELF_FIELDS}


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _like(q: str) -> str:
    """LIKE pattern matching `q` literally (escape `\\`, `%`, `_`; used with ESCAPE '\\')."""
    return "%" + q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search_players(accounts_repo: Any, q: str, limit: int = 25) -> list[dict[str, Any]]:
    """App accounts matching q (name/email/discord/id, or a bound WG nickname/account id); recent first."""
    db = accounts_repo.db
    q = (q or "").strip()
    limit = max(1, min(50, int(limit)))
    args: list[Any] = []
    where = ""
    if q:
        like = _like(q)
        where = """
            WHERE lower(a.display_name) LIKE ? ESCAPE '\\' OR lower(COALESCE(a.email, '')) LIKE ? ESCAPE '\\'
               OR lower(a.discord_username) LIKE ? ESCAPE '\\' OR a.id = ?
               OR EXISTS (
                   SELECT 1 FROM user_bindings b
                   WHERE b.discord_user_id = COALESCE(NULLIF(a.discord_user_id, ''), 'app:' || a.id)
                     AND (lower(b.nickname) LIKE ? ESCAPE '\\' OR CAST(b.account_id AS TEXT) = ?)
               )
        """
        args = [like, like, like, q, like, q]
    # Rank and limit first; count matches only for the selected owners.
    rows = db.query(
        f"""
        WITH cand AS (
            SELECT a.id, a.display_name, a.email, a.discord_username, a.discord_user_id, a.is_active, a.is_approved,
                   a.created_at,
                   (SELECT MAX(started_at) FROM live_matches m WHERE m.owner_account_id = a.id) AS last_match_at
            FROM app_accounts a
            {where}
            ORDER BY last_match_at DESC, a.created_at DESC
            LIMIT ?
        )
        SELECT cand.*, (SELECT COUNT(*) FROM live_matches m WHERE m.owner_account_id = cand.id) AS matches_count
        FROM cand ORDER BY last_match_at DESC, created_at DESC
        """,
        [*args, limit],
    )
    owners = {str(r["id"]): (r["discord_user_id"] or f"app:{r['id']}") for r in rows}
    bindings = accounts_repo.get_bindings_for_owners(list(owners.values()))
    return [
        {
            "account_id": str(r["id"]),
            "display_name": str(r["display_name"] or ""),
            "email": r["email"],
            "discord_username": str(r["discord_username"] or ""),
            "is_active": bool(r["is_active"]),
            "is_approved": bool(r["is_approved"]),
            "bindings": [
                {"realm": bd.get("realm"), "account_id": bd.get("account_id"), "nickname": bd.get("nickname")}
                for bd in bindings.get(owners[str(r["id"])], [])
            ],
            "matches_count": int(r["matches_count"] or 0),
            "last_match_at": int(r["last_match_at"]) if r["last_match_at"] is not None else None,
        }
        for r in rows
    ]


def classify_ai_row(row: Any, now: int) -> str | None:
    """Status as the summary route would present it right now.

    ready LLM (or a kept LLM summary behind a regenerate lease) → "ready"; live pending lease → "pending";
    failed cooldown → "failed"; an expired pending lease without a summary is stale → None.
    """
    st, kind = str(row["status"]), row["generator_kind"]
    has_summary = bool(row["has_summary"])
    live = int(row["lease_expires_at"] or 0) > now
    if kind == "llm" and has_summary and st in ("ready", "pending"):
        return "ready"
    if st == "pending":
        return "pending" if live else None
    if st == "failed_cooldown":
        return "failed"
    return None


def _ai_status_by_pair(
    db: Any, ai_scope: str, pairs: list[tuple[str, int]], now: int | None = None
) -> dict[tuple[str, int], str]:
    """Best current AI status per (battle_key, subject): ready > live pending > failed."""
    now = int(now if now is not None else time.time())
    rank = {"ready": 3, "pending": 2, "failed": 1}
    out: dict[tuple[str, int], str] = {}
    uniq = list(dict.fromkeys(pairs))
    for start in range(0, len(uniq), 200):
        chunk = uniq[start : start + 200]
        values = ",".join("(?, ?)" for _ in chunk)
        for r in db.query(
            f"""
            WITH k(bk, sub) AS (VALUES {values})
            SELECT k.bk AS bk, k.sub AS sub, s.status, s.generator_kind, s.lease_expires_at,
                   s.summary_json IS NOT NULL AS has_summary
            FROM k CROSS JOIN match_ai_summaries s
            WHERE s.deployment_scope = ? AND s.battle_key = k.bk AND s.subject_account_db_id = k.sub
            """,
            [*[x for p in chunk for x in p], ai_scope],
        ):
            b = classify_ai_row(r, now)
            key = (str(r["bk"]), int(r["sub"]))
            if b and rank[b] > rank.get(out.get(key, ""), 0):
                out[key] = b
    return out


def _match_pair(r: Any, me: dict[str, Any] | None) -> tuple[str, int] | None:
    if not me or not me.get("account_id"):
        return None
    players = _local_players(r["players_json"], bool(r["has_shared"]))
    cov = json.loads(r["coverage_json"] or "{}")
    return (_canonical_battle_key(str(r["realm"]), str(r["correlation_key"] or r["id"]), cov, players),
            int(me["account_id"]))


def player_stats(
    accounts_repo: Any, account_id: str, *, window: str, ai_scope: str, now: int | None = None
) -> dict[str, Any]:
    db = accounts_repo.db
    acc = accounts_repo.get_account_by_id(account_id)
    if acc is None:
        raise KeyError(account_id)
    until = int(now if now is not None else time.time())
    since = 0 if window == ALL_WINDOW else until - WINDOWS[window]
    if window == ALL_WINDOW:
        first = db.query(
            "SELECT MIN(started_at) AS t FROM live_matches WHERE owner_account_id = ? AND started_at < ?",
            [account_id, until],
        )[0]["t"]
        oldest = int(first) if first is not None else until - DAY
        width = bucket_seconds(until - min(oldest, until - DAY))
    else:
        width = bucket_seconds(until - since)
    rows = _OwnerScan(
        db,
        "id, realm, correlation_key, started_at, coverage_json, players_json, "
        "shared_players_key IS NOT NULL AS has_shared, "
        "(SELECT players_blob FROM radar_shared_players WHERE key = live_matches.shared_players_key) AS shared",
        account_id, since, until,
    )

    battles = wins = known = replay = 0
    ratings: list[float] = []
    prs: list[float] = []
    dmgs: list[float] = []
    by_day: dict[int, list[float]] = {}
    by_class: dict[str, list[float]] = {}
    ships: dict[int, dict[str, Any]] = {}
    pairs: list[tuple[str, int]] = []
    for r in rows:
        me = _self_row(r["players_json"], r["shared"], bool(r["has_shared"]))
        pair = _match_pair(r, me)
        if pair:
            pairs.append(pair)
        if not me or me.get("post_status") not in ("exact", "diluted"):
            continue
        battles += 1
        if me.get("post_source") == "replay":
            replay += 1
        win = me.get("actual_win")
        if isinstance(win, bool):
            known += 1
            wins += int(win)
        rating = _num(me.get("actual_rating"))
        if rating is not None:
            ratings.append(rating)
            by_day.setdefault(_bucket(int(r["started_at"]), width), []).append(rating)
            by_class.setdefault(str(me.get("ship_type") or "Unknown"), []).append(rating)
        if (pr := _num(me.get("actual_impact_pr"))) is not None:
            prs.append(pr)
        if (dmg := _num(me.get("actual_damage"))) is not None:
            dmgs.append(dmg)
        sid = int(me.get("ship_id") or 0)
        sh = ships.setdefault(sid, {
            "ship_id": sid, "name_en": me.get("ship_name_en"), "name_zh": me.get("ship_name_zh"),
            "tier": me.get("ship_tier"), "ship_type": me.get("ship_type"), "count": 0, "ratings": [], "wins": 0,
            "known": 0,
        })
        sh["count"] += 1
        if rating is not None:
            sh["ratings"].append(rating)
        if isinstance(win, bool):
            sh["known"] += 1
            sh["wins"] += int(win)

    def avg(xs: list[float]) -> float | None:
        return round(sum(xs) / len(xs), 2) if xs else None

    ai = {"ready": 0, "failed": 0, "pending": 0}
    for status in _ai_status_by_pair(db, ai_scope, pairs, until).values():
        ai[status] += 1
    # Admin regenerations of *this player's* battles (any admin, any owner's copy of the battle):
    # matched on the canonical (battle_key, subject) recorded in the audit detail.
    regen = 0
    pair_set = set(pairs)
    if pair_set:
        for a in db.query(
            """SELECT detail_json FROM account_audit_log
               WHERE action = 'ai_summary_regenerated' AND created_at >= ? AND created_at < ?""",
            [since, until],
        ):
            try:
                d = json.loads(a["detail_json"] or "{}")
                if (str(d.get("battle_key")), int(d.get("subject_account_db_id") or 0)) in pair_set:
                    regen += 1
            except (ValueError, TypeError, AttributeError):
                continue
    sess = db.query(
        """
        SELECT COUNT(*) AS active, MAX(last_used_at) AS last_used
        FROM app_sessions WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ?
        """,
        [account_id, until],
    )[0]
    devices = [
        str(r["device_name"])
        for r in db.query(
            """SELECT DISTINCT device_name FROM app_sessions
               WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ? AND device_name != ''
               ORDER BY device_name LIMIT 8""",
            [account_id, until],
        )
    ]
    top = sorted(ships.values(), key=lambda s: (-s["count"], -(avg(s["ratings"]) or 0)))[:8]
    return {
        "account": {
            "account_id": acc.id,
            "display_name": acc.display_name,
            "email": acc.email,
            "discord_username": acc.discord_username,
            "is_active": acc.is_active,
            "is_approved": acc.is_approved,
            "created_at": acc.created_at,
            "last_login_at": acc.last_login_at,
        },
        "bindings": owner_scope(accounts_repo, account_id)["bindings"],  # type: ignore[index]
        "window": window,
        "since": since,
        "until": until,
        "bucket_sec": width,
        "truncated": rows.truncated,
        "battles": battles,
        "wins": wins,
        "known_outcomes": known,
        "win_rate": _ratio(wins, known),
        "avg_rating": avg(ratings),
        "avg_impact_pr": round(sum(prs) / len(prs)) if prs else None,
        "avg_damage": round(sum(dmgs) / len(dmgs)) if dmgs else None,
        "replay_coverage": _ratio(replay, battles),
        "rating_trend": [{"day": d, "avg_rating": avg(v), "battles": len(v)} for d, v in sorted(by_day.items())],
        "by_class": {k: {"count": len(v), "avg_rating": avg(v)} for k, v in sorted(by_class.items())},
        "top_ships": [
            {k: s[k] for k in ("ship_id", "name_en", "name_zh", "tier", "ship_type", "count")}
            | {"avg_rating": avg(s["ratings"]), "win_rate": _ratio(s["wins"], s["known"])}
            for s in top
        ],
        "ai": {**ai, "admin_regenerations": regen},
        "sessions": {
            "active": int(sess["active"] or 0),
            "last_used_at": int(sess["last_used"]) if sess["last_used"] is not None else None,
            "devices": devices,
        },
    }


def player_matches(
    accounts_repo: Any,
    account_id: str,
    *,
    ai_scope: str,
    limit: int = 50,
    before_started: int | None = None,
    before_id: str | None = None,
) -> dict[str, Any]:
    db = accounts_repo.db
    if accounts_repo.get_account_by_id(account_id) is None:
        raise KeyError(account_id)
    limit = max(1, min(100, int(limit)))
    cursor_sql = ""
    args: list[Any] = [account_id]
    if before_started is not None:
        cursor_sql = " AND (started_at < ? OR (started_at = ? AND id < ?))"
        args.extend([int(before_started), int(before_started), str(before_id or "")])
    rows = db.query(
        f"""
        SELECT id, realm, correlation_key, map_display_name, map_name, status, outcome, started_at, coverage_json,
               players_json, shared_players_key IS NOT NULL AS has_shared,
               (SELECT players_blob FROM radar_shared_players WHERE key = live_matches.shared_players_key) AS shared
        FROM live_matches WHERE owner_account_id = ?{cursor_sql}
        ORDER BY started_at DESC, id DESC LIMIT ?
        """,
        [*args, limit + 1],
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    items: list[dict[str, Any]] = []
    pairs: list[tuple[str, int] | None] = []
    for r in rows:
        me = _self_row(r["players_json"], r["shared"], bool(r["has_shared"]))
        pairs.append(_match_pair(r, me))
        cov = json.loads(r["coverage_json"] or "{}")
        me = me or {}
        items.append({
            "match_id": str(r["id"]),
            "started_at": int(r["started_at"]),
            "realm": str(r["realm"]),
            "map": str(r["map_display_name"] or r["map_name"] or ""),
            "status": str(r["status"]),
            "outcome": str(r["outcome"]),
            "ship_name_en": me.get("ship_name_en"),
            "ship_name_zh": me.get("ship_name_zh"),
            "tier": me.get("ship_tier"),
            "ship_type": me.get("ship_type"),
            "post_status": me.get("post_status"),
            "rating": _num(me.get("actual_rating")),
            "rating_color": me.get("actual_color"),
            "damage": _num(me.get("actual_damage")),
            "frags": _num(me.get("actual_frags")),
            "impact_pr": _num(me.get("actual_impact_pr")),
            "replay": cov.get("result_source") == "replay",
        })
    statuses = _ai_status_by_pair(db, ai_scope, [p for p in pairs if p])
    for item, pair in zip(items, pairs, strict=True):
        item["ai_status"] = statuses.get(pair) if pair else None
    next_cursor = (
        {"before_started": items[-1]["started_at"], "before_id": items[-1]["match_id"]} if has_more and items else None
    )
    return {"matches": items, "next_cursor": next_cursor}


# ------------------------------------------------------------------ rating calibration

CALIBRATION_DOC_CAP = 3000
_CLASSES = ("Destroyer", "Cruiser", "Battleship", "AirCarrier", "Submarine")


def calibration_rows(
    accounts_repo: Any, *, days: int, account_id: str | None = None, now: int | None = None
) -> dict[str, Any]:
    """Exact v2-rated player rows in the window, one per (battle, player), replay-verified copies preferred.

    Only the owner-local payload is decoded (ratings & breakdowns are never in the shared replay blob).
    Identity: (realm, arena, account) — API-only copies whose (realm, correlation_key) maps to exactly one
    replay arena join that arena; else (realm, correlation_key, account or nickname+ship). With
    `account_id`, only that owner's own `is_self` rows. Rows are compact (numbers only).
    """
    db = accounts_repo.db
    until = int(now if now is not None else time.time())
    since = until - int(days) * DAY
    owner_sql = " AND owner_account_id = ?" if account_id else ""
    rows = db.query(
        f"""
        SELECT id, realm, correlation_key, coverage_json, players_json, shared_players_key IS NOT NULL AS has_shared
        FROM live_matches WHERE started_at >= ? AND started_at < ?{owner_sql}
        ORDER BY started_at DESC, id DESC LIMIT ?
        """,
        [since, until, *([account_id] if account_id else []), CALIBRATION_DOC_CAP + 1],
    )
    truncated = len(rows) > CALIBRATION_DOC_CAP
    rows = rows[:CALIBRATION_DOC_CAP]

    def arena_of(cov: dict[str, Any]) -> int:
        try:
            return int(cov.get("replay_arena_unique_id") or 0)
        except (TypeError, ValueError):
            return 0

    covs = [json.loads(r["coverage_json"] or "{}") for r in rows]
    aliases: dict[tuple[str, str], set[int]] = {}
    for r, cov in zip(rows, covs, strict=True):
        if (arena := arena_of(cov)) > 0:
            aliases.setdefault((str(r["realm"] or "").lower(), str(r["correlation_key"] or r["id"])), set()).add(arena)

    best: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r, cov in zip(rows, covs, strict=True):
        realm = str(r["realm"] or "").lower()
        corr = str(r["correlation_key"] or r["id"])
        arena = arena_of(cov)
        if arena <= 0 and len(aliases.get((realm, corr), ())) == 1:
            arena = next(iter(aliases[(realm, corr)]))
        for p in _local_players(r["players_json"], bool(r["has_shared"])):
            if account_id and not p.get("is_self"):
                continue
            bd = p.get("actual_breakdown") or {}
            rating = _num(p.get("actual_rating"))
            if p.get("post_status") != "exact" or rating is None or bd.get("model_version") != "v2":
                continue
            acc = int(p.get("account_id") or 0)
            ident: tuple[Any, ...] = (acc,) if acc > 0 else (str(p.get("nickname") or "").lower(), int(p.get("ship_id") or 0))
            key = ("arena", realm, arena, *ident) if arena > 0 else ("corr", realm, corr, *ident)
            ratios: dict[str, float] = {}
            stored_w: dict[str, float] = {}
            for f in bd.get("factors") or []:
                if not isinstance(f, dict):
                    continue
                k = str(f.get("key"))
                if (rv := _num(f.get("ratio"))) is not None:
                    ratios[k] = rv
                if (wv := _num(f.get("weight"))) is not None:
                    stored_w[k] = wv
            row = {
                "ship_type": str(p.get("ship_type") or "Unknown"),
                "signal_tier": str(bd.get("signal_tier") or ""),
                "expected_source": str(bd.get("expected_source") or ""),
                "expected_fallback": bool(bd.get("expected_fallback")),
                "rating": rating,
                "ratios": ratios,
                "weights": stored_w,
                "win_adjustment": _num(bd.get("win_adjustment")) or 0.0,
                "team_damage_penalty": _num(bd.get("team_damage_penalty")) or 0.0,
            }
            cur = best.get(key)
            if cur is None or (row["signal_tier"] == "replay_verified" and cur["signal_tier"] != "replay_verified"):
                best[key] = row
    return {"since": since, "until": until, "truncated": truncated, "rows": list(best.values())}


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo), 2)


def _dist(vals: list[float]) -> dict[str, Any]:
    v = sorted(vals)
    hist = [0] * 10
    for x in v:
        hist[min(9, max(0, int(x)))] += 1
    return {
        "count": len(v),
        "mean": round(sum(v) / len(v), 2) if v else None,
        "median": _quantile(v, 0.5),
        "p10": _quantile(v, 0.1),
        "p90": _quantile(v, 0.9),
        "histogram": hist,
    }


def calibration_summary(data: dict[str, Any]) -> dict[str, Any]:
    from wows_bot.services.rating import V2_FACTOR_KEYS, v2_class_weights

    rows = data["rows"]
    groups: dict[tuple[str, str], list[float]] = {}
    by_class: dict[str, list[float]] = {}
    sources: dict[str, int] = {}
    for r in rows:
        groups.setdefault((r["ship_type"], r["signal_tier"]), []).append(r["rating"])
        by_class.setdefault(r["ship_type"], []).append(r["rating"])
        sources[r["expected_source"] or "unknown"] = sources.get(r["expected_source"] or "unknown", 0) + 1
    return {
        "since": data["since"],
        "until": data["until"],
        "truncated": data["truncated"],
        "overall": _dist([r["rating"] for r in rows]),
        "by_class": {k: _dist(v) for k, v in sorted(by_class.items())},
        "by_class_tier": [
            {"ship_type": k[0], "signal_tier": k[1], **_dist(v)} for k, v in sorted(groups.items())
        ],
        "expected_source_mix": sources,
        "factor_keys": list(V2_FACTOR_KEYS),
        "current_weights": {c: v2_class_weights(c) for c in _CLASSES},
    }


def validate_weights(raw: Any) -> dict[str, dict[str, float]]:
    """Candidate weights per class: known classes/factors, finite 0..1 values, positive sum. Raises ValueError."""
    from wows_bot.services.rating import V2_FACTOR_KEYS

    if not isinstance(raw, dict) or not raw:
        raise ValueError("weights_required")
    out: dict[str, dict[str, float]] = {}
    for cls, w in raw.items():
        if cls not in _CLASSES:
            raise ValueError(f"unknown_class:{cls}")
        if not isinstance(w, dict) or set(w) - set(V2_FACTOR_KEYS):
            raise ValueError(f"unknown_factor:{cls}")
        vals: dict[str, float] = {}
        for k in V2_FACTOR_KEYS:
            v = w.get(k, 0.0)
            # Range check before float(): a huge JSON integer must be a 422, not an OverflowError.
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not (0 <= v <= 1):
                raise ValueError(f"invalid_weight:{cls}.{k}")
            vals[k] = float(v)
        if sum(vals.values()) <= 0:
            raise ValueError(f"zero_weights:{cls}")
        out[cls] = vals
    return out


def _row_context(r: dict[str, Any], base_cls: dict[str, float]) -> tuple[bool, bool | None, bool]:
    """(tier_a, match_has_carriers, has_objectives) recovered from a stored row's factor set.

    A missing factor only proves "inactive" when the class's default weight for it is positive.
    """
    ratios = r["ratios"]
    tier_a = r["signal_tier"] == "replay_verified"
    carriers: bool | None = None
    if "A" not in ratios and base_cls.get("A", 0.0) > 0:
        carriers = False
    has_obj = "O" in ratios or base_cls.get("O", 0.0) <= 0  # unknown when default O is 0: don't infer "none"
    return tier_a, carriers, has_obj


def whatif(data: dict[str, Any], weights: dict[str, dict[str, float]]) -> dict[str, Any]:
    """Re-score stored rows with candidate class weights using the production weighting & score curve.

    Approximate: uses each row's stored factor ratios (3 dp). Rows whose stored effective weights don't
    match what today's model would apply with the default class weights were rated by an earlier model
    revision and are excluded (`incompatible_rows`). A candidate weight on a factor that the row has no
    stored ratio for (and that the model wouldn't have zeroed anyway) is ignored and counted in
    `unsupported_rows`; rows left with no usable weight are excluded (`unusable_rows`).
    """
    from wows_bot.services.rating import (
        V2_FACTOR_KEYS,
        v2_class_weights,
        v2_composite_to_score,
        v2_effective_weights,
    )

    per_class: dict[str, dict[str, list[float]]] = {}
    unsupported = unusable = incompatible = skipped = 0
    for r in data["rows"]:
        cls = r["ship_type"]
        if cls not in weights:
            continue
        ratios = r["ratios"]
        if not ratios:
            skipped += 1
            continue
        base_cls = v2_class_weights(cls)
        tier_a, carriers, has_obj = _row_context(r, base_cls)
        ctx = dict(tier_a=tier_a, used_fallback=r["expected_fallback"], match_has_carriers=carriers, has_objectives=has_obj)
        # Comparable cohort only: today's model with default weights must reproduce the stored weights.
        expected = v2_effective_weights(base_cls, **ctx)
        if any(abs(expected.get(k, 0.0) - r["weights"].get(k, 0.0)) > 0.002 for k in V2_FACTOR_KEYS):
            incompatible += 1
            continue
        eff = v2_effective_weights(weights[cls], **ctx)
        missing = [k for k, w in eff.items() if w > 0 and k not in ratios]
        if missing:
            unsupported += 1
            present = {k: w for k, w in eff.items() if k in ratios}
            total = sum(present.values())
            if total <= 0:
                unusable += 1
                continue
            eff = {k: w / total for k, w in present.items()}
        if sum(w for k, w in eff.items() if k in ratios) <= 0:
            unusable += 1
            continue
        weighted = sum(eff.get(k, 0.0) * ratios[k] for k in ratios)
        cand = v2_composite_to_score(max(0.0, weighted + r["win_adjustment"] - r["team_damage_penalty"]))
        bucket = per_class.setdefault(cls, {"current": [], "candidate": [], "delta": []})
        bucket["current"].append(r["rating"])
        bucket["candidate"].append(cand)
        bucket["delta"].append(round(cand - r["rating"], 2))
    result = {}
    for cls, b in sorted(per_class.items()):
        deltas = b["delta"]
        dh = {"lt_-1": 0, "-1..-0.25": 0, "-0.25..0.25": 0, "0.25..1": 0, "gt_1": 0}
        for d in deltas:
            if d < -1:
                dh["lt_-1"] += 1
            elif d < -0.25:
                dh["-1..-0.25"] += 1
            elif d <= 0.25:
                dh["-0.25..0.25"] += 1
            elif d <= 1:
                dh["0.25..1"] += 1
            else:
                dh["gt_1"] += 1
        result[cls] = {
            "count": len(deltas),
            "current_mean": round(sum(b["current"]) / len(b["current"]), 2),
            "candidate_mean": round(sum(b["candidate"]) / len(b["candidate"]), 2),
            "current_median": _quantile(sorted(b["current"]), 0.5),
            "candidate_median": _quantile(sorted(b["candidate"]), 0.5),
            "delta_histogram": dh,
        }
    return {
        "approximate": True,
        "since": data["since"],
        "until": data["until"],
        "truncated": data["truncated"],
        "unsupported_rows": unsupported,
        "unusable_rows": unusable,
        "incompatible_rows": incompatible,
        "skipped_rows": skipped,
        "by_class": result,
    }
