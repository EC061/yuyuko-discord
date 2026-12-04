"""Admin console analytics: Overview (PR 1)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from test_accounts_and_api import _build_test_app

from wows_bot.api import routes_admin
from wows_bot.services.admin_stats import TTLCache, compute_overview

NOW = int(time.time()) - 3600  # recent, so route tests (real clock) see the same data
DAY = 86_400


def _match(owner: str, mid: str, *, started: int, status: str = "completed", replay: bool = False,
           realm: str = "na", deadline: int | None = None, self_acc: int = 1001) -> dict[str, Any]:
    return {
        "id": mid, "owner_account_id": owner, "ingest_idempotency_key": f"i_{mid}", "correlation_key": f"c_{mid}",
        "realm": realm, "map_name": "m", "map_display_name": "m", "match_group": "pvp", "game_logic": "Domination",
        "started_at": started, "ended_at": started + 900, "deadline_at": deadline or started + 2000,
        "status": status, "outcome": "win", "rating_model_version": "v2", "summary": {},
        "coverage": {"result_source": "replay"} if replay else {},
        "players": [{"account_id": self_acc, "nickname": "Me", "team": "friendly", "is_self": True, "ship_id": 1}],
        "created_at": started, "updated_at": started,
    }


def _seed(container: Any) -> tuple[Any, Any, Any]:
    acc = container.accounts
    admin = acc.upsert_discord_account(discord_user_id="777000111", discord_username="admin", display_name="Admin",
                                       avatar_url="", is_approved=True, is_admin=True)
    u1 = acc.create_email_account(email="u1@example.com", password_hash="h", display_name="U1", is_approved=True,
                                  email_verified=True)
    u2 = acc.create_email_account(email="u2@example.com", password_hash="h", display_name="U2", is_approved=True,
                                  email_verified=True)
    # Current 7d window: u1 3 finished (2 replay) + 1 stale post_pending; u2 1 finished (eu, no replay)
    acc.save_live_match(_match(u1.id, "a", started=NOW - 1 * DAY, replay=True))
    acc.save_live_match(_match(u1.id, "b", started=NOW - 2 * DAY, replay=True))
    acc.save_live_match(_match(u1.id, "c", started=NOW - 3 * DAY))
    acc.save_live_match(_match(u1.id, "d", started=NOW - 1000, status="post_pending", deadline=NOW - 10))
    acc.save_live_match(_match(u2.id, "e", started=NOW - 4 * DAY, realm="eu", self_acc=2002))
    # Previous window: one match
    acc.save_live_match(_match(u1.id, "old", started=NOW - 10 * DAY))
    with acc.db.transaction() as tx:
        for i, (st, kind) in enumerate([("ready", "llm"), ("ready", "llm"), ("failed_cooldown", "deterministic_v2")]):
            tx.execute(
                """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
                   input_revision, model_id, prompt_version, schema_version, status, generator_kind, created_at,
                   updated_at) VALUES ('prod', ?, 1001, 'zh', 'r', 'm', 'v', 1, ?, ?, ?, ?)""",
                [f"corr:na:c_{'abc'[i]}", st, kind, NOW - DAY, NOW - DAY],
            )
        tx.execute(
            """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
               input_revision, model_id, prompt_version, schema_version, status, generator_kind, created_at,
               updated_at) VALUES ('prod', 'corr:eu:c_e', 2002, 'zh', 'r', 'm', 'v', 1, 'ready', 'llm', ?, ?)""",
            [NOW - DAY, NOW - DAY],
        )
    return admin, u1, u2


def test_overview_counts_series_and_scope(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        _admin, u1, _u2 = _seed(container)
        ov = compute_overview(container.accounts, window="7d", ai_scope="prod", wg_origin="prod", now=NOW)
        cur, prev = ov["kpis"]["current"], ov["kpis"]["previous"]
        assert cur["matches"] == 5 and cur["finished_matches"] == 4 and cur["replay_matches"] == 2
        assert cur["replay_attach_rate"] == 0.5
        assert cur["ai_ready"] == 3 and cur["ai_failed"] == 1 and cur["ai_fallback_state_ratio"] == 0.25
        assert prev["matches"] == 1
        assert ov["postgame_backlog"] == 1
        assert len(ov["series"]) in (7, 8)  # 7 days span 8 partial UTC days unless aligned
        assert sum(d["matches"] for d in ov["series"]) == 5
        assert {r for d in ov["series"] for r in d["by_realm"]} == {"na", "eu"}

        from wows_bot.services.admin_stats import owner_scope

        scope = owner_scope(container.accounts, u1.id)
        mine = compute_overview(container.accounts, window="7d", ai_scope="prod", wg_origin="prod", scope=scope,
                                now=NOW)["kpis"]["current"]
        assert mine["matches"] == 4 and mine["replay_matches"] == 2
        # Only summaries attributable to u1's own battles (not u2's eu battle)
        assert mine["ai_ready"] == 2 and mine["ai_failed"] == 1
    finally:
        dbm.close()


def test_overview_zero_denominators_and_half_open_window(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        u = container.accounts.create_email_account(email="b@example.com", password_hash="h", display_name="B",
                                                    is_approved=True, email_verified=True)
        empty = compute_overview(container.accounts, window="24h", ai_scope="prod", wg_origin="prod", now=NOW)
        cur = empty["kpis"]["current"]
        assert cur["matches"] == 0 and cur["replay_attach_rate"] is None and cur["ai_fallback_state_ratio"] is None
        container.accounts.save_live_match(_match(u.id, "at_until", started=NOW))  # excluded
        container.accounts.save_live_match(_match(u.id, "at_since", started=NOW - DAY))  # included
        container.accounts.save_live_match(_match(u.id, "before", started=NOW - DAY - 1))  # previous window
        ov = compute_overview(container.accounts, window="24h", ai_scope="prod", wg_origin="prod", now=NOW)
        assert ov["kpis"]["current"]["matches"] == 1 and ov["kpis"]["previous"]["matches"] == 1
        assert sum(d["matches"] for d in ov["series"]) == 1  # series never reaches before `since`
    finally:
        dbm.close()


def test_scoped_ai_uses_one_canonical_key_per_battle(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import owner_scope
    from wows_bot.services.replay_results import roster_key

    client, container, dbm = _build_test_app(tmp_path)
    try:
        u = container.accounts.create_email_account(email="r@example.com", password_hash="h", display_name="R",
                                                    is_approved=True, email_verified=True)
        doc = _match(u.id, "rp", started=NOW - DAY, replay=True)
        doc["coverage"]["replay_arena_unique_id"] = 42
        container.accounts.save_live_match(doc)
        arena_key = f"arena:na:{roster_key('na', [('Me', 1)])}:42"
        with container.accounts.db.transaction() as tx:
            for bk, st, kind in ((arena_key, "ready", "llm"), ("corr:na:c_rp", "ready", "llm")):
                tx.execute(
                    """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
                       input_revision, model_id, prompt_version, schema_version, status, generator_kind, created_at,
                       updated_at) VALUES ('prod', ?, 1001, 'zh', 'r', 'm', 'v', 1, ?, ?, ?, ?)""",
                    [bk, st, kind, NOW - DAY, NOW - DAY],
                )
        scope = owner_scope(container.accounts, u.id)
        ov = compute_overview(container.accounts, window="7d", ai_scope="prod", wg_origin="prod", scope=scope, now=NOW)
        assert ov["kpis"]["current"]["ai_ready"] == 1  # pre-replay corr-key summary is not double counted
        assert sum(d["ai_ready"] for d in ov["series"]) == 1  # scoped series carries AI too
        assert ov["ai_attribution"]["truncated"] is False
    finally:
        dbm.close()


def test_scoped_sessions_new_accounts_and_wg_auth(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import owner_scope

    client, container, dbm = _build_test_app(tmp_path)
    try:
        acc = container.accounts
        u = acc.upsert_discord_account(discord_user_id="555", discord_username="d", display_name="D", avatar_url="",
                                       is_approved=True, is_admin=False)
        with acc.db.transaction() as tx:
            tx.execute("UPDATE app_accounts SET created_at = ? WHERE id = ?", [NOW - 3600, u.id])
            for i in range(3):  # several session rows for one account count once
                tx.execute(
                    """INSERT INTO app_sessions (id, account_id, family_id, refresh_token_hash, created_at, expires_at,
                       last_used_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    [f"s{i}", u.id, f"f{i}", f"h{i}", NOW - 100, NOW + DAY, NOW - 100],
                )
            rows = [
                ("w1", "prod", "555", "active", NOW + 10 * DAY),  # active, not expiring
                ("w2", "prod", f"app:{u.id}", "active", NOW + 7 * DAY),  # legacy owner key; expiring at boundary
                ("w3", "prod", "555", "revoked", NOW + 10 * DAY),  # revoked
                ("w4", "prod", "555", "active", NOW),  # expired exactly at now
                ("w5", "prod", "999", "active", NOW + 10 * DAY),  # someone else
            ]
            for i, (rid, origin, owner, st, exp) in enumerate(rows):
                tx.execute(
                    """INSERT INTO wg_authorizations (id, origin, realm, wg_account_id, owner_key, token_kid, token_ct,
                       token_expires_at, status, created_at, updated_at) VALUES (?, ?, 'na', ?, ?, 'k', 'c', ?, ?, ?, ?)""",
                    [rid, origin, 100 + i, owner, exp, st, NOW, NOW],
                )
        scope = owner_scope(acc, u.id)
        ov = compute_overview(acc, window="24h", ai_scope="prod", wg_origin="prod", scope=scope, now=NOW)
        assert ov["kpis"]["current"]["session_activity"] == 1
        assert ov["kpis"]["current"]["new_accounts"] == 1
        assert ov["wg_auth"] == {"active": 2, "expiring_7d": 1}
        glob = compute_overview(acc, window="24h", ai_scope="prod", wg_origin="prod", now=NOW)
        assert glob["wg_auth"]["active"] == 3
    finally:
        dbm.close()


def test_overview_route_admin_only_scoped_and_no_store(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        admin, u1, _ = _seed(container)
        user_headers = {"Authorization": f"Bearer {container.auth.issue_access_token(u1)}"}
        admin_headers = {"Authorization": f"Bearer {container.auth.issue_access_token(admin)}"}
        assert client.get("/api/v1/admin/stats/overview", headers=user_headers).status_code == 403
        r = client.get("/api/v1/admin/stats/overview?window=30d", headers=admin_headers)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        body = r.json()
        assert body["window"] == "30d" and body["health"]["process_local"] is True
        assert client.get("/api/v1/admin/stats/overview?window=1y", headers=admin_headers).status_code == 422
        assert client.get("/api/v1/admin/stats/overview?account_id=nope", headers=admin_headers).status_code == 404
        scoped = client.get(f"/api/v1/admin/stats/overview?account_id={u1.id}", headers=admin_headers).json()
        assert scoped["scope"]["account_id"] == u1.id
        # Warm cache never bypasses authorization
        assert client.get("/api/v1/admin/stats/overview?window=30d", headers=user_headers).status_code == 403
    finally:
        dbm.close()


def test_caches_are_per_app_instance(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    client_a, cont_a, db_a = _build_test_app(tmp_path / "a")
    client_b, cont_b, db_b = _build_test_app(tmp_path / "b")
    try:
        admin_a, _, _ = _seed(cont_a)
        admin_b = cont_b.accounts.upsert_discord_account(discord_user_id="777000111", discord_username="a",
                                                         display_name="A", avatar_url="", is_approved=True,
                                                         is_admin=True)
        ha = {"Authorization": f"Bearer {cont_a.auth.issue_access_token(admin_a)}"}
        hb = {"Authorization": f"Bearer {cont_b.auth.issue_access_token(admin_b)}"}
        a = client_a.get("/api/v1/admin/stats/overview?window=30d", headers=ha).json()
        b = client_b.get("/api/v1/admin/stats/overview?window=30d", headers=hb).json()
        assert a["kpis"]["current"]["matches"] > 0 and b["kpis"]["current"]["matches"] == 0
        assert routes_admin.admin_cache(cont_a) is not routes_admin.admin_cache(cont_b)
    finally:
        db_a.close()
        db_b.close()


@pytest.mark.asyncio
async def test_ttl_cache_coalesces_and_bounds() -> None:
    cache = TTLCache(ttl_seconds=60, max_entries=2)
    calls = 0

    def compute() -> int:
        nonlocal calls
        calls += 1
        time.sleep(0.05)
        return calls

    a, b = await asyncio.gather(cache.get_or_compute("k", compute), cache.get_or_compute("k", compute))
    assert a == b == 1 and calls == 1
    await cache.get_or_compute("k2", lambda: 2)
    await cache.get_or_compute("k3", lambda: 3)
    assert len(cache._data) == 2  # noqa: SLF001
    json.dumps(a)


@pytest.mark.asyncio
async def test_ttl_cache_cancellation_failure_and_expiry() -> None:
    cache = TTLCache(ttl_seconds=0.2, max_entries=8)
    calls = 0

    def slow() -> int:
        nonlocal calls
        calls += 1
        time.sleep(0.1)
        return calls

    first = asyncio.ensure_future(cache.get_or_compute("k", slow))
    await asyncio.sleep(0.01)
    second = asyncio.ensure_future(cache.get_or_compute("k", slow))
    await asyncio.sleep(0.01)
    first.cancel()
    assert await second == 1 and calls == 1  # cancelling the first caller doesn't cancel the shared work

    def boom() -> int:
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        await cache.get_or_compute("bad", boom)
    assert await cache.get_or_compute("bad", lambda: 7) == 7  # failures are not cached

    await asyncio.sleep(0.25)
    assert await cache.get_or_compute("k", slow) == 2  # expired entry recomputed
