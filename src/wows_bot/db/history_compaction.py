"""Rewrite existing history in bounded transactions using the current storage format."""

from __future__ import annotations

from typing import Any

from wows_bot.db.accounts_repo import AccountsRepository
from wows_bot.db.history_codec import decode_history, encode_history
from wows_bot.db.repository import Repository
from wows_bot.db.schema import DatabaseManager


def _compact_replay(tx: Any, row: dict[str, Any]) -> None:
    payload = encode_history(decode_history(row["results_json"]), compact=True)
    if isinstance(payload, bytes):
        tx.execute("UPDATE radar_replay_results SET results_json = ? WHERE rowid = ?", [payload, row["history_rowid"]])


def _compact_stats_cache(tx: Any, row: dict[str, Any]) -> None:
    payload = encode_history(decode_history(row["ships_stats_json"]), compact=True)
    if isinstance(payload, bytes):
        tx.execute("UPDATE wg_account_stats_cache SET ships_stats_json = ? WHERE rowid = ?", [payload, row["history_rowid"]])


def compact_existing_history(dbm: DatabaseManager) -> None:
    """Each batch is atomic. An interrupted run can safely restart from the beginning."""
    if not dbm.compact_history:
        raise ValueError("COMPACT_HISTORY must be enabled before compacting existing history")

    # Each cursor stops at the high-water mark captured before processing that table.
    # Normal application writes can continue between the short transactions.
    for table, predicate, rewrite in (
        ("daily_snapshots", "base_snapshot_date IS NULL AND typeof(ships_json) = 'text'",
         Repository(dbm).compact_daily_snapshot),
        ("live_matches", "shared_players_key IS NULL AND typeof(players_json) = 'text'",
         AccountsRepository(dbm).compact_live_match),
        ("radar_replay_results", "typeof(results_json) = 'text'", _compact_replay),
        ("wg_account_stats_cache", "typeof(ships_stats_json) = 'text'", _compact_stats_cache),
    ):
        last_rowid = dbm.db.query(f"SELECT MAX(rowid) AS last_id FROM {table}")[0]["last_id"]
        cursor = 0
        while last_rowid is not None and cursor < last_rowid:
            with dbm.db.transaction() as tx:
                rows = tx.query(
                    f"""
                    SELECT rowid AS history_rowid, * FROM {table}
                    WHERE rowid > ? AND rowid <= ? AND ({predicate}) ORDER BY rowid LIMIT 40
                    """,
                    [cursor, last_rowid],
                )
                if not rows:
                    break
                for row in rows:
                    rewrite(tx, row)
                cursor = rows[-1]["history_rowid"]
