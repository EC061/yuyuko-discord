"""Admin console analytics: platform overview (and, later, players & rating calibration).

All functions are synchronous and read-only; routes run them via `asyncio.to_thread` behind a small
bounded TTL cache. Windows are half-open `[since, until)` in epoch seconds; daily buckets are UTC days.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

WINDOWS: dict[str, int] = {"24h": 86_400, "7d": 7 * 86_400, "30d": 30 * 86_400}
DAY = 86_400


# ------------------------------------------------------------------ cache


class TTLCache:
    """Bounded LRU + TTL cache with per-key coalescing of concurrent misses."""

    def __init__(self, *, ttl_seconds: float = 60.0, max_entries: int = 64) -> None:
        self.ttl = float(ttl_seconds)
        self.max_entries = int(max_entries)
        self._data: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._inflight: dict[Any, asyncio.Future[Any]] = {}

    def clear(self) -> None:
        self._data.clear()

    async def get_or_compute(self, key: Any, compute: Callable[[], Any]) -> Any:
        now = time.monotonic()
        hit = self._data.get(key)
        if hit is not None and hit[0] > now:
            self._data.move_to_end(key)
            return hit[1]
        fut = self._inflight.get(key)
        if fut is not None:
            return await asyncio.shield(fut)
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._inflight[key] = fut
        try:
            value = await asyncio.to_thread(compute)
        except BaseException as exc:
            fut.set_exception(exc)
            fut.exception()  # mark retrieved for waiter-less failures
            raise
        else:
            fut.set_result(value)
            self._data[key] = (time.monotonic() + self.ttl, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)
            return value
        finally:
            self._inflight.pop(key, None)


# ------------------------------------------------------------------ helpers


def _ratio(num: int | float, den: int | float) -> float | None:
    return round(float(num) / float(den), 4) if den else None


def _day(ts: int) -> int:
    return int(ts) - int(ts) % DAY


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
        "label": acc.display_name or acc.email or acc.discord_username or acc.id,
        "bindings": [
            {"realm": str(r["realm"]), "account_id": int(r["account_id"]), "nickname": str(r["nickname"])}
            for r in rows
        ],
    }


# ------------------------------------------------------------------ overview


def _window_counts(db: Any, since: int, until: int, scope: dict[str, Any] | None, ai_scope: str) -> dict[str, Any]:
    owner_sql = " AND owner_account_id = ?" if scope else ""
    owner_args: list[Any] = [scope["account_id"]] if scope else []

    if scope:
        active = db.query(
            "SELECT COUNT(*) AS c FROM app_sessions WHERE account_id = ? AND last_used_at >= ? AND last_used_at < ?",
            [scope["account_id"], since, until],
        )[0]["c"]
    else:
        active = db.query(
            "SELECT COUNT(DISTINCT account_id) AS c FROM app_sessions WHERE last_used_at >= ? AND last_used_at < ?",
            [since, until],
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

    ai = _ai_counts(db, since, until, scope, ai_scope)
    new_accounts = (
        0
        if scope
        else int(
            db.query(
                "SELECT COUNT(*) AS c FROM app_accounts WHERE created_at >= ? AND created_at < ?", [since, until]
            )[0]["c"]
        )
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


def _ai_counts(db: Any, since: int, until: int, scope: dict[str, Any] | None, ai_scope: str) -> dict[str, int]:
    """Current cache state of AI summaries touched in the window (not a historical event log)."""
    if scope:
        keys = _owner_ai_keys(db, scope, since, until)
        if not keys:
            return {"ready": 0, "failed": 0, "pending": 0}
        out = {"ready": 0, "failed": 0, "pending": 0}
        for chunk_start in range(0, len(keys), 300):
            chunk = keys[chunk_start : chunk_start + 300]
            cond = " OR ".join("(battle_key = ? AND subject_account_db_id = ?)" for _ in chunk)
            args: list[Any] = [ai_scope]
            for bk, sub in chunk:
                args.extend([bk, sub])
            for r in db.query(
                f"""
                SELECT status, generator_kind, COUNT(*) AS c FROM match_ai_summaries
                WHERE deployment_scope = ? AND ({cond}) GROUP BY status, generator_kind
                """,
                args,
            ):
                _bump_ai(out, r)
        return out
    out = {"ready": 0, "failed": 0, "pending": 0}
    for r in db.query(
        """
        SELECT status, generator_kind, COUNT(*) AS c FROM match_ai_summaries
        WHERE deployment_scope = ? AND updated_at >= ? AND updated_at < ?
        GROUP BY status, generator_kind
        """,
        [ai_scope, since, until],
    ):
        _bump_ai(out, r)
    return out


def _bump_ai(out: dict[str, int], r: Any) -> None:
    st, kind, c = str(r["status"]), r["generator_kind"], int(r["c"])
    if st == "ready" and kind == "llm":
        out["ready"] += c
    elif st == "failed_cooldown":
        out["failed"] += c
    elif st == "pending":
        out["pending"] += c


def _owner_ai_keys(db: Any, scope: dict[str, Any], since: int, until: int) -> list[tuple[str, int]]:
    """(battle_key, subject) pairs for the owner's own self rows in the window (matches compute_battle_key)."""
    from wows_bot.db.history_codec import decode_history
    from wows_bot.services.replay_results import roster_key

    rows = db.query(
        """
        SELECT realm, correlation_key, id, coverage_json, players_json,
               (SELECT players_blob FROM radar_shared_players WHERE key = live_matches.shared_players_key) AS shared
        FROM live_matches WHERE owner_account_id = ? AND started_at >= ? AND started_at < ?
        ORDER BY started_at DESC LIMIT 2000
        """,
        [scope["account_id"], since, until],
    )
    out: list[tuple[str, int]] = []
    for r in rows:
        players = decode_history(r["players_json"])
        if r["shared"] is not None:
            shared = decode_history(r["shared"])
            players = [({**shared[i], **loc} if i >= 0 else loc) for i, loc in players]
        me = next((p for p in players if p.get("is_self")), None)
        if not me or not me.get("account_id"):
            continue
        realm = str(r["realm"] or "na").lower()
        cov = json.loads(r["coverage_json"] or "{}")
        arena = int(cov.get("replay_arena_unique_id") or 0) if str(cov.get("replay_arena_unique_id") or "0").isdigit() else 0
        if arena > 0:
            rk = roster_key(realm, [(str(p.get("nickname") or ""), int(p.get("ship_id") or 0)) for p in players])
            out.append((f"arena:{realm}:{rk}:{arena}", int(me["account_id"])))
        out.append((f"corr:{realm}:{r['correlation_key'] or r['id']}", int(me["account_id"])))
    return out


def _series(db: Any, since: int, until: int, scope: dict[str, Any] | None, ai_scope: str) -> list[dict[str, Any]]:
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
    if not scope:
        for r in db.query(
            """
            SELECT (updated_at - updated_at % 86400) AS day, status, generator_kind, COUNT(*) AS c
            FROM match_ai_summaries WHERE deployment_scope = ? AND updated_at >= ? AND updated_at < ?
            GROUP BY day, status, generator_kind
            """,
            [ai_scope, since, until],
        ):
            bucket = days.get(int(r["day"]))
            if bucket is None:
                continue
            if str(r["status"]) == "ready" and r["generator_kind"] == "llm":
                bucket["ai_ready"] += int(r["c"])
            elif str(r["status"]) == "failed_cooldown":
                bucket["ai_failed"] += int(r["c"])
    out = []
    for b in days.values():
        b["replay_attach_rate"] = _ratio(b["replay"], b["finished"])
        b["matches"] = sum(b["by_realm"].values())
        out.append(b)
    return out


def _wg_auth_counts(db: Any, origin: str, now: int, scope: dict[str, Any] | None) -> dict[str, int]:
    table = "wg_authorizations" if origin == "prod" else "wg_origin_authorizations"
    owner_sql = " AND owner_key = ?" if scope else ""
    args: list[Any] = [now, now, now + 7 * DAY, origin]
    if scope:
        args.append(scope["binding_owner_id"])
    try:
        r = db.query(
            f"""
            SELECT SUM(CASE WHEN status = 'active' AND token_expires_at > ? THEN 1 ELSE 0 END) AS active,
                   SUM(CASE WHEN status = 'active' AND token_expires_at > ? AND token_expires_at <= ? THEN 1 ELSE 0 END)
                       AS expiring
            FROM {table} WHERE origin = ?{owner_sql}
            """,
            args,
        )[0]
    except Exception:  # table may not exist on very old schemas
        return {"active": 0, "expiring_7d": 0}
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
    current = _window_counts(db, since, until, scope, ai_scope)
    previous = _window_counts(db, since - span, since, scope, ai_scope)
    series = _series(db, since if span >= 7 * DAY else _day(since), until, scope, ai_scope)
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
        "scope": scope,
        "kpis": {"current": current, "previous": previous},
        "series": series,
        "wg_auth": _wg_auth_counts(db, wg_origin, until, scope),
        "postgame_backlog": backlog,
        "db_bytes": db_bytes,
    }
