"""Wargaming OpenID authentication, permanent server-side keep-alive, and encrypted private port service."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import random
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlparse

from loguru import logger

from wows_bot.clients.wg_api import PRIORITY_DISCORD, PRIORITY_POLLER, WGApiClient, WGApiError
from wows_bot.config import Realm, Settings
from wows_bot.db.wg_auth_repo import WgAuthorizationRow, WgAuthRepository
from wows_bot.services.events import EventBus
from wows_bot.services.token_crypto import (
    TokenCipher,
    TokenUndecryptableError,
    snapshot_aad,
    token_aad,
)

MAX_EPHEMERAL_ENTRIES = 2000
PENDING_STATE_TTL_SECONDS = 600
EXCHANGE_CODE_TTL_SECONDS = 15
CONFIRM_CODE_TTL_SECONDS = 300
MAINTENANCE_BASE_INTERVAL_SECONDS = 6 * 3600
MAINTENANCE_JITTER_SECONDS = 30 * 60
RENEW_BEFORE_EXPIRY_SECONDS = 7 * 86400
INVALID_CONFIRM_GAP_SECONDS = 3600
CIRCUIT_BREAKER_MIN_ERRORS = 3
CIRCUIT_BREAKER_ERROR_RATIO = 0.20


class WgAuthError(RuntimeError):
    """Sanitized WG OpenID flow error with HTTP status & machine code."""

    def __init__(self, code: str, *, status_code: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass
class _WgPendingState:
    state: str
    purpose: str  # "desktop" | "discord"
    realm: Realm
    owner_key: str
    app_account_id: str | None
    discord_user_id: str | None
    discord_username: str
    code_challenge: str
    local_redirect_port: int
    cookie_hash: str
    confirm_code: str
    expires_at: float
    # Populated after WG callback verification (before commit):
    consumed_callback: bool = False
    exchange_code: str = ""
    exchange_expires_at: float = 0.0
    verified_wg_account_id: int = 0
    verified_nickname: str = ""
    verified_token_expires_at: int = 0
    stashed_row_id: str = ""
    stashed_token_kid: str = ""
    stashed_token_ct: str = ""
    stashed_initial_private: dict[str, Any] | None = None


@dataclass
class _WgBotTicket:
    ticket: str
    discord_user_id: str
    discord_username: str
    realm: Realm
    confirm_code: str
    expires_at: float
    in_flight: bool = False
    discarded: bool = False
    failed_attempts: int = 0


def _pkce_s256(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _human_confirm_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    left = "".join(secrets.choice(alphabet) for _ in range(4))
    right = "".join(secrets.choice(alphabet) for _ in range(4))
    return f"{left}-{right}"


class WgAuthService:
    """Manages WG OpenID desktop/Discord auth, permanent keep-alive prolongation, and private port reads."""

    def __init__(
        self,
        settings: Settings,
        wg_repo: WgAuthRepository,
        wg: WGApiClient,
        events: EventBus | None = None,
        dm_notifier: Any = None,
    ) -> None:
        self.settings = settings
        self.repo = wg_repo.for_origin(settings.wg_auth_origin)
        self.wg = wg
        self.events = events
        self.dm_notifier = dm_notifier
        self._instance_id = f"{settings.wg_auth_origin}-{uuid.uuid4().hex[:8]}"

        self.cipher: TokenCipher | None = None
        if settings.wg_token_keys.strip():
            self.cipher = TokenCipher.from_env_string(settings.wg_token_keys)
        elif settings.wg_openid_enabled:
            raise RuntimeError("WG_TOKEN_KEYS must be configured when WG_OPENID_ENABLED=true")

        self._pending_by_state: dict[str, _WgPendingState] = {}
        self._pending_by_exchange: dict[str, _WgPendingState] = {}
        self._pending_by_discord_confirm: dict[tuple[str, str], _WgPendingState] = {}
        self._bot_tickets: dict[str, _WgBotTicket] = {}
        self._port_locks: dict[tuple[str, int], asyncio.Lock] = {}
        self._bg_port_refreshes: set[tuple[str, int]] = set()
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._login_sem = asyncio.Semaphore(4)
        self._reconciled_once = False

    async def cancel_background_tasks(self) -> None:
        tasks = [task for task in list(self._bg_tasks) if not task.done()]
        for task in tasks:
            task.cancel()
        self._bg_tasks.clear()
        self._bg_port_refreshes.clear()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _new_lease_token(self) -> str:
        return f"{self._instance_id}:{uuid.uuid4().hex[:12]}"

    @property
    def enabled(self) -> bool:
        return bool(self.settings.wg_openid_enabled and self.cipher is not None and self.settings.wg_application_id.strip())

    def _require_enabled(self) -> TokenCipher:
        if not self.enabled or self.cipher is None:
            raise WgAuthError("wg_openid_disabled", status_code=503)
        return self.cipher

    def _prune_ephemeral(self) -> None:
        now = time.monotonic()
        expired_states = [k for k, v in self._pending_by_state.items() if v.expires_at <= now]
        for k in expired_states:
            st = self._pending_by_state.pop(k, None)
            if st and st.exchange_code:
                self._pending_by_exchange.pop(st.exchange_code, None)
        expired_ex = [k for k, v in self._pending_by_exchange.items() if v.exchange_expires_at <= now]
        for k in expired_ex:
            self._pending_by_exchange.pop(k, None)
        expired_dc = [k for k, v in self._pending_by_discord_confirm.items() if v.exchange_expires_at <= now]
        for k in expired_dc:
            self._pending_by_discord_confirm.pop(k, None)
        expired_tickets = [k for k, v in self._bot_tickets.items() if v.expires_at <= now]
        for k in expired_tickets:
            self._bot_tickets.pop(k, None)

        if len(self._pending_by_state) >= MAX_EPHEMERAL_ENTRIES:
            oldest = sorted(self._pending_by_state.items(), key=lambda kv: kv[1].expires_at)[: MAX_EPHEMERAL_ENTRIES // 4]
            for k, v in oldest:
                self._pending_by_state.pop(k, None)
                if v.exchange_code:
                    self._pending_by_exchange.pop(v.exchange_code, None)
        if len(self._bot_tickets) >= MAX_EPHEMERAL_ENTRIES:
            oldest_t = sorted(self._bot_tickets.items(), key=lambda kv: kv[1].expires_at)[: MAX_EPHEMERAL_ENTRIES // 4]
            for k, _ in oldest_t:
                self._bot_tickets.pop(k, None)

    def _default_expires_at(self) -> int:
        return int(time.time()) + (self.settings.wg_auth_token_ttl_days * 86400) - 60

    def _validated_redirect_base(self) -> str:
        base = self.settings.resolved_wg_redirect_base
        try:
            parsed = urlparse(base)
            _ = parsed.port
        except ValueError as exc:
            raise WgAuthError("wg_auth_requires_https", status_code=503) from exc
        host = (parsed.hostname or "").lower()
        is_valid = (
            parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and (
                (parsed.scheme == "https" and bool(host))
                or (parsed.scheme == "http" and host in ("127.0.0.1", "localhost"))
            )
        )
        if not is_valid:
            raise WgAuthError("wg_auth_requires_https", status_code=503)
        return base

    def _callback_url(self, state: str) -> str:
        return f"{self._validated_redirect_base()}/api/v1/wg-auth/callback/{state}"

    def _store_pending_state(self, pending: _WgPendingState) -> None:
        # Cap concurrent active flows per owner_key (evict oldest for this owner if >= 5)
        owner_entries = [
            (k, v)
            for k, v in self._pending_by_state.items()
            if v.owner_key == pending.owner_key
        ]
        if len(owner_entries) >= 5:
            owner_entries.sort(key=lambda kv: kv[1].expires_at)
            for k, old in owner_entries[: len(owner_entries) - 4]:
                self._pending_by_state.pop(k, None)
                if old.exchange_code:
                    self._pending_by_exchange.pop(old.exchange_code, None)
        self._pending_by_state[pending.state] = pending

    # ------------------------------------------------------------------
    # Public Serialization
    # ------------------------------------------------------------------
    def serialize_authorization(
        self,
        row: WgAuthorizationRow,
        *,
        snapshot_fetched_at: int | None = None,
        verified_binding: bool = False,
    ) -> dict[str, Any]:
        now = int(time.time())
        status = row.status
        if self.cipher is None or not self.cipher.has_kid(row.token_kid):
            status = "undecryptable"
        elif status == "active" and row.token_expires_at <= now:
            status = "expired"
        elif status == "active" and (row.token_expires_at - now) < 3 * 86400:
            status = "expiring"

        expires_in_days = round(max(0.0, (row.token_expires_at - now) / 86400.0), 2)
        needs_reauth = status in ("expired", "invalid", "revoked")
        return {
            "realm": row.realm,
            "account_id": row.wg_account_id,
            "nickname": row.nickname,
            "origin": row.origin,
            "read_only": row.origin != self.settings.wg_auth_origin,
            "status": status,
            "expires_at": row.token_expires_at,
            "expires_in_days": expires_in_days,
            "needs_reauth": needs_reauth,
            "keep_alive": status in ("active", "expiring") and self.settings.resolved_wg_auth_maintenance_enabled,
            "last_port_sync_at": snapshot_fetched_at,
            "verified_binding": verified_binding,
        }

    def list_authorizations(
        self,
        *,
        owner_key: str,
        fallback_owner_key: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.repo.list_for_owner(owner_key, fallback_owner_key=fallback_owner_key)
        out: list[dict[str, Any]] = []
        for row in rows:
            snap = self.repo.get_snapshot(row.realm, row.wg_account_id)
            out.append(
                self.serialize_authorization(
                    row,
                    snapshot_fetched_at=snap.fetched_at if (snap and snap.authorization_id == row.id) else None,
                )
            )
        return out

    # ------------------------------------------------------------------
    # Desktop RFC 8252 Loopback Flow
    # ------------------------------------------------------------------
    async def start_desktop_flow(
        self,
        *,
        app_account_id: str,
        owner_key: str,
        realm: Realm,
        code_challenge: str,
        local_redirect_port: int,
    ) -> dict[str, str]:
        self._require_enabled()
        self._prune_ephemeral()
        callback_url = self._callback_url(state := secrets.token_urlsafe(32))
        try:
            async with self._login_sem:
                authorize_url = await self.wg.auth_login_url(
                    realm,
                    callback_url,
                    self._default_expires_at(),
                )
        except WGApiError as exc:
            logger.warning("WG auth_login_url failed (desktop) realm={}: {}", realm, exc)
            raise WgAuthError("wg_login_init_failed", status_code=502) from exc
        pending = _WgPendingState(
            state=state,
            purpose="desktop",
            realm=realm,
            owner_key=owner_key,
            app_account_id=app_account_id,
            discord_user_id=None,
            discord_username="",
            code_challenge=code_challenge,
            local_redirect_port=local_redirect_port,
            cookie_hash="",
            confirm_code="",
            expires_at=time.monotonic() + PENDING_STATE_TTL_SECONDS,
        )
        self._store_pending_state(pending)
        return {"authorize_url": authorize_url, "state": state}

    # ------------------------------------------------------------------
    # Discord DM Flow (Non-mutating ticket -> cookie -> consent page)
    # ------------------------------------------------------------------
    def create_discord_ticket(
        self,
        *,
        discord_user_id: str,
        discord_username: str,
        realm: Realm,
    ) -> tuple[str, str, str]:
        """Create a single-use Discord DM auth ticket. Returns (ticket, auth_url, confirm_code)."""
        self._require_enabled()
        self._prune_ephemeral()
        base = self._validated_redirect_base()
        ticket = secrets.token_urlsafe(24)
        confirm_code = _human_confirm_code()
        self._bot_tickets[ticket] = _WgBotTicket(
            ticket=ticket,
            discord_user_id=str(discord_user_id),
            discord_username=discord_username,
            realm=realm,
            confirm_code=confirm_code,
            expires_at=time.monotonic() + PENDING_STATE_TTL_SECONDS,
        )
        url = f"{base}/api/v1/wg-auth/discord/{ticket}"
        return ticket, url, confirm_code

    def discard_discord_ticket(self, ticket: str) -> None:
        tk = self._bot_tickets.pop(ticket, None)
        if tk is not None:
            tk.discarded = True

    def peek_discord_ticket(self, ticket: str) -> _WgBotTicket | None:
        self._prune_ephemeral()
        tk = self._bot_tickets.get(ticket)
        if tk is None or tk.discarded:
            return None
        return tk

    async def start_discord_from_ticket(self, ticket: str) -> tuple[str, str]:
        """Consume ticket once at POST /go. Returns (wg_authorize_url, raw_cookie_value)."""
        self._require_enabled()
        self._prune_ephemeral()
        tk = self._bot_tickets.get(ticket)
        if tk is None or tk.discarded or tk.expires_at <= time.monotonic():
            self._bot_tickets.pop(ticket, None)
            raise WgAuthError("invalid_or_expired_ticket", status_code=400)
        if tk.in_flight:
            raise WgAuthError("ticket_in_progress", status_code=409)

        state = secrets.token_urlsafe(32)
        callback_url = self._callback_url(state)
        tk.in_flight = True
        try:
            async with self._login_sem:
                authorize_url = await self.wg.auth_login_url(
                    tk.realm,
                    callback_url,
                    self._default_expires_at(),
                )
        except WGApiError as exc:
            tk.in_flight = False
            tk.failed_attempts += 1
            if tk.discarded or tk.expires_at <= time.monotonic() or tk.failed_attempts >= 3:
                self._bot_tickets.pop(ticket, None)
            logger.warning("WG auth_login_url failed (discord) realm={}: {}", tk.realm, exc)
            raise WgAuthError("wg_login_init_failed", status_code=502) from exc
        except BaseException:
            tk.in_flight = False
            tk.failed_attempts += 1
            if tk.discarded or tk.expires_at <= time.monotonic() or tk.failed_attempts >= 3:
                self._bot_tickets.pop(ticket, None)
            raise

        tk.in_flight = False
        if tk.discarded or tk.expires_at <= time.monotonic():
            self._bot_tickets.pop(ticket, None)
            raise WgAuthError("invalid_or_expired_ticket", status_code=400)
        self._bot_tickets.pop(ticket, None)

        raw_cookie = secrets.token_urlsafe(32)
        pending = _WgPendingState(
            state=state,
            purpose="discord",
            realm=tk.realm,
            owner_key=tk.discord_user_id,
            app_account_id=None,
            discord_user_id=tk.discord_user_id,
            discord_username=tk.discord_username,
            code_challenge="",
            local_redirect_port=0,
            cookie_hash=_sha256_hex(raw_cookie),
            confirm_code=tk.confirm_code,
            expires_at=time.monotonic() + PENDING_STATE_TTL_SECONDS,
        )
        self._store_pending_state(pending)
        return authorize_url, raw_cookie

    # ------------------------------------------------------------------
    # Shared WG Callback Handler (No DB writes!)
    # ------------------------------------------------------------------
    async def handle_wg_callback(
        self,
        *,
        state: str,
        raw_params: dict[str, str],
        wgflow_cookie: str | None = None,
    ) -> dict[str, Any]:
        """Verify WG callback, rotate token via prolongate, and stash encrypted material in memory.

        Never writes to SQLite and never logs access_token.
        """
        cipher = self._require_enabled()
        self._prune_ephemeral()
        pending = self._pending_by_state.get(state)
        if pending is None or pending.consumed_callback:
            raise WgAuthError("invalid_or_expired_state", status_code=400)
        pending.consumed_callback = True

        status_val = (raw_params.get("status") or "").strip().lower()
        if status_val != "ok":
            err_code = (raw_params.get("code") or "auth_failed").strip().lower()
            self._pending_by_state.pop(state, None)
            logger.info("WG auth callback non-ok realm={} state={} code={}", pending.realm, state[:6], err_code)
            if pending.purpose == "desktop":
                qs = urlencode({"error": err_code, "state": state})
                return {
                    "kind": "redirect",
                    "url": f"http://127.0.0.1:{pending.local_redirect_port}/callback?{qs}",
                }
            return {"kind": "error_html", "error": err_code}

        if pending.purpose == "discord" and (
            not wgflow_cookie or not hmac.compare_digest(_sha256_hex(wgflow_cookie), pending.cookie_hash)
        ):
            self._pending_by_state.pop(state, None)
            return {"kind": "error_html", "error": "flow_cookie_missing_or_mismatch"}

        url_token = (raw_params.get("access_token") or "").strip()
        raw_aid = (raw_params.get("account_id") or "").strip()
        raw_nick = (raw_params.get("nickname") or "").strip()
        if not url_token or not raw_aid.isdigit():
            self._pending_by_state.pop(state, None)
            return self._callback_error_result(pending, state, "missing_callback_fields")

        claimed_aid = int(raw_aid)

        # Step 1: Verify token owns claimed_aid on pending.realm AND has a WoWS account (private != null)
        try:
            acct_info = await self.wg.get_account_private(
                pending.realm,
                claimed_aid,
                url_token,
                priority=PRIORITY_DISCORD,
            )
        except WGApiError as exc:
            self._pending_by_state.pop(state, None)
            logger.warning("WG callback verify failed realm={} state={} code={}", pending.realm, state[:6], exc.code)
            return self._callback_error_result(pending, state, "wg_verify_failed")

        if acct_info is None:
            self._pending_by_state.pop(state, None)
            return self._callback_error_result(pending, state, "no_wows_account_on_realm")

        priv = acct_info.get("private")
        if not isinstance(priv, dict):
            self._pending_by_state.pop(state, None)
            logger.warning("WG callback forged/mismatched account_id realm={} state={}", pending.realm, state[:6])
            return self._callback_error_result(pending, state, "token_account_mismatch")

        verified_nick = str(acct_info.get("nickname") or raw_nick or f"Player_{claimed_aid}")

        # Step 2: Prolongate immediately to obtain a fresh token that never appeared in browser URLs
        try:
            prolonged = await self.wg.auth_prolongate(
                pending.realm,
                url_token,
                self._default_expires_at(),
                priority=PRIORITY_DISCORD,
            )
        except WGApiError as exc:
            self._pending_by_state.pop(state, None)
            logger.warning("WG callback prolongate failed realm={} state={} code={}", pending.realm, state[:6], exc.code)
            return self._callback_error_result(pending, state, "wg_prolongate_failed")

        fresh_token = str(prolonged.get("access_token") or "")
        prolonged_aid = int(prolonged.get("account_id") or 0)
        fresh_exp = int(prolonged.get("expires_at") or self._default_expires_at())
        if not fresh_token or prolonged_aid != claimed_aid:
            self._pending_by_state.pop(state, None)
            return self._callback_error_result(pending, state, "prolongate_account_mismatch")

        # Only logout original URL token if explicitly enabled after empirical verification
        if self.settings.wg_auth_logout_callback_token and fresh_token != url_token:
            with contextlib.suppress(WGApiError):
                await self.wg.auth_logout(pending.realm, url_token, priority=PRIORITY_DISCORD)

        # Preserve existing row_id for same WG account so snapshot AAD remains valid on re-auth
        existing = self.repo.get_by_wg_account(pending.realm, claimed_aid)
        row_id = existing.id if existing is not None else self.repo.new_row_id()

        kid, ct = cipher.encrypt_str(
            fresh_token,
            aad=token_aad(row_id, pending.realm, claimed_aid),
        )

        pending.verified_wg_account_id = claimed_aid
        pending.verified_nickname = verified_nick
        pending.verified_token_expires_at = fresh_exp
        pending.stashed_row_id = row_id
        pending.stashed_token_kid = kid
        pending.stashed_token_ct = ct
        pending.stashed_initial_private = {
            "port": [int(x) for x in (priv.get("port") or []) if isinstance(x, int) or str(x).isdigit()],
            "gold": int(priv.get("gold") or 0),
            "credits": int(priv.get("credits") or 0),
            "free_xp": int(priv.get("free_xp") or 0),
            "nickname": verified_nick,
        }

        ex_code = secrets.token_urlsafe(32)
        pending.exchange_code = ex_code
        ttl = EXCHANGE_CODE_TTL_SECONDS if pending.purpose == "desktop" else CONFIRM_CODE_TTL_SECONDS
        pending.exchange_expires_at = time.monotonic() + ttl
        self._pending_by_exchange[ex_code] = pending

        logger.info("WG auth callback verified realm={} state={} purpose={}", pending.realm, state[:6], pending.purpose)

        if pending.purpose == "desktop":
            qs = urlencode({"exchange_code": ex_code, "state": state})
            return {
                "kind": "redirect",
                "url": f"http://127.0.0.1:{pending.local_redirect_port}/callback?{qs}",
            }

        # Anti-phishing H1: require the same Discord user to confirm inside Discord via `wws wgauth confirm <CODE>`
        confirm_code = _human_confirm_code()
        pending.confirm_code = confirm_code
        self._pending_by_exchange.pop(ex_code, None)
        if pending.discord_user_id:
            self._pending_by_discord_confirm[(pending.discord_user_id, confirm_code)] = pending

        return {
            "kind": "discord_confirm_code",
            "confirm_code": confirm_code,
            "realm": pending.realm,
            "wg_account_id": claimed_aid,
            "wg_nickname": verified_nick,
            "discord_user_id": pending.discord_user_id or "",
            "discord_username": pending.discord_username,
        }

    def _callback_error_result(self, pending: _WgPendingState, state: str, err: str) -> dict[str, Any]:
        if pending.purpose == "desktop":
            qs = urlencode({"error": err, "state": state})
            return {
                "kind": "redirect",
                "url": f"http://127.0.0.1:{pending.local_redirect_port}/callback?{qs}",
            }
        return {"kind": "error_html", "error": err}

    # ------------------------------------------------------------------
    # Commit Phase (Desktop Exchange + Discord Confirm)
    # ------------------------------------------------------------------
    async def exchange_desktop_code(
        self,
        *,
        exchange_code: str,
        state: str,
        code_verifier: str,
        caller_app_account_id: str,
        caller_owner_key: str,
        bind: bool = True,
        make_default: bool = False,
    ) -> dict[str, Any]:
        self._require_enabled()
        self._prune_ephemeral()
        pending = self._pending_by_exchange.pop(exchange_code, None)
        if pending is None:
            raise WgAuthError("invalid_or_expired_exchange_code", status_code=401)
        self._pending_by_state.pop(pending.state, None)
        if pending.purpose != "desktop" or not hmac.compare_digest(pending.state, state):
            raise WgAuthError("invalid_exchange_state", status_code=401)
        if pending.app_account_id != caller_app_account_id:
            raise WgAuthError("link_bearer_mismatch", status_code=403)
        computed = _pkce_s256(code_verifier)
        if not hmac.compare_digest(computed, pending.code_challenge):
            raise WgAuthError("pkce_verification_failed", status_code=401)

        return await self._commit_pending_authorization(
            pending,
            owner_key=caller_owner_key,
            audit_actor_id=caller_app_account_id,
            bind=bind,
            make_default=make_default,
        )

    async def confirm_discord_by_code(
        self,
        *,
        discord_user_id: str,
        confirm_code: str,
    ) -> dict[str, Any]:
        """Commit a pending Discord WG authorization ONLY when confirmed in Discord by the same user."""
        self._require_enabled()
        self._prune_ephemeral()
        norm_code = confirm_code.strip().upper().replace(" ", "")
        if len(norm_code) == 8 and "-" not in norm_code:
            norm_code = f"{norm_code[:4]}-{norm_code[4:]}"
        pending = self._pending_by_discord_confirm.pop((str(discord_user_id), norm_code), None)
        if pending is None:
            raise WgAuthError("invalid_or_expired_confirm", status_code=400)
        self._pending_by_state.pop(pending.state, None)
        if pending.purpose != "discord" or pending.discord_user_id != str(discord_user_id):
            raise WgAuthError("invalid_confirm_owner", status_code=403)

        return await self._commit_pending_authorization(
            pending,
            owner_key=str(discord_user_id),
            audit_actor_id=str(discord_user_id),
            bind=True,
            make_default=False,
        )

    async def _commit_pending_authorization(
        self,
        pending: _WgPendingState,
        *,
        owner_key: str,
        audit_actor_id: str,
        bind: bool,
        make_default: bool,
    ) -> dict[str, Any]:
        cipher = self._require_enabled()
        # self.repo is strictly scoped to self.settings.wg_auth_origin, so existing (if any) belongs to this origin.
        existing = self.repo.get_by_wg_account(pending.realm, pending.verified_wg_account_id)
        is_transfer = existing is not None and existing.owner_key != owner_key
        previous_owner_key: str | None = existing.owner_key if is_transfer and existing else None
        old_token_to_logout: str | None = None
        lease_token: str | None = None
        leased_row_id: str | None = None

        # M3: verify row_id did not change between callback AAD encryption and commit
        if existing is not None and existing.id != pending.stashed_row_id:
            raise WgAuthError("wg_auth_retry_required", status_code=409)

        now_ts = int(time.time())
        existing_is_live = (
            existing is not None
            and existing.status == "active"
            and existing.token_expires_at > now_ts
        )

        if is_transfer and existing is not None:
            if (
                existing_is_live
                and existing.last_transferred_at
                and (now_ts - existing.last_transferred_at) < self.repo.TRANSFER_COOLDOWN_SECONDS
            ):
                raise WgAuthError("wg_auth_transfer_cooldown", status_code=429)
            lease_token = self._new_lease_token()
            leased = self.repo.acquire_lease(
                existing.id,
                lease_owner=lease_token,
                ttl_seconds=60,
                allowed_origin=self.settings.wg_auth_origin,
            )
            if leased is None:
                raise WgAuthError("wg_auth_busy", status_code=409)
            leased_row_id = existing.id
            try:
                old_token_to_logout = cipher.decrypt_str(
                    leased.token_kid,
                    leased.token_ct,
                    aad=token_aad(leased.id, leased.realm, leased.wg_account_id),
                )
            except TokenUndecryptableError:
                old_token_to_logout = None
        elif existing is None and self.repo.count_for_owner(owner_key) >= self.repo.MAX_AUTHS_PER_OWNER:
            raise WgAuthError("wg_auth_owner_cap", status_code=409)

        try:
            saved = self.repo.upsert_authorization(
                row_id=pending.stashed_row_id,
                origin=self.settings.wg_auth_origin,
                wg_application_id_hash=self.settings.wg_application_id_hash,
                realm=pending.realm,
                wg_account_id=pending.verified_wg_account_id,
                nickname=pending.verified_nickname,
                owner_key=owner_key,
                token_kid=pending.stashed_token_kid,
                token_ct=pending.stashed_token_ct,
                token_expires_at=pending.verified_token_expires_at,
                is_transfer=is_transfer,
                is_origin_takeover=False,
                expected_existing_row_id=pending.stashed_row_id,
                audit_actor_id=audit_actor_id,
                previous_owner_key=previous_owner_key,
            )
        except ValueError as exc:
            if lease_token and leased_row_id:
                self.repo.release_lease(leased_row_id, lease_owner=lease_token)
            raise WgAuthError("wg_auth_retry_required", status_code=409) from exc
        except Exception:
            if lease_token and leased_row_id:
                self.repo.release_lease(leased_row_id, lease_owner=lease_token)
            raise

        # Prime encrypted snapshot immediately from verified callback response
        snap_ts: int | None = None
        if pending.stashed_initial_private is not None:
            s_kid, s_ct = cipher.encrypt_json(
                pending.stashed_initial_private,
                aad=snapshot_aad(saved.id, saved.realm, saved.wg_account_id),
            )
            snap = self.repo.upsert_snapshot(
                realm=saved.realm,
                wg_account_id=saved.wg_account_id,
                authorization_id=saved.id,
                payload_kid=s_kid,
                payload_ct=s_ct,
                ship_count=len(pending.stashed_initial_private.get("port") or []),
                require_active_token_gen=saved.token_gen,
            )
            snap_ts = snap.fetched_at if snap is not None else None

        verified_binding = False
        if bind:
            verified_binding = self.repo.claim_verified_binding(
                owner_key=owner_key,
                realm=saved.realm,
                wg_account_id=saved.wg_account_id,
                nickname=saved.nickname,
                make_default=make_default,
                audit_actor_id=audit_actor_id,
            )

        if old_token_to_logout:
            with contextlib.suppress(WGApiError):
                await self.wg.auth_logout(saved.realm, old_token_to_logout, priority=PRIORITY_DISCORD)

        if is_transfer and previous_owner_key and self.dm_notifier is not None and not previous_owner_key.startswith("app:"):
            with contextlib.suppress(Exception):
                await self.dm_notifier(
                    previous_owner_key,
                    f"⚠️ Your Wargaming port authorization for **{saved.nickname}** ({saved.realm.upper()}) was transferred after re-authorization by another user.",
                )

        if self.events is not None and pending.app_account_id:
            self.events.publish_to_account(
                pending.app_account_id,
                {
                    "type": "wg_auth.linked",
                    "realm": saved.realm,
                    "account_id": saved.wg_account_id,
                    "nickname": saved.nickname,
                },
            )

        return self.serialize_authorization(saved, snapshot_fetched_at=snap_ts, verified_binding=verified_binding)

    # ------------------------------------------------------------------
    # Revoke & Manual Sync / Prolong
    # ------------------------------------------------------------------
    async def revoke_authorization(
        self,
        *,
        owner_key: str,
        fallback_owner_key: str | None,
        realm: Realm,
        wg_account_id: int,
        audit_actor_id: str,
    ) -> bool:
        row = self.repo.get_for_owner(owner_key, realm, wg_account_id, fallback_owner_key=fallback_owner_key)
        if row is None:
            raise WgAuthError("wg_authorization_not_found", status_code=404)
        if row.origin != self.settings.wg_auth_origin:
            raise WgAuthError("cross_origin_mutation_forbidden", status_code=403)

        lease_token = self._new_lease_token()
        leased = self.repo.acquire_lease(
            row.id,
            lease_owner=lease_token,
            ttl_seconds=60,
            allowed_origin=self.settings.wg_auth_origin,
        )
        if leased is None:
            raise WgAuthError("wg_auth_busy", status_code=409)

        try:
            raw_token: str | None = None
            if self.cipher is not None:
                try:
                    raw_token = self.cipher.decrypt_str(
                        leased.token_kid,
                        leased.token_ct,
                        aad=token_aad(leased.id, leased.realm, leased.wg_account_id),
                    )
                except TokenUndecryptableError:
                    raw_token = None

            if raw_token:
                with contextlib.suppress(WGApiError):
                    await self.wg.auth_logout(leased.realm, raw_token, priority=PRIORITY_DISCORD)

            self.repo.delete_authorization_and_snapshot(
                leased.id,
                realm=leased.realm,
                wg_account_id=leased.wg_account_id,
                audit_actor_id=audit_actor_id,
                expected_gen=leased.token_gen,
                lease_owner=lease_token,
            )
            return True
        except Exception:
            self.repo.release_lease(leased.id, lease_owner=lease_token)
            raise

    async def prolong_single(
        self,
        row: WgAuthorizationRow,
        *,
        priority: int = PRIORITY_POLLER,
    ) -> tuple[str, str]:
        """Acquire non-reentrant pre-call lease and prolong one token. Returns (outcome, error_code)."""
        cipher = self._require_enabled()
        if row.origin != self.settings.wg_auth_origin:
            return "skipped_origin", ""
        if not cipher.has_kid(row.token_kid):
            return "undecryptable", ""

        lease_token = self._new_lease_token()
        leased = self.repo.acquire_lease(
            row.id,
            lease_owner=lease_token,
            ttl_seconds=60,
            allowed_origin=self.settings.wg_auth_origin,
        )
        if leased is None:
            return "busy", ""

        try:
            raw_token = cipher.decrypt_str(
                leased.token_kid,
                leased.token_ct,
                aad=token_aad(leased.id, leased.realm, leased.wg_account_id),
            )
        except TokenUndecryptableError:
            self.repo.release_lease(leased.id, lease_owner=lease_token)
            return "undecryptable", ""

        try:
            res = await self.wg.auth_prolongate(
                leased.realm,
                raw_token,
                self._default_expires_at(),
                priority=priority,
            )
        except WGApiError as exc:
            is_invalid = exc.code == 407 and exc.wg_message == "INVALID_ACCESS_TOKEN"
            new_status = self.repo.record_prolong_failure(
                row_id=leased.id,
                expected_gen=leased.token_gen,
                lease_owner=lease_token,
                is_invalid_access_token=is_invalid,
                min_confirm_gap_seconds=INVALID_CONFIRM_GAP_SECONDS,
            )
            if new_status == "invalid":
                await self._notify_invalidated(leased)
                return "invalidated", exc.wg_message or str(exc.code or "error")
            return "failed", exc.wg_message or str(exc.code or "error")
        except Exception:
            self.repo.release_lease(leased.id, lease_owner=lease_token)
            raise

        fresh_token = str(res.get("access_token") or "")
        prolonged_aid = int(res.get("account_id") or 0)
        if prolonged_aid and prolonged_aid != leased.wg_account_id:
            self.repo.release_lease(leased.id, lease_owner=lease_token)
            return "failed", "prolongate_account_mismatch"
        fresh_exp = int(res.get("expires_at") or self._default_expires_at())
        new_kid, new_ct = cipher.encrypt_str(
            fresh_token,
            aad=token_aad(leased.id, leased.realm, leased.wg_account_id),
        )
        committed = self.repo.commit_prolonged_token_cas(
            row_id=leased.id,
            expected_gen=leased.token_gen,
            lease_owner=lease_token,
            new_kid=new_kid,
            new_ct=new_ct,
            new_expires_at=fresh_exp,
        )
        if not committed:
            # Row was deleted or concurrently rotated during WG call -> best-effort logout orphan token
            with contextlib.suppress(WGApiError):
                await self.wg.auth_logout(leased.realm, fresh_token, priority=priority)
            self.repo.release_lease(leased.id, lease_owner=lease_token)
            return "cas_conflict", ""
        return "prolonged", ""

    async def _notify_invalidated(self, row: WgAuthorizationRow) -> None:
        if self.events is not None and row.owner_key.startswith("app:"):
            self.events.publish_to_account(
                row.owner_key[4:],
                {"type": "wg_auth.expired", "realm": row.realm, "account_id": row.wg_account_id},
            )
        if self.dm_notifier is not None and not row.owner_key.startswith("app:"):
            with contextlib.suppress(Exception):
                await self.dm_notifier(
                    row.owner_key,
                    f"⚠️ Your Wargaming port authorization for **{row.nickname}** ({row.realm.upper()}) expired or was revoked by Wargaming. Your last cached port snapshot is still viewable; run `wws wgauth {row.realm}` or re-authorize in the Desktop app to resume live sync.",
                )

    # ------------------------------------------------------------------
    # Private Port Snapshot Retrieval (Single-Flight + Stale Fallback)
    # ------------------------------------------------------------------
    async def get_private_port_payload(
        self,
        *,
        owner_key: str,
        fallback_owner_key: str | None,
        realm: Realm,
        wg_account_id: int,
        force_refresh: bool = False,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Return (decrypted_private_payload, meta) for an owner-scoped WG account.

        Returns (None, {"mode": "approximate", ...}) if no usable authorization exists.
        """
        row = self.repo.get_for_owner(owner_key, realm, wg_account_id, fallback_owner_key=fallback_owner_key)
        if row is None:
            return None, {"mode": "approximate", "auth_status": "none", "stale": False, "fetched_at": 0}

        if self.cipher is None or not self.cipher.has_kid(row.token_kid):
            return None, {"mode": "approximate", "auth_status": "undecryptable", "stale": False, "fetched_at": 0}

        now = int(time.time())
        snap = self.repo.get_snapshot(realm, wg_account_id)
        decrypted_snap: dict[str, Any] | None = None
        if snap is not None and snap.authorization_id == row.id and self.cipher.has_kid(snap.payload_kid):
            try:
                decrypted_snap = self.cipher.decrypt_json(
                    snap.payload_kid,
                    snap.payload_ct,
                    aad=snapshot_aad(snap.authorization_id, realm, wg_account_id),
                )
            except TokenUndecryptableError:
                decrypted_snap = None

        cache_ttl = self.settings.wg_port_cache_seconds
        if (
            decrypted_snap is not None
            and snap is not None
            and not force_refresh
            and (now - snap.fetched_at) < cache_ttl
        ):
            self.repo.touch_last_used(row.id)
            return decrypted_snap, {
                "mode": "authorized",
                "auth_status": self.serialize_authorization(row)["status"],
                "stale": row.status != "active",
                "fetched_at": snap.fetched_at,
                "cache_ttl_s": cache_ttl,
                "auth_row": row,
            }

        # If token is invalid/expired/read-only from another origin, serve preserved stale snapshot if available
        if row.status != "active" or row.token_expires_at <= now or row.origin != self.settings.wg_auth_origin:
            if decrypted_snap is not None and snap is not None:
                return decrypted_snap, {
                    "mode": "authorized",
                    "auth_status": self.serialize_authorization(row)["status"],
                    "stale": True,
                    "fetched_at": snap.fetched_at,
                    "cache_ttl_s": cache_ttl,
                    "auth_row": row,
                }
            return None, {
                "mode": "approximate",
                "auth_status": self.serialize_authorization(row)["status"],
                "stale": False,
                "fetched_at": 0,
            }

        # Stale-while-revalidate: serve saved snapshot instantaneously and refresh in background
        # when the cached snapshot is at least `cache_ttl` (5 min) old and caller did not force refresh.
        # Keep `stale=False` here because the authorization is active and a fresh fetch is in flight;
        # reserve `stale=True` strictly for expired/invalid/cross-origin auth or failed upstream fetches.
        if decrypted_snap is not None and snap is not None and not force_refresh:
            self.repo.touch_last_used(row.id)
            self._schedule_private_port_refresh(
                row_id=row.id,
                realm=realm,
                wg_account_id=wg_account_id,
            )
            return decrypted_snap, {
                "mode": "authorized",
                "auth_status": self.serialize_authorization(row)["status"],
                "stale": False,
                "refreshing": True,
                "fetched_at": snap.fetched_at,
                "cache_ttl_s": cache_ttl,
                "auth_row": row,
            }

        allowed_owner_keys = set(self.repo.candidate_owner_keys(owner_key, fallback_owner_key))
        return await self._fetch_and_save_private_port(
            row=row,
            realm=realm,
            wg_account_id=wg_account_id,
            force_refresh=force_refresh,
            decrypted_snap=decrypted_snap,
            snap=snap,
            priority=PRIORITY_DISCORD,
            allowed_owner_keys=allowed_owner_keys,
        )

    def _schedule_private_port_refresh(
        self,
        *,
        row_id: str,
        realm: Realm,
        wg_account_id: int,
    ) -> None:
        key = (realm, wg_account_id)
        if key in self._bg_port_refreshes:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._bg_port_refreshes.add(key)

        async def _runner() -> None:
            try:
                row = self.repo.get_by_id(row_id)
                if (
                    row is None
                    or row.status != "active"
                    or row.token_expires_at <= int(time.time())
                    or row.origin != self.settings.wg_auth_origin
                ):
                    return
                await self._fetch_and_save_private_port(
                    row=row,
                    realm=realm,
                    wg_account_id=wg_account_id,
                    force_refresh=False,
                    decrypted_snap=None,
                    snap=None,
                    priority=PRIORITY_POLLER,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug(
                    "Background private port refresh failed realm={} aid={}: {}",
                    realm,
                    wg_account_id,
                    exc,
                )
            finally:
                self._bg_port_refreshes.discard(key)

        task = loop.create_task(_runner(), name=f"wg-port-refresh-{realm}-{wg_account_id}")
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _fetch_and_save_private_port(
        self,
        *,
        row: WgAuthorizationRow,
        realm: Realm,
        wg_account_id: int,
        force_refresh: bool,
        decrypted_snap: dict[str, Any] | None,
        snap: Any | None,
        priority: int,
        allowed_owner_keys: set[str] | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        cache_ttl = self.settings.wg_port_cache_seconds
        if self.cipher is None:
            return None, {"mode": "approximate", "auth_status": "undecryptable", "stale": False, "fetched_at": 0}
        if len(self._port_locks) > 500:
            for k in [k for k, lk in list(self._port_locks.items()) if not lk.locked()]:
                self._port_locks.pop(k, None)
        lock = self._port_locks.setdefault((realm, wg_account_id), asyncio.Lock())
        async with lock:
            # Re-verify authorization is still active, owned by caller, and unchanged after acquiring lock
            fresh_row = self.repo.get_by_id(row.id)
            now_lock = int(time.time())
            if (
                fresh_row is None
                or fresh_row.status != "active"
                or fresh_row.token_expires_at <= now_lock
                or fresh_row.origin != self.settings.wg_auth_origin
                or (allowed_owner_keys is not None and fresh_row.owner_key not in allowed_owner_keys)
            ):
                is_owner_changed = (
                    fresh_row is not None
                    and allowed_owner_keys is not None
                    and fresh_row.owner_key not in allowed_owner_keys
                )
                return None, {
                    "mode": "approximate",
                    "auth_status": (
                        "revoked"
                        if (fresh_row is None or is_owner_changed)
                        else self.serialize_authorization(fresh_row)["status"]
                    ),
                    "stale": False,
                    "fetched_at": 0,
                }

            # Re-check cache after acquiring single-flight lock (avoid duplicate WG call if another
            # in-flight fetch just landed a fresh snapshot while we waited on the lock).
            snap2 = self.repo.get_snapshot(realm, wg_account_id)
            fresh_window = 5 if force_refresh else cache_ttl
            if (
                snap2 is not None
                and snap2.authorization_id == fresh_row.id
                and (now_lock - snap2.fetched_at) < fresh_window
                and self.cipher.has_kid(snap2.payload_kid)
            ):
                try:
                    cached_obj = self.cipher.decrypt_json(
                        snap2.payload_kid,
                        snap2.payload_ct,
                        aad=snapshot_aad(snap2.authorization_id, realm, wg_account_id),
                    )
                    self.repo.touch_last_used(fresh_row.id)
                    return cached_obj, {
                        "mode": "authorized",
                        "auth_status": self.serialize_authorization(fresh_row)["status"],
                        "stale": False,
                        "fetched_at": snap2.fetched_at,
                        "cache_ttl_s": cache_ttl,
                        "auth_row": fresh_row,
                    }
                except TokenUndecryptableError:
                    pass

            payload_obj: dict[str, Any] | None = None
            for attempt in range(2):
                try:
                    raw_token = self.cipher.decrypt_str(
                        fresh_row.token_kid,
                        fresh_row.token_ct,
                        aad=token_aad(fresh_row.id, fresh_row.realm, fresh_row.wg_account_id),
                    )
                    acct_info = await self.wg.get_account_private(
                        realm,
                        wg_account_id,
                        raw_token,
                        priority=priority,
                    )
                    priv = (acct_info or {}).get("private")
                    if not isinstance(priv, dict):
                        raise WGApiError("private_port_missing", code=407, wg_message="INVALID_ACCESS_TOKEN")
                    payload_obj = {
                        "port": [
                            int(x)
                            for x in (priv.get("port") or [])
                            if isinstance(x, int) or str(x).isdigit()
                        ],
                        "gold": int(priv.get("gold") or 0),
                        "credits": int(priv.get("credits") or 0),
                        "free_xp": int(priv.get("free_xp") or 0),
                        "nickname": str((acct_info or {}).get("nickname") or fresh_row.nickname),
                    }
                    break
                except WGApiError as exc:
                    if exc.code == 407 and exc.wg_message == "INVALID_ACCESS_TOKEN" and attempt == 0:
                        # Might have just been prolonged concurrently -> re-read row once,
                        # but never cross an ownership transfer boundary.
                        reread = self.repo.get_by_id(fresh_row.id)
                        if (
                            reread is not None
                            and allowed_owner_keys is not None
                            and reread.owner_key not in allowed_owner_keys
                        ):
                            return None, {
                                "mode": "approximate",
                                "auth_status": "revoked",
                                "stale": False,
                                "fetched_at": 0,
                            }
                        if (
                            reread is not None
                            and reread.status == "active"
                            and reread.token_gen != fresh_row.token_gen
                        ):
                            fresh_row = reread
                            continue
                    logger.warning(
                        "Private port refresh failed realm={} aid={} code={}",
                        realm,
                        wg_account_id,
                        exc.code,
                    )
                    break
                except TokenUndecryptableError:
                    break

            if payload_obj is not None:
                if allowed_owner_keys is not None:
                    post_fetch_row = self.repo.get_by_id(fresh_row.id)
                    if post_fetch_row is None or post_fetch_row.owner_key not in allowed_owner_keys:
                        return None, {
                            "mode": "approximate",
                            "auth_status": "revoked",
                            "stale": False,
                            "fetched_at": 0,
                        }
                s_kid, s_ct = self.cipher.encrypt_json(
                    payload_obj,
                    aad=snapshot_aad(fresh_row.id, realm, wg_account_id),
                )
                saved_snap = self.repo.upsert_snapshot(
                    realm=realm,
                    wg_account_id=wg_account_id,
                    authorization_id=fresh_row.id,
                    payload_kid=s_kid,
                    payload_ct=s_ct,
                    ship_count=len(payload_obj["port"]),
                    require_active_token_gen=fresh_row.token_gen,
                )
                if saved_snap is None:
                    # Authorization was revoked or rotated while WG fetch was in flight — never resurrect snapshot.
                    return None, {
                        "mode": "approximate",
                        "auth_status": "revoked",
                        "stale": False,
                        "fetched_at": 0,
                    }
                self.repo.touch_last_used(fresh_row.id)
                return payload_obj, {
                    "mode": "authorized",
                    "auth_status": self.serialize_authorization(fresh_row)["status"],
                    "stale": False,
                    "fetched_at": saved_snap.fetched_at,
                    "cache_ttl_s": cache_ttl,
                    "auth_row": fresh_row,
                }

            # Fallback to preserved stale snapshot if upstream failed (only if caller still owns the row)
            if allowed_owner_keys is not None:
                latest_row = self.repo.get_by_id(fresh_row.id)
                if latest_row is None or latest_row.owner_key not in allowed_owner_keys:
                    return None, {
                        "mode": "approximate",
                        "auth_status": "revoked",
                        "stale": False,
                        "fetched_at": 0,
                    }
                fresh_row = latest_row
            if decrypted_snap is not None and snap is not None and snap.authorization_id == fresh_row.id:
                return decrypted_snap, {
                    "mode": "authorized",
                    "auth_status": self.serialize_authorization(fresh_row)["status"],
                    "stale": True,
                    "fetched_at": snap.fetched_at,
                    "cache_ttl_s": cache_ttl,
                    "auth_row": fresh_row,
                }
            return None, {
                "mode": "approximate",
                "auth_status": self.serialize_authorization(fresh_row)["status"],
                "stale": False,
                "fetched_at": 0,
            }

    # ------------------------------------------------------------------
    # Permanent Keep-Alive Maintenance Tick & Loop
    # ------------------------------------------------------------------
    async def run_maintenance_tick(self) -> dict[str, int]:
        """Run one keep-alive maintenance pass on this origin only."""
        stats = {
            "reconciled": 0,
            "prolonged": 0,
            "failed": 0,
            "invalidated": 0,
            "rewrapped": 0,
            "expired": 0,
            "orphans_cleaned": 0,
            "circuit_broken": 0,
        }
        if not self.enabled or self.cipher is None or not self.settings.resolved_wg_auth_maintenance_enabled:
            return stats

        origin = self.settings.wg_auth_origin

        if not self._reconciled_once:
            stats["reconciled"] = self.repo.reconcile_drifted_owner_keys(origin=origin)
            self._reconciled_once = True

        # 1. Mark tokens past hard deadline expired
        stats["expired"] = self.repo.mark_expired_past_deadline(origin=origin)

        # 2. Key rotation rewrap (only rows whose kid != primary_kid and decryptable)
        for row in self.repo.list_needing_rewrap(origin=origin, primary_kid=self.cipher.primary_kid):
            if not self.cipher.has_kid(row.token_kid):
                continue
            try:
                pt = self.cipher.decrypt_str(
                    row.token_kid,
                    row.token_ct,
                    aad=token_aad(row.id, row.realm, row.wg_account_id),
                )
                new_kid, new_ct = self.cipher.encrypt_str(
                    pt,
                    aad=token_aad(row.id, row.realm, row.wg_account_id),
                )
                if self.repo.commit_rewrapped_token_cas(
                    row_id=row.id,
                    expected_gen=row.token_gen,
                    new_kid=new_kid,
                    new_ct=new_ct,
                ):
                    stats["rewrapped"] += 1
            except TokenUndecryptableError:
                continue

        # 3. Orphan GC BEFORE prolongation (ONLY app:<id> rows whose app_account was deleted by v6 code; NEVER raw Discord IDs)
        for orphan in self.repo.list_orphaned_app_auths(origin=origin):
            lease_token = self._new_lease_token()
            leased = self.repo.acquire_lease(
                orphan.id,
                lease_owner=lease_token,
                ttl_seconds=60,
                allowed_origin=origin,
            )
            if leased is None:
                continue
            if self.cipher.has_kid(leased.token_kid):
                with contextlib.suppress(TokenUndecryptableError, WGApiError):
                    pt = self.cipher.decrypt_str(
                        leased.token_kid,
                        leased.token_ct,
                        aad=token_aad(leased.id, leased.realm, leased.wg_account_id),
                    )
                    await self.wg.auth_logout(leased.realm, pt, priority=PRIORITY_POLLER)
            if self.repo.delete_authorization_and_snapshot(
                leased.id,
                realm=leased.realm,
                wg_account_id=leased.wg_account_id,
                audit_actor_id="system:orphan_gc",
                expected_gen=leased.token_gen,
                lease_owner=lease_token,
            ):
                stats["orphans_cleaned"] += 1

        # 4. Permanent keep-alive prolongation for active tokens with < 7 days left
        due = self.repo.list_due_for_prolong(
            origin=origin,
            wg_application_id_hash=self.settings.wg_application_id_hash,
            renew_before_ts=int(time.time()) + RENEW_BEFORE_EXPIRY_SECONDS,
        )
        error_counts: dict[str, int] = {}
        total_due = len(due)
        for row in due:
            outcome, err_code = await self.prolong_single(row, priority=PRIORITY_POLLER)
            if outcome == "prolonged":
                stats["prolonged"] += 1
            elif outcome == "invalidated":
                stats["invalidated"] += 1
            elif outcome == "failed":
                stats["failed"] += 1
                key = err_code or "unknown"
                error_counts[key] = error_counts.get(key, 0) + 1
                if (
                    error_counts[key] >= CIRCUIT_BREAKER_MIN_ERRORS
                    and total_due > 0
                    and (error_counts[key] / total_due) >= CIRCUIT_BREAKER_ERROR_RATIO
                ):
                    stats["circuit_broken"] = 1
                    logger.error(
                        "WG auth keep-alive circuit breaker tripped (code={}, failures={}/{}); halting tick",
                        key,
                        error_counts[key],
                        total_due,
                    )
                    break

        return stats

    async def maintenance_loop(self, shutdown_event: asyncio.Event) -> None:
        """Supervise permanent keep-alive loop every 6h +/- 30m jitter."""
        if not self.enabled or not self.settings.resolved_wg_auth_maintenance_enabled:
            return
        # Short initial delay after startup
        try:
            await asyncio.wait_for(shutdown_event.wait(), timeout=30.0)
            return
        except TimeoutError:
            pass

        while not shutdown_event.is_set():
            try:
                result = await self.run_maintenance_tick()
                logger.info("WG auth maintenance tick completed: {}", result)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("WG auth maintenance tick error ({}): {}", type(exc).__name__, exc)

            delay = MAINTENANCE_BASE_INTERVAL_SECONDS + random.randint(
                -MAINTENANCE_JITTER_SECONDS, MAINTENANCE_JITTER_SECONDS
            )
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=float(max(60, delay)))
            except TimeoutError:
                continue
