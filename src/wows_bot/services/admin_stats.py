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

WINDOWS: dict[str, int] = {"24h": 86_400, "7d": 7 * 86_400, "30d": 30 * 86_400}
DAY = 86_400
# Owner-scoped AI attribution: summaries are generated shortly after a battle, but may be regenerated
# later; battles that started up to this long before the window are considered.
AI_ATTRIBUTION_LOOKBACK = 7 * DAY
OWNER_MATCH_SCAN_CAP = 2000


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


def owner_ai_keys(db: Any, account_id: str, since: int, until: int) -> tuple[list[tuple[str, int]], bool]:
    """Deduplicated (battle_key, self account) pairs for the owner's matches started in [since, until).

    Returns `(pairs, truncated)`; at most OWNER_MATCH_SCAN_CAP matches are scanned (newest first).
    """
    rows = db.query(
        """
        SELECT id, realm, correlation_key, coverage_json, players_json, shared_players_key IS NOT NULL AS has_shared
        FROM live_matches WHERE owner_account_id = ? AND started_at >= ? AND started_at < ?
        ORDER BY started_at DESC, id DESC LIMIT ?
        """,
        [account_id, since, until, OWNER_MATCH_SCAN_CAP + 1],
    )
    truncated = len(rows) > OWNER_MATCH_SCAN_CAP
    seen: set[tuple[str, int]] = set()
    out: list[tuple[str, int]] = []
    for r in rows[:OWNER_MATCH_SCAN_CAP]:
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
    return out, truncated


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
    db: Any, since: int, until: int, scope: dict[str, Any] | None, ai_rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    owner_sql = " AND owner_account_id = ?" if scope else ""
    owner_args: list[Any] = [scope["account_id"]] if scope else []
    days: dict[int, dict[str, Any]] = {}
    d = _day(since)
    while d < until:
        days[d] = {"day": d, "by_realm": {}, "finished": 0, "replay": 0, "ai_ready": 0, "ai_failed": 0}
        d += DAY
    for r in db.query(
        f"""
        SELECT (started_at - started_at % 86400) AS day, realm, COUNT(*) AS c,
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
        bucket = days.get(int(r["day"]))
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
    span = WINDOWS[window]
    until = int(now if now is not None else time.time())
    since = until - span
    prev_since = since - span

    truncated = False
    pairs: list[tuple[str, int]] | None = None
    if scope:
        pairs, truncated = owner_ai_keys(db, scope["account_id"], prev_since - AI_ATTRIBUTION_LOOKBACK, until)
    ai_cur = _ai_rows(db, ai_scope, since, until, pairs)
    ai_prev = _ai_rows(db, ai_scope, prev_since, since, pairs)

    current = _window_counts(db, since, until, scope, ai_cur)
    previous = _window_counts(db, prev_since, since, scope, ai_prev)
    series = _series(db, since, until, scope, ai_cur)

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
        "since": since,
        "until": until,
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
