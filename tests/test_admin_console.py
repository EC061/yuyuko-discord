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

NOW = 1_800_000_000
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
        assert len(ov["series"]) == 8  # 7 days spanning 8 partial UTC days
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
        container.accounts.save_live_match(_match("x", "edge", started=NOW))  # exactly at `until`: excluded
        ov = compute_overview(container.accounts, window="24h", ai_scope="prod", wg_origin="prod", now=NOW)
        cur = ov["kpis"]["current"]
        assert cur["matches"] == 0 and cur["replay_attach_rate"] is None and cur["ai_fallback_state_ratio"] is None
    finally:
        dbm.close()


def test_overview_route_admin_only_scoped_and_no_store(tmp_path: Path) -> None:
    routes_admin._OVERVIEW_CACHE.clear()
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
