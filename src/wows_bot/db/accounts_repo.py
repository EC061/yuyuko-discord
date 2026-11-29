"""SQLite WAL repository for unified accounts, sessions, SMTP tokens, follows, and live matches."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Any

from wows_bot.config import Realm
from wows_bot.db.schema import DatabaseManager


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
    def get_account_by_id(self, account_id: str) -> AppAccount | None:
        rows = self.db.query("SELECT * FROM app_accounts WHERE id = ?", [account_id])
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
        now = int(time.time())
        acc_id = uuid.uuid4().hex
        approved = bool(is_approved)

        with self.db.transaction() as tx:
            existing = tx.query("SELECT id FROM app_accounts WHERE email = ?", [norm])
            if existing:
                raise AccountConflictError("email_already_registered")

            if invite_code:
                code = invite_code.strip()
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
                    WHERE code = ? AND revoked_at IS NULL AND uses_count < max_uses
                    """,
                    [code],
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
                    display_name or discord_username,
                    avatar_url,
                    did,
                    discord_username,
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
            new_approved = cur.is_approved or grant_approved
            # Admin is derived dynamically from ADMIN_USER_IDS; never escalated/copied via link/merge
            new_admin = bool(grant_admin)

            if other_rows:
                other = _row_to_account(other_rows[0])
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
                # Revoke all sessions of the absorbed shell account and remove it
                tx.execute(
                    "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                    [now, other.id],
                )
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
                [did, discord_username, avatar_url, int(new_approved), int(new_admin), now, app_account_id],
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
            tx.execute(
                "UPDATE app_accounts SET is_approved = ?, updated_at = ? WHERE id = ?",
                [int(approved), now, app_account_id],
            )
            self._write_audit_tx(
                tx, app_account_id, "set_approval", {"approved": approved, "by": admin_actor}, now
            )
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(rows[0]) if rows else None

    def set_account_active(self, app_account_id: str, *, active: bool, admin_actor: str) -> AppAccount | None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                UPDATE app_accounts
                SET is_active = ?, token_version = token_version + 1, updated_at = ?
                WHERE id = ?
                """,
                [int(active), now, app_account_id],
            )
            if not active:
                tx.execute(
                    "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                    [now, app_account_id],
                )
            self._write_audit_tx(
                tx, app_account_id, "set_active", {"active": active, "by": admin_actor}, now
            )
            rows = tx.query("SELECT * FROM app_accounts WHERE id = ?", [app_account_id])
            return _row_to_account(rows[0]) if rows else None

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
        max_uses: int = 1,
        ttl_hours: int | None = 168,
    ) -> dict[str, Any]:
        now = int(time.time())
        code = secrets.token_urlsafe(12)
        expires_at = (now + ttl_hours * 3600) if ttl_hours else None
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO invite_codes (code, created_by_admin_id, max_uses, uses_count, expires_at, revoked_at, created_at)
                VALUES (?, ?, ?, 0, ?, NULL, ?)
                """,
                [code, admin_id, max(1, max_uses), expires_at, now],
            )
        return {
            "code": code,
            "max_uses": max(1, max_uses),
            "uses_count": 0,
            "expires_at": expires_at,
            "created_at": now,
        }

    def list_invite_codes(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM invite_codes ORDER BY created_at DESC LIMIT ?",
            [limit],
        )
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Sessions & Refresh Token Family Rotation
    # ------------------------------------------------------------------
    def create_session(
        self,
        account_id: str,
        *,
        device_name: str = "",
        ttl_days: int = 30,
    ) -> tuple[str, str]:
        raw_refresh = secrets.token_urlsafe(32)
        now = int(time.time())
        sid = uuid.uuid4().hex
        family_id = uuid.uuid4().hex
        expires_at = now + ttl_days * 86400
        with self.db.transaction() as tx:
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
        return sid, raw_refresh

    def rotate_refresh_session(self, raw_refresh: str, *, device_name: str = "") -> tuple[AppAccount, str]:
        """Rotate refresh token atomically; reuse of any already-rotated token revokes the whole family."""
        token_hash = hash_opaque_token(raw_refresh)
        now = int(time.time())
        new_raw = secrets.token_urlsafe(32)
        new_sid = uuid.uuid4().hex
        auth_error: str | None = None
        rotated_account: AppAccount | None = None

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

        if auth_error is not None or rotated_account is None:
            raise AccountAuthError(auth_error or "invalid_refresh_token")
        return rotated_account, new_raw

    def revoke_refresh_token(self, raw_refresh: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE refresh_token_hash = ?",
                [now, hash_opaque_token(raw_refresh)],
            )

    def revoke_all_sessions(self, account_id: str) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                "UPDATE app_accounts SET token_version = token_version + 1, updated_at = ? WHERE id = ?",
                [now, account_id],
            )
            tx.execute(
                "UPDATE app_sessions SET revoked_at = COALESCE(revoked_at, ?) WHERE account_id = ?",
                [now, account_id],
            )
            self._write_audit_tx(tx, account_id, "revoke_all_sessions", {}, now)

    # ------------------------------------------------------------------
    # Personal Desktop Follows & Resumable Cursor Battle Feed
    # ------------------------------------------------------------------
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

    def get_verified_guildmate_account_ids(self, realm: Realm) -> set[int]:
        """Return WoWS account_ids belonging to approved, Discord-linked app accounts."""
        rows = self.db.query(
            """
            SELECT DISTINCT ub.account_id
            FROM app_accounts aa
            JOIN user_bindings ub ON ub.discord_user_id = aa.discord_user_id
            WHERE aa.is_approved = 1
              AND aa.is_active = 1
              AND aa.discord_user_id IS NOT NULL
              AND ub.realm = ?
            """,
            [realm],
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
            }
            for r in rows
        }

    def record_ship_population_samples(self, samples: list[dict[str, float | int]]) -> None:
        """Update running weighted per-ship utility averages strictly from server-fetched WG stats."""
        if not samples:
            return
        now = int(time.time())
        with self.db.transaction() as tx:
            for s in samples:
                sid = int(s["ship_id"])
                battles = int(s["battles"])
                if battles < 10:
                    continue
                cur = tx.query("SELECT * FROM ship_population_baselines WHERE ship_id = ?", [sid])
                if not cur:
                    tx.execute(
                        """
                        INSERT INTO ship_population_baselines (
                            ship_id, sample_players, total_battles,
                            avg_spotting, avg_potential, avg_planes, avg_survival, updated_at
                        ) VALUES (?, 1, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            sid,
                            battles,
                            float(s["avg_spotting"]),
                            float(s["avg_potential"]),
                            float(s["avg_planes"]),
                            float(s["avg_survival"]),
                            now,
                        ],
                    )
                else:
                    r = cur[0]
                    old_b = int(r["total_battles"])
                    # Cap incremental weight per player at 300 battles so one super-grinder doesn't dominate
                    w_new = min(battles, 300)
                    w_old = min(old_b, 50000)
                    denom = max(1, w_old + w_new)
                    tx.execute(
                        """
                        UPDATE ship_population_baselines
                        SET sample_players = sample_players + 1,
                            total_battles = total_battles + ?,
                            avg_spotting = ?,
                            avg_potential = ?,
                            avg_planes = ?,
                            avg_survival = ?,
                            updated_at = ?
                        WHERE ship_id = ?
                        """,
                        [
                            w_new,
                            (float(r["avg_spotting"]) * w_old + float(s["avg_spotting"]) * w_new) / denom,
                            (float(r["avg_potential"]) * w_old + float(s["avg_potential"]) * w_new) / denom,
                            (float(r["avg_planes"]) * w_old + float(s["avg_planes"]) * w_new) / denom,
                            (float(r["avg_survival"]) * w_old + float(s["avg_survival"]) * w_new) / denom,
                            now,
                            sid,
                        ],
                    )

    # ------------------------------------------------------------------
    # Live Matches & Post-Game Summaries (per-owner access enforced)
    # ------------------------------------------------------------------
    def get_live_match_by_idempotency(
        self, owner_account_id: str, ingest_idempotency_key: str
    ) -> dict[str, Any] | None:
        rows = self.db.query(
            """
            SELECT * FROM live_matches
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
            """
            SELECT * FROM live_matches
            WHERE correlation_key = ? AND started_at >= ?
            ORDER BY updated_at DESC LIMIT 1
            """,
            [correlation_key, cutoff],
        )
        return self._decode_live_match(rows[0]) if rows else None

    def save_live_match(self, match: dict[str, Any]) -> None:
        now = int(time.time())
        with self.db.transaction() as tx:
            tx.execute(
                """
                INSERT INTO live_matches (
                    id, owner_account_id, ingest_idempotency_key, correlation_key, realm,
                    map_name, map_display_name, match_group, game_logic, started_at,
                    ended_at, deadline_at, status, outcome, rating_model_version,
                    coverage_json, summary_json, players_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    ended_at = excluded.ended_at,
                    deadline_at = excluded.deadline_at,
                    status = excluded.status,
                    outcome = excluded.outcome,
                    coverage_json = excluded.coverage_json,
                    summary_json = excluded.summary_json,
                    players_json = excluded.players_json,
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
                    json.dumps(match.get("players") or [], separators=(",", ":")),
                    int(match.get("created_at") or now),
                    now,
                ],
            )

    def get_live_match_for_owner(self, match_id: str, owner_account_id: str) -> dict[str, Any] | None:
        rows = self.db.query(
            "SELECT * FROM live_matches WHERE id = ? AND owner_account_id = ?",
            [match_id, owner_account_id],
        )
        return self._decode_live_match(rows[0]) if rows else None

    def get_live_match_internal(self, match_id: str) -> dict[str, Any] | None:
        rows = self.db.query("SELECT * FROM live_matches WHERE id = ?", [match_id])
        return self._decode_live_match(rows[0]) if rows else None

    def list_live_matches_for_owner(self, owner_account_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        rows = self.db.query(
            """
            SELECT * FROM live_matches
            WHERE owner_account_id = ?
            ORDER BY started_at DESC, created_at DESC
            LIMIT ?
            """,
            [owner_account_id, max(1, min(100, limit))],
        )
        return [self._decode_live_match(r) for r in rows]

    def prune_account_tables(self, *, live_match_days: int = 60, name_cache_days: int = 30) -> None:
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
            tx.execute(
                "DELETE FROM player_name_cache WHERE updated_at < ?",
                [now - name_cache_days * 86400],
            )
            tx.execute(
                "DELETE FROM live_matches WHERE created_at < ?",
                [now - live_match_days * 86400],
            )

    @staticmethod
    def _decode_live_match(r: dict[str, Any]) -> dict[str, Any]:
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
            "players": json.loads(r["players_json"]),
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
