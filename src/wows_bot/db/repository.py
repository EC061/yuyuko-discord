"""SQLite WAL repository + atomic Honker outbox operations."""

from __future__ import annotations

import json
import math
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from wows_bot.config import Language, Realm
from wows_bot.db.history_codec import decode_history, encode_history
from wows_bot.db.schema import DatabaseManager
from wows_bot.services.pr import ExpectedShipValues

# Retain the last fetched stats, while bounding how old a public cache response can be.
PUBLIC_STATS_MAX_FALLBACK_AGE_SECONDS = 14 * 86400
# Daily per-account snapshots older than this are pruned (per-battle data is kept forever).
DAILY_SNAPSHOT_RETENTION_DAYS = 60



class AccountAlreadyBoundError(ValueError):
    """Raised when a WG (realm, account_id) is already bound to a different owner."""


@dataclass(frozen=True, slots=True)
class UserBinding:
    id: int
    discord_user_id: str
    realm: Realm
    account_id: int
    nickname: str
    is_default: bool
    lang_override: str | None


@dataclass(frozen=True, slots=True)
class TrackedAccount:
    realm: Realm
    account_id: int
    nickname: str
    clan_id: int | None
    clan_tag: str | None
    last_battle_time: int
    last_polled_at: int
    baseline_seeded: bool
    hidden_profile: bool


@dataclass(frozen=True, slots=True)
class ShipMeta:
    ship_id: int
    name_en: str
    name_zh: str
    tier: int
    ship_type: str
    nation: str
    is_premium: bool
    is_special: bool
    icon_small: str
    icon_medium: str
    icon_large: str

    def display_name(self, lang: str = "zh") -> str:
        return self.name_zh if lang == "zh" and self.name_zh else self.name_en


@dataclass(frozen=True, slots=True)
class BattleRecordInput:
    realm: Realm
    account_id: int
    nickname: str
    clan_tag: str | None
    ship_id: int
    ship_tier: int
    battle_type: str
    battle_time: int
    battles_delta: int
    wins_delta: int
    survived_delta: int
    damage_delta: int
    frags_delta: int
    xp_delta: int
    spotting_delta: int
    potential_delta: int
    planes_delta: int
    main_hits_delta: int
    main_shots_delta: int
    pr_value: float


@dataclass(frozen=True, slots=True)
class CoalesceOutcome:
    match_group_id: int
    created_new_group: bool
    finalized_immediately: bool
    member_count: int
    expected_div_size: int


def _row_to_ship_meta(r: dict[str, Any]) -> ShipMeta:
    return ShipMeta(
        ship_id=int(r["ship_id"]),
        name_en=str(r["name_en"]),
        name_zh=str(r["name_zh"]),
        tier=int(r["tier"]),
        ship_type=str(r["ship_type"]),
        nation=str(r["nation"]),
        is_premium=bool(r["is_premium"]),
        is_special=bool(r["is_special"]),
        icon_small=str(r["icon_small"]),
        icon_medium=str(r["icon_medium"]),
        icon_large=str(r["icon_large"]),
    )


def _row_to_tracked(r: dict[str, Any]) -> TrackedAccount:
    return TrackedAccount(
        realm=r["realm"],
        account_id=int(r["account_id"]),
        nickname=str(r["nickname"]),
        clan_id=int(r["clan_id"]) if r["clan_id"] is not None else None,
        clan_tag=r["clan_tag"],
        last_battle_time=int(r["last_battle_time"]),
        last_polled_at=int(r["last_polled_at"]),
        baseline_seeded=bool(r["baseline_seeded"]),
        hidden_profile=bool(r["hidden_profile"]),
    )


def _row_to_binding(r: dict[str, Any]) -> UserBinding:
    return UserBinding(
        id=int(r["id"]),
        discord_user_id=str(r["discord_user_id"]),
        realm=r["realm"],
        account_id=int(r["account_id"]),
        nickname=str(r["nickname"]),
        is_default=bool(r["is_default"]),
        lang_override=r["lang_override"],
    )


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Repository:
    """High-level data access over SQLite WAL + Honker transactional outbox."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.dbm = db_manager

    @property
    def db(self):
        return self.dbm.db

    # ------------------------------------------------------------------
    # Worker heartbeat
    # ------------------------------------------------------------------
    def touch_heartbeat(self, status: str = "ok") -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO metadata (key, value, updated_at)
                VALUES ('heartbeat', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                [status, now],
            )

    # ------------------------------------------------------------------
    # Guild settings & language resolution
    # ------------------------------------------------------------------
    def get_guild_settings(self, guild_id: str) -> dict[str, Any] | None:
        rows = self.db.query(
            """
            SELECT guild_id, default_lang, auto_post_channel_id, auto_group_divisions, command_prefix
            FROM guild_settings
            WHERE guild_id = ?
            """,
            [guild_id],
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "guild_id": str(r["guild_id"]),
            "default_lang": str(r["default_lang"]),
            "auto_post_channel_id": r["auto_post_channel_id"],
            "auto_group_divisions": bool(r["auto_group_divisions"]),
            "command_prefix": str(r["command_prefix"]),
        }

    def upsert_guild_settings(
        self,
        guild_id: str,
        *,
        default_lang: Language | None = None,
        auto_post_channel_id: str | None = None,
        auto_group_divisions: bool | None = None,
        fallback_lang: Language = "zh",
    ) -> None:
        cur = self.get_guild_settings(guild_id) or {
            "default_lang": fallback_lang,
            "auto_post_channel_id": None,
            "auto_group_divisions": True,
            "command_prefix": "wws",
        }
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO guild_settings (
                    guild_id, default_lang, auto_post_channel_id, auto_group_divisions, command_prefix, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    default_lang = excluded.default_lang,
                    auto_post_channel_id = excluded.auto_post_channel_id,
                    auto_group_divisions = excluded.auto_group_divisions,
                    updated_at = excluded.updated_at
                """,
                [
                    guild_id,
                    default_lang if default_lang is not None else cur["default_lang"],
                    auto_post_channel_id if auto_post_channel_id is not None else cur["auto_post_channel_id"],
                    int(auto_group_divisions if auto_group_divisions is not None else cur["auto_group_divisions"]),
                    cur["command_prefix"],
                    now,
                ],
            )

    def seed_guild_auto_post_channel_if_unset(
        self, guild_id: str, channel_id: str, default_lang: Language = "zh"
    ) -> None:
        """Seed default auto-post channel only if no channel has been configured yet."""
        cur = self.get_guild_settings(guild_id)
        if cur is None or not cur["auto_post_channel_id"]:
            self.upsert_guild_settings(
                guild_id,
                auto_post_channel_id=channel_id,
                fallback_lang=default_lang,
            )

    def resolve_language(
        self,
        *,
        user_id: str | None = None,
        guild_id: str | None = None,
        fallback: Language = "zh",
    ) -> Language:
        if user_id:
            pref = self.db.query(
                "SELECT lang FROM user_preferences WHERE discord_user_id = ?",
                [user_id],
            )
            if pref and pref[0]["lang"] in ("zh", "en"):
                return pref[0]["lang"]
            rows = self.db.query(
                """
                SELECT lang_override FROM user_bindings
                WHERE discord_user_id = ? AND lang_override IS NOT NULL
                ORDER BY is_default DESC, updated_at DESC LIMIT 1
                """,
                [user_id],
            )
            if rows and rows[0]["lang_override"] in ("zh", "en"):
                return rows[0]["lang_override"]
        if guild_id:
            gs = self.get_guild_settings(guild_id)
            if gs is not None and gs["default_lang"] in ("zh", "en"):
                return gs["default_lang"]
        return fallback

    def set_user_language(self, user_id: str, lang: Language) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO user_preferences (discord_user_id, lang, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(discord_user_id) DO UPDATE SET
                    lang = excluded.lang,
                    updated_at = excluded.updated_at
                """,
                [user_id, lang, now],
            )
            tx.execute(
                "UPDATE user_bindings SET lang_override = ?, updated_at = ? WHERE discord_user_id = ?",
                [lang, now, user_id],
            )

    # ------------------------------------------------------------------
    # Bindings & Tracking Subscriptions
    # ------------------------------------------------------------------
    def bind_account(
        self,
        *,
        discord_user_id: str,
        realm: Realm,
        account_id: int,
        nickname: str,
        guild_id: str | None = None,
        auto_post_channel_id: str | None = None,
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            conflict = tx.query(
                """
                SELECT discord_user_id FROM user_bindings
                WHERE realm = ? AND account_id = ? AND discord_user_id != ?
                LIMIT 1
                """,
                [realm, int(account_id), discord_user_id],
            )
            if conflict:
                raise AccountAlreadyBoundError("account_already_bound")
            tx.execute(
                "UPDATE user_bindings SET is_default = 0, updated_at = ? WHERE discord_user_id = ?",
                [now, discord_user_id],
            )
            tx.execute(
                """
                INSERT INTO user_bindings (
                    discord_user_id, realm, account_id, nickname, is_default, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(discord_user_id, realm, account_id) DO UPDATE SET
                    nickname = excluded.nickname,
                    is_default = 1,
                    updated_at = excluded.updated_at
                """,
                [discord_user_id, realm, account_id, nickname, now, now],
            )
            tx.execute(
                """
                INSERT INTO tracked_accounts (realm, account_id, nickname)
                VALUES (?, ?, ?)
                ON CONFLICT(realm, account_id) DO UPDATE SET
                    nickname = excluded.nickname
                """,
                [realm, account_id, nickname],
            )
            if guild_id and auto_post_channel_id:
                tx.execute(
                    """
                    INSERT INTO tracked_subscriptions (
                        realm, account_id, guild_id, channel_id, subscribed_by_user_id, enabled, created_at
                    ) VALUES (?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(realm, account_id, channel_id) DO UPDATE SET
                        enabled = 1
                    """,
                    [realm, account_id, guild_id, auto_post_channel_id, discord_user_id, now],
                )

    def get_default_binding(self, discord_user_id: str) -> UserBinding | None:
        rows = self.db.query(
            """
            SELECT id, discord_user_id, realm, account_id, nickname, is_default, lang_override
            FROM user_bindings
            WHERE discord_user_id = ?
            ORDER BY is_default DESC, updated_at DESC
            LIMIT 1
            """,
            [discord_user_id],
        )
        return _row_to_binding(rows[0]) if rows else None

    def list_bindings(self, discord_user_id: str) -> list[UserBinding]:
        rows = self.db.query(
            """
            SELECT id, discord_user_id, realm, account_id, nickname, is_default, lang_override
            FROM user_bindings
            WHERE discord_user_id = ?
            ORDER BY is_default DESC, id ASC
            """,
            [discord_user_id],
        )
        return [_row_to_binding(r) for r in rows]

    def list_exclusive_account_ids(
        self, discord_user_id: str, realm: str, *, tx: Any | None = None
    ) -> set[int]:
        """Return WG account IDs on `realm` bound to `discord_user_id` and to no other owner."""
        conn = tx if tx is not None else self.db
        rows = conn.query(
            """
            SELECT ub.account_id
            FROM user_bindings ub
            WHERE ub.discord_user_id = ?
              AND ub.realm = ?
              AND NOT EXISTS (
                  SELECT 1 FROM user_bindings other
                  WHERE other.realm = ub.realm
                    AND other.account_id = ub.account_id
                    AND other.discord_user_id != ub.discord_user_id
              )
            """,
            [discord_user_id, realm],
        )
        return {int(r["account_id"]) for r in rows}

    def set_subscription(
        self,
        *,
        realm: Realm,
        account_id: int,
        nickname: str,
        guild_id: str,
        channel_id: str,
        user_id: str,
        enabled: bool,
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO tracked_accounts (realm, account_id, nickname)
                VALUES (?, ?, ?)
                ON CONFLICT(realm, account_id) DO UPDATE SET nickname = excluded.nickname
                """,
                [realm, account_id, nickname],
            )
            tx.execute(
                """
                INSERT INTO tracked_subscriptions (
                    realm, account_id, guild_id, channel_id, subscribed_by_user_id, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(realm, account_id, channel_id) DO UPDATE SET
                    enabled = excluded.enabled
                """,
                [realm, account_id, guild_id, channel_id, user_id, int(enabled), now],
            )

    def list_tracked_accounts(self, realm: Realm) -> list[TrackedAccount]:
        """List players who still have a binding, enabled subscription, or follow for polling."""
        rows = self.db.query(
            """
            SELECT realm, account_id, nickname, clan_id, clan_tag,
                   last_battle_time, last_polled_at, baseline_seeded, hidden_profile
            FROM tracked_accounts
            WHERE realm = ?
              AND account_id IN (SELECT account_id FROM active_tracked_accounts WHERE realm = ?)
            ORDER BY account_id ASC
            """,
            [realm, realm],
        )
        return [_row_to_tracked(r) for r in rows]

    def get_enabled_subscription_channels(
        self, realm: Realm, account_id: int, guild_id: str | None = None
    ) -> list[str]:
        """Return enabled auto-post channel IDs for an account (optionally scoped to a guild)."""
        if guild_id:
            rows = self.db.query(
                """
                SELECT channel_id FROM tracked_subscriptions
                WHERE realm = ? AND account_id = ? AND guild_id = ? AND enabled = 1
                ORDER BY channel_id ASC
                """,
                [realm, account_id, guild_id],
            )
        else:
            rows = self.db.query(
                """
                SELECT channel_id FROM tracked_subscriptions
                WHERE realm = ? AND account_id = ? AND enabled = 1
                ORDER BY channel_id ASC
                """,
                [realm, account_id],
            )
        return [str(r["channel_id"]) for r in rows]

    def list_related_tracked_account_ids(self, realm: Realm, account_id: int) -> list[int]:
        """Return other tracked account IDs sharing a subscribed channel/guild or clan."""
        rows = self.db.query(
            """
            SELECT DISTINCT ts2.account_id
            FROM tracked_subscriptions ts1
            JOIN tracked_subscriptions ts2
              ON ts2.realm = ts1.realm
             AND (ts2.channel_id = ts1.channel_id OR ts2.guild_id = ts1.guild_id)
            WHERE ts1.realm = ?
              AND ts1.account_id = ?
              AND ts1.enabled = 1
              AND ts2.enabled = 1
              AND ts2.account_id != ?
            """,
            [realm, account_id, account_id],
        )
        return [int(r["account_id"]) for r in rows]

    def get_tracked_account(self, realm: Realm, account_id: int) -> TrackedAccount | None:
        rows = self.db.query(
            """
            SELECT realm, account_id, nickname, clan_id, clan_tag,
                   last_battle_time, last_polled_at, baseline_seeded, hidden_profile
            FROM tracked_accounts
            WHERE realm = ? AND account_id = ?
            """,
            [realm, account_id],
        )
        return _row_to_tracked(rows[0]) if rows else None

    def update_tracked_account_poll_state(
        self,
        *,
        realm: Realm,
        account_id: int,
        nickname: str | None = None,
        clan_id: int | None = None,
        clan_tag: str | None = None,
        last_battle_time: int | None = None,
        baseline_seeded: bool | None = None,
        hidden_profile: bool | None = None,
    ) -> None:
        now = int(time.time())
        cur = self.get_tracked_account(realm, account_id)
        if cur is None:
            return
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE tracked_accounts
                SET nickname = ?,
                    clan_id = ?,
                    clan_tag = ?,
                    last_battle_time = ?,
                    last_polled_at = ?,
                    baseline_seeded = ?,
                    hidden_profile = ?
                WHERE realm = ? AND account_id = ?
                """,
                [
                    nickname if nickname is not None else cur.nickname,
                    clan_id if clan_id is not None else cur.clan_id,
                    clan_tag if clan_tag is not None else cur.clan_tag,
                    last_battle_time if last_battle_time is not None else cur.last_battle_time,
                    now,
                    int(baseline_seeded if baseline_seeded is not None else cur.baseline_seeded),
                    int(hidden_profile if hidden_profile is not None else cur.hidden_profile),
                    realm,
                    account_id,
                ],
            )

    # ------------------------------------------------------------------
    # Ship snapshots & daily snapshots
    # ------------------------------------------------------------------
    def get_ship_snapshots(self, realm: Realm, account_id: int) -> dict[int, dict[str, Any]]:
        rows = self.db.query(
            "SELECT ship_id, stats_json FROM ship_snapshots WHERE realm = ? AND account_id = ?",
            [realm, account_id],
        )
        return {int(r["ship_id"]): json.loads(r["stats_json"]) for r in rows}

    def save_ship_snapshots(
        self,
        realm: Realm,
        account_id: int,
        snapshots: dict[int, dict[str, Any]],
        *,
        last_battle_time: int,
        old_snapshots: dict[int, dict[str, Any]] | None = None,
        nickname: str | None = None,
        clan_id: int | None = None,
        clan_tag: str | None = None,
        mark_seeded: bool = True,
        daily_snapshot_date: str | None = None,
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            self._write_snapshots_in_tx(
                tx,
                realm=realm,
                account_id=account_id,
                snapshots=snapshots,
                old_snapshots=old_snapshots,
                last_battle_time=last_battle_time,
                nickname=nickname,
                clan_id=clan_id,
                clan_tag=clan_tag,
                mark_seeded=mark_seeded,
                daily_snapshot_date=daily_snapshot_date,
                now=now,
            )

    def _write_snapshots_in_tx(
        self,
        tx,
        *,
        realm: Realm,
        account_id: int,
        snapshots: dict[int, dict[str, Any]],
        old_snapshots: dict[int, dict[str, Any]] | None,
        last_battle_time: int,
        nickname: str | None,
        clan_id: int | None,
        clan_tag: str | None,
        mark_seeded: bool,
        daily_snapshot_date: str | None,
        now: int,
    ) -> None:
        for ship_id, stats in snapshots.items():
            if old_snapshots is not None and old_snapshots.get(ship_id) == stats:
                continue
            tx.execute(
                """
                INSERT INTO ship_snapshots (realm, account_id, ship_id, stats_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(realm, account_id, ship_id) DO UPDATE SET
                    stats_json = excluded.stats_json,
                    updated_at = excluded.updated_at
                """,
                [realm, account_id, ship_id, json.dumps(stats, separators=(",", ":")), now],
            )
        tx.execute(
            """
            UPDATE tracked_accounts
            SET nickname = COALESCE(?, nickname),
                clan_id = COALESCE(?, clan_id),
                clan_tag = COALESCE(?, clan_tag),
                last_battle_time = MAX(last_battle_time, ?),
                last_polled_at = ?,
                baseline_seeded = CASE WHEN ? = 1 THEN 1 ELSE baseline_seeded END,
                hidden_profile = 0
            WHERE realm = ? AND account_id = ?
            """,
            [
                nickname,
                clan_id,
                clan_tag,
                last_battle_time,
                now,
                int(mark_seeded),
                realm,
                account_id,
            ],
        )
        if daily_snapshot_date:
            exists = tx.query(
                """
                SELECT 1 AS ok FROM daily_snapshots
                WHERE realm = ? AND account_id = ? AND snapshot_date = ?
                """,
                [realm, account_id, daily_snapshot_date],
            )
            if not exists:
                payload, base_date = self._daily_snapshot_payload(
                    tx, realm, account_id, daily_snapshot_date, {str(k): v for k, v in snapshots.items()}
                )
                tx.execute(
                    """
                    INSERT INTO daily_snapshots (
                        realm, account_id, snapshot_date, summary_json, ships_json, created_at, base_snapshot_date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(realm, account_id, snapshot_date) DO NOTHING
                    """,
                    [
                        realm,
                        account_id,
                        daily_snapshot_date,
                        json.dumps({"last_battle_time": last_battle_time}, separators=(",", ":")),
                        payload,
                        now,
                        base_date,
                    ],
                )

    def _daily_snapshot_payload(
        self, tx: Any, realm: str, account_id: int, snapshot_date: str, ships: dict[str, Any],
    ) -> tuple[str | bytes, str | None]:
        full = encode_history(ships, compact=self.dbm.compact_history)
        if not self.dbm.compact_history:
            return full, None

        # Start a new checkpoint each UTC month. Late inserts never rebase existing days.
        previous = self._read_daily_snapshot(
            tx, realm, account_id, snapshot_date, month_start=snapshot_date[:7] + "-01",
        )
        if previous is None:
            return full, None
        base = previous["ships"]
        changes = {
            ship: value
            for ship, value in ships.items()
            if ship not in base or json.dumps(value, sort_keys=True) != json.dumps(base[ship], sort_keys=True)
        }
        removed = sorted(base.keys() - ships.keys())
        delta = encode_history([changes, removed], compact=True)
        delta_bytes = delta.encode() if isinstance(delta, str) else delta
        full_bytes = full.encode() if isinstance(full, str) else full
        if len(delta_bytes) + len(previous["snapshot_date"]) < len(full_bytes):
            return delta, previous["snapshot_date"]
        return full, None

    @staticmethod
    def _read_daily_snapshot(
        conn: Any,
        realm: str,
        account_id: int,
        target_date: str,
        *,
        month_start: str | None = None,
        min_date: str | None = None,
    ) -> dict[str, Any] | None:
        if month_start is None:
            # Newest snapshot on/before the target, else the earliest one; never older than `min_date`.
            target = """
                COALESCE(
                    (SELECT MAX(snapshot_date) FROM daily_snapshots
                     WHERE realm = ?1 AND account_id = ?2 AND snapshot_date <= ?3 AND snapshot_date >= ?4),
                    (SELECT MIN(snapshot_date) FROM daily_snapshots
                     WHERE realm = ?1 AND account_id = ?2 AND snapshot_date >= ?4)
                )
            """
            params = [realm, account_id, target_date, min_date or ""]
        else:
            target = """
                (SELECT MAX(snapshot_date) FROM daily_snapshots
                 WHERE realm = ?1 AND account_id = ?2 AND snapshot_date < ?3 AND snapshot_date >= ?4)
            """
            params = [realm, account_id, target_date, month_start]
        rows = conn.query(
            f"""
            WITH RECURSIVE chain AS (
                SELECT snapshot_date, summary_json, ships_json, base_snapshot_date
                FROM daily_snapshots
                WHERE realm = ?1 AND account_id = ?2 AND snapshot_date = {target}
                UNION ALL
                SELECT d.snapshot_date, d.summary_json, d.ships_json, d.base_snapshot_date
                FROM chain JOIN daily_snapshots d
                  ON d.realm = ?1 AND d.account_id = ?2 AND d.snapshot_date = chain.base_snapshot_date
                WHERE d.snapshot_date < chain.snapshot_date
            )
            SELECT * FROM chain ORDER BY snapshot_date ASC
            """,
            params,
        )
        if not rows:
            return None
        if rows[0]["base_snapshot_date"] is not None:
            raise ValueError("Daily snapshot is missing its base")
        ships = decode_history(rows[0]["ships_json"])
        for row in rows[1:]:
            changes, removed = decode_history(row["ships_json"])
            for ship in removed:
                ships.pop(ship, None)
            ships.update(changes)
        return {
            "snapshot_date": rows[-1]["snapshot_date"],
            "summary": json.loads(rows[-1]["summary_json"]),
            "ships": ships,
        }

    def get_daily_snapshot_on_or_before(
        self, realm: Realm, account_id: int, target_date: str, *, min_date: str | None = None
    ) -> dict[str, Any] | None:
        result = self._read_daily_snapshot(self.db, realm, account_id, target_date, min_date=min_date)
        if result is not None:
            result["ships"] = {int(k): v for k, v in result["ships"].items()}
        return result

    def prune_daily_snapshots(
        self,
        *,
        keep_days: int = DAILY_SNAPSHOT_RETENTION_DAYS,
        today: str | None = None,
        batch_accounts: int = 200,
    ) -> int:
        """Delete daily snapshots dated before `today - keep_days` (UTC). Returns rows deleted.

        Snapshots are delta-chained within a UTC month, so every surviving row whose direct base is
        about to be deleted is first rewritten as a full snapshot (ascending, so later deltas keep
        resolving through it). Candidates are recomputed inside each short write transaction, so a
        concurrent poll write or an interrupted run is safe; rerunning simply continues.
        Per-battle tables are never pruned.
        """
        today_date = (
            datetime.strptime(today, "%Y-%m-%d").date() if today else datetime.now(tz=UTC).date()
        )
        cutoff = (today_date - timedelta(days=max(1, int(keep_days)))).strftime("%Y-%m-%d")
        deleted = 0
        while True:
            accounts = self.db.query(
                """SELECT realm, account_id FROM daily_snapshots WHERE snapshot_date < ?
                   GROUP BY realm, account_id LIMIT ?""",
                [cutoff, max(1, int(batch_accounts))],
            )
            if not accounts:
                return deleted
            for acc in accounts:
                deleted += self._prune_account_daily_snapshots(acc["realm"], int(acc["account_id"]), cutoff)

    def _prune_account_daily_snapshots(self, realm: str, account_id: int, cutoff: str) -> int:
        with self.db.transaction() as tx:
            orphans = tx.query(
                """SELECT rowid AS history_rowid, snapshot_date FROM daily_snapshots
                   WHERE realm = ? AND account_id = ? AND snapshot_date >= ?
                     AND base_snapshot_date IS NOT NULL AND base_snapshot_date < ?
                   ORDER BY snapshot_date ASC""",
                [realm, account_id, cutoff, cutoff],
            )
            for row in orphans:
                full = self._read_daily_snapshot(tx, realm, account_id, row["snapshot_date"])
                if full is None or full["snapshot_date"] != row["snapshot_date"]:
                    raise ValueError("Daily snapshot chain could not be materialised")
                tx.execute(
                    "UPDATE daily_snapshots SET ships_json = ?, base_snapshot_date = NULL WHERE rowid = ?",
                    [encode_history(full["ships"], compact=self.dbm.compact_history), row["history_rowid"]],
                )
            count = int(tx.query(
                "SELECT COUNT(*) AS c FROM daily_snapshots WHERE realm = ? AND account_id = ? AND snapshot_date < ?",
                [realm, account_id, cutoff],
            )[0]["c"])
            tx.execute(
                "DELETE FROM daily_snapshots WHERE realm = ? AND account_id = ? AND snapshot_date < ?",
                [realm, account_id, cutoff],
            )
            return count

    def compact_daily_snapshot(self, tx: Any, row: dict[str, Any]) -> None:
        if row["base_snapshot_date"] is not None or isinstance(row["ships_json"], bytes):
            return
        payload, base_date = self._daily_snapshot_payload(
            tx, row["realm"], row["account_id"], row["snapshot_date"], decode_history(row["ships_json"])
        )
        tx.execute(
            "UPDATE daily_snapshots SET ships_json = ?, base_snapshot_date = ? WHERE rowid = ?",
            [payload, base_date, row["history_rowid"]],
        )

    # ------------------------------------------------------------------
    # Atomic Snapshot + Battle Recording + Division Coalescing + Honker Outbox
    # ------------------------------------------------------------------
    def commit_player_poll_and_coalesce(
        self,
        *,
        realm: Realm,
        account_id: int,
        new_snapshots: dict[int, dict[str, Any]],
        old_snapshots: dict[int, dict[str, Any]],
        deltas: list[BattleRecordInput],
        last_battle_time: int,
        nickname: str | None = None,
        clan_id: int | None = None,
        clan_tag: str | None = None,
        daily_snapshot_date: str | None = None,
        time_tolerance_s: int = 20,
        recheck_delay_s: int = 12,
        finalize_delay_s: int = 40,
        enqueue_jobs: bool = True,
    ) -> list[CoalesceOutcome]:
        """Atomically persist changed snapshots, daily baseline, battle records,
        division coalescing, and Honker outbox jobs in ONE SQLite WAL transaction.
        """
        now = int(time.time())
        outcomes: list[CoalesceOutcome] = []
        with self.db.transaction() as tx:
            self._write_snapshots_in_tx(
                tx,
                realm=realm,
                account_id=account_id,
                snapshots=new_snapshots,
                old_snapshots=old_snapshots,
                last_battle_time=last_battle_time,
                nickname=nickname,
                clan_id=clan_id,
                clan_tag=clan_tag,
                mark_seeded=True,
                daily_snapshot_date=daily_snapshot_date,
                now=now,
            )
            for rec in deltas:
                outcomes.append(
                    self._record_battle_in_tx(
                        tx,
                        rec,
                        now=now,
                        time_tolerance_s=time_tolerance_s,
                        recheck_delay_s=recheck_delay_s,
                        finalize_delay_s=finalize_delay_s,
                        enqueue_jobs=enqueue_jobs,
                    )
                )
        return outcomes

    def record_battle_and_coalesce(
        self,
        record: BattleRecordInput,
        *,
        time_tolerance_s: int = 20,
        recheck_delay_s: int = 12,
        finalize_delay_s: int = 40,
        enqueue_jobs: bool = True,
    ) -> CoalesceOutcome:
        now = int(time.time())
        with self.db.transaction() as tx:
            return self._record_battle_in_tx(
                tx,
                record,
                now=now,
                time_tolerance_s=time_tolerance_s,
                recheck_delay_s=recheck_delay_s,
                finalize_delay_s=finalize_delay_s,
                enqueue_jobs=enqueue_jobs,
            )

    def _record_battle_in_tx(
        self,
        tx,
        record: BattleRecordInput,
        *,
        now: int,
        time_tolerance_s: int,
        recheck_delay_s: int,
        finalize_delay_s: int,
        enqueue_jobs: bool,
    ) -> CoalesceOutcome:
        is_win = 1 if (record.battles_delta > 0 and record.wins_delta >= record.battles_delta) else 0
        expected_div = 2 if record.battle_type == "pvp_div2" else (3 if record.battle_type == "pvp_div3" else 1)
        is_division = expected_div > 1 and record.battles_delta == 1

        match_q = self.dbm.match_queue
        render_q = self.dbm.render_queue

        sub_rows = tx.query(
            """
            SELECT guild_id, channel_id FROM tracked_subscriptions
            WHERE realm = ? AND account_id = ? AND enabled = 1
            """,
            [record.realm, record.account_id],
        )
        player_channels = {str(r["channel_id"]) for r in sub_rows}
        player_guilds = {str(r["guild_id"]) for r in sub_rows}

        # Respect guild_settings.auto_group_divisions if disabled for all of this player's guilds
        if is_division and player_guilds:
            g_placeholders = ",".join("?" for _ in player_guilds)
            gs_rows = tx.query(
                f"SELECT auto_group_divisions FROM guild_settings WHERE guild_id IN ({g_placeholders})",
                [*player_guilds],
            )
            if gs_rows and all(not bool(r["auto_group_divisions"]) for r in gs_rows):
                is_division = False

        chosen_group_id: int | None = None
        current_members = 0

        if is_division:
            candidates = tx.query(
                """
                SELECT id, battle_time, min_tier, max_tier
                FROM match_groups
                WHERE status = 'collecting'
                  AND realm = ?
                  AND battle_type = ?
                  AND is_win = ?
                  AND ABS(battle_time - ?) <= ?
                ORDER BY ABS(battle_time - ?) ASC, id ASC
                """,
                [
                    record.realm,
                    record.battle_type,
                    is_win,
                    record.battle_time,
                    time_tolerance_s,
                    record.battle_time,
                ],
            )

            best_score = 0  # Require positive affinity (shared channel/guild or shared clan) to prevent cross-guild leaks!
            for cand in candidates:
                cand_id = int(cand["id"])
                min_t = int(cand["min_tier"])
                max_t = int(cand["max_tier"])

                if record.ship_tier > 0 and min_t > 0:
                    new_min = min(min_t, record.ship_tier)
                    new_max = max(max_t, record.ship_tier)
                    if new_max - new_min > 1:
                        continue

                members = tx.query(
                    "SELECT account_id, clan_tag FROM battle_records WHERE match_group_id = ?",
                    [cand_id],
                )
                member_ids = {int(m["account_id"]) for m in members}
                if record.account_id in member_ids:
                    continue
                if len(member_ids) >= expected_div:
                    continue

                score = 0
                if member_ids:
                    placeholders = ",".join("?" for _ in member_ids)
                    member_subs = tx.query(
                        f"""
                        SELECT guild_id, channel_id FROM tracked_subscriptions
                        WHERE realm = ? AND enabled = 1 AND account_id IN ({placeholders})
                        """,
                        [record.realm, *member_ids],
                    )
                    member_channels = {str(r["channel_id"]) for r in member_subs}
                    member_guilds = {str(r["guild_id"]) for r in member_subs}

                    if player_channels and member_channels:
                        # If both players have active channel subscriptions, require same channel or same guild
                        if player_channels & member_channels:
                            score += 200
                        elif player_guilds & member_guilds:
                            score += 100
                        else:
                            # Disjoint subscribed guilds -> NEVER merge strangers across guilds!
                            continue
                    elif not player_channels and not member_channels:
                        # Neither has channel subscriptions (e.g. unit/local test) -> require matching clan tag
                        member_clans = {str(m["clan_tag"]) for m in members if m["clan_tag"]}
                        if record.clan_tag and record.clan_tag in member_clans:
                            score += 50
                        else:
                            continue
                    else:
                        continue

                if score > best_score:
                    best_score = score
                    chosen_group_id = cand_id
                    current_members = len(member_ids)

        created_new = False
        finalized_now = False

        if chosen_group_id is None:
            created_new = True
            initial_status = "collecting" if is_division else "finalized"
            finalized_at = None if is_division else now
            tx.execute(
                """
                INSERT INTO match_groups (
                    realm, battle_type, battle_time, is_win, expected_div_size,
                    min_tier, max_tier, status, created_at, finalized_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    record.realm,
                    record.battle_type,
                    record.battle_time,
                    is_win,
                    expected_div,
                    record.ship_tier,
                    record.ship_tier,
                    initial_status,
                    now,
                    finalized_at,
                ],
            )
            chosen_group_id = int(tx.query("SELECT last_insert_rowid() AS id")[0]["id"])
            new_member_count = 1
            finalized_now = not is_division
        else:
            new_member_count = current_members + 1
            if record.ship_tier > 0:
                tx.execute(
                    """
                    UPDATE match_groups
                    SET min_tier = CASE WHEN min_tier = 0 THEN ? ELSE MIN(min_tier, ?) END,
                        max_tier = MAX(max_tier, ?)
                    WHERE id = ?
                    """,
                    [record.ship_tier, record.ship_tier, record.ship_tier, chosen_group_id],
                )
            if new_member_count >= expected_div:
                tx.execute(
                    """
                    UPDATE match_groups
                    SET status = 'finalized', finalized_at = ?
                    WHERE id = ? AND status = 'collecting'
                    """,
                    [now, chosen_group_id],
                )
                finalized_now = True

        tx.execute(
            """
            INSERT INTO battle_records (
                match_group_id, realm, account_id, nickname, clan_tag, ship_id, ship_tier,
                battle_type, battle_time, battles_delta, wins_delta, survived_delta,
                damage_delta, frags_delta, xp_delta, spotting_delta, potential_delta,
                planes_delta, main_hits_delta, main_shots_delta, pr_value, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                chosen_group_id,
                record.realm,
                record.account_id,
                record.nickname,
                record.clan_tag,
                record.ship_id,
                record.ship_tier,
                record.battle_type,
                record.battle_time,
                record.battles_delta,
                record.wins_delta,
                record.survived_delta,
                record.damage_delta,
                record.frags_delta,
                record.xp_delta,
                record.spotting_delta,
                record.potential_delta,
                record.planes_delta,
                record.main_hits_delta,
                record.main_shots_delta,
                record.pr_value,
                now,
            ],
        )

        if enqueue_jobs:
            if finalized_now and render_q is not None:
                render_q.enqueue(
                    {"type": "render_and_post", "match_group_id": chosen_group_id},
                    tx=tx,
                )
            elif created_new and is_division and match_q is not None:
                # Staggered fast rechecks across the collection window so lagging squadmates are caught
                recheck_delays: list[int] = [recheck_delay_s]
                second_recheck = min(finalize_delay_s - 18, recheck_delay_s * 2 + 6)
                if second_recheck > recheck_delays[-1]:
                    recheck_delays.append(second_recheck)
                third_recheck = min(finalize_delay_s - 10, recheck_delay_s * 4 + 12)
                if third_recheck > recheck_delays[-1]:
                    recheck_delays.append(third_recheck)
                for delay_s in recheck_delays:
                    match_q.enqueue(
                        {
                            "type": "fast_squad_recheck",
                            "realm": record.realm,
                            "match_group_id": chosen_group_id,
                            "source_account_id": record.account_id,
                        },
                        tx=tx,
                        delay=float(delay_s),
                    )
                match_q.enqueue(
                    {"type": "finalize_match_group", "match_group_id": chosen_group_id},
                    tx=tx,
                    delay=float(finalize_delay_s),
                )

        return CoalesceOutcome(
            match_group_id=chosen_group_id,
            created_new_group=created_new,
            finalized_immediately=finalized_now,
            member_count=new_member_count,
            expected_div_size=expected_div,
        )

    def finalize_match_group(self, match_group_id: int, *, enqueue_render: bool = True) -> bool:
        """Atomically transition collecting -> finalized. Returns False if already finalized."""
        now = int(time.time())
        render_q = self.dbm.render_queue
        with self.db.transaction() as tx:
            rows = tx.query(
                "SELECT status FROM match_groups WHERE id = ?",
                [match_group_id],
            )
            if not rows or rows[0]["status"] != "collecting":
                return False
            tx.execute(
                """
                UPDATE match_groups
                SET status = 'finalized', finalized_at = ?
                WHERE id = ? AND status = 'collecting'
                """,
                [now, match_group_id],
            )
            if enqueue_render and render_q is not None:
                render_q.enqueue(
                    {"type": "render_and_post", "match_group_id": match_group_id},
                    tx=tx,
                )
        return True

    def get_match_group_with_records(self, match_group_id: int) -> dict[str, Any] | None:
        g_rows = self.db.query(
            """
            SELECT id, realm, battle_type, battle_time, is_win, expected_div_size,
                   min_tier, max_tier, status, created_at, finalized_at, image_path
            FROM match_groups
            WHERE id = ?
            """,
            [match_group_id],
        )
        if not g_rows:
            return None
        g = g_rows[0]
        r_rows = self.db.query(
            """
            SELECT id, realm, account_id, nickname, clan_tag, ship_id, ship_tier,
                   battle_type, battle_time, battles_delta, wins_delta, survived_delta,
                   damage_delta, frags_delta, xp_delta, spotting_delta, potential_delta,
                   planes_delta, main_hits_delta, main_shots_delta, pr_value
            FROM battle_records
            WHERE match_group_id = ?
            ORDER BY damage_delta DESC, id ASC
            """,
            [match_group_id],
        )
        records = [
            {
                "id": int(r["id"]),
                "realm": r["realm"],
                "account_id": int(r["account_id"]),
                "nickname": r["nickname"],
                "clan_tag": r["clan_tag"],
                "ship_id": int(r["ship_id"]),
                "ship_tier": int(r["ship_tier"]),
                "battle_type": r["battle_type"],
                "battle_time": int(r["battle_time"]),
                "battles_delta": int(r["battles_delta"]),
                "wins_delta": int(r["wins_delta"]),
                "survived_delta": int(r["survived_delta"]),
                "damage_delta": int(r["damage_delta"]),
                "frags_delta": int(r["frags_delta"]),
                "xp_delta": int(r["xp_delta"]),
                "spotting_delta": int(r["spotting_delta"]),
                "potential_delta": int(r["potential_delta"]),
                "planes_delta": int(r["planes_delta"]),
                "main_hits_delta": int(r["main_hits_delta"]),
                "main_shots_delta": int(r["main_shots_delta"]),
                "pr_value": float(r["pr_value"]),
            }
            for r in r_rows
        ]
        return {
            "id": int(g["id"]),
            "realm": g["realm"],
            "battle_type": g["battle_type"],
            "battle_time": int(g["battle_time"]),
            "is_win": bool(g["is_win"]),
            "expected_div_size": int(g["expected_div_size"]),
            "min_tier": int(g["min_tier"]),
            "max_tier": int(g["max_tier"]),
            "status": g["status"],
            "created_at": int(g["created_at"]),
            "finalized_at": int(g["finalized_at"]) if g["finalized_at"] is not None else None,
            "image_path": g["image_path"],
            "records": records,
        }

    def get_latest_match_group_for_account(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        tracked = self.get_tracked_account(realm, account_id)
        if tracked and tracked.hidden_profile:
            return None
        rows = self.db.query(
            """
            SELECT match_group_id FROM battle_records
            WHERE realm = ? AND account_id = ?
            ORDER BY battle_time DESC, id DESC LIMIT 1
            """,
            [realm, account_id],
        )
        if not rows:
            return None
        return self.get_match_group_with_records(int(rows[0]["match_group_id"]))

    def get_target_channels_for_match_group(self, match_group_id: int) -> list[tuple[str, str]]:
        """Return deduplicated list of (guild_id, channel_id) subscribed to any player in group."""
        rows = self.db.query(
            """
            SELECT DISTINCT ts.guild_id, ts.channel_id
            FROM battle_records br
            JOIN tracked_subscriptions ts
              ON ts.realm = br.realm AND ts.account_id = br.account_id
            WHERE br.match_group_id = ? AND ts.enabled = 1
            """,
            [match_group_id],
        )
        return [(str(r["guild_id"]), str(r["channel_id"])) for r in rows]

    def disable_subscriptions_for_channel(self, channel_id: str) -> int:
        """Disable all tracked_subscriptions targeting a permanently deleted Discord channel."""
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE tracked_subscriptions SET enabled = 0 WHERE channel_id = ? AND enabled = 1",
                [str(channel_id)],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"])

    def claim_delivery_slot(
        self, match_group_id: int, channel_id: str, *, lease_seconds: int = 180
    ) -> bool:
        """Idempotently claim a (match_group_id, channel_id) slot with stale-lease recovery."""
        now = int(time.time())
        with self.db.transaction() as tx:
            existing = tx.query(
                """
                SELECT status, claimed_at FROM match_deliveries
                WHERE match_group_id = ? AND channel_id = ?
                """,
                [match_group_id, channel_id],
            )
            if existing:
                status = existing[0]["status"]
                claimed_at = int(existing[0]["claimed_at"] or 0)
                if status == "sent":
                    return False
                if status == "sending" and (now - claimed_at) < lease_seconds:
                    return False
                tx.execute(
                    """
                    UPDATE match_deliveries
                    SET status = 'sending', claimed_at = ?, error = NULL
                    WHERE match_group_id = ? AND channel_id = ?
                    """,
                    [now, match_group_id, channel_id],
                )
            else:
                tx.execute(
                    """
                    INSERT INTO match_deliveries (match_group_id, channel_id, status, claimed_at)
                    VALUES (?, ?, 'sending', ?)
                    """,
                    [match_group_id, channel_id, now],
                )
        return True

    def mark_delivery_result(
        self,
        match_group_id: int,
        channel_id: str,
        *,
        success: bool,
        message_id: str | None = None,
        error: str | None = None,
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE match_deliveries
                SET status = ?, message_id = ?, error = ?, delivered_at = ?
                WHERE match_group_id = ? AND channel_id = ?
                """,
                [
                    "sent" if success else "failed",
                    message_id,
                    error,
                    now if success else None,
                    match_group_id,
                    channel_id,
                ],
            )
            if success:
                tx.execute(
                    "UPDATE match_groups SET status = 'posted' WHERE id = ?",
                    [match_group_id],
                )

    # ------------------------------------------------------------------
    # Encyclopedia & PR Expected Values Cache
    # ------------------------------------------------------------------
    def upsert_ships(self, ships: list[ShipMeta], *, preserve_existing_zh: bool = False) -> None:
        now = int(time.time())
        name_zh_expr = (
            "CASE WHEN encyclopedia_ships.name_zh != '' THEN encyclopedia_ships.name_zh ELSE excluded.name_zh END"
            if preserve_existing_zh
            else "excluded.name_zh"
        )
        with self.db.transaction() as tx:
            for s in ships:
                tx.execute(
                    f"""
                    INSERT INTO encyclopedia_ships (
                        ship_id, name_en, name_zh, tier, ship_type, nation,
                        is_premium, is_special, icon_small, icon_medium, icon_large, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(ship_id) DO UPDATE SET
                        name_en = excluded.name_en,
                        name_zh = {name_zh_expr},
                        tier = CASE WHEN excluded.tier > 0 THEN excluded.tier ELSE encyclopedia_ships.tier END,
                        ship_type = CASE WHEN excluded.ship_type != '' THEN excluded.ship_type ELSE encyclopedia_ships.ship_type END,
                        nation = CASE WHEN excluded.nation != '' THEN excluded.nation ELSE encyclopedia_ships.nation END,
                        is_premium = excluded.is_premium,
                        is_special = excluded.is_special,
                        icon_small = CASE WHEN excluded.icon_small != '' THEN excluded.icon_small ELSE encyclopedia_ships.icon_small END,
                        icon_medium = CASE WHEN excluded.icon_medium != '' THEN excluded.icon_medium ELSE encyclopedia_ships.icon_medium END,
                        icon_large = CASE WHEN excluded.icon_large != '' THEN excluded.icon_large ELSE encyclopedia_ships.icon_large END,
                        updated_at = excluded.updated_at
                    """,
                    [
                        s.ship_id,
                        s.name_en,
                        s.name_zh,
                        s.tier,
                        s.ship_type,
                        s.nation,
                        int(s.is_premium),
                        int(s.is_special),
                        s.icon_small,
                        s.icon_medium,
                        s.icon_large,
                        now,
                    ],
                )

    def upsert_encyclopedia_ship_tags(self, tags_map: dict[int, dict[str, Any]]) -> None:
        if not tags_map:
            return
        now = int(time.time())
        with self.db.transaction() as tx:
            for sid, info in tags_map.items():
                tx.execute(
                    """
                    INSERT INTO encyclopedia_ship_tags (ship_id, vortex_group, tags_json, raw_name, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(ship_id) DO UPDATE SET
                        vortex_group = excluded.vortex_group,
                        tags_json = excluded.tags_json,
                        raw_name = excluded.raw_name,
                        updated_at = excluded.updated_at
                    """,
                    [
                        int(sid),
                        str(info.get("vortex_group") or ""),
                        json.dumps(info.get("tags") or [], ensure_ascii=False),
                        str(info.get("raw_name") or ""),
                        now,
                    ],
                )

    def get_ship_tags_map(self, ship_ids: list[int] | None = None) -> dict[int, dict[str, Any]]:
        if ship_ids is None:
            rows = self.db.query(
                "SELECT ship_id, vortex_group, tags_json, raw_name FROM encyclopedia_ship_tags"
            )
        elif not ship_ids:
            return {}
        else:
            placeholders = ",".join("?" for _ in ship_ids)
            rows = self.db.query(
                f"SELECT ship_id, vortex_group, tags_json, raw_name FROM encyclopedia_ship_tags WHERE ship_id IN ({placeholders})",
                ship_ids,
            )
        out: dict[int, dict[str, Any]] = {}
        for r in rows:
            try:
                tags = json.loads(str(r.get("tags_json") or "[]"))
                if not isinstance(tags, list):
                    tags = []
            except ValueError:
                tags = []
            out[int(r["ship_id"])] = {
                "vortex_group": str(r.get("vortex_group") or ""),
                "tags": tags,
                "raw_name": str(r.get("raw_name") or ""),
            }
        return out

    def get_ship(self, ship_id: int) -> ShipMeta | None:
        rows = self.db.query(
            """
            SELECT ship_id, name_en, name_zh, tier, ship_type, nation,
                   is_premium, is_special, icon_small, icon_medium, icon_large
            FROM encyclopedia_ships WHERE ship_id = ?
            """,
            [ship_id],
        )
        return _row_to_ship_meta(rows[0]) if rows else None

    def get_ships_map(self, ship_ids: list[int] | None = None) -> dict[int, ShipMeta]:
        if ship_ids is None:
            rows = self.db.query(
                """
                SELECT ship_id, name_en, name_zh, tier, ship_type, nation,
                       is_premium, is_special, icon_small, icon_medium, icon_large
                FROM encyclopedia_ships
                """
            )
        elif not ship_ids:
            return {}
        else:
            placeholders = ",".join("?" for _ in ship_ids)
            rows = self.db.query(
                f"""
                SELECT ship_id, name_en, name_zh, tier, ship_type, nation,
                       is_premium, is_special, icon_small, icon_medium, icon_large
                FROM encyclopedia_ships WHERE ship_id IN ({placeholders})
                """,
                ship_ids,
            )
        return {int(r["ship_id"]): _row_to_ship_meta(r) for r in rows}

    def search_ships(self, query: str, limit: int = 10) -> list[ShipMeta]:
        q = query.strip()
        if not q:
            return []
        like = f"%{_escape_like(q)}%"
        rows = self.db.query(
            """
            SELECT ship_id, name_en, name_zh, tier, ship_type, nation,
                   is_premium, is_special, icon_small, icon_medium, icon_large
            FROM encyclopedia_ships
            WHERE lower(name_en) = lower(?) OR lower(name_zh) = lower(?)
               OR lower(name_en) LIKE lower(?) ESCAPE '\\' OR lower(name_zh) LIKE lower(?) ESCAPE '\\'
            ORDER BY
                CASE WHEN lower(name_en) = lower(?) OR lower(name_zh) = lower(?) THEN 0 ELSE 1 END,
                tier DESC,
                name_en ASC
            LIMIT ?
            """,
            [q, q, like, like, q, q, limit],
        )
        return [_row_to_ship_meta(r) for r in rows]

    def upsert_pr_expected(self, values: dict[int, ExpectedShipValues]) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            for sid, v in values.items():
                tx.execute(
                    """
                    INSERT INTO pr_expected_values (ship_id, average_damage, average_frags, win_rate, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(ship_id) DO UPDATE SET
                        average_damage = excluded.average_damage,
                        average_frags = excluded.average_frags,
                        win_rate = excluded.win_rate,
                        updated_at = excluded.updated_at
                    """,
                    [sid, v.average_damage, v.average_frags, v.win_rate, now],
                )

    def get_pr_expected_map(self) -> dict[int, ExpectedShipValues]:
        rows = self.db.query(
            "SELECT ship_id, average_damage, average_frags, win_rate FROM pr_expected_values"
        )
        return {
            int(r["ship_id"]): ExpectedShipValues(
                int(r["ship_id"]),
                float(r["average_damage"]),
                float(r["average_frags"]),
                float(r["win_rate"]),
            )
            for r in rows
        }

    def upsert_pr_expected_values(self, values: dict[int, ExpectedShipValues]) -> None:
        self.upsert_pr_expected(values)

    def upsert_pr_expected_snapshot(
        self,
        values: dict[int, ExpectedShipValues],
        *,
        source: str = "wows_numbers",
        realm_scope: str = "global",
        mode: str = "pvp",
        fetched_at: int | None = None,
        content_hash: str = "",
        is_fallback: bool = False,
    ) -> dict[str, Any]:
        if not values:
            raise ValueError("PR baseline must contain expected ship values")
        for ship_id, value in values.items():
            if not (
                math.isfinite(value.average_damage) and value.average_damage >= 1.0
                and math.isfinite(value.average_frags) and value.average_frags >= 0.01
                and math.isfinite(value.win_rate) and 0 < value.win_rate <= 100
            ):
                raise ValueError(f"Invalid PR baseline values for ship {ship_id}")

        fetched_at = int(time.time()) if fetched_at is None else fetched_at
        scope = [source, realm_scope, mode]
        with self.db.transaction() as tx:
            active_rows = tx.query(
                """
                SELECT id, ship_count, is_fallback, content_hash FROM pr_baseline_snapshots
                WHERE source = ? AND realm_scope = ? AND mode = ? AND is_active = 1
                ORDER BY id DESC LIMIT 1
                """,
                scope,
            )
            if active_rows:
                active = active_rows[0]
                if not active["is_fallback"]:
                    if is_fallback:
                        return {"activated": False, "reason": "kept_existing_remote", "snapshot_id": active["id"]}
                    if active["ship_count"] > 100 and 2 * len(values) < active["ship_count"]:
                        return {"activated": False, "reason": "ship_count_regression", "snapshot_id": active["id"]}
                if (
                    content_hash
                    and active["content_hash"] == content_hash
                    and bool(active["is_fallback"]) == bool(is_fallback)
                    and int(active["ship_count"]) == len(values)
                ):
                    tx.execute(
                        "UPDATE pr_baseline_snapshots SET fetched_at = ? WHERE id = ?",
                        [fetched_at, active["id"]],
                    )
                    return {"activated": False, "reason": "unchanged_hash", "snapshot_id": active["id"]}

            tx.execute(
                """
                INSERT INTO pr_baseline_snapshots (
                    source, realm_scope, mode, fetched_at, content_hash, is_fallback, ship_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [*scope, fetched_at, content_hash, int(is_fallback), len(values)],
            )
            snapshot_id = tx.query("SELECT last_insert_rowid() AS id")[0]["id"]
            for ship_id, value in values.items():
                tx.execute(
                    """
                    INSERT INTO pr_baseline_ships (snapshot_id, ship_id, average_damage, average_frags, win_rate)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [snapshot_id, ship_id, value.average_damage, value.average_frags, value.win_rate],
                )
            tx.execute(
                """
                UPDATE pr_baseline_snapshots SET is_active = (id = ?)
                WHERE source = ? AND realm_scope = ? AND mode = ? AND (is_active = 1 OR id = ?)
                """,
                [snapshot_id, *scope, snapshot_id],
            )
            if (source, realm_scope, mode) == ("wows_numbers", "global", "pvp"):
                tx.execute("DELETE FROM pr_expected_values")
                tx.execute(
                    """
                    INSERT INTO pr_expected_values (ship_id, average_damage, average_frags, win_rate, updated_at)
                    SELECT ship_id, average_damage, average_frags, win_rate, ?
                    FROM pr_baseline_ships WHERE snapshot_id = ?
                    """,
                    [fetched_at, snapshot_id],
                )
            # Prune old inactive snapshots beyond the last 5 to prevent unbounded table growth.
            stale = tx.query(
                """
                SELECT id FROM pr_baseline_snapshots
                WHERE source = ? AND realm_scope = ? AND mode = ? AND is_active = 0
                ORDER BY id DESC LIMIT -1 OFFSET 5
                """,
                scope,
            )
            for row in stale:
                tx.execute("DELETE FROM pr_baseline_ships WHERE snapshot_id = ?", [row["id"]])
                tx.execute("DELETE FROM pr_baseline_snapshots WHERE id = ?", [row["id"]])
        return {"activated": True, "reason": "activated", "snapshot_id": snapshot_id}

    def get_pr_baseline_meta(
        self, *, source: str = "wows_numbers", realm_scope: str = "global", mode: str = "pvp"
    ) -> dict[str, Any] | None:
        rows = self.db.query(
            """
            SELECT id AS snapshot_id, source, realm_scope, mode, fetched_at,
                   content_hash, is_fallback, ship_count
            FROM pr_baseline_snapshots
            WHERE source = ? AND realm_scope = ? AND mode = ? AND is_active = 1
            ORDER BY id DESC LIMIT 1
            """,
            [source, realm_scope, mode],
        )
        if rows:
            return {**rows[0], "is_fallback": bool(rows[0]["is_fallback"])}
        if (source, realm_scope, mode) != ("wows_numbers", "global", "pvp"):
            return None
        legacy = self.db.query(
            """
            SELECT agg.fetched_at, agg.ship_count
            FROM (
                SELECT MAX(updated_at) AS fetched_at, COUNT(*) AS ship_count
                FROM pr_expected_values
            ) AS agg
            WHERE agg.ship_count > 0 AND NOT EXISTS (
                SELECT 1 FROM pr_baseline_snapshots
                WHERE source = 'wows_numbers' AND realm_scope = 'global' AND mode = 'pvp'
            )
            """
        )
        if not legacy:
            return None
        return {
            "snapshot_id": None, "source": source, "realm_scope": realm_scope, "mode": mode,
            "content_hash": "legacy", "is_fallback": False, **legacy[0],
        }

    def get_active_rating_baselines(
        self, *, model_version: str = "v2", realm_scope: str = "global", mode: str = "pvp"
    ) -> dict[str, Any]:
        rows = self.db.query(
            """
            WITH active AS (
                SELECT s.id FROM rating_baseline_snapshots s
                WHERE s.model_version = ? AND s.is_active = 1 AND EXISTS (
                    SELECT 1 FROM rating_baseline_metrics m
                    WHERE m.snapshot_id = s.id AND m.realm_scope = ? AND m.mode = ?
                )
                ORDER BY s.id DESC LIMIT 1
            )
            SELECT m.snapshot_id, m.metric, m.cohort_key, m.median, m.mean, m.sample_battles
            FROM active a JOIN rating_baseline_metrics m ON m.snapshot_id = a.id
            WHERE m.realm_scope = ? AND m.mode = ? AND m.match_top_tier = 0
            """,
            [model_version, realm_scope, mode, realm_scope, mode],
        )
        ship_raw_xp = {}
        class_tier_raw_xp = {}
        k_class = {}
        for row in rows:
            cohort, _, key = row["cohort_key"].partition(":")
            if row["metric"] == "k_class" and cohort == "class_k":
                k_class[key] = row["median"]
            elif row["metric"] == "raw_xp":
                stats = {name: row[name] for name in ("median", "mean", "sample_battles")}
                if cohort == "ship":
                    ship_raw_xp[int(key)] = stats
                elif cohort == "class_tier":
                    ship_type, _, tier = key.rpartition(":")
                    class_tier_raw_xp[(ship_type, int(tier))] = stats
        return {
            "snapshot_id": rows[0]["snapshot_id"] if rows else None,
            "ship_raw_xp": ship_raw_xp,
            "class_tier_raw_xp": class_tier_raw_xp,
            "k_class": k_class,
        }

    def recompute_rating_baselines_from_scores(
        self,
        *,
        model_version: str = "v2",
        mode: str = "pvp",
        min_ship_samples: int = 30,
        min_class_samples: int = 50,
        since_ts: int = 0,
    ) -> dict[str, Any]:
        rows = self.db.query(
            """
            WITH verified AS (
                SELECT realm, roster_key, arena_unique_id, account_id, ship_id, ship_type, tier,
                       actual_raw_xp, lobby_median_raw_xp,
                       ROW_NUMBER() OVER (
                           PARTITION BY realm, account_id, arena_unique_id,
                                        CASE WHEN arena_unique_id = 0 THEN roster_key END
                           ORDER BY played_at DESC, roster_key
                       ) AS position
                FROM radar_player_match_scores
                WHERE model_version = ? AND mode = ? AND signal_tier = 'replay_verified'
                  AND is_afk = 0 AND short_game = 0 AND actual_raw_xp > 0 AND played_at >= ?
            )
            SELECT * FROM verified WHERE position = 1
            """,
            [model_version, mode, since_ts],
        )
        arenas: set[tuple[str, int | str]] = set()
        cohorts: dict[tuple[str, str], list[tuple[float, tuple[str, int | str], int]]] = defaultdict(list)
        ship_ct: dict[int, tuple[str, int]] = {}
        for row in rows:
            arena = (row["realm"], row["arena_unique_id"] or row["roster_key"])
            xp = float(row["actual_raw_xp"])
            ship_type = row["ship_type"]
            acct_id = int(row["account_id"] or 0)
            arenas.add(arena)
            cohorts[(f"ship:{row['ship_id']}", "raw_xp")].append((xp, arena, acct_id))
            if ship_type and row["tier"] > 0:
                ship_ct[int(row["ship_id"])] = (ship_type, int(row["tier"]))
                cohorts[(f"class_tier:{ship_type}:{row['tier']}", "raw_xp")].append((xp, arena, acct_id))
            lobby_xp = row["lobby_median_raw_xp"]
            if ship_type and lobby_xp is not None and lobby_xp > 0 and math.isfinite(lobby_xp):
                cohorts[(f"class_k:{ship_type}", "k_class")].append((xp / lobby_xp, arena, acct_id))

        # Compute class_tier medians first so ship medians can be clamped against poisoned outliers.
        ct_medians: dict[tuple[str, int], float] = {}
        for (cohort, metric), samples in cohorts.items():
            if metric == "raw_xp" and cohort.startswith("class_tier:") and len(samples) >= min_class_samples:
                _, _, rest = cohort.partition(":")
                st, _, tier_s = rest.rpartition(":")
                ct_medians[(st, int(tier_s))] = statistics.median([v for v, _, _ in samples])

        metrics = []
        for (cohort, metric), samples in cohorts.items():
            minimum = min_ship_samples if cohort.startswith("ship:") else min_class_samples
            if len(samples) < minimum:
                continue
            # Require arena diversity and cap any single account's share to resist baseline poisoning.
            distinct_arenas = len({arena for _, arena, _ in samples})
            min_arenas = max(1, min(10, minimum // 3))
            if distinct_arenas < min_arenas:
                continue
            per_acct_cap = max(5, minimum // 3)
            acct_counts: dict[int, int] = defaultdict(int)
            capped_vals: list[float] = []
            for value, _arena, acct_id in samples:
                if acct_counts[acct_id] >= per_acct_cap:
                    continue
                acct_counts[acct_id] += 1
                capped_vals.append(value)
            if len(capped_vals) < minimum:
                continue
            median_val = statistics.median(capped_vals)
            if metric == "k_class":
                median_val = max(0.75, min(1.35, median_val))
            elif metric == "raw_xp" and cohort.startswith("ship:"):
                sid = int(cohort.partition(":")[2])
                ct_key = ship_ct.get(sid)
                if ct_key and ct_key in ct_medians:
                    ref = ct_medians[ct_key]
                    median_val = max(0.55 * ref, min(1.65 * ref, median_val))
                else:
                    median_val = max(250.0, min(2200.0, median_val))
            quartiles = statistics.quantiles(capped_vals, method="inclusive") if len(capped_vals) > 1 else (0, 0, 0)
            metrics.append(
                (cohort, metric, len(capped_vals), distinct_arenas,
                 median_val, statistics.fmean(capped_vals), quartiles[2] - quartiles[0])
            )

        if not metrics:
            active = self.get_active_rating_baselines(model_version=model_version, mode=mode)
            return {"snapshot_id": active["snapshot_id"], "sample_arenas": len(arenas), "metric_count": 0}

        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE rating_baseline_snapshots SET is_active = 0
                WHERE model_version = ? AND is_active = 1 AND EXISTS (
                    SELECT 1 FROM rating_baseline_metrics m
                    WHERE m.snapshot_id = rating_baseline_snapshots.id
                      AND m.realm_scope = 'global' AND m.mode = ?
                )
                """,
                [model_version, mode],
            )
            tx.execute(
                """
                INSERT INTO rating_baseline_snapshots (model_version, created_at, sample_arenas, is_active)
                VALUES (?, ?, ?, 1)
                """,
                [model_version, int(time.time()), len(arenas)],
            )
            snapshot_id = tx.query("SELECT last_insert_rowid() AS id")[0]["id"]
            for metric_row in metrics:
                tx.execute(
                    """
                    INSERT INTO rating_baseline_metrics (
                        snapshot_id, mode, cohort_key, metric, sample_battles,
                        distinct_arenas, median, mean, iqr
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [snapshot_id, mode, *metric_row],
                )
            stale = tx.query(
                """
                SELECT id FROM rating_baseline_snapshots
                WHERE model_version = ? AND is_active = 0
                ORDER BY id DESC LIMIT -1 OFFSET 5
                """,
                [model_version],
            )
            for row in stale:
                tx.execute("DELETE FROM rating_baseline_metrics WHERE snapshot_id = ?", [row["id"]])
                tx.execute("DELETE FROM rating_baseline_snapshots WHERE id = ?", [row["id"]])
        return {"snapshot_id": snapshot_id, "sample_arenas": len(arenas), "metric_count": len(metrics)}

    def get_local_ship_leaderboard(self, realm: Realm, ship_id: int, limit: int = 15) -> list[dict[str, Any]]:
        """Local tracked-player leaderboard fallback (excludes hidden profiles)."""
        rows = self.db.query(
            """
            SELECT ta.account_id, ta.nickname, ta.clan_tag, ss.stats_json
            FROM ship_snapshots ss
            JOIN tracked_accounts ta
              ON ta.realm = ss.realm AND ta.account_id = ss.account_id
            WHERE ss.realm = ? AND ss.ship_id = ? AND ta.hidden_profile = 0 AND ta.baseline_seeded = 1
              AND ss.account_id IN (SELECT account_id FROM active_tracked_accounts WHERE realm = ?)
            """,
            [realm, ship_id, realm],
        )
        entries: list[dict[str, Any]] = []
        for r in rows:
            stats = json.loads(r["stats_json"])
            pvp = stats.get("pvp") or {}
            battles = int(pvp.get("battles") or 0)
            if battles <= 0:
                continue
            wins = int(pvp.get("wins") or 0)
            dmg = int(pvp.get("damage_dealt") or 0)
            frags = int(pvp.get("frags") or 0)
            xp = int(pvp.get("xp") or 0)
            entries.append(
                {
                    "account_id": int(r["account_id"]),
                    "nickname": str(r["nickname"]),
                    "clan_tag": str(r["clan_tag"] or ""),
                    "battles": battles,
                    "win_rate": round(wins / battles * 100.0, 2),
                    "avg_damage": round(dmg / battles, 1),
                    "avg_frags": round(frags / battles, 2),
                    "avg_xp": round(xp / battles, 1),
                    "pr": 0,
                }
            )
        entries.sort(key=lambda e: (e["avg_damage"], e["win_rate"]), reverse=True)
        return entries[:limit]

    # ------------------------------------------------------------------
    # Persistent WG Public Account Stats Cache (Stale-While-Revalidate)
    # ------------------------------------------------------------------
    def get_account_stats_cache(self, realm: Realm, account_id: int) -> dict[str, Any] | None:
        rows = self.db.query(
            """
            SELECT account_info_json, ships_stats_json, clan_json, fetched_at
            FROM wg_account_stats_cache
            WHERE realm = ? AND account_id = ? AND fetched_at >= ?
            """,
            [realm, int(account_id), int(time.time()) - PUBLIC_STATS_MAX_FALLBACK_AGE_SECONDS],
        )
        if not rows:
            return None
        r = rows[0]
        try:
            account_info = json.loads(r["account_info_json"])
            ships_stats = decode_history(r["ships_stats_json"])
            clan = json.loads(r["clan_json"]) if r["clan_json"] else None
        except (TypeError, ValueError):
            return None
        if not isinstance(account_info, dict) or not isinstance(ships_stats, list):
            return None
        if clan is not None and not isinstance(clan, dict):
            clan = None
        return {
            "account_info": account_info,
            "ships_stats": ships_stats,
            "clan": clan,
            "fetched_at": int(r["fetched_at"]),
        }

    def get_previous_ship_battle_time(
        self,
        realm: Realm,
        account_id: int,
        ship_id: int,
        *,
        before_battle_time: int,
    ) -> int | None:
        rows = self.db.query(
            """
            SELECT MAX(battle_time) AS prev_bt
            FROM battle_records
            WHERE realm = ? AND account_id = ? AND ship_id = ? AND battle_time < ?
            """,
            [realm, int(account_id), int(ship_id), int(before_battle_time)],
        )
        if not rows or rows[0]["prev_bt"] is None:
            return None
        return int(rows[0]["prev_bt"])

    def get_account_stats_cache_clan(
        self, realm: Realm, account_id: int
    ) -> tuple[bool, dict[str, Any] | None]:
        """Lightweight read of only `clan_json` (avoids parsing full `ships_stats_json`)."""
        rows = self.db.query(
            """
            SELECT clan_json
            FROM wg_account_stats_cache
            WHERE realm = ? AND account_id = ? AND fetched_at >= ?
            """,
            [realm, int(account_id), int(time.time()) - PUBLIC_STATS_MAX_FALLBACK_AGE_SECONDS],
        )
        if not rows:
            return False, None
        raw = rows[0]["clan_json"]
        if not raw:
            return True, None
        try:
            clan = json.loads(raw)
        except Exception:
            return True, None
        return True, clan if isinstance(clan, dict) else None

    def upsert_account_stats_cache(
        self,
        realm: Realm,
        account_id: int,
        *,
        account_info: dict[str, Any],
        ships_stats: list[dict[str, Any]],
        clan: dict[str, Any] | None,
        fetched_at: int | None = None,
    ) -> int:
        ts = int(time.time()) if fetched_at is None else int(fetched_at)
        info_json = json.dumps(account_info, separators=(",", ":"))
        ships_json = encode_history(ships_stats, compact=self.dbm.compact_history)
        clan_json = json.dumps(clan, separators=(",", ":")) if clan is not None else None
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO wg_account_stats_cache (
                    realm, account_id, account_info_json, ships_stats_json, clan_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(realm, account_id) DO UPDATE SET
                    account_info_json = excluded.account_info_json,
                    ships_stats_json = excluded.ships_stats_json,
                    clan_json = excluded.clan_json,
                    fetched_at = excluded.fetched_at
                WHERE excluded.fetched_at >= wg_account_stats_cache.fetched_at
                """,
                [realm, int(account_id), info_json, ships_json, clan_json, ts],
            )
        return ts

    def update_account_stats_cache_ships(
        self,
        realm: Realm,
        account_id: int,
        *,
        ships_stats: list[dict[str, Any]],
        clan: dict[str, Any] | None = None,
        update_clan: bool = False,
        last_battle_time: int | None = None,
        nickname: str | None = None,
        fetched_at: int | None = None,
    ) -> bool:
        """Atomically refresh ships_stats (and optionally clan/last_battle_time) on an existing non-hidden cache entry."""
        ts = int(time.time()) if fetched_at is None else int(fetched_at)
        ships_json = encode_history(ships_stats, compact=self.dbm.compact_history)
        with self.db.transaction() as tx:
            tracked = tx.query(
                "SELECT hidden_profile FROM tracked_accounts WHERE realm = ? AND account_id = ?",
                [realm, int(account_id)],
            )
            if tracked and int(tracked[0]["hidden_profile"] or 0) == 1:
                tx.execute(
                    "DELETE FROM wg_account_stats_cache WHERE realm = ? AND account_id = ?",
                    [realm, int(account_id)],
                )
                return False
            rows = tx.query(
                """
                SELECT account_info_json, clan_json, fetched_at
                FROM wg_account_stats_cache
                WHERE realm = ? AND account_id = ?
                """,
                [realm, int(account_id)],
            )
            if not rows:
                return False
            existing_fetched_at = int(rows[0]["fetched_at"])
            if ts < existing_fetched_at:
                return False
            try:
                info = json.loads(rows[0]["account_info_json"])
            except Exception:
                return False
            if not isinstance(info, dict) or info.get("hidden_profile"):
                return False
            if last_battle_time is not None and last_battle_time > int(info.get("last_battle_time") or 0):
                info["last_battle_time"] = int(last_battle_time)
            if nickname:
                info["nickname"] = str(nickname)
            info_json = json.dumps(info, separators=(",", ":"))
            clan_json = (
                (json.dumps(clan, separators=(",", ":")) if clan is not None else None)
                if update_clan
                else rows[0]["clan_json"]
            )
            tx.execute(
                """
                UPDATE wg_account_stats_cache
                SET account_info_json = ?,
                    ships_stats_json = ?,
                    clan_json = ?,
                    fetched_at = ?
                WHERE realm = ? AND account_id = ? AND fetched_at <= ?
                """,
                [info_json, ships_json, clan_json, ts, realm, int(account_id), ts],
            )
        return True

    def delete_account_stats_cache(self, realm: Realm, account_id: int) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM wg_account_stats_cache WHERE realm = ? AND account_id = ?",
                [realm, int(account_id)],
            )
