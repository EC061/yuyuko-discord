"""SQLite persistence for WG OpenID authorizations, encrypted port snapshots, and festive preferences."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

from wows_bot.config import CurrencyCode, Realm
from wows_bot.db.schema import DatabaseManager


@dataclass(slots=True)
class WgAuthorizationRow:
    id: str
    origin: str
    wg_application_id_hash: str
    realm: Realm
    wg_account_id: int
    nickname: str
    owner_key: str
    token_kid: str
    token_ct: str
    token_expires_at: int
    token_gen: int
    status: str
    last_used_at: int
    last_prolonged_at: int
    prolong_fail_count: int
    first_invalid_at: int | None
    last_transferred_at: int
    lease_owner: str
    lease_until: int
    created_at: int
    updated_at: int


@dataclass(slots=True)
class WgSnapshotRow:
    realm: Realm
    wg_account_id: int
    authorization_id: str
    payload_kid: str
    payload_ct: str
    ship_count: int
    fetched_at: int


def _row_to_auth(row: dict[str, Any]) -> WgAuthorizationRow:
    return WgAuthorizationRow(
        id=str(row["id"]),
        origin=str(row.get("origin") or "prod"),
        wg_application_id_hash=str(row.get("wg_application_id_hash") or ""),
        realm=row["realm"],
        wg_account_id=int(row["wg_account_id"]),
        nickname=str(row.get("nickname") or ""),
        owner_key=str(row["owner_key"]),
        token_kid=str(row["token_kid"]),
        token_ct=str(row["token_ct"]),
        token_expires_at=int(row["token_expires_at"]),
        token_gen=int(row["token_gen"]),
        status=str(row["status"]),
        last_used_at=int(row.get("last_used_at") or 0),
        last_prolonged_at=int(row.get("last_prolonged_at") or 0),
        prolong_fail_count=int(row.get("prolong_fail_count") or 0),
        first_invalid_at=int(row["first_invalid_at"]) if row.get("first_invalid_at") is not None else None,
        last_transferred_at=int(row.get("last_transferred_at") or 0),
        lease_owner=str(row.get("lease_owner") or ""),
        lease_until=int(row.get("lease_until") or 0),
        created_at=int(row["created_at"]),
        updated_at=int(row["updated_at"]),
    )


def _row_to_snapshot(row: dict[str, Any]) -> WgSnapshotRow:
    return WgSnapshotRow(
        realm=row["realm"],
        wg_account_id=int(row["wg_account_id"]),
        authorization_id=str(row["authorization_id"]),
        payload_kid=str(row["payload_kid"]),
        payload_ct=str(row["payload_ct"]),
        ship_count=int(row.get("ship_count") or 0),
        fetched_at=int(row["fetched_at"]),
    )


class WgAuthRepository:
    """Owner-scoped repository for permanent WG OpenID tokens, snapshots, and festive prefs."""

    MAX_AUTHS_PER_OWNER = 6
    TRANSFER_COOLDOWN_SECONDS = 24 * 3600

    def __init__(self, dbm: DatabaseManager) -> None:
        self.dbm = dbm

    @property
    def db(self):
        return self.dbm.db

    # ------------------------------------------------------------------
    # Owner Key Helpers (dual-key fallback for shared v6 prod / v7 staging DB)
    # ------------------------------------------------------------------
    @staticmethod
    def candidate_owner_keys(primary_owner_key: str, fallback_owner_key: str | None = None) -> list[str]:
        keys = [primary_owner_key]
        if fallback_owner_key and fallback_owner_key != primary_owner_key:
            keys.append(fallback_owner_key)
        return keys

    # ------------------------------------------------------------------
    # Festive Preferences (Currency)
    # ------------------------------------------------------------------
    def get_preferred_currency(
        self,
        owner_key: str,
        *,
        fallback_owner_key: str | None = None,
    ) -> tuple[CurrencyCode, int]:
        keys = self.candidate_owner_keys(owner_key, fallback_owner_key)
        placeholders = ",".join("?" for _ in keys)
        rows = self.db.query(
            f"SELECT owner_key, preferred_currency, updated_at FROM user_festive_preferences WHERE owner_key IN ({placeholders})",
            keys,
        )
        by_key = {str(r["owner_key"]): r for r in rows}
        for k in keys:
            if k in by_key:
                cur = str(by_key[k]["preferred_currency"])
                if cur in ("USD", "EUR", "CNY", "JPY"):
                    return cur, int(by_key[k]["updated_at"])  # type: ignore[return-value]
        return "USD", 0

    def set_preferred_currency(
        self,
        owner_key: str,
        currency: CurrencyCode,
        *,
        fallback_owner_key: str | None = None,
    ) -> int:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO user_festive_preferences (owner_key, preferred_currency, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(owner_key) DO UPDATE SET
                    preferred_currency = excluded.preferred_currency,
                    updated_at = excluded.updated_at
                """,
                [owner_key, currency, now],
            )
            if fallback_owner_key and fallback_owner_key != owner_key:
                tx.execute("DELETE FROM user_festive_preferences WHERE owner_key = ?", [fallback_owner_key])
        return now

    # ------------------------------------------------------------------
    # WG Authorizations CRUD, Leasing & CAS
    # ------------------------------------------------------------------
    def get_by_wg_account(self, realm: Realm, wg_account_id: int) -> WgAuthorizationRow | None:
        rows = self.db.query(
            "SELECT * FROM wg_authorizations WHERE realm = ? AND wg_account_id = ?",
            [realm, int(wg_account_id)],
        )
        return _row_to_auth(rows[0]) if rows else None

    def get_by_id(self, row_id: str) -> WgAuthorizationRow | None:
        rows = self.db.query("SELECT * FROM wg_authorizations WHERE id = ?", [row_id])
        return _row_to_auth(rows[0]) if rows else None

    def get_for_owner(
        self,
        owner_key: str,
        realm: Realm,
        wg_account_id: int,
        *,
        fallback_owner_key: str | None = None,
    ) -> WgAuthorizationRow | None:
        keys = self.candidate_owner_keys(owner_key, fallback_owner_key)
        placeholders = ",".join("?" for _ in keys)
        rows = self.db.query(
            f"""
            SELECT * FROM wg_authorizations
            WHERE realm = ? AND wg_account_id = ? AND owner_key IN ({placeholders})
            """,
            [realm, int(wg_account_id), *keys],
        )
        return _row_to_auth(rows[0]) if rows else None

    def list_for_owner(
        self,
        owner_key: str,
        *,
        fallback_owner_key: str | None = None,
    ) -> list[WgAuthorizationRow]:
        keys = self.candidate_owner_keys(owner_key, fallback_owner_key)
        placeholders = ",".join("?" for _ in keys)
        rows = self.db.query(
            f"""
            SELECT * FROM wg_authorizations
            WHERE owner_key IN ({placeholders})
            ORDER BY updated_at DESC
            """,
            keys,
        )
        return [_row_to_auth(r) for r in rows]

    def count_for_owner(self, owner_key: str) -> int:
        rows = self.db.query(
            "SELECT COUNT(*) AS cnt FROM wg_authorizations WHERE owner_key = ?",
            [owner_key],
        )
        return int(rows[0]["cnt"]) if rows else 0

    def acquire_lease(
        self,
        row_id: str,
        *,
        lease_owner: str,
        ttl_seconds: int = 60,
        allowed_origin: str | None = None,
    ) -> WgAuthorizationRow | None:
        """Atomically acquire a non-reentrant pre-call lease before invoking WG prolongate/logout/transfer."""
        now = int(time.time())
        until = now + max(10, ttl_seconds)
        with self.db.transaction() as tx:
            cur_rows = tx.query(
                "SELECT origin, lease_owner, lease_until FROM wg_authorizations WHERE id = ?",
                [row_id],
            )
            if not cur_rows:
                return None
            cur_origin = str(cur_rows[0]["origin"] or "")
            if allowed_origin is not None and cur_origin != allowed_origin:
                return None
            cur_owner = str(cur_rows[0]["lease_owner"] or "")
            cur_until = int(cur_rows[0]["lease_until"] or 0)
            if cur_owner and cur_until >= now:
                return None
            tx.execute(
                """
                UPDATE wg_authorizations
                SET lease_owner = ?, lease_until = ?
                WHERE id = ?
                  AND (lease_until IS NULL OR lease_until < ? OR lease_owner = '')
                """,
                [lease_owner, until, row_id, now],
            )
            rows = tx.query(
                "SELECT * FROM wg_authorizations WHERE id = ? AND lease_owner = ? AND lease_until = ?",
                [row_id, lease_owner, until],
            )
            return _row_to_auth(rows[0]) if rows else None

    def release_lease(self, row_id: str, *, lease_owner: str) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE wg_authorizations
                SET lease_owner = '', lease_until = 0
                WHERE id = ? AND lease_owner = ?
                """,
                [row_id, lease_owner],
            )

    def upsert_authorization(
        self,
        *,
        row_id: str,
        origin: str,
        wg_application_id_hash: str,
        realm: Realm,
        wg_account_id: int,
        nickname: str,
        owner_key: str,
        token_kid: str,
        token_ct: str,
        token_expires_at: int,
        is_transfer: bool = False,
        is_origin_takeover: bool = False,
        expected_existing_row_id: str | None = None,
        audit_actor_id: str | None = None,
        previous_owner_key: str | None = None,
    ) -> WgAuthorizationRow:
        now = int(time.time())
        with self.db.transaction() as tx:
            existing = tx.query(
                "SELECT * FROM wg_authorizations WHERE realm = ? AND wg_account_id = ?",
                [realm, int(wg_account_id)],
            )
            if existing:
                old = _row_to_auth(existing[0])
                if expected_existing_row_id is not None and old.id != expected_existing_row_id:
                    raise ValueError("row_id_changed_during_commit")
                new_gen = old.token_gen + 1
                transferred_at = now if is_transfer else old.last_transferred_at
                tx.execute(
                    """
                    UPDATE wg_authorizations
                    SET origin = ?,
                        wg_application_id_hash = ?,
                        nickname = ?,
                        owner_key = ?,
                        token_kid = ?,
                        token_ct = ?,
                        token_expires_at = ?,
                        token_gen = ?,
                        status = 'active',
                        last_used_at = ?,
                        last_prolonged_at = ?,
                        prolong_fail_count = 0,
                        first_invalid_at = NULL,
                        last_transferred_at = ?,
                        lease_owner = '',
                        lease_until = 0,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    [
                        origin,
                        wg_application_id_hash,
                        nickname,
                        owner_key,
                        token_kid,
                        token_ct,
                        int(token_expires_at),
                        new_gen,
                        now,
                        now,
                        transferred_at,
                        now,
                        old.id,
                    ],
                )
                if is_transfer or is_origin_takeover:
                    tx.execute(
                        "DELETE FROM wg_private_snapshots WHERE realm = ? AND wg_account_id = ?",
                        [realm, int(wg_account_id)],
                    )
                    tx.execute(
                        """
                        INSERT INTO account_audit_log (account_id, action, detail_json, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        [
                            audit_actor_id or owner_key,
                            "wg_auth_origin_takeover" if is_origin_takeover else "wg_auth_transferred",
                            json.dumps(
                                {
                                    "realm": realm,
                                    "wg_account_id": int(wg_account_id),
                                    "from_origin": old.origin,
                                    "to_origin": origin,
                                    "from_owner_key": previous_owner_key or old.owner_key,
                                    "to_owner_key": owner_key,
                                }
                            ),
                            now,
                        ],
                    )
                updated = tx.query("SELECT * FROM wg_authorizations WHERE id = ?", [old.id])
                return _row_to_auth(updated[0])

            tx.execute(
                """
                INSERT INTO wg_authorizations (
                    id, origin, wg_application_id_hash, realm, wg_account_id, nickname,
                    owner_key, token_kid, token_ct, token_expires_at, token_gen, status,
                    last_used_at, last_prolonged_at, prolong_fail_count, first_invalid_at,
                    last_transferred_at, lease_owner, lease_until, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', ?, ?, 0, NULL, 0, '', 0, ?, ?)
                """,
                [
                    row_id,
                    origin,
                    wg_application_id_hash,
                    realm,
                    int(wg_account_id),
                    nickname,
                    owner_key,
                    token_kid,
                    token_ct,
                    int(token_expires_at),
                    now,
                    now,
                    now,
                    now,
                ],
            )
            tx.execute(
                """
                INSERT INTO account_audit_log (account_id, action, detail_json, created_at)
                VALUES (?, 'wg_auth_linked', ?, ?)
                """,
                [
                    audit_actor_id or owner_key,
                    json.dumps({"realm": realm, "wg_account_id": int(wg_account_id), "owner_key": owner_key}),
                    now,
                ],
            )
            created = tx.query("SELECT * FROM wg_authorizations WHERE id = ?", [row_id])
            return _row_to_auth(created[0])

    def commit_prolonged_token_cas(
        self,
        *,
        row_id: str,
        expected_gen: int,
        lease_owner: str,
        new_kid: str,
        new_ct: str,
        new_expires_at: int,
    ) -> bool:
        """Compare-and-set prolonged token while holding lease; returns False if row changed/deleted."""
        now = int(time.time())
        with self.db.transaction() as tx:
            cur = tx.query(
                "SELECT token_gen, lease_owner FROM wg_authorizations WHERE id = ?",
                [row_id],
            )
            if not cur or int(cur[0]["token_gen"]) != expected_gen or str(cur[0]["lease_owner"]) != lease_owner:
                return False
            tx.execute(
                """
                UPDATE wg_authorizations
                SET token_kid = ?,
                    token_ct = ?,
                    token_expires_at = ?,
                    token_gen = token_gen + 1,
                    status = 'active',
                    last_prolonged_at = ?,
                    prolong_fail_count = 0,
                    first_invalid_at = NULL,
                    lease_owner = '',
                    lease_until = 0,
                    updated_at = ?
                WHERE id = ? AND token_gen = ? AND lease_owner = ?
                """,
                [new_kid, new_ct, int(new_expires_at), now, now, row_id, expected_gen, lease_owner],
            )
            return True

    def commit_rewrapped_token_cas(
        self,
        *,
        row_id: str,
        expected_gen: int,
        new_kid: str,
        new_ct: str,
    ) -> bool:
        now = int(time.time())
        with self.db.transaction() as tx:
            cur = tx.query(
                "SELECT token_gen, lease_owner, lease_until FROM wg_authorizations WHERE id = ?",
                [row_id],
            )
            if not cur or int(cur[0]["token_gen"]) != expected_gen:
                return False
            l_owner = str(cur[0]["lease_owner"] or "")
            l_until = int(cur[0]["lease_until"] or 0)
            if l_owner and l_until >= now:
                return False
            tx.execute(
                """
                UPDATE wg_authorizations
                SET token_kid = ?, token_ct = ?, token_gen = token_gen + 1, updated_at = ?
                WHERE id = ? AND token_gen = ? AND (lease_owner = '' OR lease_until < ?)
                """,
                [new_kid, new_ct, now, row_id, expected_gen, now],
            )
            return True

    def record_prolong_failure(
        self,
        *,
        row_id: str,
        expected_gen: int,
        lease_owner: str,
        is_invalid_access_token: bool,
        min_confirm_gap_seconds: int = 3600,
    ) -> str:
        """Record a prolong failure; only transitions to 'invalid' on 2-strike INVALID_ACCESS_TOKEN."""
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM wg_authorizations WHERE id = ?", [row_id])
            if not rows:
                return "deleted"
            cur = _row_to_auth(rows[0])
            if cur.token_gen != expected_gen:
                return "stale_gen"

            new_status = cur.status
            first_invalid = cur.first_invalid_at
            if is_invalid_access_token:
                if first_invalid is None:
                    first_invalid = now
                elif (now - first_invalid) >= min_confirm_gap_seconds:
                    new_status = "invalid"

            tx.execute(
                """
                UPDATE wg_authorizations
                SET status = ?,
                    prolong_fail_count = prolong_fail_count + 1,
                    first_invalid_at = ?,
                    lease_owner = '',
                    lease_until = 0,
                    updated_at = ?
                WHERE id = ? AND token_gen = ?
                """,
                [new_status, first_invalid, now, row_id, expected_gen],
            )
            return new_status

    def touch_last_used(self, row_id: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE wg_authorizations SET last_used_at = ? WHERE id = ?",
                [now, row_id],
            )

    def delete_authorization_and_snapshot(
        self,
        row_id: str,
        *,
        realm: Realm,
        wg_account_id: int,
        audit_actor_id: str,
    ) -> bool:
        now = int(time.time())
        with self.db.transaction() as tx:
            existing = tx.query("SELECT id FROM wg_authorizations WHERE id = ?", [row_id])
            if not existing:
                return False
            tx.execute(
                "DELETE FROM wg_private_snapshots WHERE realm = ? AND wg_account_id = ?",
                [realm, int(wg_account_id)],
            )
            tx.execute("DELETE FROM wg_authorizations WHERE id = ?", [row_id])
            tx.execute(
                """
                INSERT INTO account_audit_log (account_id, action, detail_json, created_at)
                VALUES (?, 'wg_auth_revoked', ?, ?)
                """,
                [
                    audit_actor_id,
                    json.dumps({"realm": realm, "wg_account_id": int(wg_account_id), "row_id": row_id}),
                    now,
                ],
            )
            return True

    def list_due_for_prolong(
        self,
        *,
        origin: str,
        wg_application_id_hash: str,
        renew_before_ts: int,
        limit: int = 200,
    ) -> list[WgAuthorizationRow]:
        rows = self.db.query(
            """
            SELECT * FROM wg_authorizations
            WHERE origin = ?
              AND wg_application_id_hash = ?
              AND status = 'active'
              AND token_expires_at < ?
            ORDER BY token_expires_at ASC
            LIMIT ?
            """,
            [origin, wg_application_id_hash, int(renew_before_ts), int(limit)],
        )
        return [_row_to_auth(r) for r in rows]

    def list_needing_rewrap(self, *, origin: str, primary_kid: str, limit: int = 200) -> list[WgAuthorizationRow]:
        rows = self.db.query(
            """
            SELECT * FROM wg_authorizations
            WHERE origin = ? AND token_kid != ?
            ORDER BY updated_at ASC
            LIMIT ?
            """,
            [origin, primary_kid, int(limit)],
        )
        return [_row_to_auth(r) for r in rows]

    def mark_expired_past_deadline(self, *, origin: str) -> int:
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query(
                """
                SELECT id FROM wg_authorizations
                WHERE origin = ? AND status = 'active' AND token_expires_at <= ?
                """,
                [origin, now],
            )
            if not rows:
                return 0
            tx.execute(
                """
                UPDATE wg_authorizations
                SET status = 'expired', updated_at = ?
                WHERE origin = ? AND status = 'active' AND token_expires_at <= ?
                """,
                [now, origin, now],
            )
            return len(rows)

    def reconcile_drifted_owner_keys(self, *, origin: str) -> int:
        """Reconcile any `app:<id>` keys whose app_account was linked to Discord while prod ran v6."""
        now = int(time.time())
        with self.db.transaction() as tx:
            linked = tx.query(
                """
                SELECT a.id AS app_id, a.discord_user_id AS did
                FROM app_accounts a
                WHERE a.discord_user_id IS NOT NULL AND a.discord_user_id != ''
                """
            )
            updated = 0
            for row in linked:
                src = f"app:{row['app_id']}"
                did = str(row["did"])
                matches = tx.query(
                    "SELECT id FROM wg_authorizations WHERE origin = ? AND owner_key = ?",
                    [origin, src],
                )
                if matches:
                    tx.execute(
                        "UPDATE wg_authorizations SET owner_key = ?, updated_at = ? WHERE origin = ? AND owner_key = ?",
                        [did, now, origin, src],
                    )
                    updated += len(matches)
                fprefs = tx.query("SELECT preferred_currency FROM user_festive_preferences WHERE owner_key = ?", [src])
                if fprefs:
                    tx.execute(
                        """
                        INSERT INTO user_festive_preferences (owner_key, preferred_currency, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(owner_key) DO NOTHING
                        """,
                        [did, str(fprefs[0]["preferred_currency"]), now],
                    )
                    tx.execute("DELETE FROM user_festive_preferences WHERE owner_key = ?", [src])
            return updated

    def list_orphaned_app_auths(self, *, origin: str, limit: int = 100) -> list[WgAuthorizationRow]:
        """Return ONLY `app:<id>` rows whose app_account no longer exists (never raw Discord IDs)."""
        rows = self.db.query(
            """
            SELECT w.*
            FROM wg_authorizations w
            WHERE w.origin = ?
              AND w.owner_key LIKE 'app:%'
              AND NOT EXISTS (
                  SELECT 1 FROM app_accounts a WHERE ('app:' || a.id) = w.owner_key
              )
            LIMIT ?
            """,
            [origin, int(limit)],
        )
        return [_row_to_auth(r) for r in rows]

    def admin_summary(self) -> dict[str, Any]:
        by_status = self.db.query(
            "SELECT origin, status, COUNT(*) AS cnt FROM wg_authorizations GROUP BY origin, status"
        )
        by_kid = self.db.query(
            "SELECT origin, token_kid, COUNT(*) AS cnt FROM wg_authorizations GROUP BY origin, token_kid"
        )
        failing = self.db.query(
            "SELECT COUNT(*) AS cnt FROM wg_authorizations WHERE prolong_fail_count > 0 AND status = 'active'"
        )
        return {
            "by_status": [
                {"origin": str(r["origin"]), "status": str(r["status"]), "count": int(r["cnt"])}
                for r in by_status
            ],
            "by_kid": [
                {"origin": str(r["origin"]), "token_kid": str(r["token_kid"]), "count": int(r["cnt"])}
                for r in by_kid
            ],
            "active_with_failures": int(failing[0]["cnt"]) if failing else 0,
        }

    # ------------------------------------------------------------------
    # Encrypted Private Snapshots
    # ------------------------------------------------------------------
    def get_snapshot(self, realm: Realm, wg_account_id: int) -> WgSnapshotRow | None:
        rows = self.db.query(
            "SELECT * FROM wg_private_snapshots WHERE realm = ? AND wg_account_id = ?",
            [realm, int(wg_account_id)],
        )
        return _row_to_snapshot(rows[0]) if rows else None

    def upsert_snapshot(
        self,
        *,
        realm: Realm,
        wg_account_id: int,
        authorization_id: str,
        payload_kid: str,
        payload_ct: str,
        ship_count: int,
        fetched_at: int | None = None,
        require_active_token_gen: int | None = None,
    ) -> WgSnapshotRow | None:
        ts = int(fetched_at if fetched_at is not None else time.time())
        with self.db.transaction() as tx:
            if require_active_token_gen is not None:
                auth_rows = tx.query(
                    """
                    SELECT id FROM wg_authorizations
                    WHERE id = ? AND realm = ? AND wg_account_id = ?
                      AND status = 'active' AND token_gen = ?
                    """,
                    [authorization_id, realm, int(wg_account_id), int(require_active_token_gen)],
                )
                if not auth_rows:
                    return None
            tx.execute(
                """
                INSERT INTO wg_private_snapshots (
                    realm, wg_account_id, authorization_id, payload_kid, payload_ct, ship_count, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(realm, wg_account_id) DO UPDATE SET
                    authorization_id = excluded.authorization_id,
                    payload_kid = excluded.payload_kid,
                    payload_ct = excluded.payload_ct,
                    ship_count = excluded.ship_count,
                    fetched_at = excluded.fetched_at
                """,
                [realm, int(wg_account_id), authorization_id, payload_kid, payload_ct, int(ship_count), ts],
            )
            rows = tx.query(
                "SELECT * FROM wg_private_snapshots WHERE realm = ? AND wg_account_id = ?",
                [realm, int(wg_account_id)],
            )
            return _row_to_snapshot(rows[0])

    # ------------------------------------------------------------------
    # Verified Binding Reclaim
    # ------------------------------------------------------------------
    def claim_verified_binding(
        self,
        *,
        owner_key: str,
        realm: Realm,
        wg_account_id: int,
        nickname: str,
        make_default: bool = False,
        audit_actor_id: str | None = None,
    ) -> None:
        """Bind a WG-OpenID-verified account, reclaiming any unverified squatter binding atomically."""
        now = int(time.time())
        with self.db.transaction() as tx:
            squatters = tx.query(
                """
                SELECT discord_user_id FROM user_bindings
                WHERE realm = ? AND account_id = ? AND discord_user_id != ?
                """,
                [realm, int(wg_account_id), owner_key],
            )
            for sq in squatters:
                sq_owner = str(sq["discord_user_id"])
                tx.execute(
                    "DELETE FROM user_bindings WHERE discord_user_id = ? AND realm = ? AND account_id = ?",
                    [sq_owner, realm, int(wg_account_id)],
                )
                tx.execute(
                    """
                    INSERT INTO account_audit_log (account_id, action, detail_json, created_at)
                    VALUES (?, 'wg_binding_reclaimed', ?, ?)
                    """,
                    [
                        audit_actor_id or owner_key,
                        json.dumps(
                            {
                                "realm": realm,
                                "wg_account_id": int(wg_account_id),
                                "reclaimed_from": sq_owner,
                                "new_owner": owner_key,
                            }
                        ),
                        now,
                    ],
                )

            existing_for_owner = tx.query(
                "SELECT id, is_default FROM user_bindings WHERE discord_user_id = ?",
                [owner_key],
            )
            should_be_default = make_default or not any(int(r["is_default"]) == 1 for r in existing_for_owner)
            if should_be_default:
                tx.execute(
                    "UPDATE user_bindings SET is_default = 0, updated_at = ? WHERE discord_user_id = ?",
                    [now, owner_key],
                )
            tx.execute(
                """
                INSERT INTO user_bindings (
                    discord_user_id, realm, account_id, nickname, is_default, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(discord_user_id, realm, account_id) DO UPDATE SET
                    nickname = excluded.nickname,
                    is_default = CASE WHEN ? = 1 THEN 1 ELSE user_bindings.is_default END,
                    updated_at = excluded.updated_at
                """,
                [
                    owner_key,
                    realm,
                    int(wg_account_id),
                    nickname,
                    int(should_be_default),
                    now,
                    now,
                    int(should_be_default),
                ],
            )
            tx.execute(
                """
                INSERT INTO tracked_accounts (realm, account_id, nickname)
                VALUES (?, ?, ?)
                ON CONFLICT(realm, account_id) DO UPDATE SET nickname = excluded.nickname
                """,
                [realm, int(wg_account_id), nickname],
            )

    @staticmethod
    def new_row_id() -> str:
        return uuid.uuid4().hex
