from __future__ import annotations

from pathlib import Path

from wows_bot.db.repository import Repository
from wows_bot.db.schema import DatabaseManager


def _ships(n: int) -> dict[int, dict]:
    # Only ship 1 changes between days, so the writer stores compact deltas.
    ships = {sid: {"pvp": {"battles": sid * 3, "damage_dealt": sid * 97}} for sid in range(1, 81)}
    ships[1] = {"pvp": {"battles": 100 + n, "damage_dealt": 9000 + n}}
    return ships


def _ints(ships: dict) -> dict[int, dict]:
    return {int(k): v for k, v in ships.items()}


def _dates(dbm: DatabaseManager, account_id: int) -> list[str]:
    return [r["snapshot_date"] for r in dbm.db.query(
        "SELECT snapshot_date FROM daily_snapshots WHERE account_id = ? ORDER BY snapshot_date", [account_id]
    )]


def _base(dbm: DatabaseManager, account_id: int, day: str) -> str | None:
    return dbm.db.query(
        "SELECT base_snapshot_date FROM daily_snapshots WHERE account_id = ? AND snapshot_date = ?",
        [account_id, day],
    )[0]["base_snapshot_date"]


def test_prune_drops_old_days_and_rematerialises_delta_chain(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "retention.db", compact_history=True).open()
    repo = Repository(dbm)

    def save(account_id: int, day: str, ships: dict) -> None:
        repo.save_ship_snapshots("na", account_id, ships, last_battle_time=1, daily_snapshot_date=day)

    try:
        # today=2026-05-10, keep 60 days -> cutoff 2026-03-11 (kept), 2026-03-10 and older dropped.
        days = [f"2026-03-{d:02d}" for d in range(1, 21)]
        for i, day in enumerate(days):
            save(1, day, _ships(i))
        # Late insert: two surviving rows end up referencing deleted bases.
        save(2, "2026-03-01", _ships(0))
        save(2, "2026-03-15", _ships(15))
        save(2, "2026-03-08", _ships(8))   # late insert, bases on 03-01
        save(2, "2026-03-12", _ships(12))  # bases on 03-08 (deleted); 03-15 still bases on 03-01
        save(3, "2026-01-05", _ships(1))   # entirely outside the window
        assert _base(dbm, 1, "2026-03-15") is not None
        assert _base(dbm, 2, "2026-03-15") == "2026-03-01"
        assert _base(dbm, 2, "2026-03-12") == "2026-03-08"

        deleted = repo.prune_daily_snapshots(keep_days=60, today="2026-05-10", batch_accounts=1)

        assert deleted == 10 + 2 + 1
        assert _dates(dbm, 1) == days[10:]
        assert _dates(dbm, 2) == ["2026-03-12", "2026-03-15"]
        assert _dates(dbm, 3) == []
        assert _base(dbm, 1, "2026-03-11") is None
        assert _base(dbm, 1, "2026-03-12") == "2026-03-11"  # untouched delta resolves through the new full row
        for i, day in enumerate(days[10:], start=10):
            assert repo.get_daily_snapshot_on_or_before("na", 1, day)["ships"] == _ints(_ships(i))
        assert repo.get_daily_snapshot_on_or_before("na", 2, "2026-03-12")["ships"] == _ints(_ships(12))
        assert repo.get_daily_snapshot_on_or_before("na", 2, "2026-03-15")["ships"] == _ints(_ships(15))
        # Lookback before the window falls back to the earliest retained day.
        assert repo.get_daily_snapshot_on_or_before("na", 1, "2026-03-01")["snapshot_date"] == "2026-03-11"

        assert repo.prune_daily_snapshots(keep_days=60, today="2026-05-10") == 0
        save(1, "2026-03-21", _ships(21))  # new snapshots keep chaining after a prune
        assert repo.get_daily_snapshot_on_or_before("na", 1, "2026-03-21")["ships"] == _ints(_ships(21))
    finally:
        dbm.close()


def test_on_or_before_lookup_respects_min_date(tmp_path: Path) -> None:
    dbm = DatabaseManager(tmp_path / "floor.db", compact_history=True).open()
    repo = Repository(dbm)
    try:
        for i, day in enumerate(["2026-01-01", "2026-03-15", "2026-03-20"]):
            repo.save_ship_snapshots("na", 1, _ships(i), last_battle_time=1, daily_snapshot_date=day)
        get = repo.get_daily_snapshot_on_or_before
        assert get("na", 1, "2026-03-11")["snapshot_date"] == "2026-01-01"  # unbounded (legacy)
        assert get("na", 1, "2026-03-11", min_date="2026-03-11")["snapshot_date"] == "2026-03-15"
        assert get("na", 1, "2026-03-18", min_date="2026-03-11")["snapshot_date"] == "2026-03-15"
        assert get("na", 1, "2026-03-18", min_date="2026-04-01") is None
    finally:
        dbm.close()
