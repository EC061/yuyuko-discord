from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from wows_bot.clients.pr_source import PRSourceClient
from wows_bot.config import Settings
from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.repository import Repository
from wows_bot.db.schema import MIGRATIONS, DatabaseManager
from wows_bot.services.poller import PollerService
from wows_bot.services.pr import ExpectedShipValues
from wows_bot.services.worker import WorkerRunner


@pytest.fixture
def dbm(tmp_path: Path):
    manager = DatabaseManager(tmp_path / "rating.db").open()
    try:
        yield manager
    finally:
        manager.close()


def _expected(count: int, damage: float = 40_000) -> dict[int, ExpectedShipValues]:
    return {ship_id: ExpectedShipValues(ship_id, damage, 0.8, 52.0) for ship_id in range(1, count + 1)}


def test_v6_migration_preserves_and_backfills_legacy_pr(tmp_path: Path) -> None:
    path = tmp_path / "v6.db"
    conn = sqlite3.connect(path)
    try:
        with conn:
            for version in range(1, 7):
                for statement in MIGRATIONS[version]:
                    conn.execute(statement)
            conn.executemany(
                "INSERT INTO pr_expected_values VALUES (?, ?, ?, ?, ?)",
                [(1, 50_000, 1.0, 51.0, 100), (2, 60_000, 1.1, 52.0, 200)],
            )
            conn.execute("PRAGMA user_version = 6")
    finally:
        conn.close()

    manager = DatabaseManager(path).open()
    try:
        repo = Repository(manager)
        assert manager.db.query("PRAGMA user_version")[0]["user_version"] >= 7
        assert repo.get_pr_baseline_meta() == {
            "snapshot_id": 1, "source": "wows_numbers", "realm_scope": "global", "mode": "pvp",
            "fetched_at": 200, "content_hash": "legacy_migrated", "is_fallback": False, "ship_count": 2,
        }
        assert repo.get_pr_expected_map()[2] == ExpectedShipValues(2, 60_000, 1.1, 52.0)
        assert manager.db.query(
            "SELECT ship_id, average_damage FROM pr_baseline_ships WHERE snapshot_id = 1 ORDER BY ship_id"
        ) == [{"ship_id": 1, "average_damage": 50_000}, {"ship_id": 2, "average_damage": 60_000}]
    finally:
        manager.close()


def test_pr_snapshot_guards_and_legacy_mirror(dbm: DatabaseManager) -> None:
    repo = Repository(dbm)
    assert repo.get_pr_baseline_meta() is None
    repo.upsert_pr_expected_values(_expected(2))
    assert repo.get_pr_baseline_meta()["snapshot_id"] is None
    assert repo.get_pr_baseline_meta()["ship_count"] == 2

    repo.upsert_pr_expected_snapshot(_expected(2), is_fallback=True)
    assert repo.get_pr_baseline_meta()["is_fallback"] is True
    remote_values = _expected(120)
    remote = repo.upsert_pr_expected_snapshot(remote_values, content_hash="live")
    assert remote["activated"]
    assert repo.upsert_pr_expected_snapshot(_expected(120, 60_000), is_fallback=True) == {
        "activated": False,
        "reason": "kept_existing_remote",
        "snapshot_id": remote["snapshot_id"],
    }
    assert repo.upsert_pr_expected_snapshot(_expected(59, 60_000)) == {
        "activated": False,
        "reason": "ship_count_regression",
        "snapshot_id": remote["snapshot_id"],
    }
    assert repo.upsert_pr_expected_snapshot(_expected(2), realm_scope="eu", is_fallback=True)["activated"]
    assert repo.get_pr_baseline_meta()["content_hash"] == "live"
    assert repo.get_pr_expected_map() == remote_values

    replacement = _expected(60, 60_000)
    assert repo.upsert_pr_expected_snapshot(replacement, fetched_at=500)["activated"]
    assert repo.get_pr_baseline_meta()["fetched_at"] == 500
    assert repo.get_pr_expected_map() == replacement


@pytest.mark.parametrize(
    ("damage", "frags", "win_rate"),
    [(0, 1, 50), (float("inf"), 1, 50), (1, -1, 50), (1, float("nan"), 50), (1, 1, 101)],
)
def test_pr_snapshot_rejects_invalid_rows(dbm: DatabaseManager, damage: float, frags: float, win_rate: float) -> None:
    repo = Repository(dbm)
    with pytest.raises(ValueError, match="Invalid PR baseline values"):
        repo.upsert_pr_expected_snapshot({1: ExpectedShipValues(1, damage, frags, win_rate)})
    assert repo.get_pr_baseline_meta() is None


@pytest.mark.asyncio
async def test_pr_fetch_hash_and_poller_fallback_protection(dbm: DatabaseManager, tmp_path: Path) -> None:
    url = "https://example.invalid/expected"
    ships = {
        "1": {"average_damage_dealt": 100, "average_frags": 1, "win_rate": 51},
        "2": {"average_damage_dealt": 200, "average_frags": 2, "win_rate": 52},
    }
    fallback_path = tmp_path / "fallback.json"
    fallback_path.write_text(json.dumps({"data": dict(reversed(list(ships.items())))}), encoding="utf-8")
    client = PRSourceClient(url, fallback_file=fallback_path)
    repo = Repository(dbm)
    wg = AsyncMock()
    wg.fetch_encyclopedia_ships.return_value = []
    poller = PollerService(Settings(), repo, wg, client)
    try:
        with respx.mock:
            route = respx.get(url).mock(return_value=httpx.Response(200, json={"data": ships}))
            live = await client.fetch_expected_values_with_meta()
            assert not live.is_fallback
            assert await client.fetch_expected_values() == live.values
            await poller.sync_reference_data()
            remote = repo.get_pr_baseline_meta()
            assert remote["content_hash"] == live.content_hash

            route.mock(return_value=httpx.Response(503))
            fallback = await client.fetch_expected_values_with_meta()
            assert fallback.is_fallback
            assert fallback.content_hash == live.content_hash
            await poller.sync_reference_data()
            assert repo.get_pr_baseline_meta() == remote
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_poller_accepts_legacy_pr_client(dbm: DatabaseManager) -> None:
    repo = Repository(dbm)
    wg = AsyncMock()
    wg.fetch_encyclopedia_ships.return_value = []
    pr_client = SimpleNamespace(fetch_expected_values=AsyncMock(return_value=_expected(2)))
    await PollerService(Settings(), repo, wg, pr_client).sync_reference_data()

    pr_client.fetch_expected_values.assert_awaited_once()
    assert repo.get_pr_baseline_meta()["ship_count"] == 2
    assert repo.get_pr_expected_map() == _expected(2)


def _score(arena: int, played_at: int, xp: int, **overrides):
    return {
        "realm": "na", "roster_key": f"roster-{arena}", "arena_unique_id": arena,
        "account_id": 1, "played_at": played_at, "ship_id": 101, "ship_type": "Destroyer",
        "tier": 10, "signal_tier": "replay_verified", "actual_raw_xp": xp,
        "lobby_median_raw_xp": 1_000, **overrides,
    }


def test_match_scores_and_rating_baselines(dbm: DatabaseManager) -> None:
    accounts = AccountsRepository(dbm)
    repo = Repository(dbm)
    assert repo.get_active_rating_baselines()["snapshot_id"] is None

    assert accounts.upsert_player_match_scores([_score(1, 100, 700)]) == 1
    accounts.upsert_player_match_scores([
        _score(1, 100, 800, actual_impact_pr=900, private_earnings={"credits": 100}),
        _score(1, 99, 600, roster_key="another-roster"),
        _score(1, 100, 2_000, account_id=2, ship_id=102),
        _score(2, 200, 1_400),
        _score(3, 300, 9_000, is_afk=True),
        _score(4, 400, 9_000, short_game=True),
        _score(5, 500, 9_000, signal_tier="api_exact"),
        _score(6, 600, 9_000, mode="rank_solo"),
        _score(7, 700, 9_000, model_version="v1"),
        _score(8, 800, 9_000, realm="eu", is_afk=True),
    ])
    recent = accounts.get_player_match_scores("na", 1, mode="pvp", since_ts=200, limit=2)
    assert [row["arena_unique_id"] for row in recent] == [5, 4]
    ranked = accounts.get_player_match_scores("na", 1, mode="rank_solo")
    assert [row["arena_unique_id"] for row in ranked] == [6]
    scores = accounts.get_player_match_scores("na", 1, mode="pvp")
    assert [row["arena_unique_id"] for row in scores] == [5, 4, 3, 2, 1]
    assert scores[-1]["actual_raw_xp"] == 800
    assert scores[-1]["actual_impact_pr"] == 900
    assert "private_earnings" not in scores[-1]

    result = repo.recompute_rating_baselines_from_scores(min_ship_samples=2, min_class_samples=3)
    assert result["sample_arenas"] == 2
    assert result["metric_count"] == 3
    assert repo.get_active_rating_baselines() == {
        "snapshot_id": result["snapshot_id"],
        "ship_raw_xp": {101: {"median": 1_100, "mean": 1_100, "sample_battles": 2}},
        "class_tier_raw_xp": {("Destroyer", 10): {"median": 1_400, "mean": 1_400, "sample_battles": 3}},
        "k_class": {"Destroyer": 1.35},
    }
    assert dbm.db.query(
        "SELECT distinct_arenas, iqr FROM rating_baseline_metrics WHERE cohort_key = 'ship:101'"
    ) == [{"distinct_arenas": 2, "iqr": 300}]

    repo.recompute_rating_baselines_from_scores(mode="rank_solo", min_ship_samples=1, min_class_samples=1)
    assert repo.get_active_rating_baselines(mode="rank_solo")["ship_raw_xp"][101]["median"] == 9_000
    refreshed = repo.recompute_rating_baselines_from_scores(min_ship_samples=2, min_class_samples=3)
    assert refreshed["snapshot_id"] != result["snapshot_id"]
    assert repo.get_active_rating_baselines()["snapshot_id"] == refreshed["snapshot_id"]
    assert repo.get_active_rating_baselines(mode="rank_solo")["snapshot_id"] is not None
    assert dbm.db.query(
        "SELECT is_active FROM rating_baseline_snapshots WHERE id = ?", [result["snapshot_id"]]
    ) == [{"is_active": 0}]


async def test_periodic_maintenance_retains_player_and_match_history(dbm: DatabaseManager) -> None:
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    now = int(time.time())
    old = now - 400 * 86400
    owner = accounts.create_email_account(
        email="captain@example.com", password_hash="unused", display_name="Captain", is_approved=True,
    )
    accounts.create_session(owner.id, device_name="expired")
    accounts.create_session(owner.id, device_name="current")
    accounts.save_live_match({
        "id": "old-match", "owner_account_id": owner.id, "ingest_idempotency_key": "first",
        "correlation_key": "roster", "realm": "na", "started_at": old, "created_at": old,
        "status": "completed",
    })
    accounts.upsert_cached_names("na", [(1, "Captain")])
    repo.upsert_account_stats_cache("na", 1, account_info={"nickname": "Captain"}, ships_stats=[], clan=None, fetched_at=old)
    accounts.upsert_player_match_scores([
        _score(1, old, 10_000_000),
        _score(2, now - 100 * 86400, 800),
    ])
    with dbm.db.transaction() as tx:
        tx.execute("UPDATE app_sessions SET expires_at = ? WHERE device_name = 'expired'", [old])
        tx.execute("UPDATE player_name_cache SET updated_at = ?", [old])
        tx.execute(
            "INSERT INTO tracked_accounts (realm, account_id, nickname) VALUES ('na', 1, 'Captain')"
        )
        tx.execute(
            "INSERT INTO daily_snapshots (realm, account_id, snapshot_date, summary_json, ships_json, created_at) VALUES ('na', 1, '2024-01-01', '{}', '{}', ?)", [old]
        )
        tx.execute(
            """
            INSERT INTO match_groups (id, realm, battle_type, battle_time, is_win, status, created_at)
            VALUES (1, 'na', 'pvp', ?, 1, 'posted', ?)
            """,
            [old, old],
        )
        tx.execute(
            """
            INSERT INTO battle_records (match_group_id, realm, account_id, nickname, ship_id,
                                        battle_type, battle_time, created_at)
            VALUES (1, 'na', 1, 'Captain', 101, 'pvp', ?, ?)
            """,
            [old, old],
        )
        tx.execute(
            """
            INSERT INTO radar_replay_results (roster_key, arena_unique_id, realm, match_started_at,
                                              game_build, constants_build, results_json, created_at, updated_at)
            VALUES ('roster', 1, 'na', ?, 1, 1, '{}', ?, ?)
            """,
            [old, old, old],
        )

    worker = WorkerRunner(
        Settings(), repo, SimpleNamespace(sync_reference_data=AsyncMock()),
        None, AsyncMock(), accounts_repo=accounts,
    )
    recompute = repo.recompute_rating_baselines_from_scores
    seen = []

    def run_refresh(**kwargs):
        seen.append(recompute(min_ship_samples=1, min_class_samples=1, **kwargs))

    async def sync_once():
        worker._stop.set()

    worker.poller.sync_reference_data.side_effect = sync_once
    repo.recompute_rating_baselines_from_scores = run_refresh
    await worker._periodic_reference_sync()

    assert seen[0]["sample_arenas"] == 1
    assert dbm.db.query("SELECT device_name FROM app_sessions") == [{"device_name": "current"}]
    assert dbm.db.query("SELECT nickname FROM player_name_cache") == [{"nickname": "Captain"}]
    assert repo.get_tracked_account("na", 1) is not None
    assert repo.get_account_stats_cache("na", 1) is None
    assert dbm.db.query("SELECT fetched_at FROM wg_account_stats_cache") == [{"fetched_at": old}]
    # Daily snapshots past the 60-day retention are pruned; per-battle history below is kept forever.
    assert repo.get_daily_snapshot_on_or_before("na", 1, "2024-01-01") is None
    assert len(repo.get_match_group_with_records(1)["records"]) == 1
    assert accounts.get_live_match_for_owner("old-match", owner.id) is not None
    assert accounts.get_replay_results("roster", 1) == {}
    assert [row["arena_unique_id"] for row in accounts.get_player_match_scores("na", 1)] == [2, 1]


def test_save_live_match_updates_rating_model_version(dbm: DatabaseManager) -> None:
    accounts = AccountsRepository(dbm)
    owner = accounts.create_email_account(
        email="captain@example.com", password_hash="unused", display_name="Captain", is_approved=True,
    )
    match = {
        "id": "match", "owner_account_id": owner.id, "ingest_idempotency_key": "first",
        "correlation_key": "roster", "realm": "na", "started_at": 100, "rating_model_version": "v1",
    }
    accounts.save_live_match(match)
    accounts.save_live_match({**match, "rating_model_version": "v2"})
    assert accounts.get_live_match_internal("match")["rating_model_version"] == "v2"


def test_pr_snapshot_dedups_unchanged_hash_and_prunes_old_snapshots(dbm: DatabaseManager) -> None:
    repo = Repository(dbm)
    vals = {1: ExpectedShipValues(1, 50000.0, 0.8, 50.0)}
    first = repo.upsert_pr_expected_snapshot(vals, content_hash="same_hash", fetched_at=100)
    assert first["activated"] is True
    second = repo.upsert_pr_expected_snapshot(vals, content_hash="same_hash", fetched_at=200)
    assert second["activated"] is False and second["reason"] == "unchanged_hash"
    assert dbm.db.query("SELECT COUNT(*) AS n FROM pr_baseline_snapshots")[0]["n"] == 1
    assert repo.get_pr_baseline_meta()["fetched_at"] == 200

    for i in range(8):
        repo.upsert_pr_expected_snapshot(vals, content_hash=f"hash_{i}", fetched_at=300 + i)
    assert dbm.db.query("SELECT COUNT(*) AS n FROM pr_baseline_snapshots")[0]["n"] <= 6


def test_rating_baselines_resist_single_account_poisoning(dbm: DatabaseManager) -> None:
    repo = Repository(dbm)
    accounts = AccountsRepository(dbm)
    poison_rows = [
        {
            "realm": "na",
            "roster_key": f"rk_{i}",
            "arena_unique_id": 1000 + i,
            "account_id": 99999,  # single account trying to poison baseline
            "model_version": "v2",
            "played_at": 100 + i,
            "ship_id": 777,
            "ship_type": "Destroyer",
            "tier": 10,
            "mode": "pvp",
            "signal_tier": "replay_verified",
            "actual_raw_xp": 4900,
            "actual_base_xp": 4900,
            "actual_impact_pr": 3000,
            "actual_classic_pr": 1000,
            "actual_rating_v2": 9.8,
            "lobby_median_raw_xp": 900.0,
            "short_game": False,
            "is_afk": False,
        }
        for i in range(40)
    ]
    accounts.upsert_player_match_scores(poison_rows)
    res = repo.recompute_rating_baselines_from_scores(min_ship_samples=30, min_class_samples=50)
    assert res["metric_count"] == 0
