"""SQLite WAL repository for unified accounts, sessions, SMTP tokens, follows, and live matches."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from wows_bot.config import Realm
from wows_bot.db.history_codec import decode_history, encode_history, split_radar_players
from wows_bot.db.schema import DatabaseManager

# Keep owner checks and the shared payload lookup in the same SQLite statement.
_LIVE_MATCH_COLUMNS = """
    live_matches.*,
    (SELECT players_blob FROM radar_shared_players WHERE key = live_matches.shared_players_key) AS shared_players
"""


class AccountConflictError(ValueError):
    """Raised on duplicate email or already-linked Discord ID conflicts."""


class AccountAuthError(PermissionError):
    """Raised on invalid credentials, expired/revoked tokens, or reuse detection."""


def normalize_email(raw: str) -> str:
    """Unicode NFKC + strip + casefold email normalization."""
    return unicodedata.normalize("NFKC", raw).strip().casefold()


def sanitize_display_name(raw: str) -> str:
    """Strip control and bidirectional override characters from display names."""
    cleaned = "".join(
        ch for ch in raw.strip() if unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return cleaned[:64]


def hash_opaque_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class AppAccount:
    id: str
    email: str | None
    email_verified: bool
    password_hash: str | None
    display_name: str
    avatar_url: str
    discord_user_id: str | None
    discord_username: str
    token_version: int
    is_approved: bool
    is_admin: bool
    is_active: bool
    created_at: int
    updated_at: int
    last_login_at: int

    @property
    def binding_owner_id(self) -> str:
        """Unified owner key in `user_bindings` and `user_preferences`."""
        return self.discord_user_id if self.discord_user_id else f"app:{self.id}"

    def to_public_dict(self, *, admin_user_ids: set[str] | None = None) -> dict[str, Any]:
        # Derive admin status dynamically from ADMIN_USER_IDS when provided (never sticky!)
        effective_admin = (
            bool(self.discord_user_id and self.discord_user_id in admin_user_ids)
            if admin_user_ids is not None
            else self.is_admin
        )
        return {
            "id": self.id,
            "email": self.email,
            "email_verified": self.email_verified,
            "has_password": bool(self.password_hash),
            "display_name": self.display_name,
            "avatar_url": self.avatar_url,
            "discord_linked": bool(self.discord_user_id),
            "discord_user_id": self.discord_user_id,
            "discord_username": self.discord_username,
            "is_approved": self.is_approved,
            "is_admin": effective_admin,
            "is_active": self.is_active,
            "created_at": self.created_at,
            "last_login_at": self.last_login_at,
        }


def _row_to_account(r: dict[str, Any]) -> AppAccount:
    return AppAccount(
        id=str(r["id"]),
        email=r["email"],
        email_verified=bool(r["email_verified"]),
        password_hash=r["password_hash"],
        display_name=str(r["display_name"] or ""),
        avatar_url=str(r["avatar_url"] or ""),
        discord_user_id=r["discord_user_id"],
        discord_username=str(r["discord_username"] or ""),
        token_version=int(r["token_version"]),
        is_approved=bool(r["is_approved"]),
        is_admin=bool(r["is_admin"]),
        is_active=bool(r["is_active"]),
        created_at=int(r["created_at"]),
        updated_at=int(r["updated_at"]),
        last_login_at=int(r["last_login_at"]),
    )


class AccountsRepository:
    """Data access layer for unified accounts, sessions, follows, name cache, and live matches."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.dbm = db_manager

    @property
    def db(self):
        return self.dbm.db

    # ------------------------------------------------------------------
    # Accounts CRUD
    # ------------------------------------------------------------------
    def get_account_by_id(self, account_id: str, *, tx: Any | None = None) -> AppAccount | None:
        conn = tx if tx is not None else self.db
        rows = conn.query("SELECT * FROM app_accounts WHERE id = ?", [account_id])
        return _row_to_account(rows[0]) if rows else None

    def get_account_by_email(self, email: str) -> AppAccount | None:
        norm = normalize_email(email)
        rows = self.db.query("SELECT * FROM app_accounts WHERE email = ?", [norm])
        return _row_to_account(rows[0]) if rows else None

    def get_account_by_discord_id(self, discord_user_id: str) -> AppAccount | None:
        rows = self.db.query(
            "SELECT * FROM app_accounts WHERE discord_user_id = ?",
            [str(discord_user_id)],
        )
        return _row_to_account(rows[0]) if rows else None

    def list_accounts(self, *, limit: int = 100, pending_only: bool = False) -> list[AppAccount]:
        if pending_only:
            rows = self.db.query(
                "SELECT * FROM app_accounts WHERE is_approved = 0 ORDER BY created_at DESC LIMIT ?",
                [limit],
            )
        else:
            rows = self.db.query(
                "SELECT * FROM app_accounts ORDER BY created_at DESC LIMIT ?",
                [limit],
            )
        return [_row_to_account(r) for r in rows]

    def list_accounts_admin(
        self,
        *,
        search: str = "",
        status: str = "all",
        auth_type: str = "all",
        pending_only: bool = False,
        limit: int = 50,
        offset: int = 0,
        account_id: str | None = None,
    ) -> tuple[list[AppAccount], int, dict[str, int]]:
        """Paginated admin listing with server-side search/filter and global COUNT stats."""
        now = int(time.time())
        clauses: list[str] = []
        params: list[Any] = []

        eff_status = "pending" if pending_only else status
        if eff_status == "pending":
            clauses.append("is_approved = 0 AND is_active = 1")
        elif eff_status == "approved":
            clauses.append("is_approved = 1 AND is_active = 1")
        elif eff_status == "banned":
            clauses.append("is_active = 0")

        if auth_type == "discord":
            clauses.append("discord_user_id IS NOT NULL")
        elif auth_type == "email":
            clauses.append("email IS NOT NULL AND password_hash IS NOT NULL")

        if account_id:
            clauses.append("id = ?")
            params.append(account_id)

        q = search.strip()
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pat = f"%{escaped}%"
            clauses.append(
                "(display_name LIKE ? ESCAPE '\\' OR COALESCE(email, '') LIKE ? ESCAPE '\\' "
                "OR discord_username LIKE ? ESCAPE '\\' OR COALESCE(discord_user_id, '') LIKE ? ESCAPE '\\')"
            )
            params.extend([pat, pat, pat, pat])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(100, int(limit)))
        safe_offset = max(0, int(offset))

        total_rows = self.db.query(f"SELECT COUNT(*) AS c FROM app_accounts {where_sql}", params)
        total = int(total_rows[0]["c"]) if total_rows else 0

        rows = self.db.query(
            f"SELECT * FROM app_accounts {where_sql} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            [*params, safe_limit, safe_offset],
        )
        accounts = [_row_to_account(r) for r in rows]

        # Dedicated global COUNT queries (never derived from current page)
        stat_row = self.db.query(
            """
            SELECT
                COUNT(*) AS total_accounts,
                SUM(CASE WHEN is_approved = 0 AND is_active = 1 THEN 1 ELSE 0 END) AS pending_accounts,
                SUM(CASE WHEN is_active = 0 THEN 1 ELSE 0 END) AS banned_accounts
            FROM app_accounts
            """
        )[0]
        active_sess_row = self.db.query(
            """
            SELECT COUNT(DISTINCT family_id) AS c
            FROM app_sessions
            WHERE revoked_at IS NULL AND replaced_by IS NULL AND expires_at > ?
            """,
            [now],
        )[0]
        active_inv_row = self.db.query(
            """
            SELECT COUNT(*) AS c
            FROM invite_codes
            WHERE revoked_at IS NULL
              AND uses_count < max_uses
              AND (expires_at IS NULL OR expires_at > ?)
            """,
            [now],
        )[0]
        stats = {
            "total_accounts": int(stat_row["total_accounts"] or 0),
            "pending_accounts": int(stat_row["pending_accounts"] or 0),
            "banned_accounts": int(stat_row["banned_accounts"] or 0),
            "active_sessions": int(active_sess_row["c"] or 0),
            "active_invites": int(active_inv_row["c"] or 0),
        }
        return accounts, total, stats

    def get_bindings_for_owners(self, owner_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Batch-fetch WoWS user_bindings for a list of binding_owner_ids."""
        unique = [o for o in dict.fromkeys(owner_ids) if o]
        if not unique:
            return {}
        placeholders = ",".join("?" for _ in unique)
        rows = self.db.query(
            f"""
            SELECT discord_user_id, id, realm, account_id, nickname, is_default
            FROM user_bindings
            WHERE discord_user_id IN ({placeholders})
            ORDER BY is_default DESC, id ASC
            """,
            unique,
        )
        out: dict[str, list[dict[str, Any]]] = {o: [] for o in unique}
        for r in rows:
            out[str(r["discord_user_id"])].append(
                {
                    "id": int(r["id"]),
                    "realm": str(r["realm"]),
                    "account_id": int(r["account_id"]),
                    "nickname": str(r["nickname"]),
                    "is_default": bool(r["is_default"]),
                }
            )
        return out

    def get_active_sessions_for_accounts(self, account_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Batch-fetch active session families (never returning refresh_token_hash)."""
        unique = [a for a in dict.fromkeys(account_ids) if a]
        if not unique:
            return {}
        now = int(time.time())
        placeholders = ",".join("?" for _ in unique)
        rows = self.db.query(
            f"""
            SELECT id, account_id, family_id, device_name, created_at, last_used_at, expires_at
            FROM app_sessions
            WHERE account_id IN ({placeholders})
              AND revoked_at IS NULL
              AND replaced_by IS NULL
              AND expires_at > ?
            ORDER BY last_used_at DESC, created_at DESC
            """,
            [*unique, now],
        )
        out: dict[str, list[dict[str, Any]]] = {a: [] for a in unique}
        for r in rows:
            out[str(r["account_id"])].append(
                {
                    "session_id": str(r["id"]),
                    "family_id": str(r["family_id"]),
                    "device_name": str(r["device_name"] or ""),
                    "created_at": int(r["created_at"]),
                    "last_used_at": int(r["last_used_at"]),
                    "expires_at": int(r["expires_at"]),
                }
            )
        return out

    def create_email_account(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
        is_approved: bool,
        email_verified: bool = False,
        invite_code: str | None = None,
    ) -> AppAccount:
        norm = normalize_email(email)
        acc_id = uuid.uuid4().hex
        approved = bool(is_approved)
        clean_invite = (invite_code or "").strip()

        with self.db.transaction() as tx:
            now = int(time.time())
            existing = tx.query("SELECT id FROM app_accounts WHERE email = ?", [norm])
            if existing:
                raise AccountConflictError("email_already_registered")

            if clean_invite:
                code = clean_invite
                inv = tx.query(
                    """
                    SELECT code, max_uses, uses_count, expires_at, revoked_at
                    FROM invite_codes WHERE code = ?
                    """,
                    [code],
                )
                if not inv:
                    raise AccountAuthError("invalid_invite_code")
                row = inv[0]
                if (
                    row["revoked_at"] is not None
                    or (row["expires_at"] is not None and int(row["expires_at"]) <= now)
                    or int(row["uses_count"]) >= int(row["max_uses"])
                ):
                    raise AccountAuthError("invalid_invite_code")
                tx.execute(
                    """
                    UPDATE invite_codes
                    SET uses_count = uses_count + 1
                    WHERE code = ?
                      AND revoked_at IS NULL
                      AND uses_count < max_uses
                      AND (expires_at IS NULL OR expires_at > ?)
                    """,
                    [code, now],
                )
                if int(tx.query("SELECT changes() AS c")[0]["c"]) != 1:
                    raise AccountAuthError("invalid_invite_code")
                approved = True

            safe_name = sanitize_display_name(display_name) or norm.split("@")[0]
            tx.execute(
                """
                INSERT INTO app_accounts (
                    id, email, email_verified, password_hash, display_name, avatar_url,
                    discord_user_id, discord_username, token_version, is_approved, is_admin,
                    is_active, created_at, updated_at, last_login_at
                ) VALUES (?, ?, ?, ?, ?, '', NULL, '', 1, ?, 0, 1, ?, ?, 0)
                """,
                [acc_id, norm, int(email_verified), password_hash, safe_name, int(approved), now, now],
            )
            self._write_audit_tx(tx, acc_id, "register_email", {"approved": approved, "via_invite": bool(invite_code)}, now)
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [acc_id])
            return _row_to_account(rows[0])

    def upsert_discord_account(
        self,
        *,
        discord_user_id: str,
        discord_username: str,
        display_name: str,
        avatar_url: str,
        is_approved: bool,
        is_admin: bool,
    ) -> AppAccount:
        now = int(time.time())
        did = str(discord_user_id)
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM app_accounts WHERE discord_user_id = ?", [did])
            if rows:
                cur = _row_to_account(rows[0])
                new_approved = cur.is_approved or is_approved
                tx.execute(
                    """
                    UPDATE app_accounts
                    SET discord_username = ?,
                        display_name = CASE WHEN display_name = '' THEN ? ELSE display_name END,
                        avatar_url = ?,
                        is_approved = ?,
                        is_admin = ?,
                        updated_at = ?,
                        last_login_at = ?
                    WHERE id = ?
                    """,
                    [
                        sanitize_display_name(discord_username),
                        sanitize_display_name(display_name or discord_username),
                        avatar_url,
                        int(new_approved),
                        int(is_admin),
                        now,
                        now,
                        cur.id,
                    ],
                )
                updated = tx.query("SELECT * FROM app_accounts WHERE id = ?", [cur.id])
                return _row_to_account(updated[0])

            acc_id = uuid.uuid4().hex
            tx.execute(
                """
                INSERT INTO app_accounts (
                    id, email, email_verified, password_hash, display_name, avatar_url,
                    discord_user_id, discord_username, token_version, is_approved, is_admin,
                    is_active, created_at, updated_at, last_login_at
                ) VALUES (?, NULL, 0, NULL, ?, ?, ?, ?, 1, ?, ?, 1, ?, ?, ?)
                """,
                [
                    acc_id,
                    sanitize_display_name(display_name or discord_username),
                    avatar_url,
                    did,
                    sanitize_display_name(discord_username),
                    int(is_approved or is_admin),
                    int(is_admin),
                    now,
                    now,
                    now,
                ],
            )
            self._write_audit_tx(tx, acc_id, "register_discord", {"discord_user_id": did, "approved": bool(is_approved or is_admin)}, now)
            created = tx.query("SELECT * FROM app_accounts WHERE id = ?", [acc_id])
            return _row_to_account(created[0])

    def link_discord_account(
        self,
        *,
        app_account_id: str,
        discord_user_id: str,
        discord_username: str,
        avatar_url: str,
        grant_approved: bool = False,
        grant_admin: bool = False,
    ) -> AppAccount:
        """Atomically link a Discord identity to an existing app account and migrate bindings."""
        now = int(time.time())
        did = str(discord_user_id)
        synthetic_owner = f"app:{app_account_id}"

        with self.db.transaction() as tx:
            cur_rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not cur_rows:
                raise AccountAuthError("account_not_found")
            cur = _row_to_account(cur_rows[0])
            if not cur.is_active:
                raise AccountAuthError("account_disabled")

            if cur.discord_user_id and cur.discord_user_id != did:
                raise AccountConflictError("account_already_linked_different_discord")

            other_rows = tx.query(
                "SELECT * FROM app_accounts WHERE discord_user_id = ? AND id != ?",
                [did, app_account_id],
            )
            merged_from_id: str | None = None
            other: AppAccount | None = None
            new_approved = cur.is_approved or grant_approved
            # Admin is derived dynamically from ADMIN_USER_IDS; never escalated/copied via link/merge
            new_admin = bool(grant_admin)

            if other_rows:
                other = _row_to_account(other_rows[0])
                if not other.is_active:
                    raise AccountAuthError("account_disabled")
                if other.email is not None:
                    raise AccountConflictError("discord_already_linked_to_another_email_account")
                # Absorb Discord-only shell account atomically
                merged_from_id = other.id
                new_approved = new_approved or other.is_approved

                tx.execute(
                    """
                    INSERT OR IGNORE INTO app_follows (app_account_id, realm, account_id, nickname, created_at)
                    SELECT ?, realm, account_id, nickname, created_at
                    FROM app_follows WHERE app_account_id = ?
                    """,
                    [app_account_id, other.id],
                )
                tx.execute("DELETE FROM app_follows WHERE app_account_id = ?", [other.id])
                self._merge_player_notes_tx(tx, source_id=other.id, target_id=app_account_id)

                # Re-parent live_matches, avoiding idempotency key collisions
                tx.execute(
                    """
                    DELETE FROM live_matches
                    WHERE owner_account_id = ?
                      AND ingest_idempotency_key IN (
                          SELECT ingest_idempotency_key FROM live_matches WHERE owner_account_id = ?
                      )
                    """,
                    [other.id, app_account_id],
                )
                tx.execute(
                    "UPDATE live_matches SET owner_account_id = ? WHERE owner_account_id = ?",
                    [app_account_id, other.id],
                )
                # Rekey WG authorizations BEFORE deleting shell account or updating discord_user_id
                # so v10 audit counts capture every rekeyed row before the SQLite triggers fire as no-ops.
                rekey_sources = [synthetic_owner, f"app:{other.id}"]
            else:
                rekey_sources = [synthetic_owner]

            for src_key in rekey_sources:
                rekeyed_prod = tx.query(
                    "SELECT id FROM wg_authorizations WHERE owner_key = ?",
                    [src_key],
                )
                if rekeyed_prod:
                    tx.execute(
                        "UPDATE wg_authorizations SET owner_key = ?, updated_at = ? WHERE owner_key = ?",
                        [did, now, src_key],
                    )
                rekeyed_scoped = tx.query(
                    "SELECT id FROM wg_origin_authorizations WHERE owner_key = ?",
                    [src_key],
                )
                if rekeyed_scoped:
                    tx.execute(
                        "UPDATE wg_origin_authorizations SET owner_key = ?, updated_at = ? WHERE owner_key = ?",
                        [did, now, src_key],
                    )
                total_rekeyed = len(rekeyed_prod) + len(rekeyed_scoped)
                if total_rekeyed:
                    self._write_audit_tx(
                        tx,
                        app_account_id,
                        "wg_auth_rekeyed",
                        {"from_owner_key": src_key, "to_owner_key": did, "count": total_rekeyed},
                        now,
                    )

            if other is not None and other.id != app_account_id:
                # Explicitly clean child rows (do not rely on SQLite FK cascade) before deleting shell account
                tx.execute("DELETE FROM app_sessions WHERE account_id = ?", [other.id])
                tx.execute("DELETE FROM email_action_tokens WHERE account_id = ?", [other.id])
                tx.execute("DELETE FROM app_accounts WHERE id = ?", [other.id])

            tx.execute(
                """
                UPDATE app_accounts
                SET discord_user_id = ?,
                    discord_username = ?,
                    avatar_url = CASE WHEN avatar_url = '' THEN ? ELSE avatar_url END,
                    is_approved = ?,
                    is_admin = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                [did, sanitize_display_name(discord_username), avatar_url, int(new_approved), int(new_admin), now, app_account_id],
            )

            # Reconcile language preferences (prefer existing Discord preference)
            discord_pref = tx.query(
                "SELECT lang FROM user_preferences WHERE discord_user_id = ?",
                [did],
            )
            app_pref = tx.query(
                "SELECT lang FROM user_preferences WHERE discord_user_id = ?",
                [synthetic_owner],
            )
            winning_lang: str | None = None
            if discord_pref:
                winning_lang = str(discord_pref[0]["lang"])
            elif app_pref:
                winning_lang = str(app_pref[0]["lang"])
                tx.execute(
                    """
                    INSERT INTO user_preferences (discord_user_id, lang, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(discord_user_id) DO NOTHING
                    """,
                    [did, winning_lang, now],
                )
            tx.execute("DELETE FROM user_preferences WHERE discord_user_id = ?", [synthetic_owner])

            # Reconcile canonical owner_key on festive preferences (v7)
            discord_fpref = tx.query(
                "SELECT preferred_currency FROM user_festive_preferences WHERE owner_key = ?",
                [did],
            )
            app_fpref = tx.query(
                "SELECT preferred_currency FROM user_festive_preferences WHERE owner_key = ?",
                [synthetic_owner],
            )
            if not discord_fpref and app_fpref:
                tx.execute(
                    """
                    INSERT INTO user_festive_preferences (owner_key, preferred_currency, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(owner_key) DO NOTHING
                    """,
                    [did, str(app_fpref[0]["preferred_currency"]), now],
                )
            tx.execute("DELETE FROM user_festive_preferences WHERE owner_key = ?", [synthetic_owner])
            if merged_from_id:
                tx.execute(
                    "DELETE FROM user_festive_preferences WHERE owner_key = ?",
                    [f"app:{merged_from_id}"],
                )

            # Migrate app:<id> WoWS bindings -> discord_user_id with strictly ONE is_default=1
            discord_existing_default = tx.query(
                "SELECT id FROM user_bindings WHERE discord_user_id = ? AND is_default = 1 ORDER BY updated_at DESC LIMIT 1",
                [did],
            )
            app_default_row = tx.query(
                """
                SELECT realm, account_id FROM user_bindings
                WHERE discord_user_id = ?
                ORDER BY is_default DESC, updated_at DESC LIMIT 1
                """,
                [synthetic_owner],
            )
            tx.execute(
                """
                INSERT OR IGNORE INTO user_bindings (
                    discord_user_id, realm, account_id, nickname, is_default, lang_override, created_at, updated_at
                )
                SELECT ?, realm, account_id, nickname, 0, COALESCE(?, lang_override), created_at, ?
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                [did, winning_lang, now, synthetic_owner],
            )
            tx.execute("DELETE FROM user_bindings WHERE discord_user_id = ?", [synthetic_owner])

            if winning_lang:
                tx.execute(
                    "UPDATE user_bindings SET lang_override = ?, updated_at = ? WHERE discord_user_id = ?",
                    [winning_lang, now, did],
                )

            if discord_existing_default:
                win_id = int(discord_existing_default[0]["id"])
                tx.execute(
                    "UPDATE user_bindings SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END WHERE discord_user_id = ?",
                    [win_id, did],
                )
            elif app_default_row:
                tx.execute("UPDATE user_bindings SET is_default = 0 WHERE discord_user_id = ?", [did])
                tx.execute(
                    """
                    UPDATE user_bindings SET is_default = 1, updated_at = ?
                    WHERE discord_user_id = ? AND realm = ? AND account_id = ?
                    """,
                    [now, did, app_default_row[0]["realm"], int(app_default_row[0]["account_id"])],
                )

            self._write_audit_tx(
                tx,
                app_account_id,
                "merge_discord_account" if merged_from_id else "link_discord",
                {"discord_user_id": did, "merged_from": merged_from_id},
                now,
            )
            updated = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(updated[0])

    def unlink_discord_account(self, app_account_id: str) -> AppAccount:
        """Unlink Discord from an account that has email+password set.

        Discord bot bindings remain with the Discord user ID; active binding is copied
        to `app:<id>` so the desktop client keeps its lookup preference cleanly.
        """
        now = int(time.time())
        synthetic_owner = f"app:{app_account_id}"
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not rows:
                raise AccountAuthError("account_not_found")
            cur = _row_to_account(rows[0])
            if not cur.discord_user_id:
                return cur
            if not cur.password_hash or not cur.email:
                raise AccountConflictError("cannot_unlink_without_password")
            if not cur.email_verified:
                raise AccountConflictError("cannot_unlink_without_verified_email")

            old_did = cur.discord_user_id
            default_b = tx.query(
                """
                SELECT realm, account_id, nickname, lang_override
                FROM user_bindings
                WHERE discord_user_id = ?
                ORDER BY is_default DESC, updated_at DESC LIMIT 1
                """,
                [old_did],
            )
            if default_b:
                b = default_b[0]
                tx.execute(
                    """
                    INSERT OR REPLACE INTO user_bindings (
                        discord_user_id, realm, account_id, nickname, is_default, lang_override, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    [synthetic_owner, b["realm"], int(b["account_id"]), b["nickname"], b["lang_override"], now, now],
                )
            pref = tx.query("SELECT lang FROM user_preferences WHERE discord_user_id = ?", [old_did])
            if pref:
                tx.execute(
                    """
                    INSERT OR REPLACE INTO user_preferences (discord_user_id, lang, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    [synthetic_owner, pref[0]["lang"], now],
                )
            fpref = tx.query(
                "SELECT preferred_currency FROM user_festive_preferences WHERE owner_key = ?",
                [old_did],
            )
            if fpref:
                tx.execute(
                    """
                    INSERT OR REPLACE INTO user_festive_preferences (owner_key, preferred_currency, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    [synthetic_owner, fpref[0]["preferred_currency"], now],
                )
            # Note: wg_authorizations and wg_origin_authorizations remain on old_did (same contract as user_bindings);
            # desktop loses access immediately and shows "re-authorize". Never duplicate token rows.

            tx.execute(
                """
                UPDATE app_accounts
                SET discord_user_id = NULL,
                    discord_username = '',
                    is_admin = 0,
                    token_version = token_version + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                [now, app_account_id],
            )
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                [now, app_account_id],
            )
            self._write_audit_tx(tx, app_account_id, "unlink_discord", {"former_discord_user_id": old_did}, now)
            updated = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(updated[0])

    def set_email_and_password(
        self,
        app_account_id: str,
        *,
        email: str,
        password_hash: str,
        email_verified: bool = False,
    ) -> AppAccount:
        norm = normalize_email(email)
        now = int(time.time())
        with self.db.transaction() as tx:
            cur_rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not cur_rows:
                raise AccountAuthError("account_not_found")
            cur = _row_to_account(cur_rows[0])
            if cur.email is not None or cur.password_hash is not None:
                raise AccountConflictError("email_already_configured")

            conflict = tx.query(
                "SELECT id FROM app_accounts WHERE email = ? AND id != ?",
                [norm, app_account_id],
            )
            if conflict:
                raise AccountConflictError("email_already_registered")
            tx.execute(
                """
                UPDATE app_accounts
                SET email = ?, email_verified = ?, password_hash = ?,
                    token_version = token_version + 1, updated_at = ?
                WHERE id = ?
                """,
                [norm, int(email_verified), password_hash, now, app_account_id],
            )
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                [now, app_account_id],
            )
            self._write_audit_tx(tx, app_account_id, "add_email", {"email": norm}, now)
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(rows[0])

    def update_password_and_revoke_sessions(self, app_account_id: str, password_hash: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE app_accounts
                SET password_hash = ?, email_verified = 1, token_version = token_version + 1, updated_at = ?
                WHERE id = ?
                """,
                [password_hash, now, app_account_id],
            )
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                [now, app_account_id],
            )
            self._write_audit_tx(tx, app_account_id, "password_reset", {}, now)

    def mark_email_verified(self, app_account_id: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE app_accounts SET email_verified = 1, updated_at = ? WHERE id = ?",
                [now, app_account_id],
            )
            self._write_audit_tx(tx, app_account_id, "email_verified", {}, now)

    def touch_login(self, app_account_id: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE app_accounts SET last_login_at = ?, updated_at = ? WHERE id = ?",
                [now, now, app_account_id],
            )

    def set_account_approval(self, app_account_id: str, *, approved: bool, admin_actor: str) -> AppAccount | None:
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not rows:
                return None
            tx.execute(
                "UPDATE app_accounts SET is_approved = ?, updated_at = ? WHERE id = ?",
                [int(approved), now, app_account_id],
            )
            self._write_audit_tx(
                tx, app_account_id, "set_approval", {"approved": approved, "by": admin_actor}, now
            )
            updated = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(updated[0]) if updated else None

    def set_account_active(self, app_account_id: str, *, active: bool, admin_actor: str) -> AppAccount | None:
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not rows:
                return None
            cur = _row_to_account(rows[0])
            should_bump = (not active) or (cur.is_active != bool(active))
            tx.execute(
                """
                UPDATE app_accounts
                SET is_active = ?,
                    token_version = token_version + ?,
                    updated_at = ?
                WHERE id = ?
                """,
                [int(active), int(should_bump), now, app_account_id],
            )
            if not active:
                tx.execute(
                    "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                    [now, app_account_id],
                )
            self._write_audit_tx(
                tx, app_account_id, "set_active", {"active": active, "by": admin_actor}, now
            )
            updated = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(updated[0]) if updated else None

    def delete_account_admin(self, app_account_id: str, *, admin_actor: str) -> dict[str, Any] | None:
        """Delete a desktop account and all owned child rows explicitly while preserving real Discord bot data."""
        now = int(time.time())
        synthetic_owner = f"app:{app_account_id}"
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            if not rows:
                return None
            target = _row_to_account(rows[0])
            snapshot = {
                "display_name": target.display_name,
                "email": target.email,
                "discord_user_id": target.discord_user_id,
                "discord_username": target.discord_username,
                "by": admin_actor,
            }
            # Explicit child-table cleanup (never rely on SQLite PRAGMA foreign_keys CASCADE)
            tx.execute("DELETE FROM app_sessions WHERE account_id = ?", [app_account_id])
            tx.execute("DELETE FROM email_action_tokens WHERE account_id = ?", [app_account_id])
            tx.execute("DELETE FROM app_follows WHERE app_account_id = ?", [app_account_id])
            tx.execute("DELETE FROM player_notes WHERE app_account_id = ?", [app_account_id])
            tx.execute("DELETE FROM live_matches WHERE owner_account_id = ?", [app_account_id])
            # Delete ONLY synthetic desktop-only bindings/prefs/WG auths; strictly preserve real Discord user rows!
            tx.execute("DELETE FROM user_bindings WHERE discord_user_id = ?", [synthetic_owner])
            tx.execute("DELETE FROM user_preferences WHERE discord_user_id = ?", [synthetic_owner])
            tx.execute("DELETE FROM user_festive_preferences WHERE owner_key = ?", [synthetic_owner])
            tx.execute(
                """
                DELETE FROM wg_private_snapshots
                WHERE authorization_id IN (SELECT id FROM wg_authorizations WHERE owner_key = ?)
                """,
                [synthetic_owner],
            )
            tx.execute("DELETE FROM wg_authorizations WHERE owner_key = ?", [synthetic_owner])
            tx.execute(
                """
                DELETE FROM wg_origin_private_snapshots
                WHERE authorization_id IN (SELECT id FROM wg_origin_authorizations WHERE owner_key = ?)
                """,
                [synthetic_owner],
            )
            tx.execute("DELETE FROM wg_origin_authorizations WHERE owner_key = ?", [synthetic_owner])
            tx.execute("DELETE FROM app_accounts WHERE id = ?", [app_account_id])
            self._write_audit_tx(tx, app_account_id, "admin_delete_account", snapshot, now)
            return snapshot

    # ------------------------------------------------------------------
    # Email Verification / Password Reset Tokens
    # ------------------------------------------------------------------
    def create_email_action_token(
        self,
        account_id: str,
        purpose: str,
        *,
        ttl_seconds: int = 1800,
    ) -> str:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_opaque_token(raw_token)
        now = int(time.time())
        tid = uuid.uuid4().hex
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE email_action_tokens
                SET used_at = COALESCE(used_at, ?)
                WHERE account_id = ? AND purpose = ? AND used_at IS NULL
                """,
                [now, account_id, purpose],
            )
            tx.execute(
                """
                INSERT INTO email_action_tokens (id, account_id, purpose, token_hash, expires_at, used_at, created_at)
                VALUES (?, ?, ?, ?, ?, NULL, ?)
                """,
                [tid, account_id, purpose, token_hash, now + ttl_seconds, now],
            )
        return raw_token

    def consume_email_action_token(self, raw_token: str, purpose: str) -> str | None:
        token_hash = hash_opaque_token(raw_token.strip())
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query(
                """
                SELECT id, account_id, expires_at, used_at
                FROM email_action_tokens
                WHERE token_hash = ? AND purpose = ?
                """,
                [token_hash, purpose],
            )
            if not rows:
                return None
            r = rows[0]
            if r["used_at"] is not None or int(r["expires_at"]) <= now:
                return None
            tx.execute(
                "UPDATE email_action_tokens SET used_at = ? WHERE id = ?",
                [now, r["id"]],
            )
            return str(r["account_id"])

    # ------------------------------------------------------------------
    # Invite Codes (for REGISTRATION_MODE=guild_or_invite)
    # ------------------------------------------------------------------
    def create_invite_code(
        self,
        *,
        admin_id: str,
        max_uses: int = 5,
        ttl_hours: int | None = 168,
    ) -> dict[str, Any]:
        now = int(time.time())
        code = secrets.token_urlsafe(12)
        expires_at = (now + ttl_hours * 3600) if ttl_hours else None
        safe_max = max(1, min(100, int(max_uses)))
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO invite_codes (code, created_by_admin_id, max_uses, uses_count, expires_at, revoked_at, created_at)
                VALUES (?, ?, ?, 0, ?, NULL, ?)
                """,
                [code, admin_id, safe_max, expires_at, now],
            )
            self._write_audit_tx(
                tx,
                admin_id,
                "admin_create_invite",
                {"code_prefix": f"{code[:4]}…", "max_uses": safe_max, "ttl_hours": ttl_hours, "by": admin_id},
                now,
            )
        return {
            "code": code,
            "created_by_admin_id": admin_id,
            "max_uses": safe_max,
            "uses_count": 0,
            "expires_at": expires_at,
            "revoked_at": None,
            "created_at": now,
            "status": "active",
        }

    def list_invite_codes(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        now = int(time.time())
        rows = self.db.query(
            """
            SELECT i.*, a.display_name AS created_by_name
            FROM invite_codes i
            LEFT JOIN app_accounts a ON a.id = i.created_by_admin_id
            ORDER BY i.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [max(1, min(200, int(limit))), max(0, int(offset))],
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            if item["revoked_at"] is not None:
                st = "revoked"
            elif item["expires_at"] is not None and int(item["expires_at"]) <= now:
                st = "expired"
            elif int(item["uses_count"]) >= int(item["max_uses"]):
                st = "exhausted"
            else:
                st = "active"
            item["status"] = st
            item["created_by_name"] = str(item.get("created_by_name") or item.get("created_by_admin_id") or "")
            out.append(item)
        return out

    def revoke_invite_code(self, code: str, *, admin_actor: str) -> dict[str, Any] | None:
        now = int(time.time())
        clean = code.strip()
        with self.db.transaction() as tx:
            rows = tx.query("SELECT * FROM invite_codes WHERE code = ?", [clean])
            if not rows:
                return None
            was_revoked = rows[0]["revoked_at"] is not None
            if not was_revoked:
                tx.execute(
                    "UPDATE invite_codes SET revoked_at = ? WHERE code = ? AND revoked_at IS NULL",
                    [now, clean],
                )
                self._write_audit_tx(
                    tx,
                    admin_actor,
                    "admin_revoke_invite",
                    {"code_prefix": f"{clean[:4]}…", "by": admin_actor},
                    now,
                )
            updated = tx.query("SELECT * FROM invite_codes WHERE code = ?", [clean])
            item = dict(updated[0])
            item["status"] = "revoked"
            return item

    def delete_invite_code(self, code: str, *, admin_actor: str) -> bool:
        now = int(time.time())
        clean = code.strip()
        with self.db.transaction() as tx:
            rows = tx.query("SELECT code FROM invite_codes WHERE code = ?", [clean])
            if not rows:
                return False
            tx.execute("DELETE FROM invite_codes WHERE code = ?", [clean])
            self._write_audit_tx(
                tx,
                admin_actor,
                "admin_delete_invite",
                {"code_prefix": f"{clean[:4]}…", "by": admin_actor},
                now,
            )
            return True

    def write_admin_audit(self, *, target_account_id: str, admin_id: str, action: str, detail: dict[str, Any]) -> None:
        """Audit an admin action against its *target* account (actor in `detail.by`, existing convention)."""
        now = int(time.time())
        with self.db.transaction() as tx:
            self._write_audit_tx(tx, target_account_id, action, {**detail, "by": admin_id}, now)

    def list_audit_logs(
        self, *, limit: int = 100, offset: int = 0, account_id: str | None = None
    ) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if account_id:
            where = "WHERE l.account_id = ?"
            params.append(account_id)
        params.extend([max(1, min(200, int(limit))), max(0, int(offset))])
        rows = self.db.query(
            f"""
            SELECT l.id, l.account_id, l.action, l.detail_json, l.created_at,
                   a.display_name AS account_display_name,
                   a.email AS account_email,
                   a.discord_username AS account_discord_username
            FROM account_audit_log l
            LEFT JOIN app_accounts a ON a.id = l.account_id
            {where}
            ORDER BY l.id DESC
            LIMIT ? OFFSET ?
            """,
            params,
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                detail = json.loads(str(r["detail_json"] or "{}"))
                if not isinstance(detail, dict):
                    detail = {"raw": str(r["detail_json"])}
            except Exception:
                detail = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "account_id": str(r["account_id"]),
                    "account_display_name": str(
                        r["account_display_name"]
                        or detail.get("display_name")
                        or detail.get("discord_username")
                        or detail.get("email")
                        or ""
                    ),
                    "account_email": r["account_email"] or detail.get("email"),
                    "account_discord_username": str(
                        r["account_discord_username"] or detail.get("discord_username") or ""
                    ),
                    "action": str(r["action"]),
                    "detail": detail,
                    "created_at": int(r["created_at"]),
                }
            )
        return out

    # ------------------------------------------------------------------
    # Sessions & Refresh Token Family Rotation
    # ------------------------------------------------------------------
    def create_session(
        self,
        account_id: str,
        *,
        device_name: str = "",
        ttl_days: int = 30,
    ) -> tuple[str, str, str]:
        raw_refresh = secrets.token_urlsafe(32)
        now = int(time.time())
        sid = uuid.uuid4().hex
        family_id = uuid.uuid4().hex
        expires_at = now + ttl_days * 86400
        with self.db.transaction() as tx:
            acc = tx.query("SELECT is_active FROM app_accounts WHERE id = ?", [account_id])
            if not acc or not int(acc[0]["is_active"]):
                raise AccountAuthError("account_not_active")
            tx.execute(
                """
                INSERT INTO app_sessions (
                    id, account_id, family_id, refresh_token_hash, replaced_by,
                    device_name, created_at, expires_at, revoked_at, last_used_at
                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, NULL, ?)
                """,
                [
                    sid,
                    account_id,
                    family_id,
                    hash_opaque_token(raw_refresh),
                    device_name[:100],
                    now,
                    expires_at,
                    now,
                ],
            )
        return sid, family_id, raw_refresh

    def is_session_family_active(self, account_id: str, family_id: str) -> bool:
        now = int(time.time())
        rows = self.db.query(
            """
            SELECT 1 AS ok
            FROM app_sessions
            WHERE account_id = ?
              AND family_id = ?
              AND revoked_at IS NULL
              AND replaced_by IS NULL
              AND expires_at > ?
            LIMIT 1
            """,
            [account_id, family_id, now],
        )
        return bool(rows)

    def rotate_refresh_session(self, raw_refresh: str, *, device_name: str = "") -> tuple[AppAccount, str, str]:
        """Rotate refresh token atomically; reuse of any already-rotated token revokes the whole family."""
        token_hash = hash_opaque_token(raw_refresh)
        now = int(time.time())
        new_raw = secrets.token_urlsafe(32)
        new_sid = uuid.uuid4().hex
        auth_error: str | None = None
        rotated_account: AppAccount | None = None
        rotated_family: str = ""

        with self.db.transaction() as tx:
            rows = tx.query(
                "SELECT * FROM app_sessions WHERE refresh_token_hash = ?",
                [token_hash],
            )
            if not rows:
                auth_error = "invalid_refresh_token"
            else:
                sess = rows[0]
                family_id = str(sess["family_id"])
                acc_id = str(sess["account_id"])

                # Reuse detection: commit family revocation before raising!
                if sess["replaced_by"] is not None or sess["revoked_at"] is not None:
                    tx.execute(
                        "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE family_id = ?",
                        [now, family_id],
                    )
                    self._write_audit_tx(tx, acc_id, "refresh_reuse_revoked", {"family_id": family_id}, now)
                    auth_error = "refresh_token_reuse_detected"
                elif int(sess["expires_at"]) <= now:
                    tx.execute("UPDATE app_sessions SET revoked_at = ? WHERE id = ?", [now, sess["id"]])
                    auth_error = "refresh_token_expired"
                else:
                    acc_rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [acc_id])
                    if not acc_rows:
                        auth_error = "account_not_found"
                    else:
                        account = _row_to_account(acc_rows[0])
                        if not account.is_active:
                            auth_error = "account_disabled"
                        else:
                            tx.execute(
                                "UPDATE app_sessions SET replaced_by = ?, revoked_at = ?, last_used_at = ? WHERE id = ?",
                                [new_sid, now, now, sess["id"]],
                            )
                            tx.execute(
                                """
                                INSERT INTO app_sessions (
                                    id, account_id, family_id, refresh_token_hash, replaced_by,
                                    device_name, created_at, expires_at, revoked_at, last_used_at
                                ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, NULL, ?)
                                """,
                                [
                                    new_sid,
                                    acc_id,
                                    family_id,
                                    hash_opaque_token(new_raw),
                                    (device_name or str(sess["device_name"]))[:100],
                                    now,
                                    int(sess["expires_at"]),  # Absolute expiry never extended infinitely
                                    now,
                                ],
                            )
                            rotated_account = account
                            rotated_family = family_id

        if auth_error is not None or rotated_account is None:
            raise AccountAuthError(auth_error or "invalid_refresh_token")
        return rotated_account, rotated_family, new_raw

    def revoke_refresh_token(self, raw_refresh: str) -> tuple[str, str] | None:
        now = int(time.time())
        th = hash_opaque_token(raw_refresh)
        with self.db.transaction() as tx:
            rows = tx.query(
                "SELECT account_id, family_id FROM app_sessions WHERE refresh_token_hash = ?",
                [th],
            )
            if not rows:
                return None
            acc_id = str(rows[0]["account_id"])
            fam_id = str(rows[0]["family_id"])
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ? AND family_id = ?",
                [now, acc_id, fam_id],
            )
            return acc_id, fam_id

    def revoke_session_family(
        self, account_id: str, family_or_session_id: str, *, admin_actor: str
    ) -> str | None:
        """Revoke a single device session family (resolving either family_id or any rotated session_id)."""
        now = int(time.time())
        clean = family_or_session_id.strip()
        with self.db.transaction() as tx:
            rows = tx.query(
                """
                SELECT DISTINCT family_id
                FROM app_sessions
                WHERE account_id = ? AND (family_id = ? OR id = ?)
                LIMIT 1
                """,
                [account_id, clean, clean],
            )
            if not rows:
                return None
            fam = str(rows[0]["family_id"])
            tx.execute(
                """
                UPDATE app_sessions
                SET revoked_at = COALESCE(revoked_at, ?)
                WHERE account_id = ? AND family_id = ?
                """,
                [now, account_id, fam],
            )
            self._write_audit_tx(
                tx,
                account_id,
                "admin_revoke_session",
                {"family_id": fam, "by": admin_actor},
                now,
            )
            return fam

    def revoke_all_sessions(self, account_id: str, *, admin_actor: str | None = None) -> bool:
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query("SELECT id FROM app_accounts WHERE id = ?", [account_id])
            if not rows:
                return False
            tx.execute(
                "UPDATE app_accounts SET token_version = token_version + 1, updated_at = ? WHERE id = ?",
                [now, account_id],
            )
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                [now, account_id],
            )
            action = "admin_revoke_sessions" if admin_actor else "revoke_all_sessions"
            detail = {"by": admin_actor} if admin_actor else {}
            self._write_audit_tx(tx, account_id, action, detail, now)
            return True

    # ------------------------------------------------------------------
    # Personal Desktop Follows & Resumable Cursor Battle Feed
    # ------------------------------------------------------------------
    # Notebook: private tags and dated remarks about players
    @staticmethod
    def _decode_player_note(row: Any) -> dict[str, Any]:
        return {
            "realm": str(row["realm"]),
            "account_id": int(row["account_id"]),
            "nickname": str(row["nickname"]),
            "tags": json.loads(row["tags_json"]),
            "entries": json.loads(row["entries_json"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    def list_player_notes(self, app_account_id: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM player_notes WHERE app_account_id = ? ORDER BY updated_at DESC, account_id",
            [app_account_id],
        )
        return [self._decode_player_note(r) for r in rows]

    def update_player_note(
        self,
        app_account_id: str,
        realm: Realm,
        account_id: int,
        *,
        change: Callable[[dict[str, Any]], None],
        max_players: int = 2000,
    ) -> dict[str, Any] | None:
        """Apply `change` to one note inside a write transaction. An empty note is removed (returns None).

        Raises ValueError when the owner is gone: a request can be authenticated just before its account
        is linked into another one or deleted, and must not leave notes nobody can reach.
        """
        now = int(time.time())
        key = [app_account_id, realm, account_id]
        where = "app_account_id = ? AND realm = ? AND account_id = ?"
        with self.db.transaction() as tx:
            if not tx.query("SELECT 1 AS ok FROM app_accounts WHERE id = ?", [app_account_id]):
                raise ValueError("account_not_found")
            rows = tx.query(f"SELECT * FROM player_notes WHERE {where}", key)
            if rows:
                note = self._decode_player_note(rows[0])
            else:
                count = tx.query("SELECT COUNT(*) AS c FROM player_notes WHERE app_account_id = ?", [app_account_id])
                if int(count[0]["c"]) >= max_players:
                    raise ValueError("note_limit_reached")
                note = {"realm": realm, "account_id": account_id, "nickname": "", "tags": [], "entries": [],
                        "created_at": now}
            change(note)
            note["updated_at"] = now
            if not note["tags"] and not note["entries"]:
                tx.execute(f"DELETE FROM player_notes WHERE {where}", key)
                return None
            self._save_player_note_tx(tx, app_account_id, note)
            return note

    def delete_player_note(self, app_account_id: str, realm: Realm, account_id: int) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM player_notes WHERE app_account_id = ? AND realm = ? AND account_id = ?",
                [app_account_id, realm, account_id],
            )

    @staticmethod
    def _save_player_note_tx(tx: Any, app_account_id: str, note: dict[str, Any]) -> None:
        tx.execute(
            """
            INSERT INTO player_notes (
                app_account_id, realm, account_id, nickname, tags_json, entries_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(app_account_id, realm, account_id) DO UPDATE SET
                nickname = excluded.nickname, tags_json = excluded.tags_json,
                entries_json = excluded.entries_json, updated_at = excluded.updated_at
            """,
            [
                app_account_id, note["realm"], note["account_id"], note["nickname"],
                json.dumps(note["tags"], ensure_ascii=False), json.dumps(note["entries"], ensure_ascii=False),
                note["created_at"], note["updated_at"],
            ],
        )

    def _merge_player_notes_tx(self, tx: Any, *, source_id: str, target_id: str) -> None:
        """Move notes to another account; notes on the same player keep both sides' tags and remarks."""
        mine = {
            (n["realm"], n["account_id"]): n
            for n in map(
                self._decode_player_note,
                tx.query("SELECT * FROM player_notes WHERE app_account_id = ?", [target_id]),
            )
        }
        for row in tx.query("SELECT * FROM player_notes WHERE app_account_id = ?", [source_id]):
            note = self._decode_player_note(row)
            kept = mine.get((note["realm"], note["account_id"]))
            if kept is not None:
                note["tags"] = list(dict.fromkeys([*kept["tags"], *note["tags"]]))
                note["entries"] = sorted([*kept["entries"], *note["entries"]], key=lambda e: e["at"], reverse=True)
                note["nickname"] = kept["nickname"] or note["nickname"]
                note["created_at"] = min(kept["created_at"], note["created_at"])
                note["updated_at"] = max(kept["updated_at"], note["updated_at"])
            self._save_player_note_tx(tx, target_id, note)
        tx.execute("DELETE FROM player_notes WHERE app_account_id = ?", [source_id])

    def add_follow(
        self, app_account_id: str, realm: Realm, account_id: int, nickname: str, *, max_follows: int = 50
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            existing = tx.query(
                "SELECT 1 AS ok FROM app_follows WHERE app_account_id = ? AND realm = ? AND account_id = ?",
                [app_account_id, realm, account_id],
            )
            if not existing:
                cnt = int(
                    tx.query("SELECT COUNT(*) AS c FROM app_follows WHERE app_account_id = ?", [app_account_id])[0]["c"]
                )
                if cnt >= max_follows:
                    raise ValueError("follow_limit_reached")
            tx.execute(
                """
                INSERT INTO app_follows (app_account_id, realm, account_id, nickname, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(app_account_id, realm, account_id) DO UPDATE SET
                    nickname = excluded.nickname
                """,
                [app_account_id, realm, account_id, nickname, now],
            )
            # Also ensure tracked_accounts polls this player (without creating any Discord channel subscription!)
            tx.execute(
                """
                INSERT INTO tracked_accounts (realm, account_id, nickname)
                VALUES (?, ?, ?)
                ON CONFLICT(realm, account_id) DO UPDATE SET nickname = excluded.nickname
                """,
                [realm, account_id, nickname],
            )

    def remove_follow(self, app_account_id: str, realm: Realm, account_id: int) -> None:
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM app_follows WHERE app_account_id = ? AND realm = ? AND account_id = ?",
                [app_account_id, realm, account_id],
            )

    def list_follows(self, app_account_id: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            """
            SELECT realm, account_id, nickname, created_at
            FROM app_follows
            WHERE app_account_id = ?
            ORDER BY created_at DESC
            """,
            [app_account_id],
        )
        return [
            {
                "realm": str(r["realm"]),
                "account_id": int(r["account_id"]),
                "nickname": str(r["nickname"]),
                "created_at": int(r["created_at"]),
            }
            for r in rows
        ]

    def get_battle_feed(
        self,
        *,
        app_account_id: str,
        binding_owner_id: str,
        before_group_id: int | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Cursor-paginated feed via JOIN over followed + bound WoWS accounts (bounded SQL depth)."""
        params: list[Any] = [binding_owner_id, app_account_id]
        cursor_sql = ""
        if before_group_id is not None:
            cursor_sql = "AND mg.id < ?"
            params.append(before_group_id)
        params.append(max(1, min(50, limit)))

        group_rows = self.db.query(
            f"""
            WITH targets AS (
                SELECT realm, account_id FROM user_bindings WHERE discord_user_id = ?
                UNION
                SELECT realm, account_id FROM app_follows WHERE app_account_id = ?
            )
            SELECT DISTINCT mg.id, mg.realm, mg.battle_type, mg.battle_time, mg.is_win,
                            mg.expected_div_size, mg.min_tier, mg.max_tier, mg.status, mg.finalized_at
            FROM match_groups mg
            JOIN battle_records br ON br.match_group_id = mg.id
            JOIN targets t ON t.realm = br.realm AND t.account_id = br.account_id
            WHERE mg.status IN ('finalized', 'posted')
              {cursor_sql}
            ORDER BY mg.id DESC
            LIMIT ?
            """,
            params,
        )
        if not group_rows:
            return []

        g_ids = [int(g["id"]) for g in group_rows]
        placeholders = ",".join("?" for _ in g_ids)
        rec_rows = self.db.query(
            f"""
            SELECT match_group_id, id, realm, account_id, nickname, clan_tag, ship_id, ship_tier,
                   battle_type, battle_time, battles_delta, wins_delta, survived_delta,
                   damage_delta, frags_delta, xp_delta, spotting_delta, potential_delta,
                   planes_delta, main_hits_delta, main_shots_delta, pr_value
            FROM battle_records
            WHERE match_group_id IN ({placeholders})
            ORDER BY damage_delta DESC, id ASC
            """,
            g_ids,
        )
        recs_by_group: dict[int, list[dict[str, Any]]] = {gid: [] for gid in g_ids}
        for r in rec_rows:
            gid = int(r["match_group_id"])
            recs_by_group[gid].append(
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
            )
        return [
            {
                "id": int(g["id"]),
                "realm": g["realm"],
                "battle_type": g["battle_type"],
                "battle_time": int(g["battle_time"]),
                "is_win": bool(g["is_win"]),
                "expected_div_size": int(g["expected_div_size"]),
                "min_tier": int(g["min_tier"]),
                "max_tier": int(g["max_tier"]),
                "status": g["status"],
                "finalized_at": int(g["finalized_at"]) if g["finalized_at"] is not None else None,
                "records": recs_by_group[int(g["id"])],
            }
            for g in group_rows
        ]

    # ------------------------------------------------------------------
    # Player Name Cache & Ship Population Utility Baselines
    # ------------------------------------------------------------------
    def get_cached_names(self, realm: Realm, nicknames: list[str], *, ttl_seconds: int = 86400 * 3) -> dict[str, tuple[int, str]]:
        lows = list({n.strip().lower() for n in nicknames if n.strip()})
        if not lows:
            return {}
        cutoff = int(time.time()) - ttl_seconds
        placeholders = ",".join("?" for _ in lows)
        rows = self.db.query(
            f"""
            SELECT account_id, nickname, nickname_lower
            FROM player_name_cache
            WHERE realm = ? AND nickname_lower IN ({placeholders}) AND updated_at >= ?
            """,
            [realm, *lows, cutoff],
        )
        return {str(r["nickname_lower"]): (int(r["account_id"]), str(r["nickname"])) for r in rows}

    def upsert_cached_names(self, realm: Realm, entries: list[tuple[int, str]]) -> None:
        if not entries:
            return
        now = int(time.time())
        with self.db.transaction() as tx:
            for aid, nick in entries:
                tx.execute(
                    """
                    INSERT INTO player_name_cache (realm, account_id, nickname, nickname_lower, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(realm, account_id) DO UPDATE SET
                        nickname = excluded.nickname,
                        nickname_lower = excluded.nickname_lower,
                        updated_at = excluded.updated_at
                    """,
                    [realm, aid, nick, nick.lower(), now],
                )

    def get_verified_guildmate_account_ids(
        self, realm: Realm, default_guild_id: str | None = None
    ) -> set[int]:
        """Return WoWS account_ids belonging to approved app accounts or guild-tracked Discord bot members."""
        rows = self.db.query(
            """
            SELECT ub.account_id
            FROM app_accounts aa
            JOIN user_bindings ub
              ON ub.discord_user_id = COALESCE(aa.discord_user_id, 'app:' || aa.id)
            WHERE aa.is_approved = 1
              AND aa.is_active = 1
              AND ub.realm = ?
            UNION
            SELECT ub.account_id
            FROM user_bindings ub
            JOIN tracked_subscriptions ts
              ON ts.realm = ub.realm
              AND ts.account_id = ub.account_id
              AND ts.subscribed_by_user_id = ub.discord_user_id
              AND ts.enabled = 1
            WHERE ub.realm = ?
              AND ub.discord_user_id NOT LIKE 'app:%'
              AND (? IS NULL OR ts.guild_id = ?)
              AND NOT EXISTS (
                SELECT 1 FROM app_accounts aa
                WHERE aa.discord_user_id = ub.discord_user_id
                  AND (aa.is_approved = 0 OR aa.is_active = 0)
              )
            """,
            [realm, realm, default_guild_id, default_guild_id],
        )
        return {int(r["account_id"]) for r in rows}

    def get_ship_population_baselines(self, ship_ids: list[int] | None = None) -> dict[int, dict[str, float]]:
        if ship_ids is None:
            rows = self.db.query("SELECT * FROM ship_population_baselines")
        elif not ship_ids:
            return {}
        else:
            placeholders = ",".join("?" for _ in ship_ids)
            rows = self.db.query(
                f"SELECT * FROM ship_population_baselines WHERE ship_id IN ({placeholders})",
                ship_ids,
            )
        return {
            int(r["ship_id"]): {
                "sample_players": float(r["sample_players"]),
                "total_battles": float(r["total_battles"]),
                "avg_spotting": float(r["avg_spotting"]),
                "avg_potential": float(r["avg_potential"]),
                "avg_planes": float(r["avg_planes"]),
                "avg_survival": float(r["avg_survival"]),
                "xp_sample_players": float(r.get("xp_sample_players") or 0.0),
                "xp_total_battles": float(r.get("xp_total_battles") or 0.0),
                "avg_raw_xp": float(r.get("avg_raw_xp") or 0.0),
                "avg_base_xp": float(r.get("avg_base_xp") or 0.0),
            }
            for r in rows
        }

    def record_ship_population_samples(self, samples: list[dict[str, float | int]]) -> None:
        """Update running weighted per-ship utility and Vortex Base/Raw XP averages."""
        if not samples:
            return
        now = int(time.time())
        with self.db.transaction() as tx:
            for s in samples:
                sid = int(s["ship_id"])
                battles = int(s["battles"])
                if battles < 10:
                    continue
                raw_xp = s.get("avg_raw_xp")
                base_xp = s.get("avg_base_xp")
                has_xp = (
                    raw_xp is not None
                    and base_xp is not None
                    and 100.0 <= float(raw_xp) <= 4000.0
                    and 100.0 <= float(base_xp) <= 5000.0
                )
                # Cap incremental weight per player at 300 battles so one super-grinder doesn't dominate
                w_new = min(battles, 300)
                cur = tx.query("SELECT * FROM ship_population_baselines WHERE ship_id = ?", [sid])
                if not cur:
                    tx.execute(
                        """
                        INSERT INTO ship_population_baselines (
                            ship_id, sample_players, total_battles,
                            avg_spotting, avg_potential, avg_planes, avg_survival,
                            xp_sample_players, xp_total_battles, avg_raw_xp, avg_base_xp,
                            updated_at
                        ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            sid,
                            w_new,
                            float(s["avg_spotting"]),
                            float(s["avg_potential"]),
                            float(s["avg_planes"]),
                            float(s["avg_survival"]),
                            1 if has_xp else 0,
                            w_new if has_xp else 0,
                            float(raw_xp) if has_xp else 0.0,
                            float(base_xp) if has_xp else 0.0,
                            now,
                        ],
                    )
                else:
                    r = cur[0]
                    old_b = int(r["total_battles"])
                    w_old = min(old_b, 50000)
                    denom = max(1, w_old + w_new)
                    xp_players = int(r.get("xp_sample_players") or 0)
                    xp_battles = int(r.get("xp_total_battles") or 0)
                    old_raw_xp = float(r.get("avg_raw_xp") or 0.0)
                    old_base_xp = float(r.get("avg_base_xp") or 0.0)
                    if has_xp:
                        xp_w_old = min(xp_battles, 50000)
                        xp_denom = max(1, xp_w_old + w_new)
                        new_raw_xp = (old_raw_xp * xp_w_old + float(raw_xp) * w_new) / xp_denom
                        new_base_xp = (old_base_xp * xp_w_old + float(base_xp) * w_new) / xp_denom
                        xp_players += 1
                        xp_battles += w_new
                    else:
                        new_raw_xp = old_raw_xp
                        new_base_xp = old_base_xp
                    tx.execute(
                        """
                        UPDATE ship_population_baselines
                        SET sample_players = sample_players + 1,
                            total_battles = total_battles + ?,
                            avg_spotting = ?,
                            avg_potential = ?,
                            avg_planes = ?,
                            avg_survival = ?,
                            xp_sample_players = ?,
                            xp_total_battles = ?,
                            avg_raw_xp = ?,
                            avg_base_xp = ?,
                            updated_at = ?
                        WHERE ship_id = ?
                        """,
                        [
                            w_new,
                            (float(r["avg_spotting"]) * w_old + float(s["avg_spotting"]) * w_new) / denom,
                            (float(r["avg_potential"]) * w_old + float(s["avg_potential"]) * w_new) / denom,
                            (float(r["avg_planes"]) * w_old + float(s["avg_planes"]) * w_new) / denom,
                            (float(r["avg_survival"]) * w_old + float(s["avg_survival"]) * w_new) / denom,
                            xp_players,
                            xp_battles,
                            new_raw_xp,
                            new_base_xp,
                            now,
                            sid,
                        ],
                    )

    def filter_unsampled_vortex_accounts(
        self,
        realm: str,
        account_ids: list[int],
        *,
        cooldown_seconds: int = 7 * 86400,
        limit: int = 3,
    ) -> list[int]:
        """Return up to `limit` distinct account_ids not sampled from Vortex within `cooldown_seconds`."""
        unique = list(dict.fromkeys(int(a) for a in account_ids if a and int(a) > 0))
        if not unique or limit <= 0:
            return []
        cutoff = int(time.time()) - max(60, int(cooldown_seconds))
        placeholders = ",".join("?" for _ in unique)
        rows = self.db.query(
            f"""
            SELECT account_id FROM vortex_sampled_accounts
            WHERE realm = ? AND account_id IN ({placeholders}) AND sampled_at >= ?
            """,
            [realm, *unique, cutoff],
        )
        recent = {int(r["account_id"]) for r in rows}
        return [aid for aid in unique if aid not in recent][:limit]

    def mark_vortex_accounts_sampled(self, realm: str, account_ids: list[int]) -> None:
        unique = list(dict.fromkeys(int(a) for a in account_ids if a and int(a) > 0))
        if not unique:
            return
        now = int(time.time())
        with self.db.transaction() as tx:
            for aid in unique:
                tx.execute(
                    """
                    INSERT INTO vortex_sampled_accounts (realm, account_id, sampled_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(realm, account_id) DO UPDATE SET sampled_at = excluded.sampled_at
                    """,
                    [realm, aid, now],
                )

    def list_vortex_sample_candidates(
        self,
        *,
        limit: int = 10,
        cooldown_seconds: int = 7 * 86400,
    ) -> list[tuple[str, int]]:
        """Pick recently seen accounts across realms that have not been Vortex-sampled recently."""
        if limit <= 0:
            return []
        cutoff = int(time.time()) - max(60, int(cooldown_seconds))
        rows = self.db.query(
            """
            SELECT c.realm, c.account_id
            FROM (
                SELECT realm, account_id, updated_at AS seen_at FROM player_name_cache
                UNION ALL
                SELECT realm, account_id, last_battle_time AS seen_at FROM tracked_accounts
                WHERE hidden_profile = 0
            ) c
            LEFT JOIN vortex_sampled_accounts v
              ON v.realm = c.realm AND v.account_id = c.account_id
            WHERE v.sampled_at IS NULL OR v.sampled_at < ?
            GROUP BY c.realm, c.account_id
            ORDER BY MAX(c.seen_at) DESC
            LIMIT ?
            """,
            [cutoff, int(limit)],
        )
        return [(str(r["realm"]), int(r["account_id"])) for r in rows if r["realm"] and int(r["account_id"] or 0) > 0]

    # ------------------------------------------------------------------
    # Live Matches & Post-Game Summaries (per-owner access enforced)
    # ------------------------------------------------------------------
    def get_live_match_by_idempotency(
        self, owner_account_id: str, ingest_idempotency_key: str, *, tx: Any | None = None
    ) -> dict[str, Any] | None:
        conn = tx if tx is not None else self.db
        rows = conn.query(
            f"""
            SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches
            WHERE owner_account_id = ? AND ingest_idempotency_key = ?
            """,
            [owner_account_id, ingest_idempotency_key],
        )
        return self._decode_live_match(rows[0]) if rows else None

    def get_recent_correlated_match(
        self, correlation_key: str, *, within_seconds: int = 3600
    ) -> dict[str, Any] | None:
        cutoff = int(time.time()) - within_seconds
        rows = self.db.query(
            f"""
            SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches
            WHERE correlation_key = ? AND started_at >= ?
            ORDER BY updated_at DESC LIMIT 1
            """,
            [correlation_key, cutoff],
        )
        return self._decode_live_match(rows[0]) if rows else None

    def save_live_match(self, match: dict[str, Any], *, tx: Any | None = None) -> None:
        now = int(time.time())

        def _write(cur_tx: Any) -> None:
            owner_exists = cur_tx.query(
                "SELECT 1 AS ok FROM app_accounts WHERE id = ?",
                [match["owner_account_id"]],
            )
            if not owner_exists:
                return
            players_payload, shared_key = self._radar_players_payload(
                cur_tx, match.get("players") or [], match["realm"], match.get("coverage") or {}
            )
            cur_tx.execute(
                """
                INSERT INTO live_matches (
                    id, owner_account_id, ingest_idempotency_key, correlation_key, realm,
                    map_name, map_display_name, match_group, game_logic, started_at,
                    ended_at, deadline_at, status, outcome, rating_model_version,
                    coverage_json, summary_json, players_json, created_at, updated_at, shared_players_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    ended_at = excluded.ended_at,
                    deadline_at = excluded.deadline_at,
                    status = excluded.status,
                    outcome = excluded.outcome,
                    rating_model_version = excluded.rating_model_version,
                    coverage_json = excluded.coverage_json,
                    summary_json = excluded.summary_json,
                    players_json = excluded.players_json,
                    shared_players_key = excluded.shared_players_key,
                    updated_at = excluded.updated_at
                """,
                [
                    match["id"],
                    match["owner_account_id"],
                    match["ingest_idempotency_key"],
                    match["correlation_key"],
                    match["realm"],
                    match.get("map_name", ""),
                    match.get("map_display_name", ""),
                    match.get("match_group", "pvp"),
                    match.get("game_logic", ""),
                    int(match["started_at"]),
                    match.get("ended_at"),
                    match.get("deadline_at"),
                    match.get("status", "live"),
                    match.get("outcome", "unknown"),
                    match.get("rating_model_version", "v1"),
                    json.dumps(match.get("coverage") or {}, separators=(",", ":")),
                    json.dumps(match.get("summary") or {}, separators=(",", ":")),
                    players_payload,
                    int(match.get("created_at") or now),
                    now,
                    shared_key,
                ],
            )

        if tx is not None:
            _write(tx)
        else:
            with self.db.transaction() as new_tx:
                _write(new_tx)

    def _radar_players_payload(
        self, tx: Any, players: list[dict[str, Any]], realm: str, coverage: dict[str, Any]
    ) -> tuple[str | bytes, str | None]:
        if not self.dbm.compact_history:
            return encode_history(players, compact=False), None
        arena_id = int(coverage.get("replay_arena_unique_id") or 0)
        split = split_radar_players(players, realm, arena_id) if arena_id > 0 else None
        if split is None:
            return encode_history(players, compact=True), None

        key, shared, local = split
        tx.execute(
            "INSERT INTO radar_shared_players (key, players_blob) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
            [key, encode_history(shared, compact=True)],
        )
        return encode_history(local, compact=True), key

    def compact_live_match(self, tx: Any, row: dict[str, Any]) -> None:
        if row["shared_players_key"] is not None or isinstance(row["players_json"], bytes):
            return
        players, key = self._radar_players_payload(
            tx, decode_history(row["players_json"]), row["realm"], json.loads(row["coverage_json"])
        )
        tx.execute(
            "UPDATE live_matches SET players_json = ?, shared_players_key = ? WHERE rowid = ?",
            [players, key, row["history_rowid"]],
        )

    def upsert_player_match_scores(self, rows: list[dict[str, Any]]) -> int:
        """Persist normalized public score fields for each player and match."""
        if not rows:
            return 0
        with self.db.transaction() as tx:
            for row in rows:
                tx.execute(
                    """
                    INSERT INTO radar_player_match_scores (
                        realm, roster_key, arena_unique_id, account_id, model_version,
                        played_at, ship_id, ship_type, tier, mode, signal_tier,
                        actual_raw_xp, actual_base_xp, actual_impact_pr, actual_classic_pr,
                        actual_rating_v2, lobby_median_raw_xp, short_game, is_afk, snapshot_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(realm, roster_key, arena_unique_id, account_id, model_version)
                    DO UPDATE SET
                        played_at = excluded.played_at,
                        ship_id = excluded.ship_id,
                        ship_type = excluded.ship_type,
                        tier = excluded.tier,
                        mode = excluded.mode,
                        signal_tier = excluded.signal_tier,
                        actual_raw_xp = excluded.actual_raw_xp,
                        actual_base_xp = excluded.actual_base_xp,
                        actual_impact_pr = excluded.actual_impact_pr,
                        actual_classic_pr = excluded.actual_classic_pr,
                        actual_rating_v2 = excluded.actual_rating_v2,
                        lobby_median_raw_xp = excluded.lobby_median_raw_xp,
                        short_game = excluded.short_game,
                        is_afk = excluded.is_afk,
                        snapshot_id = excluded.snapshot_id
                    """,
                    [
                        str(row["realm"]),
                        str(row["roster_key"]),
                        int(row.get("arena_unique_id") or 0),
                        int(row["account_id"]),
                        str(row.get("model_version") or "v2"),
                        int(row["played_at"]),
                        int(row["ship_id"]),
                        str(row.get("ship_type") or ""),
                        int(row.get("tier") or 0),
                        str(row.get("mode") or "pvp"),
                        str(row["signal_tier"]),
                        row.get("actual_raw_xp"),
                        row.get("actual_base_xp"),
                        row.get("actual_impact_pr"),
                        row.get("actual_classic_pr"),
                        row.get("actual_rating_v2"),
                        row.get("lobby_median_raw_xp"),
                        int(bool(row.get("short_game"))),
                        int(bool(row.get("is_afk"))),
                        row.get("snapshot_id"),
                    ],
                )
        return len(rows)

    def delete_player_match_scores(self, realm: str, account_id: int) -> int:
        """Purge stored score observations for a player whose profile is hidden."""
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM radar_player_match_scores WHERE realm = ? AND account_id = ?",
                [realm, int(account_id)],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"])

    def get_player_match_scores(
        self,
        realm: str,
        account_id: int,
        *,
        mode: str | None = None,
        ship_id: int | None = None,
        model_version: str = "v2",
        since_ts: int | None = None,
        until_ts: int | None = None,
        signal_tiers: tuple[str, ...] | None = None,
        exclude_afk: bool = False,
        require_rating_v2: bool = False,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        filters = ["realm = ?", "account_id = ?", "model_version = ?"]
        params: list[Any] = [realm, account_id, model_version]
        if mode is not None:
            filters.append("mode = ?")
            params.append(mode)
        if ship_id is not None:
            filters.append("ship_id = ?")
            params.append(int(ship_id))
        if since_ts is not None:
            filters.append("played_at >= ?")
            params.append(since_ts)
        if until_ts is not None:
            filters.append("played_at <= ?")
            params.append(until_ts)
        if signal_tiers:
            placeholders = ", ".join("?" for _ in signal_tiers)
            filters.append(f"signal_tier IN ({placeholders})")
            params.extend(signal_tiers)
        if exclude_afk:
            filters.append("COALESCE(is_afk, 0) = 0")
        if require_rating_v2:
            filters.append("actual_rating_v2 IS NOT NULL AND actual_impact_pr IS NOT NULL")
        rows = self.db.query(
            f"""
            WITH ranked AS (
                SELECT rowid AS score_id, ROW_NUMBER() OVER (
                    PARTITION BY arena_unique_id,
                                 CASE WHEN arena_unique_id = 0 THEN roster_key END
                    ORDER BY CASE signal_tier
                                 WHEN 'replay_verified' THEN 0 WHEN 'api_exact' THEN 1 ELSE 2
                             END, played_at DESC, roster_key
                ) AS position
                FROM radar_player_match_scores
                WHERE {" AND ".join(filters)}
            )
            SELECT s.realm, s.roster_key, s.arena_unique_id, s.account_id, s.model_version,
                   s.played_at, s.ship_id, s.ship_type, s.tier, s.mode, s.signal_tier,
                   s.actual_raw_xp, s.actual_base_xp, s.actual_impact_pr, s.actual_classic_pr,
                   s.actual_rating_v2, s.lobby_median_raw_xp, s.short_game, s.is_afk, s.snapshot_id,
                   rr.results_json AS _replay_results_blob
            FROM ranked r
            JOIN radar_player_match_scores s ON s.rowid = r.score_id
            LEFT JOIN radar_replay_results rr
              ON s.arena_unique_id > 0 AND rr.roster_key = s.roster_key AND rr.arena_unique_id = s.arena_unique_id
            WHERE r.position = 1
            ORDER BY s.played_at DESC, s.arena_unique_id DESC, s.roster_key
            LIMIT ?
            """,
            [*params, max(0, limit)],
        )
        for row in rows:
            blob = row.pop("_replay_results_blob", None)
            duration_sec = 0
            if blob is not None:
                try:
                    decoded = decode_history(blob)
                    if isinstance(decoded, dict):
                        duration_sec = max(0, int(decoded.get("duration_sec") or 0))
                except Exception:
                    duration_sec = 0
            row["duration_sec"] = duration_sec
        return rows

    def get_live_match_for_owner(
        self, match_id: str, owner_account_id: str, *, tx: Any | None = None
    ) -> dict[str, Any] | None:
        conn = tx if tx is not None else self.db
        rows = conn.query(
            f"SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches WHERE id = ? AND owner_account_id = ?",
            [match_id, owner_account_id],
        )
        return self._decode_live_match(rows[0]) if rows else None

    def get_live_match_internal(self, match_id: str, *, tx: Any | None = None) -> dict[str, Any] | None:
        conn = tx if tx is not None else self.db
        rows = conn.query(f"SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches WHERE id = ?", [match_id])
        return self._decode_live_match(rows[0]) if rows else None

    def list_live_matches_for_owner(
        self,
        owner_account_id: str,
        *,
        limit: int = 30,
        since: int | None = None,
        until: int | None = None,
        before_started: int | None = None,
        before_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Owner's matches, newest first. `since`/`until` bound `started_at` half-open `[since, until)`;
        `(before_started, before_id)` is a keyset cursor (ordered by `started_at DESC, id DESC`)."""
        lim = max(1, min(100, limit))
        # One total order for every page (first or continued), so ties on started_at never skip rows.
        where = ["owner_account_id = ?"]
        args: list[Any] = [owner_account_id]
        if since is not None:
            where.append("started_at >= ?")
            args.append(int(since))
        if until is not None:
            where.append("started_at < ?")
            args.append(int(until))
        if before_started is not None:
            where.append("(started_at, id) < (?, ?)")
            args.extend([int(before_started), str(before_id or "")])
        rows = self.db.query(
            f"""
            SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches
            WHERE {" AND ".join(where)}
            ORDER BY started_at DESC, id DESC
            LIMIT ?
            """,
            [*args, lim],
        )
        return [self._decode_live_match(r) for r in rows]

    def count_live_matches_for_owner(self, owner_account_id: str, bounds: list[int]) -> list[int]:
        """Counts for the half-open `started_at` ranges split by ascending `bounds`:
        `(-inf, b0), [b0, b1), ..., [bn, +inf)` (len(bounds) + 1 values)."""
        edges = [int(b) for b in bounds]
        cases = []
        args: list[Any] = []
        lo: int | None = None
        for hi in [*edges, None]:
            cond = []
            if lo is not None:
                cond.append("started_at >= ?")
                args.append(lo)
            if hi is not None:
                cond.append("started_at < ?")
                args.append(hi)
            cases.append(f"SUM(CASE WHEN {' AND '.join(cond) or '1'} THEN 1 ELSE 0 END) AS c{len(cases)}")
            lo = hi
        row = self.db.query(
            f"SELECT {', '.join(cases)} FROM live_matches WHERE owner_account_id = ?",
            [*args, owner_account_id],
        )[0]
        return [int(row[f"c{i}"] or 0) for i in range(len(cases))]

    def list_recent_live_matches_for_owner(
        self, owner_account_id: str, realm: str, *, since: int, until: int, tx: Any | None = None
    ) -> list[dict[str, Any]]:
        conn = tx if tx is not None else self.db
        rows = conn.query(
            f"""
            SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches
            WHERE owner_account_id = ? AND realm = ? AND started_at >= ? AND started_at <= ?
            ORDER BY started_at DESC LIMIT 50
            """,
            [owner_account_id, realm, since, until],
        )
        return [self._decode_live_match(r) for r in rows]

    def owner_has_attached_arena(
        self,
        owner_account_id: str,
        realm: str,
        arena_unique_id: int,
        *,
        exclude_match_id: str,
        tx: Any | None = None,
    ) -> bool:
        """True if `owner_account_id` already has a different match in `realm` bound to `arena_unique_id`."""
        if arena_unique_id <= 0:
            return False
        conn = tx if tx is not None else self.db
        rows = conn.query(
            """
            SELECT id, coverage_json FROM live_matches
            WHERE owner_account_id = ? AND realm = ? AND id != ?
              AND coverage_json LIKE '%"replay_arena_unique_id"%'
            ORDER BY started_at DESC LIMIT 200
            """,
            [owner_account_id, realm, exclude_match_id],
        )
        for r in rows:
            try:
                cov = json.loads(r["coverage_json"])
            except ValueError:
                continue
            existing = cov.get("replay_arena_unique_id")
            if existing is not None:
                try:
                    if int(existing) == int(arena_unique_id):
                        return True
                except (TypeError, ValueError):
                    pass
        return False

    def list_recent_live_matches(
        self, realm: str, *, since: int, until: int | None = None
    ) -> list[dict[str, Any]]:
        """All owners' matches in a realm within `[since, until]` (for cross-squad replay sharing)."""
        if until is not None:
            rows = self.db.query(
                f"""
                SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches
                WHERE realm = ? AND started_at >= ? AND started_at <= ?
                ORDER BY started_at DESC LIMIT 500
                """,
                [realm, since, until],
            )
        else:
            rows = self.db.query(
                f"SELECT {_LIVE_MATCH_COLUMNS} FROM live_matches WHERE realm = ? AND started_at >= ? ORDER BY started_at DESC LIMIT 500",
                [realm, since],
            )
        return [self._decode_live_match(r) for r in rows]

    def get_replay_results(
        self,
        roster_key: str,
        arena_unique_id: int | None = None,
        *,
        tx: Any | None = None,
    ) -> dict[str, Any] | None:
        conn = tx if tx is not None else self.db
        if arena_unique_id is not None:
            rows = conn.query(
                "SELECT results_json FROM radar_replay_results WHERE roster_key = ? AND arena_unique_id = ?",
                [roster_key, int(arena_unique_id)],
            )
        else:
            rows = conn.query(
                """
                SELECT results_json FROM radar_replay_results
                WHERE roster_key = ?
                ORDER BY updated_at DESC LIMIT 1
                """,
                [roster_key],
            )
        return decode_history(rows[0]["results_json"]) if rows else None

    def list_replay_results_for_roster(
        self,
        roster_key: str,
        *,
        started_at: int,
        window_seconds: int = 1200,
    ) -> list[dict[str, Any]]:
        """All stored replay results matching `roster_key` within `started_at ± window_seconds`."""
        rows = self.db.query(
            """
            SELECT results_json FROM radar_replay_results
            WHERE roster_key = ?
              AND match_started_at BETWEEN ? AND ?
            ORDER BY updated_at DESC
            """,
            [roster_key, int(started_at) - int(window_seconds), int(started_at) + int(window_seconds)],
        )
        return [decode_history(r["results_json"]) for r in rows]

    def merge_and_save_replay_results(
        self,
        roster_key: str,
        *,
        realm: str,
        arena_unique_id: int,
        match_started_at: int,
        game_build: int,
        constants_build: int,
        incoming: dict[str, Any],
        merger: Callable[[dict[str, Any] | None, dict[str, Any]], dict[str, Any]],
        tx: Any | None = None,
    ) -> dict[str, Any]:
        """Atomically read, merge private earnings, and persist replay results in one SQLite transaction."""
        now = int(time.time())
        arena_id = int(arena_unique_id)

        def _do(cur_tx: Any) -> dict[str, Any]:
            rows = cur_tx.query(
                """
                SELECT results_json, match_started_at FROM radar_replay_results
                WHERE roster_key = ? AND arena_unique_id = ?
                """,
                [roster_key, arena_id],
            )
            existing = decode_history(rows[0]["results_json"]) if rows else None
            effective_started_at = (
                int(rows[0]["match_started_at"])
                if rows and int(rows[0]["match_started_at"]) > 0
                else int(match_started_at)
            )
            merged = merger(existing, incoming)
            if existing is not None and merged == existing:
                return existing
            cur_tx.execute(
                """
                INSERT INTO radar_replay_results (
                    roster_key, arena_unique_id, realm, match_started_at, game_build, constants_build,
                    results_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(roster_key, arena_unique_id) DO UPDATE SET
                    results_json = excluded.results_json,
                    updated_at = excluded.updated_at
                """,
                [
                    roster_key,
                    arena_id,
                    realm,
                    effective_started_at,
                    int(game_build),
                    int(constants_build),
                    encode_history(merged, compact=self.dbm.compact_history),
                    now,
                    now,
                ],
            )
            return merged

        if tx is not None:
            return _do(tx)
        with self.db.transaction() as new_tx:
            return _do(new_tx)

    def save_replay_results(
        self,
        roster_key: str,
        *,
        realm: str,
        arena_unique_id: int,
        game_build: int,
        constants_build: int,
        results: dict[str, Any],
        match_started_at: int | None = None,
    ) -> None:
        now = int(time.time())
        started = int(match_started_at) if match_started_at is not None else now
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO radar_replay_results (
                    roster_key, arena_unique_id, realm, match_started_at, game_build, constants_build,
                    results_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(roster_key, arena_unique_id) DO UPDATE SET
                    results_json = excluded.results_json,
                    updated_at = excluded.updated_at
                """,
                [
                    roster_key,
                    int(arena_unique_id),
                    realm,
                    started,
                    int(game_build),
                    int(constants_build),
                    encode_history(results, compact=self.dbm.compact_history),
                    now,
                    now,
                ],
            )

    def prune_expired_credentials(self) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "DELETE FROM app_sessions WHERE expires_at < ? OR (revoked_at IS NOT NULL AND revoked_at < ?)",
                [now - 86400, now - 7 * 86400],
            )
            tx.execute(
                "DELETE FROM email_action_tokens WHERE expires_at < ?",
                [now - 86400],
            )

    def upsert_replay_timeline(
        self,
        *,
        roster_key: str,
        arena_unique_id: int,
        uploader_account_db_id: int,
        owner_account_id: str,
        timeline: dict[str, Any],
        signal_flags: dict[str, Any],
    ) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO radar_replay_timelines (
                    roster_key, arena_unique_id, uploader_account_db_id, owner_account_id,
                    timeline_json, signal_flags_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(roster_key, arena_unique_id, uploader_account_db_id, owner_account_id)
                DO UPDATE SET
                    timeline_json = excluded.timeline_json,
                    signal_flags_json = excluded.signal_flags_json,
                    updated_at = excluded.updated_at
                """,
                [
                    roster_key,
                    int(arena_unique_id),
                    int(uploader_account_db_id),
                    owner_account_id,
                    json.dumps(timeline, separators=(",", ":")),
                    json.dumps(signal_flags, separators=(",", ":")),
                    now,
                    now,
                ],
            )

    def get_replay_timeline(
        self,
        *,
        roster_key: str,
        arena_unique_id: int,
        uploader_account_db_id: int,
        owner_account_id: str | None = None,
    ) -> dict[str, Any] | None:
        if owner_account_id is not None:
            rows = self.db.query(
                """
                SELECT timeline_json, signal_flags_json, updated_at
                FROM radar_replay_timelines
                WHERE roster_key = ? AND arena_unique_id = ? AND uploader_account_db_id = ? AND owner_account_id = ?
                ORDER BY updated_at DESC LIMIT 1
                """,
                [roster_key, int(arena_unique_id), int(uploader_account_db_id), owner_account_id],
            )
        else:
            rows = self.db.query(
                """
                SELECT timeline_json, signal_flags_json, updated_at
                FROM radar_replay_timelines
                WHERE roster_key = ? AND arena_unique_id = ? AND uploader_account_db_id = ?
                ORDER BY updated_at DESC LIMIT 1
                """,
                [roster_key, int(arena_unique_id), int(uploader_account_db_id)],
            )
        if not rows:
            return None
        r = rows[0]
        return {
            "timeline": json.loads(r["timeline_json"]),
            "signal_flags": json.loads(r["signal_flags_json"]),
            "updated_at": int(r["updated_at"]),
        }

    def get_ai_summary(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
    ) -> dict[str, Any] | None:
        rows = self.db.query(
            """
            SELECT status, lease_token, lease_expires_at, generator_kind, summary_json, created_at, updated_at
            FROM match_ai_summaries
            WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
              AND lang = ? AND input_revision = ? AND model_id = ?
              AND prompt_version = ? AND schema_version = ?
            LIMIT 1
            """,
            [
                deployment_scope,
                battle_key,
                int(subject_account_db_id),
                lang,
                input_revision,
                model_id,
                prompt_version,
                int(schema_version),
            ],
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "status": str(r["status"]),
            "lease_token": r["lease_token"],
            "lease_expires_at": int(r["lease_expires_at"]) if r["lease_expires_at"] is not None else None,
            "generator_kind": r["generator_kind"],
            "summary": json.loads(r["summary_json"]) if r["summary_json"] else None,
            "created_at": int(r["created_at"]),
            "updated_at": int(r["updated_at"]),
        }

    def get_latest_llm_summary(
        self,
        *,
        deployment_scope: str,
        battle_keys: list[str],
        subject_account_db_id: int,
        lang: str,
    ) -> dict[str, Any] | None:
        """Most recently saved LLM summary for a battle & player in any revision / prompt / model.

        Saved reviews stay visible forever; only an admin regenerate replaces them (as the newest row).
        """
        keys = [k for k in dict.fromkeys(battle_keys) if k]
        if not keys:
            return None
        rows = self.db.query(
            f"""
            SELECT battle_key, input_revision, model_id, prompt_version, summary_json, updated_at
            FROM match_ai_summaries
            WHERE deployment_scope = ? AND battle_key IN ({",".join("?" for _ in keys)})
              AND subject_account_db_id = ? AND lang = ?
              AND generator_kind = 'llm' AND summary_json IS NOT NULL AND status IN ('ready', 'pending')
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            [deployment_scope, *keys, int(subject_account_db_id), lang],
        )
        if not rows:
            return None
        r = rows[0]
        try:
            summary = json.loads(r["summary_json"])
        except (TypeError, ValueError):
            return None
        return {
            "battle_key": str(r["battle_key"]),
            "input_revision": str(r["input_revision"]),
            "model_id": str(r["model_id"]),
            "prompt_version": str(r["prompt_version"]),
            "summary": summary,
            "updated_at": int(r["updated_at"]),
        }

    def claim_ai_summary_job(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        lease_ttl_seconds: int = 120,
        force: bool = False,
        audit_account_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Atomically claim a battle-scoped summary generation job (1 per player per battle).

        Returns `(claimed, existing_row)`. If `claimed` is False, another squadmate/client/worker
        already owns an active lease, completed `'ready'`, or recorded a `'failed_cooldown'`.

        `force=True` (admin regenerate) also reclaims `'ready'` / `'failed_cooldown'` rows, but never
        steals a live pending lease. The previous `summary_json` is kept so a failed regenerate can
        restore it via `restore_ai_summary_ready`.
        """
        with self.db.transaction() as tx:
            return self._claim_ai_summary_tx(
                tx,
                deployment_scope=deployment_scope,
                battle_key=battle_key,
                subject_account_db_id=subject_account_db_id,
                lang=lang,
                input_revision=input_revision,
                model_id=model_id,
                prompt_version=prompt_version,
                schema_version=schema_version,
                lease_token=lease_token,
                lease_ttl_seconds=lease_ttl_seconds,
                force=force,
                audit_account_id=audit_account_id,
                audit_detail=audit_detail,
            )

    def _claim_ai_summary_tx(
        self,
        tx: Any,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        lease_ttl_seconds: int,
        force: bool,
        audit_account_id: str | None,
        audit_detail: dict[str, Any] | None,
    ) -> tuple[bool, dict[str, Any] | None]:
        now = int(time.time())
        expires = now + max(15, int(lease_ttl_seconds))
        rows = tx.query(
            """
            SELECT status, lease_token, lease_expires_at, generator_kind, summary_json, created_at, updated_at
            FROM match_ai_summaries
            WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
              AND lang = ? AND input_revision = ? AND model_id = ?
              AND prompt_version = ? AND schema_version = ?
            LIMIT 1
            """,
            [
                deployment_scope,
                battle_key,
                int(subject_account_db_id),
                lang,
                input_revision,
                model_id,
                prompt_version,
                int(schema_version),
            ],
        )
        if rows:
            r = rows[0]
            st = str(r["status"])
            exp = int(r["lease_expires_at"] or 0)
            if st == "pending" and exp > now:
                return False, {
                    "status": st,
                    "generator_kind": r["generator_kind"],
                    "summary": json.loads(r["summary_json"]) if r["summary_json"] else None,
                }
            kept_llm = r["generator_kind"] == "llm" and bool(r["summary_json"])
            if not force and st == "pending" and kept_llm:
                tx.execute(
                    """
                    UPDATE match_ai_summaries
                    SET status = 'ready', lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                    WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                      AND lang = ? AND input_revision = ? AND model_id = ?
                      AND prompt_version = ? AND schema_version = ?
                    """,
                    [
                        now,
                        deployment_scope,
                        battle_key,
                        int(subject_account_db_id),
                        lang,
                        input_revision,
                        model_id,
                        prompt_version,
                        int(schema_version),
                    ],
                )
                return False, {
                    "status": "ready",
                    "generator_kind": "llm",
                    "summary": json.loads(r["summary_json"]),
                }
            if not force and st == "ready" and r["generator_kind"] == "llm":
                return False, {
                    "status": st,
                    "generator_kind": r["generator_kind"],
                    "summary": json.loads(r["summary_json"]) if r["summary_json"] else None,
                }
            if not force and st == "failed_cooldown" and exp > now:
                return False, {
                    "status": st,
                    "generator_kind": r["generator_kind"],
                    "summary": json.loads(r["summary_json"]) if r["summary_json"] else None,
                }
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET status = 'pending', lease_token = ?, lease_expires_at = ?, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                """,
                [
                    lease_token,
                    expires,
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                ],
            )
            if force and audit_account_id:
                self._write_audit_tx(tx, audit_account_id, "ai_summary_regenerated", audit_detail or {}, now)
            return True, None

        tx.execute(
            """
            INSERT INTO match_ai_summaries (
                deployment_scope, battle_key, subject_account_db_id, lang, input_revision,
                model_id, prompt_version, schema_version, status, lease_token, lease_expires_at,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
            """,
            [
                deployment_scope,
                battle_key,
                int(subject_account_db_id),
                lang,
                input_revision,
                model_id,
                prompt_version,
                int(schema_version),
                lease_token,
                expires,
                now,
                now,
            ],
        )
        if force and audit_account_id:
            self._write_audit_tx(tx, audit_account_id, "ai_summary_regenerated", audit_detail or {}, now)
        return True, None

    def find_active_ai_summary_job(
        self,
        *,
        deployment_scope: str,
        battle_keys: list[str],
        subject_account_db_id: int,
        lang: str,
        tx: Any | None = None,
    ) -> dict[str, Any] | None:
        """A live pending job for this player & battle under any alias key / revision / prompt / model."""
        keys = [k for k in dict.fromkeys(battle_keys) if k]
        if not keys:
            return None
        rows = (tx or self.db).query(
            f"""
            SELECT battle_key, input_revision, model_id, prompt_version, schema_version, generator_kind,
                   summary_json, lease_expires_at
            FROM match_ai_summaries
            WHERE deployment_scope = ? AND battle_key IN ({",".join("?" for _ in keys)})
              AND subject_account_db_id = ? AND lang = ? AND status = 'pending' AND lease_expires_at > ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            [deployment_scope, *keys, int(subject_account_db_id), lang, int(time.time())],
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "status": "pending",
            "battle_key": str(r["battle_key"]),
            "input_revision": str(r["input_revision"]),
            "model_id": str(r["model_id"]),
            "prompt_version": str(r["prompt_version"]),
            "schema_version": int(r["schema_version"]),
            "generator_kind": r["generator_kind"],
            "summary": json.loads(r["summary_json"]) if r["summary_json"] else None,
            "lease_expires_at": int(r["lease_expires_at"] or 0),
        }

    def claim_and_enqueue_ai_summary_job(
        self,
        *,
        queue: Any,
        payload: dict[str, Any],
        alias_battle_keys: list[str],
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        lease_ttl_seconds: int,
        force: bool = False,
        audit_account_id: str | None = None,
        audit_detail: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Claim the summary row and enqueue its durable job in ONE transaction.

        Refuses (returns the live row) while any alias key / revision already has a live pending job,
        so a replay attach or a new prompt version never starts a second generation for the same player.
        """
        with self.db.transaction() as tx:
            active = self.find_active_ai_summary_job(
                deployment_scope=deployment_scope,
                battle_keys=[battle_key, *alias_battle_keys],
                subject_account_db_id=subject_account_db_id,
                lang=lang,
                tx=tx,
            )
            if active is not None:
                return False, active
            claimed, existing = self._claim_ai_summary_tx(
                tx,
                deployment_scope=deployment_scope,
                battle_key=battle_key,
                subject_account_db_id=subject_account_db_id,
                lang=lang,
                input_revision=input_revision,
                model_id=model_id,
                prompt_version=prompt_version,
                schema_version=schema_version,
                lease_token=lease_token,
                lease_ttl_seconds=lease_ttl_seconds,
                force=force,
                audit_account_id=audit_account_id,
                audit_detail=audit_detail,
            )
            if claimed and queue is not None:
                queue.enqueue(payload, tx=tx)
            return claimed, existing

    def takeover_ai_summary_lease(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        request_token: str,
        exec_token: str,
        lease_ttl_seconds: int,
        deadline_at: int,
    ) -> str:
        """Fence a queue delivery: swap in this delivery's `exec_token` (= `request_token:<suffix>`).

        The request stays recoverable until `deadline_at` even if an earlier delivery's lease lapsed: as
        long as the row is still pending under this request's token (nobody re-claimed it), the delivery
        takes it over. Any earlier delivery loses its token, so its publish / restore / release / cooldown
        writes become no-ops.

        Returns `"ok"` (full execution lease granted), `"late"` (taken over with a short lease because a
        full call no longer fits before the deadline: the caller must settle the row now) or `"gone"`
        (published, settled or re-claimed by a newer request).
        """
        now = int(time.time())
        expires = now + max(15, int(lease_ttl_seconds))
        result = "ok"
        if expires > int(deadline_at):
            expires, result = now + 15, "late"
        prefix = f"{request_token}:"
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET lease_token = ?, lease_expires_at = ?, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                  AND status = 'pending'
                  AND (lease_token = ? OR substr(lease_token, 1, ?) = ?)
                """,
                [
                    exec_token,
                    expires,
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                    request_token,
                    len(prefix),
                    prefix,
                ],
            )
            return result if int(tx.query("SELECT changes() AS c")[0]["c"]) == 1 else "gone"

    def publish_ai_summary(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        generator_kind: str,
        summary: dict[str, Any],
    ) -> bool:
        """Compare-and-set publish on lease_token so stale workers never overwrite newer results."""
        now = int(time.time())
        with self.db.transaction() as tx:
            rows = tx.query(
                """
                SELECT lease_token FROM match_ai_summaries
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                LIMIT 1
                """,
                [
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                ],
            )
            if not rows or rows[0]["lease_token"] != lease_token:
                return False
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET status = 'ready', lease_token = NULL, lease_expires_at = NULL,
                    generator_kind = ?, summary_json = ?, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                """,
                [
                    generator_kind,
                    json.dumps(summary, ensure_ascii=False, separators=(",", ":")),
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                ],
            )
            return True

    def fail_ai_summary_cooldown(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        cooldown_seconds: int = 60,
    ) -> bool:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET status = 'failed_cooldown', lease_token = NULL, lease_expires_at = ?, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ? AND lease_token = ?
                """,
                [
                    now + max(10, int(cooldown_seconds)),
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                    lease_token,
                ],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"]) == 1

    def restore_ai_summary_ready(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
    ) -> bool:
        """Undo a failed forced regenerate: flip back to the kept LLM summary if this lease still holds."""
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET status = 'ready', lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                  AND status = 'pending' AND lease_token = ?
                  AND generator_kind = 'llm' AND summary_json IS NOT NULL
                """,
                [
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                    lease_token,
                ],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"]) == 1

    def release_ai_summary_lease(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
    ) -> bool:
        """Drop a pending job row if this worker still holds its lease (e.g. skipped due to open circuit).

        A row still carrying a previous LLM summary (forced regenerate) is never deleted.
        """
        with self.db.transaction() as tx:
            tx.execute(
                """
                DELETE FROM match_ai_summaries
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                  AND status = 'pending' AND lease_token = ?
                  AND NOT (generator_kind = 'llm' AND summary_json IS NOT NULL)
                """,
                [
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                    lease_token,
                ],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"]) == 1

    def renew_ai_summary_lease(
        self,
        *,
        deployment_scope: str,
        battle_key: str,
        subject_account_db_id: int,
        lang: str,
        input_revision: str,
        model_id: str,
        prompt_version: str,
        schema_version: int,
        lease_token: str,
        lease_ttl_seconds: int,
    ) -> bool:
        """Extend a still-live pending lease this worker holds (called once LLM capacity is acquired).

        An already-expired lease is not revived: clients were told the job ended, so the worker aborts.
        """
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE match_ai_summaries
                SET lease_expires_at = ?, updated_at = ?
                WHERE deployment_scope = ? AND battle_key = ? AND subject_account_db_id = ?
                  AND lang = ? AND input_revision = ? AND model_id = ?
                  AND prompt_version = ? AND schema_version = ?
                  AND status = 'pending' AND lease_token = ? AND lease_expires_at > ?
                """,
                [
                    now + max(15, int(lease_ttl_seconds)),
                    now,
                    deployment_scope,
                    battle_key,
                    int(subject_account_db_id),
                    lang,
                    input_revision,
                    model_id,
                    prompt_version,
                    int(schema_version),
                    lease_token,
                    now,
                ],
            )
            return int(tx.query("SELECT changes() AS c")[0]["c"]) == 1

    def list_owner_matches_by_correlation(self, realm: str, correlation_key: str) -> list[dict[str, str]]:
        rows = self.db.query(
            """
            SELECT id, owner_account_id
            FROM live_matches
            WHERE realm = ? AND correlation_key = ?
            """,
            [realm, correlation_key],
        )
        return [{"match_id": str(r["id"]), "owner_account_id": str(r["owner_account_id"])} for r in rows]

    @staticmethod
    def _decode_live_match(r: dict[str, Any]) -> dict[str, Any]:
        players = decode_history(r["players_json"])
        if r["shared_players_key"] is not None:
            shared = decode_history(r["shared_players"])
            players = [({**shared[index], **local} if index >= 0 else local) for index, local in players]
        return {
            "id": str(r["id"]),
            "owner_account_id": str(r["owner_account_id"]),
            "ingest_idempotency_key": str(r["ingest_idempotency_key"]),
            "correlation_key": str(r["correlation_key"]),
            "realm": str(r["realm"]),
            "map_name": str(r["map_name"]),
            "map_display_name": str(r["map_display_name"]),
            "match_group": str(r["match_group"]),
            "game_logic": str(r["game_logic"]),
            "started_at": int(r["started_at"]),
            "ended_at": int(r["ended_at"]) if r["ended_at"] is not None else None,
            "deadline_at": int(r["deadline_at"]) if r["deadline_at"] is not None else None,
            "status": str(r["status"]),
            "outcome": str(r["outcome"]),
            "rating_model_version": str(r["rating_model_version"]),
            "coverage": json.loads(r["coverage_json"]),
            "summary": json.loads(r["summary_json"]),
            "players": players,
            "created_at": int(r["created_at"]),
            "updated_at": int(r["updated_at"]),
        }

    @staticmethod
    def _write_audit_tx(tx, account_id: str, action: str, detail: dict[str, Any], now: int) -> None:
        tx.execute(
            """
            INSERT INTO account_audit_log (account_id, action, detail_json, created_at)
            VALUES (?, ?, ?, ?)
            """,
            [account_id, action, json.dumps(detail, separators=(",", ":")), now],
        )
