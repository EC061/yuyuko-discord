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


# ---------------------------------------------------------------- PR 2: players


def _pm(owner: str, mid: str, started: int, *, rating: float | None, win: bool | None, ship: int = 1,
        ship_type: str = "Cruiser", replay: bool = False, self_acc: int = 1001) -> dict[str, Any]:
    doc = _match(owner, mid, started=started, replay=replay, self_acc=self_acc)
    doc["players"] = [
        {
            "account_id": self_acc, "nickname": "Me", "team": "friendly", "is_self": True, "ship_id": ship,
            "ship_name_en": f"Ship{ship}", "ship_name_zh": f"船{ship}", "ship_tier": 10, "ship_type": ship_type,
            "post_status": "exact" if rating is not None else "pending",
            "post_source": "replay" if replay else "wg_api",
            "actual_rating": rating, "actual_color": "#00a699", "actual_win": win, "actual_impact_pr": 1500,
            "actual_damage": 100_000, "actual_frags": 1, "earned_credits": 999_999, "earned_xp": 5_000,
        },
        {"account_id": 2, "nickname": "Mate", "team": "friendly", "is_self": False, "ship_id": 2,
         "post_status": "exact", "actual_damage": 5, "actual_rating": 1.0, "actual_win": win},
    ]
    return doc


def _seed_players(container: Any) -> tuple[Any, Any]:
    acc = container.accounts
    admin = acc.upsert_discord_account(discord_user_id="777000111", discord_username="admin", display_name="Admin",
                                       avatar_url="", is_approved=True, is_admin=True)
    u = acc.upsert_discord_account(discord_user_id="424242", discord_username="captain_d", display_name="Captain",
                                   avatar_url="", is_approved=True, is_admin=False)
    with acc.db.transaction() as tx:
        tx.execute(
            """INSERT INTO user_bindings (discord_user_id, realm, account_id, nickname, is_default, created_at,
               updated_at) VALUES ('424242', 'na', 1001, 'SeaWolf', 1, 0, 0)"""
        )
    acc.save_live_match(_pm(u.id, "p1", NOW - 100, rating=8.0, win=True, ship=1, replay=True))
    acc.save_live_match(_pm(u.id, "p2", NOW - 200, rating=6.0, win=False, ship=1))
    acc.save_live_match(_pm(u.id, "p3", NOW - 200, rating=4.0, win=None, ship=2, ship_type="Destroyer"))  # tie
    acc.save_live_match(_pm(u.id, "p4", NOW - 300, rating=None, win=None))  # unresolved: not a battle
    return admin, u


def test_player_search_by_email_nickname_and_wg_id(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import search_players

    client, container, dbm = _build_test_app(tmp_path)
    try:
        _admin, u = _seed_players(container)
        for q in ("captain", "seawolf", "1001", u.id):
            ids = [p["account_id"] for p in search_players(container.accounts, q)]
            assert ids == [u.id], q
        top = search_players(container.accounts, "")
        assert top[0]["account_id"] == u.id and top[0]["matches_count"] == 4
        assert top[0]["bindings"][0]["nickname"] == "SeaWolf"
    finally:
        dbm.close()


def test_player_stats_and_matches_routes(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        admin, u = _seed_players(container)
        h = {"Authorization": f"Bearer {container.auth.issue_access_token(admin)}"}
        uh = {"Authorization": f"Bearer {container.auth.issue_access_token(u)}"}
        assert client.get(f"/api/v1/admin/players/{u.id}/stats", headers=uh).status_code == 403
        assert client.get("/api/v1/admin/players", headers=uh).status_code == 403
        assert client.get("/api/v1/admin/players/nope/stats", headers=h).status_code == 404

        r = client.get(f"/api/v1/admin/players/{u.id}/stats?window=7d", headers=h)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        st = r.json()
        assert st["battles"] == 3 and st["known_outcomes"] == 2 and st["wins"] == 1 and st["win_rate"] == 0.5
        assert st["avg_rating"] == 6.0 and st["replay_coverage"] == round(1 / 3, 4)
        assert st["by_class"]["Destroyer"] == {"count": 1, "avg_rating": 4.0}
        assert st["top_ships"][0]["ship_id"] == 1 and st["top_ships"][0]["count"] == 2
        assert "earned_credits" not in json.dumps(st) and "999999" not in json.dumps(st)

        page1 = client.get(f"/api/v1/admin/players/{u.id}/matches?limit=2", headers=h).json()
        assert [m["match_id"] for m in page1["matches"]] == ["p1", "p3"]  # ties ordered by id desc
        cur = page1["next_cursor"]
        page2 = client.get(
            f"/api/v1/admin/players/{u.id}/matches?limit=2&before_started={cur['before_started']}"
            f"&before_id={cur['before_id']}",
            headers=h,
        ).json()
        assert [m["match_id"] for m in page2["matches"]] == ["p2", "p4"] and page2["next_cursor"] is None
        assert "earned" not in json.dumps(page1)
        assert client.get(f"/api/v1/admin/players/{u.id}/matches?before_started=1", headers=h).status_code == 422

        # Audited against the target account, actor in detail.by — stats is audited even on a cache hit
        client.get(f"/api/v1/admin/players/{u.id}/stats?window=7d", headers=h)
        logs = container.accounts.list_audit_logs(account_id=u.id)
        views = [log for log in logs if log["action"] == "admin_view_player"]
        assert len(views) == 4 and all(v["detail"]["by"] == admin.id for v in views)
        assert {v["detail"]["view"] for v in views} == {"stats", "matches"}
    finally:
        dbm.close()


def test_search_is_literal_and_handles_email_only_bindings(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import search_players

    client, container, dbm = _build_test_app(tmp_path)
    try:
        _admin, u = _seed_players(container)
        acc = container.accounts
        e = acc.create_email_account(email="mail_only@example.com", password_hash="h", display_name="Mailer",
                                     is_approved=True, email_verified=True)
        with acc.db.transaction() as tx:
            tx.execute(
                """INSERT INTO user_bindings (discord_user_id, realm, account_id, nickname, is_default, created_at,
                   updated_at) VALUES (?, 'eu', 3003, 'Harbor', 1, 0, 0)""",
                [f"app:{e.id}"],
            )
        assert search_players(acc, "%") == []
        # "_" is literal: only accounts that really contain an underscore (captain_d, mail_only@)
        assert sorted(p["account_id"] for p in search_players(acc, "_")) == sorted([u.id, e.id])
        assert search_players(acc, "x_y") == []
        assert [p["account_id"] for p in search_players(acc, "mail_only@")] == [e.id]
        hit = search_players(acc, "harbor")
        assert [p["account_id"] for p in hit] == [e.id] and hit[0]["bindings"][0]["nickname"] == "Harbor"
    finally:
        dbm.close()


def test_regen_attribution_ai_status_and_devices(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import _canonical_battle_key, player_stats

    client, container, dbm = _build_test_app(tmp_path)
    try:
        admin, u = _seed_players(container)
        acc = container.accounts
        # The admin also owns a copy of battle p1 (same correlation key) — regenerating the *player's*
        # summary from the admin's copy must count for the player, never for the admin.
        admin_copy = _pm(admin.id, "admin_copy", NOW - 100, rating=5.0, win=True, self_acc=9999)
        admin_copy["correlation_key"] = "c_p1"
        acc.save_live_match(admin_copy)
        bk = _canonical_battle_key("na", "c_p1", {}, [])
        bk_p2 = _canonical_battle_key("na", "c_p2", {}, [])
        bk_p3 = _canonical_battle_key("na", "c_p3", {}, [])
        acc.write_admin_audit(target_account_id=admin.id, admin_id=admin.id, action="ai_summary_regenerated",
                              detail={"match_id": "admin_copy", "battle_key": bk, "subject_account_db_id": 1001})
        with acc.db.transaction() as tx:
            tx.execute("UPDATE account_audit_log SET created_at = ? WHERE action = 'ai_summary_regenerated'", [NOW])
        with acc.db.transaction() as tx:
            def ins(battle: str, status: str, kind: str | None, lease: int | None, summary: bool) -> None:
                tx.execute(
                    """INSERT INTO match_ai_summaries (deployment_scope, battle_key, subject_account_db_id, lang,
                       input_revision, model_id, prompt_version, schema_version, status, generator_kind,
                       lease_expires_at, summary_json, created_at, updated_at)
                       VALUES ('prod', ?, 1001, ?, 'r', 'm', 'v', 1, ?, ?, ?, ?, ?, ?)""",
                    [battle, f"{status}{lease}", status, kind, lease, "{}" if summary else None, NOW, NOW],
                )
            ins(bk, "pending", "llm", NOW + 100, True)  # regenerate in flight over a kept summary -> ready
            ins(bk_p2, "pending", None, NOW - 10, False)  # expired lease -> stale, ignored
            ins(bk_p2, "failed_cooldown", "deterministic_v2", NOW - 5, False)  # -> failed
            ins(bk_p3, "pending", None, NOW + 100, False)  # live pending outranks...
            ins(bk_p3, "failed_cooldown", "deterministic_v2", NOW + 50, False)  # ...an older failure
        with acc.db.transaction() as tx:
            for i, name in enumerate(["Desktop, upstairs", "Laptop"]):
                tx.execute(
                    """INSERT INTO app_sessions (id, account_id, family_id, refresh_token_hash, device_name,
                       created_at, expires_at, last_used_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    [f"d{i}", u.id, f"df{i}", f"dh{i}", name, NOW, NOW + DAY, NOW],
                )
        st = player_stats(acc, u.id, window="7d", ai_scope="prod", now=NOW + 1)
        assert st["ai"] == {"ready": 1, "failed": 1, "pending": 1, "admin_regenerations": 1}
        assert st["sessions"]["devices"] == ["Desktop, upstairs", "Laptop"]
        admin_st = player_stats(acc, admin.id, window="7d", ai_scope="prod", now=NOW + 1)
        assert admin_st["ai"]["admin_regenerations"] == 0
    finally:
        dbm.close()


def test_shared_roster_rows_merge_public_facts_without_earnings(tmp_path: Path) -> None:
    from wows_bot.services.admin_stats import player_matches, player_stats

    client, container, dbm = _build_test_app(tmp_path)
    try:
        _admin, u = _seed_players(container)
        container.accounts.dbm.compact_history = True
        doc = _pm(u.id, "shared1", NOW - 50, rating=9.0, win=True, replay=True)
        doc["coverage"]["replay_arena_unique_id"] = 77
        doc["players"][0]["actual_damage"] = 123_456
        container.accounts.save_live_match(doc)
        stored = container.accounts.db.query("SELECT shared_players_key FROM live_matches WHERE id = 'shared1'")
        assert stored[0]["shared_players_key"] is not None  # compact path exercised
        page = player_matches(container.accounts, u.id, ai_scope="prod", limit=1)
        assert page["matches"][0]["match_id"] == "shared1" and page["matches"][0]["damage"] == 123_456
        assert page["matches"][0]["rating"] == 9.0
        st = player_stats(container.accounts, u.id, window="7d", ai_scope="prod", now=NOW + 1)
        assert st["battles"] == 4 and "999999" not in json.dumps(st) and "999999" not in json.dumps(page)
    finally:
        dbm.close()


# ---------------------------------------------------------------- PR 3: global player filter


def test_player_filter_endpoints(tmp_path: Path) -> None:
    client, container, dbm = _build_test_app(tmp_path)
    try:
        admin, u = _seed_players(container)
        other = container.accounts.create_email_account(email="z@example.com", password_hash="h", display_name="Z",
                                                        is_approved=True, email_verified=True)
        h = {"Authorization": f"Bearer {container.auth.issue_access_token(admin)}"}
        uh = {"Authorization": f"Bearer {container.auth.issue_access_token(u)}"}

        s = client.get(f"/api/v1/admin/players/{u.id}/summary", headers=h)
        assert s.status_code == 200 and s.headers["cache-control"] == "no-store"
        assert s.json() == {
            "account_id": u.id,
            "label": "Captain",
            "bindings": [{"realm": "na", "account_id": 1001, "nickname": "SeaWolf"}],
        }
        gone = client.get("/api/v1/admin/players/gone/summary", headers=h)
        assert gone.status_code == 404 and gone.headers["cache-control"] == "no-store"
        for path in ("/api/v1/admin/accounts?account_id=", "/api/v1/admin/audit?account_id=",
                     "/api/v1/admin/stats/overview?account_id="):
            assert client.get(path, headers=h).status_code == 422, path
        assert client.get(f"/api/v1/admin/players/{u.id}/summary", headers=uh).status_code == 403
        # Identity lookup is not audited
        assert not [x for x in container.accounts.list_audit_logs(account_id=u.id) if x["action"] == "admin_view_player"]

        all_rows = client.get("/api/v1/admin/accounts", headers=h).json()
        one = client.get(f"/api/v1/admin/accounts?account_id={u.id}", headers=h).json()
        assert [a["id"] for a in one["accounts"]] == [u.id] and one["total"] == 1
        assert one["stats"] == all_rows["stats"]  # header stats stay global
        none = client.get(f"/api/v1/admin/accounts?account_id={u.id}&search=nomatch", headers=h).json()
        assert none["accounts"] == [] and none["total"] == 0
        assert other.id in [a["id"] for a in all_rows["accounts"]]

        # Audit Log filtered by the player finds admin views of that player, and only that player
        client.get(f"/api/v1/admin/players/{u.id}/stats", headers=h)
        client.get(f"/api/v1/admin/players/{other.id}/stats", headers=h)
        logs = client.get(f"/api/v1/admin/audit?account_id={u.id}", headers=h).json()["logs"]
        assert any(x["action"] == "admin_view_player" and x["detail"]["by"] == admin.id for x in logs)
        assert all(x["account_id"] == u.id for x in logs)
    finally:
        dbm.close()
