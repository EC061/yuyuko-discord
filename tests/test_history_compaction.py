from __future__ import annotations

from pathlib import Path

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.history_compaction import compact_existing_history
from wows_bot.db.repository import Repository
from wows_bot.db.schema import DatabaseManager


def test_daily_snapshot_changes_keep_exact_history_and_month_checkpoints(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "history.db").open()
    repo = Repository(dbm)
    first = {sid: {"pvp": {"battles": sid, "damage_dealt": sid * 97}} for sid in range(1, 101)}

    def save(day, ships, timestamp=1):
        repo.save_ship_snapshots("na", 1, ships, last_battle_time=timestamp, daily_snapshot_date=day)

    def read(day):
        return repo.get_daily_snapshot_on_or_before("na", 1, day)

    try:
        save("2026-01-01", first)
        assert dbm.db.query("SELECT typeof(ships_json) AS kind FROM daily_snapshots")[0]["kind"] == "text"
        dbm.compact_history = True
        third = {**first, 5: {"rank_solo": {"battles": 1, "capture_points": 0}}}
        third.pop(9)
        third[6] = {"pvp": {"battles": 6.0, "damage_dealt": 582}}
        save("2026-01-03", third, 3)
        save("2026-01-03", {}, 4)  # Same-day retries keep the original observation.
        save("2026-01-02", first)  # A late insert cannot change the existing delta's base.
        save("2026-01-04", third)
        save("2026-02-01", third)
        for _ in range(2):
            compact_existing_history(dbm)
        assert read("2025-12-31")["ships"] == first
        assert read("2026-01-02")["ships"] == first
        assert read("2026-01-03") == {
            "snapshot_date": "2026-01-03",
            "summary": {"last_battle_time": 3},
            "ships": third,
        }
        assert isinstance(read("2026-01-03")["ships"][6]["pvp"]["battles"], float)
        assert read("2026-01-20")["ships"] == third
        assert read("2026-02-02")["ships"] == third
        assert dbm.db.query(
            "SELECT base_snapshot_date FROM daily_snapshots ORDER BY snapshot_date"
        ) == [
            {"base_snapshot_date": None},
            {"base_snapshot_date": "2026-01-01"},
            {"base_snapshot_date": "2026-01-01"},
            {"base_snapshot_date": "2026-01-03"},
            {"base_snapshot_date": None},
        ]
        assert dbm.db.query(
            "SELECT typeof(ships_json) AS kind FROM daily_snapshots WHERE snapshot_date = '2026-01-01'"
        ) == [{"kind": "blob"}]
    finally:
        dbm.close()


def test_compaction_shares_public_facts_and_preserves_owner_data(tmp_path: Path) -> None:
    path = tmp_path / "radar.db"
    dbm = DatabaseManager(path).open()
    accounts = AccountsRepository(dbm)
    first_owner, second_owner = [
        accounts.create_email_account(email=email, password_hash="test", display_name=email, is_approved=True)
        for email in ("first@example.com", "second@example.com")
    ]
    facts = {"post_source": "replay", "actual_damage": 9000, "actual_ribbons": {"hit": 20}}
    first = {
        "id": "first",
        "owner_account_id": first_owner.id,
        "ingest_idempotency_key": "one",
        "correlation_key": "roster",
        "realm": "na",
        "started_at": 1,
        "status": "completed",
        "coverage": {"replay_arena_unique_id": "9007199254740993"},
        "players": [
            {"nickname": "Captain", "is_self": True, "earned_credits": 90, "actual_rating": 9, **facts},
            {"nickname": "Mate", "is_self": False, **facts, "actual_damage": 1000},
        ],
    }
    second = {
        **first,
        "id": "second",
        "owner_account_id": second_owner.id,
        "players": [
            {"nickname": "Mate", "is_self": True, "earned_credits": 10, **facts, "actual_damage": 1000},
            {"nickname": "Captain", "is_self": False, "actual_rating": None, **facts},
        ],
    }
    results = {"private": {"1": {"credits": 90}}, "results": [facts] * 24}
    try:
        accounts.save_live_match(first)
        accounts.save_live_match(second)
        accounts.save_replay_results(
            "roster", realm="na", arena_unique_id=9007199254740993,
            game_build=1, constants_build=1, results=results, match_started_at=1,
        )
        original = accounts.list_recent_live_matches("na", since=0)
        dbm.compact_history = True
        for _ in range(2):
            compact_existing_history(dbm)
        assert accounts.list_recent_live_matches("na", since=0) == original
        assert accounts.get_live_match_for_owner("first", second_owner.id) is None
        assert accounts.get_replay_results("roster", 9007199254740993) == results
        assert accounts.list_replay_results_for_roster("roster", started_at=1) == [results]
        assert dbm.db.query("SELECT COUNT(*) AS n FROM radar_shared_players") == [{"n": 1}]
        assert dbm.db.query("SELECT typeof(results_json) AS kind FROM radar_replay_results") == [{"kind": "blob"}]

        # Readers read both formats with compact writes turned off. Updating one owner
        # and deleting the other releases the shared payload only after its last reference.
        dbm.compact_history = False
        assert accounts.get_live_match_by_idempotency(second_owner.id, "one")["players"] == second["players"]
        accounts.save_live_match(first)
        assert dbm.db.query("SELECT COUNT(*) AS n FROM radar_shared_players") == [{"n": 1}]
        accounts.delete_account_admin(second_owner.id, admin_actor="admin")
        assert dbm.db.query("SELECT COUNT(*) AS n FROM radar_shared_players") == [{"n": 0}]
        assert accounts.get_live_match_internal("first")["players"] == first["players"]
        assert accounts.get_replay_results("roster", 9007199254740993) == results
    finally:
        dbm.close()
